"""Hand over a member's open work (release 0.2.0; functional plan "Later" item 1, research M10).

When a person leaves a project (or an owner removes them), their open work must not get lost:

| Kind      | What counts as open                                       | What "hand over" does            |
|-----------|-----------------------------------------------------------|----------------------------------|
| tasks     | not done, assigned to the person (or one of their agents) | assignee -> the new person       |
| issues    | open or confirmed, assigned to the person                  | assignee -> the new person       |
| ideas     | raw / discussing / planned / testing, owned by the person  | owner -> the new person          |
| steps     | planned or running, by the person (or their agents)        | kept as they are (who did the    |
|           |                                                           | work stays true); the new person |
|           |                                                           | follows them; optional: stop     |
|           |                                                           | them (abandoned, with a note)    |
| datasets  | active, added by the person (or their agents)              | the new person follows them and  |
|           |                                                           | is named as the contact          |
| results   | not checked and not retracted, by the person (or agents)   | the new person follows them      |
| tokens    | agent tokens of the person that can use this project       | revoked (never moved): a token   |
|           |                                                           | only for this project is revoked;|
|           |                                                           | a token for more projects loses  |
|           |                                                           | this one (see below)             |

A token for "all projects" (`project_ids` None) is not changed when the person also leaves the
project (`removing=True`, as the web drawer does): it follows the person's memberships, so it
stops working here at once and still works in projects they join later. When the person stays
a member, it cannot lose one project without a list: it becomes a token for the projects the
person is in now, and the Handover doc says so (it does not work in projects joined later).

Authorship never changes: a step, dataset or result keeps its `by:`; from then on it counts as
open work of the new person (`holders`: the last `<type>.handed_over` event names who took it
over; the event log is in the folder too, under `.cairn/`). Assignees and owners are
written to the item files as usual (`assignee:` / `owner:` front matter), so the project folder
stays the truth. Each moved item gets a `<type>.handed_over` event, and the whole handover is one
`member.handed_over` event plus a "Handover: <person> to <person>" doc in the folder that lists
every item and has empty sections for the human part (known quirks, what I would do next, who to
ask). The new person gets one notification (a mention in that event), not one per item
(`notify` does not tell followers about the per-item events).

Follows are instance state (only in the database). The handover's follows come back from the
event log on a rebuild into a new database (`restore_follows`, called by `vault.reader`), so a
rebuild from the folder loses nothing of a handover.

Callers check permissions and commit. `api/projects.py` (REST), `mcp_tools/handover.py` (read
only) and `cli_export.py` (`cairn handover`) use this module.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from cairn import entities
from cairn.auth import Actor
from cairn.db import utcnow
from cairn.enums import status_word
from cairn.events import record_event
from cairn.models.core import Agent, ApiToken, Event, Follow, Membership, Project, User
from cairn.models.data import Dataset, Issue
from cairn.models.ideas import Idea
from cairn.models.log import Finding, Step
from cairn.models.tasks import Task

# Display order and the words used in lists, the doc, the CLI and the web drawer.
KINDS: tuple[str, ...] = ("tasks", "issues", "ideas", "steps", "datasets", "results", "tokens")
KIND_WORDS: dict[str, tuple[str, str]] = {
    "tasks": ("open task", "open tasks"),
    "issues": ("data issue", "data issues"),
    "ideas": ("idea", "ideas"),
    "steps": ("running step", "running steps"),
    "datasets": ("dataset", "datasets"),
    "results": ("unchecked result", "unchecked results"),
    "tokens": ("agent token", "agent tokens"),
}
OPEN_TASK = ("backlog", "todo", "doing", "review")
OPEN_ISSUE = ("open", "confirmed")
OPEN_IDEA = ("raw", "discussing", "planned", "testing")
OPEN_STEP = ("planned", "running")
# who may take over open work: a person who can write in the project
TARGET_ROLES = ("owner", "editor")
LIMIT_PER_KIND = 500  # a list longer than this is cut (the count stays right)


@dataclass
class Item:
    kind: str
    type: str  # entity type ("task", "finding", ...) or "token"
    id: str
    ref: str  # "task:12", "finding:<id>", "token:<prefix>"
    title: str
    status: str = ""
    url: str = ""
    note: str = ""  # one short extra line ("since 2 Nov", "for all projects", ...)

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "type": self.type,
            "id": self.id,
            "ref": self.ref,
            "title": self.title,
            "status": self.status,
            "url": self.url,
            "note": self.note,
        }


@dataclass
class OpenWork:
    person: User
    items: dict[str, list[Item]] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    def summary(self) -> str:
        """ "3 open tasks, 1 running step and 2 agent tokens" (or "nothing open")."""
        return summary_words(self.counts)


def summary_words(counts: dict[str, int]) -> str:
    parts = []
    for k in KINDS:
        n = counts.get(k, 0)
        if n:
            one, many = KIND_WORDS[k]
            parts.append(f"{n} {one if n == 1 else many}")
    if not parts:
        return "nothing open"
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


# --------------------------------------------------------------------------- finding people


def find_member(db: Session, project: Project, key: str) -> Membership | None:
    """A member by user id, handle (with or without @), email, or exact name (when unique)."""
    key = (key or "").strip()
    if not key:
        return None
    base = select(Membership).join(User, User.id == Membership.user_id)
    base = base.where(Membership.project_id == project.id)
    m = db.scalar(base.where(Membership.user_id == key))
    if m is not None:
        return m
    low = key.lower().lstrip("@")
    m = db.scalar(base.where(func.lower(Membership.handle) == low))
    if m is not None:
        return m
    m = db.scalar(base.where(func.lower(User.email) == key.lower()))
    if m is not None:
        return m
    rows = list(db.scalars(base.where(func.lower(User.name) == key.lower())))
    return rows[0] if len(rows) == 1 else None


def _agent_ids(db: Session, user_id: str) -> list[str]:
    return list(db.scalars(select(Agent.id).where(Agent.owner_user_id == user_id)))


def _by_person(model: Any, user_id: str, agent_ids: list[str]) -> Any:
    """Rows made by the person, or by one of their agents."""
    conds = [model.created_by_user_id == user_id]
    if agent_ids:
        conds.append(model.created_by_agent_id.in_(agent_ids))
    return or_(*conds)


# Kinds that keep their author: who answers for them after a handover is in the event log
# (`<type>.handed_over`, payload to_user_id), which the folder keeps under .cairn/ as well.
HELD_TYPES = ("step", "dataset", "finding")


def holders(db: Session, project_id: str) -> dict[tuple[str, str], str]:
    """(type, id) -> the person who took the item over last (only items that were handed over)."""
    out: dict[tuple[str, str], str] = {}
    rows = db.execute(
        select(Event.entity_type, Event.entity_id, Event.payload)
        .where(
            Event.project_id == project_id,
            Event.kind.in_([f"{t}.handed_over" for t in HELD_TYPES]),
        )
        .order_by(Event.seq)
    )
    for etype, eid, payload in rows:
        to = (payload or {}).get("to_user_id") if isinstance(payload, dict) else None
        if to:
            out[(etype, eid)] = to
    return out


def _held_by(
    model: Any,
    etype: str,
    user_id: str,
    agent_ids: list[str],
    held: dict[tuple[str, str], str],
) -> Any:
    """Rows this person answers for: made by them (or their agents) and not handed to someone
    else, or handed to them."""
    away = [i for (t, i), u in held.items() if t == etype and u != user_id]
    mine = [i for (t, i), u in held.items() if t == etype and u == user_id]
    own = _by_person(model, user_id, agent_ids)
    if away:
        own = and_(own, model.id.not_in(away))
    return or_(own, model.id.in_(mine)) if mine else own


def _day(ts: datetime | None) -> str:
    if ts is None:
        return ""
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return ts.date().isoformat()


# --------------------------------------------------------------------------- open work


def _rows(db: Session, stmt: Any, limit: int) -> tuple[list[Any], int]:
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = list(db.scalars(stmt.limit(limit))) if total else []
    return rows, total


def _token_rows(db: Session, project: Project, user_id: str) -> list[ApiToken]:
    now = utcnow()
    rows = db.scalars(
        select(ApiToken)
        .where(
            ApiToken.user_id == user_id,
            ApiToken.agent_id.is_not(None),
            ApiToken.revoked_at.is_(None),
        )
        .order_by(ApiToken.created_at)
    )
    out = []
    for t in rows:
        exp = t.expires_at
        if exp is not None:
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=UTC)
            if exp <= now:
                continue
        if t.project_ids is None or project.id in (t.project_ids or []):
            out.append(t)
    return out


def open_work(
    db: Session,
    project: Project,
    user_id: str,
    *,
    with_tokens: bool = True,
    limit: int = LIMIT_PER_KIND,
) -> OpenWork:
    """Everything of one person in one project that someone must take over (see the table at
    the top). `with_tokens=False` counts the tokens but leaves out their names."""
    person = db.get(User, user_id)
    if person is None:
        raise ValueError("No such person")
    slug = project.slug
    agents = _agent_ids(db, user_id)
    held = holders(db, project.id)
    work = OpenWork(person=person)

    def url(etype: str, row: Any) -> str:
        return entities.entity_url(db, slug, etype, row)

    # tasks: an agent assignment always carries its person (tasks.resolve_assignee)
    stmt = (
        select(Task)
        .where(
            Task.project_id == project.id,
            Task.status.in_(OPEN_TASK),
            or_(
                Task.assignee_user_id == user_id,
                *([Task.assignee_agent_id.in_(agents)] if agents else []),
            ),
        )
        .order_by(Task.number)
    )
    rows, n = _rows(db, stmt, limit)
    work.items["tasks"] = [
        Item("tasks", "task", t.id, f"task:{t.number}", t.title, t.status, url("task", t))
        for t in rows
    ]
    work.counts["tasks"] = n

    stmt = (
        select(Issue)
        .where(
            Issue.project_id == project.id,
            Issue.status.in_(OPEN_ISSUE),
            Issue.assignee_user_id == user_id,
        )
        .order_by(Issue.number)
    )
    rows, n = _rows(db, stmt, limit)
    work.items["issues"] = [
        Item("issues", "issue", i.id, f"issue:{i.number}", i.title, i.status, url("issue", i))
        for i in rows
    ]
    work.counts["issues"] = n

    stmt = (
        select(Idea)
        .where(
            Idea.project_id == project.id,
            Idea.status.in_(OPEN_IDEA),
            Idea.owner_user_id == user_id,
        )
        .order_by(Idea.number)
    )
    rows, n = _rows(db, stmt, limit)
    work.items["ideas"] = [
        Item("ideas", "idea", i.id, f"idea:{i.number}", i.title, i.status, url("idea", i))
        for i in rows
    ]
    work.counts["ideas"] = n

    stmt = (
        select(Step)
        .where(
            Step.project_id == project.id,
            Step.status.in_(OPEN_STEP),
            _held_by(Step, "step", user_id, agents, held),
        )
        .order_by(Step.created_at)
    )
    rows, n = _rows(db, stmt, limit)
    work.items["steps"] = [
        Item(
            "steps",
            "step",
            s.id,
            f"step:{s.id}",
            s.title,
            s.status,
            url("step", s),
            f"since {_day(s.started_at or s.created_at)}",
        )
        for s in rows
    ]
    work.counts["steps"] = n

    stmt = (
        select(Dataset)
        .where(
            Dataset.project_id == project.id,
            Dataset.status == "active",
            _held_by(Dataset, "dataset", user_id, agents, held),
        )
        .order_by(Dataset.name)
    )
    rows, n = _rows(db, stmt, limit)
    work.items["datasets"] = [
        Item("datasets", "dataset", d.id, f"dataset:{d.slug}", d.name, d.status, url("dataset", d))
        for d in rows
    ]
    work.counts["datasets"] = n

    stmt = (
        select(Finding)
        .where(
            Finding.project_id == project.id,
            Finding.status != "retracted",
            or_(Finding.checked_at.is_(None), Finding.status == "draft"),
            _held_by(Finding, "finding", user_id, agents, held),
        )
        .order_by(Finding.created_at)
    )
    rows, n = _rows(db, stmt, limit)
    work.items["results"] = [
        Item(
            "results",
            "finding",
            f.id,
            f"result:{f.id}",
            f.title,
            f.status,
            url("finding", f),
            "made by an agent" if f.created_by_agent_id else "",
        )
        for f in rows
    ]
    work.counts["results"] = n

    tokens = _token_rows(db, project, user_id)
    work.counts["tokens"] = len(tokens)
    work.items["tokens"] = (
        [
            Item(
                "tokens",
                "token",
                t.id,
                f"token:{t.prefix}",
                f"{t.agent.name if t.agent else 'agent'}: {t.name}",
                "active",
                "",
                "only this project" if t.project_ids == [project.id] else "also other projects",
            )
            for t in tokens
        ]
        if with_tokens
        else []
    )
    return work


# --------------------------------------------------------------------------- hand over


@dataclass
class HandoverResult:
    moved: dict[str, int] = field(default_factory=dict)
    steps_stopped: int = 0
    tokens_revoked: int = 0
    tokens_narrowed: int = 0
    doc_id: str | None = None
    doc_title: str | None = None
    doc_url: str | None = None
    event_id: str | None = None

    @property
    def total(self) -> int:
        return sum(self.moved.values())


def _follow(db: Session, project_id: str, user_id: str, etype: str, eid: str) -> bool:
    """Follow the item (True when a new follow was added)."""
    exists = db.scalar(
        select(Follow.id).where(
            Follow.user_id == user_id,
            Follow.project_id == project_id,
            Follow.target_type == etype,
            Follow.target_id == eid,
        )
    )
    if exists is not None:
        return False
    db.add(Follow(user_id=user_id, project_id=project_id, target_type=etype, target_id=eid))
    return True


def _member_ids(db: Session, user_id: str) -> list[str]:
    return list(db.scalars(select(Membership.project_id).where(Membership.user_id == user_id)))


def _tokens_line(pname: str, revoked: int, narrowed: dict[str, int]) -> str:
    """The "Agent tokens" line of the Handover doc ("" when no token changed)."""

    def tokens(n: int) -> str:
        return f"{n} agent token{'s' if n != 1 else ''} of {pname}"

    bits = []
    if revoked:
        bits.append(f"{tokens(revoked)} revoked")
    n = narrowed.get("list", 0) + narrowed.get("all", 0)
    if n:
        bits.append(
            f"{tokens(n)} no longer work{'s' if n == 1 else ''} in this project "
            f"({'it still works' if n == 1 else 'they still work'} in {pname}'s other projects)"
        )
    n = narrowed.get("fixed", 0)
    if n:
        bits.append(
            f"{tokens(n)} for all projects no longer work{'s' if n == 1 else ''} in this "
            f"project: {'it works' if n == 1 else 'they work'} only in the other projects "
            f"{pname} is in now, not in projects {pname} joins later"
        )
    return "; ".join(bits) + "." if bits else ""


def restore_follows(db: Session, project: Project) -> int:
    """Give the people who took over work their follows again, from the event log
    (`<type>.handed_over` and `member.handed_over`, payload `to_user_id`). For a rebuild from
    the folder into a new database: follows live only in the database. Only members, and only
    items that exist. Returns the number of follows added."""
    from cairn.models.docs import Doc

    members = set(db.scalars(select(Membership.user_id).where(Membership.project_id == project.id)))
    rows = db.execute(
        select(Event.kind, Event.entity_type, Event.entity_id, Event.payload)
        .where(Event.project_id == project.id, Event.kind.like("%.handed_over"))
        .order_by(Event.seq)
    )
    added = 0
    seen: set[tuple[str, str, str]] = set()
    for kind, etype, eid, payload in rows:
        to = (payload or {}).get("to_user_id") if isinstance(payload, dict) else None
        if not isinstance(to, str) or to not in members:
            continue
        if kind == "member.handed_over":
            etype, eid = "doc", str((payload or {}).get("doc_id") or eid)
            model: Any = Doc
        else:
            reg = entities.REGISTRY.get(etype)
            model = reg.model if reg is not None else None
        row = db.get(model, eid) if model is not None else None
        if row is None or getattr(row, "project_id", None) != project.id:
            continue
        key = (to, etype, eid)
        if key in seen:
            continue
        seen.add(key)
        added += _follow(db, project.id, to, etype, eid)
    db.flush()
    return added


def _bullets(items: Iterable[Item], extra: str = "") -> list[str]:
    out = []
    for i in items:
        if i.type == "token":
            out.append(f"- {i.title} ({i.note})")
            continue
        label = " ".join(i.title.replace("[", "(").replace("]", ")").replace("|", "/").split())
        ref = f"finding:{i.id}" if i.type == "finding" else i.ref
        bits = [b for b in (status_word(i.status), i.note) if b]
        tail = f" ({', '.join(bits)})" if bits else ""
        out.append(f"- [[{ref}|{label}]]{tail}{extra}")
    return out


def doc_body(
    work: OpenWork,
    target: User,
    actor: Actor,
    *,
    stopped_steps: bool,
    tokens_line: str,
) -> str:
    """The Markdown of the "Handover" doc: the lists, then three empty human sections."""
    p, t = work.person.name, target.name
    who = actor.display
    day = utcnow().date().isoformat()
    lines = [
        (
            f"{p} handed over their open work to {t} on {day}."
            if actor.user_id == work.person.id and actor.agent is None
            else f"{who} handed over the open work of {p} to {t} on {day}."
        ),
        "",
        f"{t} now owns the tasks, data issues and ideas below. Steps, datasets and results keep "
        f"their author; {t} follows them and is the person to ask.",
    ]
    sections = (
        ("tasks", "Tasks"),
        ("issues", "Data issues"),
        ("ideas", "Ideas"),
        (
            "steps",
            "Running steps (stopped at the handover)" if stopped_steps else "Running steps",
        ),
        ("datasets", "Datasets"),
        ("results", "Results that still need a check"),
    )
    for kind, title in sections:
        items = work.items.get(kind) or []
        n = work.counts.get(kind, 0)
        if not n:
            continue
        lines += ["", f"## {title} ({n})", ""]
        if kind == "datasets":
            lines += [f"{t} is the contact for these now.", ""]
        lines += _bullets(items)
        if n > len(items):
            lines.append(f"- … and {n - len(items)} more")
    if tokens_line:
        lines += ["", "## Agent tokens", "", tokens_line]
    lines += [
        "",
        "## Known quirks",
        "",
        f"_{p}: odd data, scripts that need care, things that are easy to get wrong._",
        "",
        "## What I would do next",
        "",
        "_The next steps, in order._",
        "",
        "## Who to ask",
        "",
        "_People inside or outside the team who know the details._",
        "",
    ]
    return "\n".join(lines)


def _doc_title(db: Session, project: Project, person: User, target: User) -> str:
    from cairn.api.docs import _title_taken

    base = f"Handover: {person.name} to {target.name}"
    title, n = base, 2
    day = utcnow().date().isoformat()
    if _title_taken(db, project.id, title):
        title = f"{base} ({day})"
    while _title_taken(db, project.id, title):
        title = f"{base} ({day}, {n})"
        n += 1
    return title[:300]


def hand_over(
    db: Session,
    project: Project,
    actor: Actor,
    person: Membership,
    target: Membership,
    *,
    stop_steps: bool = False,
    removing: bool = False,
) -> HandoverResult:
    """Move the open work of `person` to `target` (see the table at the top). Records events,
    writes the Handover doc, revokes the agent tokens. `removing`: the caller removes the
    person from the project right after (their tokens for all projects then stay as they are).
    Does not check permissions, does not commit. Raises ValueError for a bad target."""
    if target.user_id == person.user_id:
        raise ValueError("Pick another member to take over the work.")
    if target.role not in TARGET_ROLES:
        raise ValueError(
            f"{target.user.name} is a {target.role}. Only owners and editors can take over work."
        )
    uid, to = person.user_id, target.user_id
    pname, tname = person.user.name, target.user.name
    work = open_work(db, project, uid, limit=10_000)
    res = HandoverResult()
    if work.total == 0:
        return res
    now = utcnow()
    common = {"from_user_id": uid, "to_user_id": to}

    def moved(kind: str, etype: str, row: Any, label: str, extra: dict | None = None) -> None:
        record_event(
            db,
            project.id,
            actor,
            f"{etype}.handed_over",
            etype,
            row.id,
            f"Handed over {label} from {pname} to {tname}",
            {**common, **(extra or {}), "stage": getattr(row, "stage", None)},
        )
        _follow(db, project.id, to, etype, row.id)
        res.moved[kind] = res.moved.get(kind, 0) + 1

    for it in work.items.get("tasks", []):
        t = db.get(Task, it.id)
        if t is None:
            continue
        t.assignee_user_id, t.assignee_agent_id = to, None
        t.updated_at = now
        moved("tasks", "task", t, f"task #{t.number}", {"number": t.number})
    for it in work.items.get("issues", []):
        i = db.get(Issue, it.id)
        if i is None:
            continue
        i.assignee_user_id = to
        i.updated_at = now
        moved("issues", "issue", i, f"issue #{i.number}", {"number": i.number})
    for it in work.items.get("ideas", []):
        idea = db.get(Idea, it.id)
        if idea is None:
            continue
        idea.owner_user_id = to
        idea.updated_at = now
        moved("ideas", "idea", idea, f"idea #{idea.number}", {"number": idea.number})
    for it in work.items.get("steps", []):
        s = db.get(Step, it.id)
        if s is None:
            continue
        moved("steps", "step", s, f'step "{s.title}"')
        if stop_steps:
            s.status = "abandoned"
            s.ended_at = now
            if s.started_at is None:
                s.started_at = now
            note = f"Stopped at the handover: {pname} left the project; {tname} takes over."
            s.outcome = f"{s.outcome}\n\n{note}".strip() if s.outcome else note
            s.updated_at = now
            record_event(
                db,
                project.id,
                actor,
                "step.finished",
                "step",
                s.id,
                f'Abandoned step "{s.title}"',
                {"stage": s.stage, "status": "abandoned", "outcome": s.outcome, "handover": True},
            )
            res.steps_stopped += 1
    for it in work.items.get("datasets", []):
        d = db.get(Dataset, it.id)
        if d is not None:
            moved("datasets", "dataset", d, f'dataset "{d.name}"')
    for it in work.items.get("results", []):
        f = db.get(Finding, it.id)
        if f is not None:
            moved("results", "finding", f, f'result "{f.title}"')

    tokens_info = []
    other_projects = [p for p in _member_ids(db, uid) if p != project.id]
    narrowed = {"list": 0, "all": 0, "fixed": 0}  # how each narrowed token changed
    for tok in _token_rows(db, project, uid):
        if not tok.project_ids:  # None or []: every project of the person
            rest = list(other_projects)
            how = "all" if removing else "fixed"
        else:
            rest = [p for p in tok.project_ids if p != project.id]
            how = "list"
        if not rest:
            tok.revoked_at = now
            res.tokens_revoked += 1
            action = "revoked"
        else:
            if how != "all":  # "all": the membership check stops it here after the removal
                tok.project_ids = rest
            res.tokens_narrowed += 1
            narrowed[how] += 1
            action = "other projects only"
        tokens_info.append(
            {"id": tok.id, "prefix": tok.prefix, "agent_id": tok.agent_id, "action": action}
        )

    tokens_line = _tokens_line(pname, res.tokens_revoked, narrowed)

    from cairn.api.docs import create_doc

    doc = create_doc(
        db,
        project,
        actor,
        title=_doc_title(db, project, person.user, target.user),
        body=doc_body(work, target.user, actor, stopped_steps=stop_steps, tokens_line=tokens_line),
        kind="note",
        message=f"Handover of {pname} to {tname}",
        event_payload={"handover": True},
    )
    _follow(db, project.id, to, "doc", doc.id)
    res.doc_id, res.doc_title = doc.id, doc.title
    res.doc_url = entities.entity_url(db, project.slug, "doc", doc)
    counts = {k: v for k, v in res.moved.items() if v}
    if tokens_info:
        counts["tokens"] = len(tokens_info)
    ev = record_event(
        db,
        project.id,
        actor,
        "member.handed_over",
        "doc",
        doc.id,
        f"Handed over the open work of {pname} to {tname} ({summary_words(counts)})",
        {
            **common,
            "counts": counts,
            "steps_stopped": res.steps_stopped,
            "tokens": tokens_info,
            "doc_id": doc.id,
            # one notification for the new person, not one per item
            "mention_user_ids": [to] if to != actor.user_id else [],
        },
    )
    res.event_id = ev.id
    return res


def as_text(work: OpenWork, per_kind: int = 20) -> str:
    """Plain text for the MCP tool and the CLI."""
    if work.total == 0:
        return f"{work.person.name} has nothing open in this project."
    lines = [f"{work.person.name} has {work.summary()}:"]
    for k in KINDS:
        items = work.items.get(k) or []
        n = work.counts.get(k, 0)
        if not n:
            continue
        lines.append(f"{KIND_WORDS[k][1].capitalize()} ({n}):")
        for i in items[:per_kind]:
            bits = [b for b in (i.status, i.note) if b]
            tail = f" ({', '.join(bits)})" if bits else ""
            lines.append(
                f"  {i.ref}  {i.title}{tail}" if i.type != "token" else f"  {i.title}{tail}"
            )
        if n > min(len(items), per_kind):
            lines.append(f"  … and {n - min(len(items), per_kind)} more")
    return "\n".join(lines)
