"""Waiting for you (pro round D1): agent proposals that need a person.

One rule decides what waits (principle 5): only changes to the shared record wait for a person.
Agent steps, runs and comments never wait. What waits, for one person in one project:

| kind     | what                                                             | who sees it        | actions           |
|----------|------------------------------------------------------------------|--------------------|-------------------|
| decision | a proposed decision made by an agent or by someone else           | editors            | accept / decline  |
| edit     | an open suggested edit on text you wrote                         | the author         | accept / decline  |
| paper    | a pending paper suggestion (from a person or an agent)           | editors            | accept / decline  |
| result   | a draft result made by your agent                                | the agent's person | share / discard   |
| answer   | a rebuttal answer an agent drafted (review point "drafted")      | editors            | accept / decline  |
| github   | a GitHub issue draft your agent made (task "Post on GitHub: …")  | the agent's person | discard (+ Open)  |

`act()` runs the action through the item's normal service (permission check, event, search
index, file), so the record is the same as when the person clicks in the item page. Agents
cannot act (a person decides). `outcomes()` tells an agent what happened to its proposals
(for `briefing`).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from cairn.auth import Actor
from cairn.db import utcnow
from cairn.entities import REGISTRY, entity_title, entity_url
from cairn.enums import ROLE_RANK
from cairn.models.core import Agent, Event, Project, actor_dict
from cairn.models.docs import Comment
from cairn.models.lit import Suggestion
from cairn.models.log import Finding
from cairn.models.submissions import ReviewPoint
from cairn.models.tasks import Decision, Task

GITHUB_DRAFT_PREFIX = "Post on GitHub:"
KIND_LABELS = {
    "decision": "Proposed decision",
    "edit": "Suggested edit",
    "paper": "Suggested paper",
    "result": "Draft result",
    "answer": "Draft answer",
    "github": "GitHub issue draft",
}
ACTIONS: dict[str, list[tuple[str, str]]] = {
    "decision": [("accept", "Accept"), ("decline", "Decline")],
    "edit": [("accept", "Accept"), ("decline", "Decline")],
    "paper": [("accept", "Accept"), ("decline", "Decline")],
    "result": [("share", "Share"), ("discard", "Discard")],
    "answer": [("accept", "Accept"), ("decline", "Decline")],
    "github": [("discard", "Discard")],
}
SECTIONS = {
    "decision": "decisions",
    "edit": None,  # the section of the commented item
    "paper": "literature",
    "result": "results",
    "answer": "submissions",
    "github": "tasks",
}
SCAN_LIMIT = 100  # rows looked at per kind
_MIN = datetime.min.replace(tzinfo=UTC)


class WaitingAction(BaseModel):
    key: str
    label: str


class WaitingItem(BaseModel):
    kind: str
    kind_label: str
    ref: str  # "<entity type>:<id>" of the row to act on
    title: str
    line: str = ""  # one short line: the suggested text, the decision...
    url: str
    project: str  # slug
    by: dict[str, Any]
    at: datetime | None
    actions: list[WaitingAction]


class WaitingOut(BaseModel):
    items: list[WaitingItem]
    total: int


class ActIn(BaseModel):
    ref: str
    action: str


class ActOut(BaseModel):
    ref: str
    action: str
    ok: bool
    message: str


def _short(text: str | None, n: int = 140) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def _role_ok(role: str | None, minimum: str) -> bool:
    return role is not None and ROLE_RANK.get(role, 0) >= ROLE_RANK[minimum]


def _by(row: Any) -> dict[str, Any]:
    return actor_dict(getattr(row, "created_by_user", None), getattr(row, "created_by_agent", None))


def _item(
    db: Session, project: Project, kind: str, etype: str, row: Any, title: str, line: str = ""
) -> WaitingItem:
    return WaitingItem(
        kind=kind,
        kind_label=KIND_LABELS[kind],
        ref=f"{etype}:{row.id}",
        title=title,
        line=line,
        url=entity_url(db, project.slug, etype, row),
        project=project.slug,
        by=_by(row),
        at=row.created_at,
        actions=[WaitingAction(key=k, label=lbl) for k, lbl in ACTIONS[kind]],
    )


def _target_authors(db: Session, comments: list[Comment]) -> dict[tuple[str, str], str | None]:
    """(target type, id) -> the person who wrote the target (or whose agent did)."""
    out: dict[tuple[str, str], str | None] = {}
    by_type: dict[str, set[str]] = {}
    for c in comments:
        by_type.setdefault(c.target_type, set()).add(c.target_id)
    for ttype, ids in by_type.items():
        kind = REGISTRY.get(ttype)
        model = getattr(kind, "model", None)
        if model is None or not hasattr(model, "created_by_user_id"):
            continue
        rows = db.execute(
            select(model.id, model.created_by_user_id, model.created_by_agent_id).where(
                model.id.in_(list(ids))
            )
        ).all()
        agents = {r[2] for r in rows if r[2]}
        owners = (
            dict(
                db.execute(select(Agent.id, Agent.owner_user_id).where(Agent.id.in_(agents))).all()
            )
            if agents
            else {}
        )
        for rid, uid, aid in rows:
            out[(ttype, rid)] = uid or owners.get(aid)
    return out


def waiting_for(
    db: Session, project: Project, actor: Actor, role: str | None, *, visible: Any = None
) -> list[WaitingItem]:
    """Everything that waits for this person in this project, newest first."""
    uid = actor.user_id
    if not uid or role in (None, "guest", "viewer"):
        return []
    pid = project.id
    my_agents = list(db.scalars(select(Agent.id).where(Agent.owner_user_id == uid)))
    editor = _role_ok(role, "editor")
    items: list[WaitingItem] = []

    if editor:
        # proposed decisions that someone else (or any agent, also mine) proposed
        for d in db.scalars(
            select(Decision)
            .where(
                Decision.project_id == pid,
                Decision.status == "proposed",
                or_(
                    Decision.created_by_agent_id.is_not(None),
                    Decision.created_by_user_id.is_(None),
                    Decision.created_by_user_id != uid,
                ),
            )
            .order_by(Decision.created_at.desc())
            .limit(SCAN_LIMIT)
        ):
            items.append(_item(db, project, "decision", "decision", d, d.title, _short(d.decision)))
        # pending paper suggestions
        for s in db.scalars(
            select(Suggestion)
            .where(
                Suggestion.project_id == pid,
                Suggestion.status == "pending",
                Suggestion.source.in_(("agent", "user")),
                or_(
                    Suggestion.created_by_agent_id.is_not(None),
                    Suggestion.created_by_user_id != uid,
                ),
            )
            .order_by(Suggestion.created_at.desc())
            .limit(SCAN_LIMIT)
        ):
            items.append(_item(db, project, "paper", "suggestion", s, s.title, _short(s.reason)))
        # rebuttal answers an agent drafted
        drafted = list(
            db.scalars(
                select(ReviewPoint)
                .where(ReviewPoint.project_id == pid, ReviewPoint.status == "drafted")
                .limit(SCAN_LIMIT)
            )
        )
        if drafted:
            by_agent = _last_actor_is_agent(db, pid, "review_point", [p.id for p in drafted])
            for p in drafted:
                if p.id not in by_agent:
                    continue
                agent_id = by_agent[p.id]
                agent = db.get(Agent, agent_id)
                item = _item(
                    db,
                    project,
                    "answer",
                    "review_point",
                    p,
                    f"{p.reviewer}.{p.number}: {_short(p.quote, 80)}",
                    _short(p.response),
                )
                item.by = actor_dict(agent.owner if agent else None, agent)
                items.append(item)

    # suggested edits on my text (open, not my own suggestion)
    open_edits = list(
        db.scalars(
            select(Comment)
            .where(
                Comment.project_id == pid,
                Comment.parent_id.is_(None),
                Comment.suggestion.is_not(None),
                Comment.suggestion_status == "open",
            )
            .order_by(Comment.created_at.desc())
            .limit(SCAN_LIMIT)
        )
    )
    if open_edits:
        authors = _target_authors(db, open_edits)
        for c in open_edits:
            if authors.get((c.target_type, c.target_id)) != uid:
                continue
            if c.created_by_user_id == uid and c.created_by_agent_id is None:
                continue
            target = REGISTRY.get(c.target_type)
            row = db.get(target.model, c.target_id) if target else None
            title = entity_title(c.target_type, row) if row is not None else "an item"
            quote = (c.anchor or {}).get("quote") if isinstance(c.anchor, dict) else ""
            line = (
                f"“{_short(quote, 50)}” → “{_short(c.suggestion, 70)}”"
                if quote
                else _short(c.suggestion)
            )
            item = _item(db, project, "edit", "comment", c, title, line)
            if row is not None:
                item.url = f"{entity_url(db, project.slug, c.target_type, row)}?comment={c.id}"
            items.append(item)

    if my_agents:
        # draft results my agents made
        from cairn import trust

        drafts = list(
            db.scalars(
                select(Finding)
                .where(
                    Finding.project_id == pid,
                    Finding.status == "draft",
                    Finding.created_by_agent_id.in_(my_agents),
                )
                .order_by(Finding.created_at.desc())
                .limit(SCAN_LIMIT)
            )
        )
        trust_evidence = trust.evidence_refs(db, [f.id for f in drafts])
        for f in drafts:
            item = _item(db, project, "result", "finding", f, f.title, _short(f.body))
            if not trust_evidence.get(f.id):
                # no evidence: it cannot be shared yet (open it to add evidence, or discard it)
                item.actions = [a for a in item.actions if a.key != "share"]
                item.line = "No evidence yet: open it to add a run or dataset before you share it."
            items.append(item)
        # GitHub issue drafts my agents made
        for t in db.scalars(
            select(Task)
            .where(
                Task.project_id == pid,
                Task.status != "done",
                Task.created_by_agent_id.in_(my_agents),
                Task.title.like(f"{GITHUB_DRAFT_PREFIX}%"),
            )
            .order_by(Task.created_at.desc())
            .limit(SCAN_LIMIT)
        ):
            title = t.title[len(GITHUB_DRAFT_PREFIX) :].strip() or t.title
            items.append(_item(db, project, "github", "task", t, title))

    if visible is not None:
        items = [i for i in items if visible(*i.ref.split(":", 1))]
    items.sort(key=lambda i: i.at or _MIN, reverse=True)
    return items


def _last_actor_is_agent(
    db: Session, project_id: str, etype: str, ids: list[str]
) -> dict[str, str]:
    """{entity id: agent id} for the entities whose newest event was made by an agent."""
    last = (
        select(Event.entity_id, func.max(Event.seq).label("seq"))
        .where(Event.project_id == project_id, Event.entity_type == etype, Event.entity_id.in_(ids))
        .group_by(Event.entity_id)
        .subquery()
    )
    rows = db.execute(
        select(Event.entity_id, Event.actor_agent_id).join(
            last,
            and_(
                Event.project_id == project_id,
                Event.entity_id == last.c.entity_id,
                Event.seq == last.c.seq,
            ),
        )
    ).all()
    return {eid: aid for eid, aid in rows if aid}


# --------------------------------------------------------------------------- acting


def _kind_of(
    db: Session, project: Project, actor: Actor, role: str | None, ref: str
) -> WaitingItem:
    for item in waiting_for(db, project, actor, role):
        if item.ref == ref:
            return item
    raise HTTPException(404, "This is not waiting for you any more")


def act(
    db: Session, project: Project, actor: Actor, role: str | None, ref: str, action: str
) -> ActOut:
    """Run one action (accept, decline, share, discard) on a waiting item. No commit."""
    from cairn.permissions import require_project_role, section_for_entity

    if actor.agent_id is not None:
        raise HTTPException(403, "Only a person can accept or decline. Ask your person.")
    if not actor.can_write:
        raise HTTPException(403, "This token is read-only")
    item = _kind_of(db, project, actor, role, ref)
    if action not in {k for k, _ in ACTIONS[item.kind]}:
        raise HTTPException(422, f"Use one of: {', '.join(k for k, _ in ACTIONS[item.kind])}")
    etype, rid = ref.split(":", 1)
    kind = item.kind
    section = SECTIONS[kind]
    if kind == "edit":
        c = db.get(Comment, rid)
        assert c is not None
        section = section_for_entity(c.target_type)
    require_project_role(db, project.slug, actor, "editor", section=section)

    if kind == "decision":
        from cairn.api.decisions import update_decision
        from cairn.schemas.tasks import DecisionPatch

        d = db.get(Decision, rid)
        status = "accepted" if action == "accept" else "rejected"
        update_decision(db, project, actor, d, DecisionPatch(status=status))  # type: ignore[arg-type]
        msg = f"Decision {status}."
    elif kind == "edit":
        from cairn.api import comments as comments_service

        c = db.get(Comment, rid)
        if action == "accept":
            comments_service.accept_suggestion(db, project, actor, c)  # type: ignore[arg-type]
            msg = "Edit accepted."
        else:
            comments_service.reject_suggestion(db, project, actor, c)  # type: ignore[arg-type]
            msg = "Edit declined."
    elif kind == "paper":
        from cairn.api import papers as papers_service
        from cairn.schemas.lit import AcceptIn

        s = db.get(Suggestion, rid)
        if action == "accept":
            papers_service.accept_suggestion(db, project, actor, s, AcceptIn())  # type: ignore[arg-type]
            msg = "Paper added to Literature."
        else:
            papers_service.reject_suggestion(db, project, actor, s, "")  # type: ignore[arg-type]
            msg = "Suggestion declined."
    elif kind == "result":
        msg = _set_finding_status(db, project, actor, rid, action)
    elif kind == "answer":
        from cairn.api import submissions as sub_service

        p = db.get(ReviewPoint, rid)
        assert p is not None
        from cairn.models.submissions import Submission

        sub = db.get(Submission, p.submission_id)
        status = "done" if action == "accept" else "todo"
        sub_service.update_review_point(
            db, project, actor, sub, p, sub_service.ReviewPointPatch(status=status)
        )
        msg = "Answer accepted." if action == "accept" else "Answer sent back to To do."
    elif kind == "github":
        from cairn.api.tasks import update_task
        from cairn.schemas.tasks import TaskPatch

        t = db.get(Task, rid)
        update_task(db, project, actor, t, TaskPatch(status="done"))  # type: ignore[arg-type]
        msg = "Draft discarded (the task is closed)."
    else:  # pragma: no cover - every kind is handled above
        raise HTTPException(422, "Unknown kind")
    return ActOut(ref=ref, action=action, ok=True, message=msg)


def _set_finding_status(db: Session, project: Project, actor: Actor, rid: str, action: str) -> str:
    """Share (published) or discard (retracted, so the record stays honest) a draft result."""
    from cairn import search, trust
    from cairn.events import record_event

    f = db.get(Finding, rid)
    assert f is not None
    if action == "share" and not trust.evidence_refs(db, [f.id]).get(f.id):
        # the evidence rule: a result without evidence stays a draft
        raise HTTPException(422, trust.NO_EVIDENCE)
    old = f.status
    f.status = "published" if action == "share" else "retracted"
    f.updated_at = utcnow()
    kind = "finding.published" if f.status == "published" else "finding.retracted"
    verb = "Shared" if f.status == "published" else "Discarded"
    record_event(
        db,
        project.id,
        actor,
        kind,
        "finding",
        f.id,
        f'{verb} the draft result "{f.title}"',
        {"stage": f.stage, "status": f.status, "from": old, "changed": ["status"]},
    )
    search.index_entity(db, project.id, "finding", f.id, f.title, f.body)
    return "Result shared." if f.status == "published" else "Draft discarded (kept as retracted)."


# --------------------------------------------------------------------------- for briefing


class Outcome(BaseModel):
    ref: str
    title: str
    outcome: str  # accepted | declined | shared | discarded | checked
    at: datetime | None


def outcomes(
    db: Session, project: Project, agent_id: str, since: datetime | None = None, limit: int = 10
) -> list[Outcome]:
    """What a person did with this agent's proposals (newest first): for `briefing`.

    Looks at the proposals the agent made (decisions, suggested edits, paper suggestions, draft
    results) whose state a person changed after `since` (default: the last 7 days)."""
    since = since or (utcnow() - timedelta(days=7))
    pid = project.id
    out: list[Outcome] = []
    for d in db.scalars(
        select(Decision).where(
            Decision.project_id == pid,
            Decision.created_by_agent_id == agent_id,
            Decision.status.in_(("accepted", "rejected")),
            Decision.updated_at > since,
        )
    ):
        out.append(
            Outcome(
                ref=f"decision:{d.number}",
                title=d.title,
                outcome="accepted" if d.status == "accepted" else "declined",
                at=d.updated_at,
            )
        )
    for c in db.scalars(
        select(Comment).where(
            Comment.project_id == pid,
            Comment.created_by_agent_id == agent_id,
            Comment.suggestion_status.in_(("accepted", "rejected")),
            Comment.updated_at > since,
        )
    ):
        out.append(
            Outcome(
                ref=f"comment:{c.id}",
                title=_short(c.suggestion, 80),
                outcome="accepted" if c.suggestion_status == "accepted" else "declined",
                at=c.updated_at,
            )
        )
    for s in db.scalars(
        select(Suggestion).where(
            Suggestion.project_id == pid,
            Suggestion.created_by_agent_id == agent_id,
            Suggestion.status.in_(("accepted", "rejected")),
            func.coalesce(Suggestion.decided_at, Suggestion.updated_at) > since,
        )
    ):
        out.append(
            Outcome(
                ref=f"suggestion:{s.id}",
                title=s.title,
                outcome="accepted" if s.status == "accepted" else "declined",
                at=s.decided_at or s.updated_at,
            )
        )
    for f in db.scalars(
        select(Finding).where(
            Finding.project_id == pid,
            Finding.created_by_agent_id == agent_id,
            Finding.status != "draft",
            Finding.updated_at > since,
        )
    ):
        word = {"published": "shared", "retracted": "discarded", "checked": "checked"}
        out.append(
            Outcome(
                ref=f"finding:{f.id}",
                title=f.title,
                outcome=word.get(f.status, f.status),
                at=f.updated_at,
            )
        )
    out.sort(key=lambda o: o.at or _MIN, reverse=True)
    return out[:limit]
