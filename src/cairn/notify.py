"""Notifications fan-out (module J owns this file).

`cairn.events.record_event` calls `on_event(db, event)` right after it inserts an event, inside a
SAVEPOINT: if this function raises, its changes are rolled back and the write still succeeds.

Who gets a notification for an event (one row per user and event, never the actor):

- **mention**: project members named with `@Name`, `@email` or `@email-local-part` in the
  Markdown fields of the event payload (`body`, `text`, `why`, ...). Code blocks are ignored.
  Also users listed in `payload["mention_user_ids"]`. A user is told about a mention in the same
  entity only once (editing a post does not notify again; `payload["is_first_post"]` with
  `thread_id` marks the first post of a thread, announced by "thread.created").
- **assigned**: `payload["assignee_user_id"]` (or the owner of `assignee_agent_id`) on
  created/opened/assigned/claimed/reported events.
- **review_requested**: `payload["reviewer_user_id(s)"]` / `payload["review_requested_user_ids"]`.
- **run** (pro round, M6): a run that failed or was lost (night build: or that someone else
  reproduced, `run.reproduced`) tells the person it belongs to (its
  creator, or the person of the agent that made it), also when that person made the change
  (the run usually ends while nobody watches it: a cluster job, an agent).
- **reply**: `payload["reply_to_user_id(s)"]`, and the author of the thing that got a new
  comment (`comment.added`).
- **follow**: followers of the entity, of its parent (`payload["target_type"/"target_id"]`,
  `payload["thread_id"]`) and of the whole project. Noisy kinds (reactions, links) are skipped.

If a user matches several rules, the strongest reason wins
(mention > assigned > review_requested > reply > follow). In a private project only members are
notified; in a public project followers who are not members are notified too.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from cairn.models.core import Agent, Event, Follow, Membership, Notification, Project, User

REASON_RANK = {
    "mention": 6,
    "assigned": 5,
    "review_requested": 4,
    "run": 3,
    "reply": 2,
    "follow": 1,
}
# M6: run statuses that reach the bell of the run's person ("lost": no update for a long time)
RUN_ALERT_STATUSES = ("failed", "lost")

# payload keys that may hold Markdown written by a person or an agent
TEXT_KEYS = (
    "body",
    "text",
    "title",
    "why",
    "how",
    "notes",
    "motivation",
    "hypothesis",
    "expected_outcome",
    "resolution",
    "context",
    "decision",
    "alternatives",
    "caption",
    "reason",
    "description",
    "intent",
    "workaround",
    "prompt",
    "critique",
    "comment",
)

ASSIGN_VERBS = {"created", "opened", "assigned", "claimed", "reported", "logged", "proposed"}

# kinds that never notify followers (too noisy)
QUIET_FOR_FOLLOWERS = ("reaction.", "link.", "follow.", "notification.")
# kinds that do not notify followers of the whole project (only followers of the entity)
QUIET_FOR_PROJECT = ("attachment.updated", "attachment.removed", "pointer.", "annotation.updated")

_FENCED = re.compile(r"```.*?```|~~~.*?~~~", re.S)
_INLINE_CODE = re.compile(r"`[^`\n]*`")
_AT = re.compile(r"(?<![\w@.+\-])@")


# --------------------------------------------------------------------------- mention parser


@dataclass(frozen=True)
class Member:
    user_id: str
    name: str
    email: str


def _aliases(members: list[Member]) -> list[tuple[str, str]]:
    """(alias, user_id), longest alias first. Aliases are lower case."""
    first_names: dict[str, set[str]] = {}
    for m in members:
        parts = m.name.split()
        if parts:
            first_names.setdefault(parts[0].lower(), set()).add(m.user_id)
    out: dict[str, set[str]] = {}
    for m in members:
        name = " ".join(m.name.split()).lower()
        email = m.email.lower()
        local = email.split("@", 1)[0]
        cands = {name, name.replace(" ", ""), email, local}
        parts = name.split()
        if parts and len(first_names.get(parts[0], ())) == 1:
            cands.add(parts[0])
        for a in cands:
            if a:
                out.setdefault(a, set()).add(m.user_id)
    # an alias shared by two people (e.g. two "Sam") is ambiguous: drop it
    pairs = [(a, next(iter(ids))) for a, ids in out.items() if len(ids) == 1]
    return sorted(pairs, key=lambda p: -len(p[0]))


def strip_code(md: str) -> str:
    return _INLINE_CODE.sub(" ", _FENCED.sub(" ", md or ""))


def parse_mentions(texts: Iterable[str | None], members: list[Member]) -> set[str]:
    """User ids of the members mentioned with @... in the texts (case-insensitive)."""
    aliases = _aliases(members)
    if not aliases:
        return set()
    found: set[str] = set()
    for raw in texts:
        if not raw or "@" not in raw:
            continue
        text = strip_code(raw)
        low = text.lower()
        for m in _AT.finditer(text):
            rest = low[m.end() :]
            for alias, user_id in aliases:
                if not rest.startswith(alias):
                    continue
                nxt = rest[len(alias) : len(alias) + 1]
                if nxt and (nxt.isalnum() or nxt in "_@"):
                    continue
                found.add(user_id)
                break
    return found


def project_members(db: Session, project_id: str) -> list[Member]:
    rows = db.execute(
        select(User.id, User.name, User.email)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.project_id == project_id)
    ).all()
    return [Member(r[0], r[1] or "", r[2] or "") for r in rows]


def mentioned_user_ids(db: Session, project_id: str, *texts: str | None) -> set[str]:
    """Members of the project mentioned in the texts."""
    return parse_mentions(texts, project_members(db, project_id))


def texts_of(payload: dict[str, Any]) -> list[str]:
    return [v for k in TEXT_KEYS if isinstance(v := payload.get(k), str) and v]


# --------------------------------------------------------------------------- fan-out


def _ids(payload: dict[str, Any], *keys: str) -> set[str]:
    out: set[str] = set()
    for k in keys:
        v = payload.get(k)
        if isinstance(v, str) and v:
            out.add(v)
        elif isinstance(v, list | tuple):
            out.update(x for x in v if isinstance(x, str) and x)
    return out


def _follow_targets(ev: Event, payload: dict[str, Any]) -> set[tuple[str, str]]:
    targets = {(ev.entity_type, ev.entity_id)}
    tt, tid = payload.get("target_type"), payload.get("target_id")
    if isinstance(tt, str) and isinstance(tid, str) and tt and tid:
        targets.add((tt, tid))
    if isinstance(payload.get("thread_id"), str):
        targets.add(("thread", payload["thread_id"]))
    return targets


def _target_author(db: Session, project_id: str, payload: dict[str, Any]) -> str | None:
    """Creator (user) of payload target_type/target_id, e.g. the author of a commented result."""
    from cairn import entities

    tt, tid = payload.get("target_type"), payload.get("target_id")
    if not (isinstance(tt, str) and isinstance(tid, str)) or tt == "project":
        return None
    kind = entities.REGISTRY.get(tt)
    if kind is None:
        return None
    row = db.get(kind.model, tid)
    if row is None or getattr(row, "project_id", None) != project_id:
        return None
    return getattr(row, "created_by_user_id", None)


def _run_alert_owner(db: Session, ev: Event, payload: dict[str, Any]) -> str | None:
    """The person a failed or lost run belongs to (None when the event is not such a change).
    Night build (item 9): also the person of a run that someone else reproduced (or tried to):
    `run.reproduced` on the original run."""
    if ev.entity_type != "run" or not (ev.kind or "").startswith("run."):
        return None
    if ev.kind == "run.reproduced":
        from cairn.models.log import Run

        run = db.get(Run, ev.entity_id)
        if run is None:
            return None
        owner = run.created_by_user_id
        if owner is None and run.created_by_agent_id:
            owner = db.scalar(
                select(Agent.owner_user_id).where(Agent.id == run.created_by_agent_id)
            )
        return None if owner == ev.actor_user_id else owner
    status = payload.get("status")
    if status not in RUN_ALERT_STATUSES and ev.kind not in ("run.failed", "run.lost"):
        return None
    if payload.get("from") == status:
        return None
    from cairn.models.log import Run

    run = db.get(Run, ev.entity_id)
    if run is None:
        return None
    if run.created_by_user_id:
        return run.created_by_user_id
    if run.created_by_agent_id:
        return db.scalar(select(Agent.owner_user_id).where(Agent.id == run.created_by_agent_id))
    return None


def recipients(db: Session, ev: Event) -> dict[str, str]:
    """{user_id: reason} for an event (see the module docstring)."""
    payload: dict[str, Any] = ev.payload or {}
    kind = ev.kind or ""
    verb = kind.rsplit(".", 1)[-1]
    out: dict[str, str] = {}

    def give(user_ids: Iterable[str | None], reason: str) -> None:
        for uid in user_ids:
            if not uid:
                continue
            if REASON_RANK[reason] > REASON_RANK.get(out.get(uid, ""), 0):
                out[uid] = reason

    members = project_members(db, ev.project_id)
    member_ids = {m.user_id for m in members}

    # mentions (only members can be mentioned)
    if not kind.startswith(("reaction.", "link.")):
        mentioned = parse_mentions(texts_of(payload), members)
        mentioned |= _ids(payload, "mention_user_ids") & member_ids
        if mentioned:
            same = [and_(Event.entity_type == ev.entity_type, Event.entity_id == ev.entity_id)]
            if payload.get("is_first_post") and isinstance(payload.get("thread_id"), str):
                # the first post of a thread was announced by "thread.created"
                same.append(
                    and_(Event.entity_type == "thread", Event.entity_id == payload["thread_id"])
                )
            already = set(
                db.scalars(
                    select(Notification.user_id)
                    .join(Event, Event.id == Notification.event_id)
                    .where(
                        Notification.user_id.in_(mentioned),
                        Notification.reason == "mention",
                        Event.project_id == ev.project_id,
                        or_(*same),
                    )
                )
            )
            give(mentioned - already, "mention")

    # assignment
    if verb in ASSIGN_VERBS:
        assignees = _ids(payload, "assignee_user_id", "assignee_user_ids")
        agent_ids = _ids(payload, "assignee_agent_id")
        if agent_ids:
            assignees |= set(db.scalars(select(Agent.owner_user_id).where(Agent.id.in_(agent_ids))))
        give(assignees, "assigned")

    # review requests
    give(
        _ids(payload, "reviewer_user_id", "reviewer_user_ids", "review_requested_user_ids"),
        "review_requested",
    )

    # replies
    replies = _ids(payload, "reply_to_user_id", "reply_to_user_ids")
    if kind == "comment.added":
        author = _target_author(db, ev.project_id, payload)
        if author:
            replies.add(author)
    give(replies, "reply")

    # a failed or lost run: the person it belongs to
    run_owner = _run_alert_owner(db, ev, payload)
    give([run_owner], "run")

    # followers
    if not kind.startswith(QUIET_FOR_FOLLOWERS):
        conds = [
            and_(Follow.target_type == t, Follow.target_id == i)
            for t, i in _follow_targets(ev, payload)
        ]
        if not kind.startswith(QUIET_FOR_PROJECT):
            conds.append(and_(Follow.target_type.is_(None), Follow.target_id.is_(None)))
        followers = db.scalars(
            select(Follow.user_id).where(Follow.project_id == ev.project_id, or_(*conds))
        )
        give(followers, "follow")

    # never the actor; in private projects only members. An agent may ask its own person to
    # check something (request_check): that one request still reaches the person.
    # A failed run always reaches its own person (they may have started it hours ago).
    keep_actor = out.get(ev.actor_user_id or "") == "run" or (
        ev.actor_agent_id and out.get(ev.actor_user_id or "") == "review_requested"
    )
    if not keep_actor:
        out.pop(ev.actor_user_id or "", None)
    if out:
        project = db.get(Project, ev.project_id)
        if project is None or project.visibility != "public":
            out = {u: r for u, r in out.items() if u in member_ids}
            if project is not None and out:
                out = _drop_guests_who_cannot_see(db, project, ev, out)
        else:
            # mentions/assignments only make sense for people who exist
            known = set(db.scalars(select(User.id).where(User.id.in_(list(out)))))
            out = {u: r for u, r in out.items() if u in known}
    return out


def _drop_guests_who_cannot_see(
    db: Session, project: Project, ev: Event, out: dict[str, str]
) -> dict[str, str]:
    """Guests (module L) get notified only about items in their scopes."""
    from cairn.permissions import GuestScope, Visibility

    guests = {
        m.user_id: m
        for m in db.scalars(
            select(Membership).where(
                Membership.project_id == project.id,
                Membership.role == "guest",
                Membership.user_id.in_(list(out)),
            )
        )
    }
    if not guests:
        return out
    keep: dict[str, str] = {}
    for user_id, reason in out.items():
        m = guests.get(user_id)
        if m is None or Visibility(db, project, GuestScope.parse(m.scopes or [])).event(ev):
            keep[user_id] = reason
    return keep


# PLAN A10: agents cannot flood a person. At most this many follow/reply notifications per person
# per hour come from agent events; mentions, assignments and check requests always come through.
AGENT_NOTIFY_PER_HOUR = 5
_ALWAYS = {"mention", "assigned", "review_requested", "run"}


def _agent_quota_left(db: Session, user_ids: list[str]) -> dict[str, int]:
    from datetime import timedelta

    from sqlalchemy import func

    from cairn.db import utcnow

    if not user_ids:
        return {}
    since = utcnow() - timedelta(hours=1)
    rows = db.execute(
        select(Notification.user_id, func.count())
        .join(Event, Event.id == Notification.event_id)
        .where(
            Notification.user_id.in_(user_ids),
            Notification.created_at >= since,
            Event.actor_agent_id.is_not(None),
            Notification.reason.not_in(list(_ALWAYS)),
        )
        .group_by(Notification.user_id)
    ).all()
    used = {u: n for u, n in rows}
    return {u: AGENT_NOTIFY_PER_HOUR - used.get(u, 0) for u in user_ids}


def on_event(db: Session, event: Event) -> None:
    """Create Notification rows for this event."""
    if not event.project_id:
        return
    found = recipients(db, event)
    if event.actor_agent_id and found:
        left = _agent_quota_left(db, [u for u, r in found.items() if r not in _ALWAYS])
        found = {u: r for u, r in found.items() if r in _ALWAYS or left.get(u, 0) > 0}
    for user_id, reason in found.items():
        db.add(
            Notification(
                user_id=user_id, project_id=event.project_id, event_id=event.id, reason=reason
            )
        )
    db.flush()
