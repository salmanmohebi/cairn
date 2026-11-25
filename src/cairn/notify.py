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
  0.2.0: one bell item per run group. Alerts of runs of the same group (`Run.group`) fold into
  ONE notification while it was updated in the last FOLD_WINDOW: the row is pointed at the
  newest event, comes back unread (and out of Done; a snooze stays) and moves to the top. When
  the last running run of a group (2 runs or more) ends, its person hears "sweep finished"
  through the same item (also by e-mail: a folded item is mailed again only when its group
  has finished, not for each later failure). A Saved item never folds. `run_group_alert` gives
  the text people read ("12 failed: OOM 9, killed 3"; "sweep finished: 48 done, 12 failed"),
  computed from the runs when it is read, so nothing new is stored. Runs without a group
  behave as before.
- **reply**: `payload["reply_to_user_id(s)"]`, and the author of the thing that got a new
  comment (`comment.added`).
- **follow**: followers of the entity, of its parent (`payload["target_type"/"target_id"]`,
  `payload["thread_id"]`) and of the whole project. Noisy kinds (reactions, links) and the
  per-item events of a handover (`<type>.handed_over`) are skipped.

If a user matches several rules, the strongest reason wins
(mention > assigned > review_requested > reply > follow). In a private project only members are
notified; in a public project followers who are not members are notified too.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from cairn.db import utcnow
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
# 0.2.0 handover: each moved item gets a `<type>.handed_over` event (and a stopped step a
# `step.finished` with payload["handover"]); followers do not get one item each. The one
# `member.handed_over` event tells the new person (a mention) and the project's followers.
HANDOVER_SUMMARY_KIND = "member.handed_over"


def _quiet_for_followers(kind: str, payload: dict[str, Any]) -> bool:
    if kind.startswith(QUIET_FOR_FOLLOWERS):
        return True
    if kind.endswith(".handed_over") and kind != HANDOVER_SUMMARY_KIND:
        return True
    return payload.get("handover") is True and kind != HANDOVER_SUMMARY_KIND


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
    from cairn.models.log import Run

    if status == "done" and _ends_a_run(ev, payload):
        # 0.2.0: the last running run of a group ended -> "sweep finished" (one item per group)
        run = db.get(Run, ev.entity_id)
        if run is None or not run.group or not group_finished(db, run.project_id, run.group):
            return None
    else:
        if status not in RUN_ALERT_STATUSES and ev.kind not in ("run.failed", "run.lost"):
            return None
        if payload.get("from") == status:
            return None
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
    if not _quiet_for_followers(kind, payload):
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
        if reason == "run" and _fold_run_alert(db, event, user_id):
            continue
        db.add(
            Notification(
                user_id=user_id, project_id=event.project_id, event_id=event.id, reason=reason
            )
        )
    db.flush()


# --------------------------------------------------------------------------- run groups (0.2.0)

# Alerts of one run group fold into the group's item while that item was updated within this
# time; after it, the next alert starts a new item. Built in, nothing to configure.
FOLD_WINDOW = timedelta(hours=24)
# A group needs at least this many runs to be shown (and finished) as a group.
GROUP_MIN_RUNS = 2


def _ends_a_run(ev: Event, payload: dict[str, Any]) -> bool:
    """The event ends the run now (a status change, not a later edit of an ended run)."""
    frm = payload.get("from")
    if ev.kind == "run.finished":
        return frm != payload.get("status")
    return ev.kind == "run.updated" and isinstance(frm, str) and frm != payload.get("status")


def _group_runs(db: Session, project_id: str, group: str) -> list[Any]:
    from cairn.models.log import Run

    return list(
        db.execute(
            select(
                Run.id,
                Run.status,
                Run.end_reason,
                Run.heartbeat_at,
                Run.updated_at,
                Run.started_at,
                Run.created_at,
                Run.source,
                Run.ended_at,
            ).where(Run.project_id == project_id, Run.group == group)
        )
    )


def _lost(row: Any, now: datetime) -> bool:
    from cairn.experiments import is_lost

    return is_lost(row, now)  # duck-typed: is_lost reads only these columns


def group_finished(db: Session, project_id: str, group: str) -> bool:
    """The group has 2 runs or more and none of them is still running (a "Lost?" run does not
    count as running)."""
    rows = _group_runs(db, project_id, group)
    if len(rows) < GROUP_MIN_RUNS:
        return False
    now = utcnow()
    return not any(r.status == "running" and not _lost(r, now) for r in rows)


def reason_label(end_reason: str | None) -> str:
    """A short word for why a run ended: "OOM", "killed", "stopped", "exit 1", or the reason
    (as it was written: "ValueError: bad batch", matched without case)."""
    text = " ".join((end_reason or "").split())
    r = text.lower()
    if not r:
        return "no reason given"
    if "out of memory" in r or re.search(r"\boom\b", r) or "memoryerror" in r:
        return "OOM"
    if r.startswith("killed") or "time limit" in r or "preempt" in r or "sigkill" in r:
        return "killed"
    if r.startswith("stopped") or "sigint" in r or "ctrl-c" in r:
        return "stopped"
    m = re.match(r"exit code (-?\d+)", r)
    if m:
        # 137 / 143: SIGKILL / SIGTERM (the cluster or the kernel's OOM killer stopped it)
        return "killed" if m.group(1) in ("137", "143") else f"exit {m.group(1)}"
    return text if len(text) <= 40 else text[:39] + "…"


def _counted(pairs: list[tuple[str, int]], top: int = 3) -> str:
    if len(pairs) == 1:
        return pairs[0][0]  # one reason for all: "12 failed: OOM"
    # "OOM 9", but "exit 1 ×2" (a number after a code would read as part of it)
    shown = [f"{k} ×{n}" if k[-1:].isdigit() else f"{k} {n}" for k, n in pairs[:top]]
    rest = sum(n for _k, n in pairs[top:])
    if rest:
        shown.append(f"other {rest}")
    return ", ".join(shown)


def run_group_alert(db: Session, project_id: str, group: str) -> dict[str, Any] | None:
    """The text of a run group's bell item, from the runs now (None for a group of fewer than
    GROUP_MIN_RUNS runs: it shows as a single run, as before 0.2.0).

    {"name", "text", "finished", "runs", "done", "failed", "lost", "running", "reasons":
    [{"reason", "count"}]}. Counts are for the whole group, as on its runs page."""
    if not group:
        return None
    rows = _group_runs(db, project_id, group)
    if len(rows) < GROUP_MIN_RUNS:
        return None
    now = utcnow()
    lost = sum(1 for r in rows if r.status == "running" and _lost(r, now))
    running = sum(1 for r in rows if r.status == "running") - lost
    done = sum(1 for r in rows if r.status == "done")
    failed_rows = [r for r in rows if r.status == "failed"]
    by_reason: dict[str, int] = {}
    for r in failed_rows:
        key = reason_label(r.end_reason)
        by_reason[key] = by_reason.get(key, 0) + 1
    # most first; at the same count words ("OOM", "killed") before exit codes
    # (free text sorts by its lower case, so "Segfault" and "segfault" sort the same)
    reasons = sorted(
        by_reason.items(),
        key=lambda kv: (-kv[1], kv[0][-1:].isdigit(), kv[0] if kv[0] == "OOM" else kv[0].lower()),
    )
    failed = len(failed_rows)
    finished = running == 0
    why = _counted(reasons)
    if finished:
        parts = [f"{done} done"] if done or not (failed or lost) else []
        if failed:
            parts.append(f"{failed} failed" + (f" ({why})" if why else ""))
        if lost:
            parts.append(f"{lost} lost")
        text = "sweep finished: " + ", ".join(parts)
    else:
        text = f"{failed} failed" + (f": {why}" if why else "") if failed else ""
        if lost:
            text = f"{text}; {lost} lost" if text else f"{lost} lost"
        text = f"{text}; {running} still running" if text else f"{running} still running"
    return {
        "name": group,
        "text": text,
        "finished": finished,
        "runs": len(rows),
        "done": done,
        "failed": failed,
        "lost": lost,
        "running": running,
        "reasons": [{"reason": k, "count": n} for k, n in reasons],
    }


def run_group_of_event(db: Session, ev: Event) -> str:
    """The group of the run a run alert is about ("" when it has none or is not such an alert)."""
    if ev.entity_type != "run" or ev.kind == "run.reproduced":
        return ""
    from cairn.models.log import Run

    return db.scalar(select(Run.group).where(Run.id == ev.entity_id)) or ""


def _fold_run_alert(db: Session, event: Event, user_id: str) -> bool:
    """Fold a run alert into the user's open item of the same run group (True when folded)."""
    group = run_group_of_event(db, event)
    if not group:
        return False
    from cairn.models.log import Run

    now = utcnow()
    n = db.scalar(
        select(Notification)
        .join(Event, Event.id == Notification.event_id)
        .join(Run, Run.id == Event.entity_id)
        .where(
            Notification.user_id == user_id,
            Notification.project_id == event.project_id,
            Notification.reason == "run",
            Event.entity_type == "run",
            Event.kind != "run.reproduced",
            Run.project_id == event.project_id,
            Run.group == group,
            Notification.created_at >= now - FOLD_WINDOW,
            # a Saved item keeps what the person saved (that run); a new item starts
            Notification.saved_at.is_(None),
        )
        .order_by(Notification.created_at.desc())
        .limit(1)
    )
    if n is None:
        return False
    # the item now tells about the newest event: unread again, back from Done, on top.
    # A snooze stays (the person asked for quiet until then).
    n.event_id = event.id
    n.event = event
    n.created_at = now
    n.read_at = None
    n.done_at = None
    # E-mail (cairn.mail): the first alert of a group is mailed; later failures only fold, so
    # a long sweep does not send one e-mail per failure. When the group has finished, the item
    # may be mailed again ("sweep finished: 48 done, 12 failed").
    if n.emailed_at is not None and group_finished(db, event.project_id, group):
        n.emailed_at = None
    return True
