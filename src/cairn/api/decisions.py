"""Module D (tasks): decisions router (ADR-style log). Prefix: /api/projects/{slug}/decisions

Routes:
  GET    ""                    list; filters: status (comma-separated), source_meeting, q,
                               sort (number | -number | decided | updated)
  POST   ""                    record a decision (DecisionIn; `supersedes` replaces an older one)
  GET    "/{key}"              one decision with its supersede chain (key = number or id)
  PATCH  "/{key}"              change fields (DecisionPatch)
  POST   "/{key}/supersede"    mark this decision as replaced by a newer one {by}
  DELETE "/{key}"              delete (owners only; decisions are a log and are rarely deleted)

Service functions (create_decision, update_decision, supersede_decision, decision_out) do the
change -> record_event -> index_entity part and do not commit. Other modules (MCP, meetings
extract, "turn thread into decision") can call them after their own permission check.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cairn import search
from cairn.auth import Actor
from cairn.db import (
    PageParams,
    apply_text_filter,
    existing_by_client_key,
    get_in_project,
    get_or_404,
    next_number,
    page_params,
)
from cairn.entities import get_entity
from cairn.enums import ENTITY_TYPES
from cairn.events import record_event
from cairn.links import LinkError, Ref, add_link, remove_links_of
from cairn.models.core import Project
from cairn.models.docs import Comment, Meeting
from cairn.models.tasks import Decision
from cairn.permissions import (
    LOG_ONLY_MESSAGE,
    PERSONAL_TOKEN_WHERE,
    ProjectContext,
    project_dep,
)
from cairn.schemas.core import Page
from cairn.schemas.tasks import (
    DecisionDetailOut,
    DecisionIn,
    DecisionOut,
    DecisionPatch,
    DecisionRef,
    MeetingRef,
    SupersedeIn,
)

router = APIRouter(tags=["tasks"])


# --------------------------------------------------------------------------- helpers


def _split(value: str | None) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


def _label(d: Decision) -> str:
    return f'D{d.number} "{d.title}"'


def _ref(d: Decision) -> DecisionRef:
    return DecisionRef(
        id=d.id, number=d.number, title=d.title, status=d.status, decided_on=d.decided_on
    )


def _index(db: Session, d: Decision) -> None:
    body = "\n\n".join(x for x in (d.context, d.decision, d.alternatives) if x)
    search.index_entity(db, d.project_id, "decision", d.id, f"D{d.number} {d.title}", body)


def _sync_mentions(db: Session, project: Project, actor: Actor, d: Decision) -> None:
    """Turn [[wikilinks]] into `mentions` links (cairn.wikilinks, module C)."""
    from cairn.wikilinks import sync_mentions

    with db.begin_nested():
        sync_mentions(
            db, project.id, actor, ("decision", d.id), d.context, d.decision, d.alternatives
        )


def _check_meeting(db: Session, project: Project, meeting_id: str | None) -> str | None:
    if not meeting_id:
        return None
    meeting = db.get(Meeting, meeting_id)
    if meeting is None or meeting.project_id != project.id:
        raise HTTPException(422, "Source meeting not found in this project")
    return meeting.id


def _find(db: Session, project: Project, key: str, what: str) -> Decision:
    row = get_in_project(db, Decision, project.id, key.strip().lstrip("Dd") if key else key)
    if row is None:
        row = get_in_project(db, Decision, project.id, key)
    if row is None:
        raise HTTPException(422, f"{what} decision {key!r} not found in this project")
    return row


def chain_of(db: Session, d: Decision) -> list[Decision]:
    """All decisions in the supersede chain of `d` (older ones and newer ones), oldest first."""
    seen: dict[str, Decision] = {d.id: d}
    todo = [d]
    while todo:
        cur = todo.pop()
        older = db.scalars(select(Decision).where(Decision.superseded_by_id == cur.id))
        newer = [db.get(Decision, cur.superseded_by_id)] if cur.superseded_by_id else []
        for nxt in [*older, *newer]:
            if nxt is not None and nxt.id not in seen:
                seen[nxt.id] = nxt
                todo.append(nxt)
    return sorted(seen.values(), key=lambda x: x.number)


def decisions_out(db: Session, rows: list[Decision]) -> list[DecisionOut]:
    if not rows:
        return []
    ids = [d.id for d in rows]
    counts = dict(
        db.execute(
            select(Comment.target_id, func.count())
            .where(Comment.target_type == "decision", Comment.target_id.in_(ids))
            .group_by(Comment.target_id)
        ).all()
    )
    meeting_ids = {d.source_meeting_id for d in rows if d.source_meeting_id}
    meetings = (
        {m.id: m for m in db.scalars(select(Meeting).where(Meeting.id.in_(meeting_ids)))}
        if meeting_ids
        else {}
    )
    newer_ids = {d.superseded_by_id for d in rows if d.superseded_by_id}
    newer = (
        {x.id: x for x in db.scalars(select(Decision).where(Decision.id.in_(newer_ids)))}
        if newer_ids
        else {}
    )
    older: dict[str, list[Decision]] = {}
    for x in db.scalars(
        select(Decision).where(Decision.superseded_by_id.in_(ids)).order_by(Decision.number)
    ):
        older.setdefault(x.superseded_by_id or "", []).append(x)
    out = []
    for d in rows:
        item = DecisionOut.model_validate(d)
        item.comment_count = int(counts.get(d.id, 0))
        if (m := meetings.get(d.source_meeting_id or "")) is not None:
            item.source_meeting = MeetingRef(
                id=m.id, title=m.title or f"Meeting {m.date.isoformat()}", date=m.date
            )
        if (n := newer.get(d.superseded_by_id or "")) is not None:
            item.superseded_by = _ref(n)
        item.supersedes = [_ref(x) for x in older.get(d.id, [])]
        out.append(item)
    return out


def decision_out(db: Session, d: Decision) -> DecisionOut:
    return decisions_out(db, [d])[0]


def decision_detail(db: Session, d: Decision) -> DecisionDetailOut:
    base = decision_out(db, d)
    return DecisionDetailOut(**base.model_dump(), chain=[_ref(x) for x in chain_of(db, d)])


# --------------------------------------------------------------------------- services


def supersede_decision(
    db: Session, project: Project, actor: Actor, old: Decision, new: Decision
) -> None:
    """Mark `old` as replaced by `new`. Refuses self-links and cycles. No commit."""
    if old.id == new.id:
        raise HTTPException(422, "A decision cannot supersede itself")
    # walking forward from `new` must never reach `old`
    cur, steps = new, 0
    while cur is not None and steps < 1000:
        if cur.id == old.id:
            raise HTTPException(422, "That would make a loop in the supersede chain")
        cur = db.get(Decision, cur.superseded_by_id) if cur.superseded_by_id else None
        steps += 1
    if old.superseded_by_id == new.id and old.status == "superseded":
        return
    previous_status = old.status
    old.superseded_by_id = new.id
    old.status = "superseded"
    db.flush()
    try:
        add_link(
            db,
            project.id,
            actor,
            ("decision", new.id),
            "relates",
            ("decision", old.id),
            "supersedes",
            record=False,
        )
    except LinkError:  # pragma: no cover
        pass
    record_event(
        db,
        project.id,
        actor,
        "decision.superseded",
        "decision",
        old.id,
        f"Decision {_label(old)} was superseded by {_label(new)}",
        {
            "number": old.number,
            "by_id": new.id,
            "by_number": new.number,
            "previous_status": previous_status,
        },
    )
    _index(db, old)


def create_decision(
    db: Session,
    project: Project,
    actor: Actor,
    data: DecisionIn,
    *,
    extra_payload: dict[str, Any] | None = None,
) -> Decision:
    """Record a decision (no permission check, no commit). `extra_payload` is added to the
    decision.created event (e.g. the discussion it came from)."""
    older = _find(db, project, data.supersedes, "Superseded") if data.supersedes else None
    decided_on = data.decided_on
    if decided_on is None and data.status == "accepted":
        decided_on = date.today()
    d = Decision(
        project_id=project.id,
        number=next_number(db, Decision, project.id),
        title=data.title,
        context=data.context,
        decision=data.decision,
        alternatives=data.alternatives,
        status=data.status,
        decided_on=decided_on,
        source_meeting_id=_check_meeting(db, project, data.source_meeting_id),
        client_key=data.client_key,
        **actor.creator_fields(),
    )
    db.add(d)
    db.flush()
    related = _link_related(db, project, actor, d, data.links)
    record_event(
        db,
        project.id,
        actor,
        "decision.created",
        "decision",
        d.id,
        f"Recorded decision {_label(d)}",
        {
            "number": d.number,
            "title": d.title,
            "status": d.status,
            "decided_on": d.decided_on.isoformat() if d.decided_on else None,
            "source_meeting_id": d.source_meeting_id,
            "supersedes": older.id if older else None,
            **({"links": related} if related else {}),
            **(extra_payload or {}),
        },
    )
    _index(db, d)
    _sync_mentions(db, project, actor, d)
    if older is not None:
        supersede_decision(db, project, actor, older, d)
    return d


def _parse_refs(db: Session, project: Project, values: list[str]) -> list[Ref]:
    """ "type:key" strings -> refs of this project (422 for an unknown type or a missing item)."""
    out: list[Ref] = []
    for raw in values:
        kind, sep, key = (raw or "").strip().partition(":")
        kind, key = kind.strip().lower(), key.strip().lstrip("#")
        kind = {"result": "finding", "discussion": "thread"}.get(kind, kind)
        if not sep or not key or kind not in ENTITY_TYPES:
            raise HTTPException(422, f'Link "{raw}" must be "type:key", for example "issue:12"')
        row = get_entity(db, project.id, kind, key)
        if row is None:
            raise HTTPException(422, f"Link {kind}:{key} was not found in this project")
        ref = Ref(kind, row.id)
        if ref not in out:
            out.append(ref)
    return out


def _link_related(
    db: Session, project: Project, actor: Actor, d: Decision, values: list[str]
) -> list[str]:
    """Link the decision to related items ("relates"); returns the refs as "type:id"."""
    refs = _parse_refs(db, project, values)
    out: list[str] = []
    for ref in refs:
        if ref == Ref("decision", d.id):
            continue
        try:
            add_link(db, project.id, actor, ("decision", d.id), "relates", ref, record=False)
        except LinkError as e:
            raise HTTPException(422, str(e)) from e
        out.append(f"{ref.type}:{ref.id}")
    return out


def update_decision(
    db: Session, project: Project, actor: Actor, d: Decision, patch: DecisionPatch
) -> Decision:
    sent = patch.model_fields_set
    changes: dict[str, list[Any]] = {}
    for field in ("title", "context", "decision", "alternatives"):
        if field in sent:
            value = getattr(patch, field)
            if value is None:
                raise HTTPException(422, f"{field} cannot be null")
            if value != getattr(d, field):
                changes[field] = [getattr(d, field), value] if field == "title" else ["…", "…"]
                setattr(d, field, value)
    if "decided_on" in sent and patch.decided_on != d.decided_on:
        changes["decided_on"] = [
            d.decided_on.isoformat() if d.decided_on else None,
            patch.decided_on.isoformat() if patch.decided_on else None,
        ]
        d.decided_on = patch.decided_on
    if "source_meeting_id" in sent:
        mid = _check_meeting(db, project, patch.source_meeting_id)
        if mid != d.source_meeting_id:
            changes["source_meeting_id"] = [d.source_meeting_id, mid]
            d.source_meeting_id = mid

    old_status = d.status
    if "status" in sent and patch.status is not None and patch.status != d.status:
        d.status = patch.status
        if d.status != "superseded":
            d.superseded_by_id = None  # no longer replaced
        if d.status == "accepted" and d.decided_on is None and "decided_on" not in sent:
            d.decided_on = date.today()
    db.flush()
    if d.status != old_status:
        verb = {
            "accepted": "Accepted",
            "rejected": "Rejected",
            "proposed": "Re-opened",
            "superseded": "Marked as superseded",
        }[d.status]
        record_event(
            db,
            project.id,
            actor,
            f"decision.{d.status}",
            "decision",
            d.id,
            f"{verb} decision {_label(d)}",
            {"number": d.number, "from": old_status, "to": d.status},
        )
    if changes:
        record_event(
            db,
            project.id,
            actor,
            "decision.updated",
            "decision",
            d.id,
            f"Updated decision {_label(d)} ({', '.join(changes)})",
            {"number": d.number, "changes": changes},
        )
    if changes or d.status != old_status:
        _index(db, d)
    if any(f in changes for f in ("context", "decision", "alternatives")):
        _sync_mentions(db, project, actor, d)
    return d


def delete_decision(db: Session, project: Project, actor: Actor, d: Decision) -> None:
    record_event(
        db,
        project.id,
        actor,
        "decision.deleted",
        "decision",
        d.id,
        f"Deleted decision {_label(d)}",
        {"number": d.number, "title": d.title, "status": d.status},
    )
    for older in db.scalars(select(Decision).where(Decision.superseded_by_id == d.id)):
        older.superseded_by_id = None
    search.remove_entity(db, "decision", d.id)
    remove_links_of(db, ("decision", d.id))
    db.delete(d)
    db.flush()


# --------------------------------------------------------------------------- routes


@router.get("", response_model=Page[DecisionOut])
def list_decisions(
    status: str | None = Query(None, description="comma-separated statuses"),
    source_meeting: str | None = None,
    sort: str = Query("-number", pattern="^(number|-number|decided|updated)$"),
    page: PageParams = Depends(page_params),
    ctx: ProjectContext = Depends(project_dep("viewer", "decisions")),
) -> Page[DecisionOut]:
    db, project = ctx.db, ctx.project
    stmt = select(Decision).where(Decision.project_id == project.id)
    if statuses := _split(status):
        stmt = stmt.where(Decision.status.in_(statuses))
    if source_meeting:
        stmt = stmt.where(Decision.source_meeting_id == source_meeting)
    stmt = apply_text_filter(
        stmt, page.q, Decision.title, Decision.context, Decision.decision, Decision.alternatives
    )
    if sort == "number":
        stmt = stmt.order_by(Decision.number)
    elif sort == "-number":
        stmt = stmt.order_by(Decision.number.desc())
    elif sort == "decided":
        stmt = stmt.order_by(
            Decision.decided_on.is_(None), Decision.decided_on.desc(), Decision.number.desc()
        )
    else:
        stmt = stmt.order_by(Decision.updated_at.desc())
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = list(db.scalars(stmt.limit(page.limit).offset(page.offset)))
    return Page(items=decisions_out(db, rows), total=total)


@router.post("", response_model=DecisionDetailOut, status_code=201)
def create_decision_route(
    data: DecisionIn, ctx: ProjectContext = Depends(project_dep("editor", "decisions"))
) -> DecisionDetailOut:
    old = existing_by_client_key(ctx.db, Decision, ctx.project, ctx.actor, data.client_key)
    if old is not None:  # a retry with the same client_key: no second decision
        return decision_detail(ctx.db, old)
    if ctx.actor.log_only:  # like MCP record_decision: a log token only proposes
        if data.supersedes:
            raise HTTPException(
                403, "With this token you cannot mark an older decision as superseded."
            )
        if data.status != "proposed":
            if ctx.actor.agent is not None:
                raise HTTPException(
                    403,
                    "This agent token can only propose a decision (status=proposed); a person "
                    "accepts it. To record an accepted decision, use a personal token with full "
                    f"access ({PERSONAL_TOKEN_WHERE}).",
                )
            raise HTTPException(
                403,
                f"{LOG_ONLY_MESSAGE} With this token you can only propose a decision "
                "(status=proposed); a person accepts it.",
            )
    d = create_decision(ctx.db, ctx.project, ctx.actor, data)
    ctx.db.commit()
    return decision_detail(ctx.db, d)


@router.get("/{key}", response_model=DecisionDetailOut)
def get_decision(
    key: str, ctx: ProjectContext = Depends(project_dep("viewer", "decisions"))
) -> DecisionDetailOut:
    d = get_or_404(ctx.db, Decision, ctx.project.id, key, "Decision")
    return decision_detail(ctx.db, d)


@router.patch("/{key}", response_model=DecisionDetailOut)
def patch_decision(
    key: str,
    patch: DecisionPatch,
    ctx: ProjectContext = Depends(project_dep("editor", "decisions")),
) -> DecisionDetailOut:
    d = get_or_404(ctx.db, Decision, ctx.project.id, key, "Decision")
    update_decision(ctx.db, ctx.project, ctx.actor, d, patch)
    ctx.db.commit()
    return decision_detail(ctx.db, d)


@router.post("/{key}/supersede", response_model=DecisionDetailOut)
def supersede_route(
    key: str, data: SupersedeIn, ctx: ProjectContext = Depends(project_dep("editor", "decisions"))
) -> DecisionDetailOut:
    old = get_or_404(ctx.db, Decision, ctx.project.id, key, "Decision")
    new = _find(ctx.db, ctx.project, data.by, "Newer")
    supersede_decision(ctx.db, ctx.project, ctx.actor, old, new)
    ctx.db.commit()
    return decision_detail(ctx.db, old)


@router.delete("/{key}", status_code=204)
def delete_decision_route(
    key: str, ctx: ProjectContext = Depends(project_dep("owner", "decisions"))
) -> None:
    d = get_or_404(ctx.db, Decision, ctx.project.id, key, "Decision")
    delete_decision(ctx.db, ctx.project, ctx.actor, d)
    ctx.db.commit()
