"""Module B (log): findings router (shown in the UI as **Results**). Prefix: /api/projects/{slug}/findings.

A result is a claim (title) with a Markdown body, figures (attachments) and evidence links
(finding -evidence-> run / dataset / idea / step / paper ...).

Routes:
  GET    ""                       list (?status=&stage=&evidence=type:id&has_figures=&actor=&q=)
  POST   ""                       share a result {title, body, status, stage?, evidence: [refs]}
  GET    "/{finding_id}"
  PATCH  "/{finding_id}"          `evidence` replaces the evidence set when given
  POST   "/{finding_id}/request-check"       ask teammates to check it {user_ids, note}
  POST   "/{finding_id}/evidence"            add one evidence ref {type, id}
  DELETE "/{finding_id}/evidence/{type}/{id}" remove one evidence ref
  DELETE "/{finding_id}"

Figures are uploaded with the core attachments API (target_type "finding").

Checked results (PLAN C3, decision D5): only a person other than the author may set status
"checked", with a short `check_note`; agents may not (they ask with request-check). The API
stores who checked it and when. `needs_recheck` is true when an issue that affects the evidence
was opened or fixed after the check. PATCH with status "checked" and a new `check_note` on a
checked result records a new check (for example after a re-check).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from cairn import entities, search
from cairn.api.steps import (
    LINK_COLUMNS,
    existing_by_client_key,
    fixed_issues,
    infos,
    issue_fixed_times,
    issue_keys,
    known_issues,
    ref_strings,
    resolve_refs,
    set_links,
    split_csv,
)
from cairn.attachments import delete_file
from cairn.auth import Actor
from cairn.db import PageParams, page_params, utcnow
from cairn.events import record_event
from cairn.links import (
    LinkError,
    Ref,
    add_link,
    issue_impact,
    open_issue_impact,
    remove_link,
    remove_links_of,
)
from cairn.models.core import Attachment, Link, Membership, Project, User
from cairn.models.data import Issue
from cairn.models.log import Finding
from cairn.permissions import ProjectContext, project_dep
from cairn.schemas.core import Page, UserRef
from cairn.schemas.log import EvidenceOut, FigureOut, FindingIn, FindingOut, FindingPatch, RefIn
from cairn.wikilinks import sync_mentions_safe

router = APIRouter(tags=["log"])


def _evidence_links(db: Session, ids: list[str]) -> list[Link]:
    if not ids:
        return []
    return list(
        db.scalars(
            select(Link)
            .where(Link.src_type == "finding", Link.src_id.in_(ids), Link.rel == "evidence")
            .order_by(Link.created_at)
        )
    )


def findings_out(db: Session, project: Project, rows: list[Finding]) -> list[FindingOut]:
    ids = [r.id for r in rows]
    links = (
        list(
            db.execute(
                select(*LINK_COLUMNS)
                .where(Link.src_type == "finding", Link.src_id.in_(ids), Link.rel == "evidence")
                .order_by(Link.created_at)
            )
        )
        if ids
        else []
    )
    me = [Ref("finding", i) for i in ids]
    impact_map = open_issue_impact(db, project.id, me) if me else {}
    info = infos(
        db,
        project,
        [(link.dst_type, link.dst_id) for link in links] + issue_keys(impact_map, me),
    )
    ev: dict[str, list[EvidenceOut]] = defaultdict(list)
    for link in links:
        if (i := info.get((link.dst_type, link.dst_id))) is not None:
            ev[link.src_id].append(EvidenceOut(**i.model_dump(), link_id=link.id, note=link.note))
    figs: dict[str, list[FigureOut]] = defaultdict(list)
    if ids:
        for a in db.scalars(
            select(Attachment)
            .where(
                Attachment.project_id == project.id,
                Attachment.target_type == "finding",
                Attachment.target_id.in_(ids),
            )
            .order_by(Attachment.created_at)
        ):
            figs[a.target_id].append(
                FigureOut(
                    id=a.id,
                    filename=a.filename,
                    content_type=a.content_type,
                    caption=a.caption,
                    url=f"/api/projects/{project.slug}/attachments/{a.id}/download",
                )
            )
    issues = known_issues(db, project, me, impact_map, info)
    old_issues = fixed_issues(db, project, me)
    recheck = needs_recheck(db, project, rows)
    checker_ids = {r.checked_by_user_id for r in rows if r.checked_by_user_id}
    checkers = (
        dict(db.execute(select(User.id, User.name).where(User.id.in_(checker_ids))).all())
        if checker_ids
        else {}
    )
    out = []
    for r in rows:
        o = FindingOut.model_validate(r)
        o.needs_recheck = r.id in recheck
        # from the id (the relationship may still hold the old person right after a check)
        uid = r.checked_by_user_id
        o.checked_by = UserRef(id=uid, name=checkers[uid]) if uid in checkers else None
        o.evidence = ev.get(r.id, [])
        o.figures = figs.get(r.id, [])
        o.open_issues = issues.get(Ref("finding", r.id), [])
        o.fixed_issues = old_issues.get(Ref("finding", r.id), [])
        out.append(o)
    return out


# issue statuses that can make a checked result need a new check
RECHECK_STATUSES = ("open", "confirmed", "fixed")


def needs_recheck(db: Session, project: Project, rows: list[Finding]) -> set[str]:
    """Ids of checked results with an issue on their evidence (or anything the evidence was
    made from) that was opened, or fixed, after the result was checked. One walk query."""
    checked = {r.id: _aware(r.checked_at) for r in rows if r.checked_at is not None}
    if not checked:
        return set()
    impact_map = issue_impact(
        db, project.id, RECHECK_STATUSES, refs=[Ref("finding", i) for i in checked]
    )
    issue_ids = {h[0] for hits in impact_map.values() for h in hits}
    if not issue_ids:
        return set()
    info = {
        iid: (status, _aware(created))
        for iid, status, created in db.execute(
            select(Issue.id, Issue.status, Issue.created_at).where(Issue.id.in_(issue_ids))
        )
    }
    fixed_ids = [i for i, (status, _) in info.items() if status == "fixed"]
    fixed_at = {k: _aware(v) for k, v in issue_fixed_times(db, project.id, fixed_ids).items()}
    out: set[str] = set()
    for ref, hits in impact_map.items():
        when = checked.get(ref.id)
        for issue_id, _depth, _via in hits:
            status, opened = info.get(issue_id, ("", None))
            changed = fixed_at.get(issue_id) if status == "fixed" else opened
            if when is not None and changed is not None and changed > when:
                out.add(ref.id)
                break
    return out


def _aware(ts: datetime | None) -> datetime | None:
    if ts is None:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


CHECK_ASK = "Ask a teammate to check this result."


def check_refusal(actor: Actor, f: Finding) -> str | None:
    """Why `actor` may not mark the result as checked, or None when they may (decision D5).
    MCP tools use it too."""
    if actor.agent is not None:
        return f"An agent cannot mark a result as checked. {CHECK_ASK} (request_check)"
    if actor.user_id is None:
        return CHECK_ASK
    if actor.user_id == f.created_by_user_id:
        return f"You wrote this result, so you cannot check it yourself. {CHECK_ASK}"
    return None


def request_check(
    db: Session, project: Project, actor: Actor, f: Finding, user_ids: list[str], note: str = ""
) -> list[str]:
    """Ask members to check a result: records `finding.check_requested`, and each person gets
    a "review requested" notification. Returns the user ids. Raises HTTPException(422) for
    people who are not members (or guests), the author, or a person asking themselves (an agent
    may ask its own person). MCP's request_check calls this."""
    wanted = list(dict.fromkeys(u for u in user_ids if u))
    if not wanted:
        raise HTTPException(422, "Pick at least one teammate to check the result")
    roles = dict(
        db.execute(
            select(Membership.user_id, Membership.role).where(
                Membership.project_id == project.id, Membership.user_id.in_(wanted)
            )
        ).all()
    )
    names = dict(db.execute(select(User.id, User.name).where(User.id.in_(wanted))).all())
    for uid in wanted:
        if roles.get(uid) in (None, "guest"):
            raise HTTPException(422, f"User {uid} is not a member of this project")
        if uid == f.created_by_user_id:
            raise HTTPException(422, f"{names.get(uid, uid)} wrote this result; pick someone else")
        if uid == actor.user_id and actor.agent is None:
            # (an agent may ask its own person to check the result)
            raise HTTPException(422, "You cannot ask yourself; pick a teammate")
    who = ", ".join(names.get(u, u) for u in wanted)
    record_event(
        db,
        project.id,
        actor,
        "finding.check_requested",
        "finding",
        f.id,
        f'Asked {who} to check result "{f.title}"',
        {
            "stage": f.stage,
            "title": f.title,
            "review_requested_user_ids": wanted,
            "note": note,
        },
    )
    return wanted


class RequestCheckIn(BaseModel):
    """Who should check the result, and an optional note for them."""

    user_ids: list[str] = Field(min_length=1, max_length=20)
    note: str = Field("", max_length=2000)


def finding_out(db: Session, project: Project, row: Finding) -> FindingOut:
    return findings_out(db, project, [row])[0]


def _get(db: Session, project: Project, finding_id: str) -> Finding:
    row = db.scalar(
        select(Finding).where(Finding.project_id == project.id, Finding.id == finding_id)
    )
    if row is None:
        raise HTTPException(404, "Result not found")
    return row


def _index(db: Session, f: Finding) -> None:
    search.index_entity(db, f.project_id, "finding", f.id, f.title, f.body)


def _check_evidence(refs: list[Ref], me: str | None = None) -> None:
    if me and Ref("finding", me) in refs:
        raise HTTPException(422, "A result cannot be evidence for itself")


# --------------------------------------------------------------------------- read


@router.get("", response_model=Page[FindingOut])
def list_findings(
    status: str | None = Query(None, description="comma-separated statuses"),
    stage: str | None = Query(None, description="comma-separated stages"),
    evidence: str | None = Query(None, description="only results with this evidence: type:id"),
    has_figures: bool | None = None,
    actor_id: str | None = Query(None, alias="actor"),
    sort: str = Query("new", pattern="^(new|old|title)$"),
    page: PageParams = Depends(page_params),
    ctx: ProjectContext = Depends(project_dep("viewer", "results")),
) -> Page[FindingOut]:
    db, project = ctx.db, ctx.project
    stmt = select(Finding).where(Finding.project_id == project.id)
    if statuses := split_csv(status):
        stmt = stmt.where(Finding.status.in_(statuses))
    if stages := split_csv(stage):
        stmt = stmt.where(Finding.stage.in_(stages))
    if actor_id:
        stmt = stmt.where(
            or_(Finding.created_by_user_id == actor_id, Finding.created_by_agent_id == actor_id)
        )
    if evidence:
        ref = RefIn.model_validate(evidence) if ":" in evidence else None
        if ref is None:
            raise HTTPException(422, 'evidence must be "type:id"')
        row = entities.get_entity(db, project.id, ref.type, ref.id)
        target_id = row.id if row is not None else ref.id
        stmt = stmt.where(
            exists().where(
                Link.src_type == "finding",
                Link.src_id == Finding.id,
                Link.rel == "evidence",
                Link.dst_type == ref.type,
                Link.dst_id == target_id,
            )
        )
    if has_figures is not None:
        has = exists().where(
            Attachment.target_type == "finding", Attachment.target_id == Finding.id
        )
        stmt = stmt.where(has if has_figures else ~has)
    if page.q:
        like = f"%{page.q.strip()}%"
        stmt = stmt.where(or_(Finding.title.ilike(like), Finding.body.ilike(like)))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    order = {
        "new": (Finding.created_at.desc(), Finding.id.desc()),
        "old": (Finding.created_at.asc(), Finding.id.asc()),
        "title": (Finding.title.asc(), Finding.id.asc()),
    }[sort]
    rows = list(db.scalars(stmt.order_by(*order).limit(page.limit).offset(page.offset)))
    return Page(items=findings_out(db, project, rows), total=total)


@router.get("/{finding_id}", response_model=FindingOut)
def get_finding(
    finding_id: str, ctx: ProjectContext = Depends(project_dep("viewer", "results"))
) -> FindingOut:
    return finding_out(ctx.db, ctx.project, _get(ctx.db, ctx.project, finding_id))


# --------------------------------------------------------------------------- write


@router.post("", response_model=FindingOut, status_code=201)
def create_finding(
    body: FindingIn, ctx: ProjectContext = Depends(project_dep("editor", "results"))
) -> FindingOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    if body.status == "checked":
        raise HTTPException(
            403, f"A new result cannot start as checked. Share it, then: {CHECK_ASK}"
        )
    if body.status != "draft" and getattr(actor, "log_only", False):
        raise HTTPException(
            403, "This token can only log work: a new result starts as a draft. A person shares it."
        )
    if (old := existing_by_client_key(db, Finding, project, actor, body.client_key)) is not None:
        return finding_out(db, project, old)
    evidence = resolve_refs(db, project, body.evidence, "Evidence")
    f = Finding(
        project_id=project.id,
        title=body.title.strip(),
        body=body.body,
        status=body.status,
        stage=body.stage,
        client_key=body.client_key,
        **actor.creator_fields(),
    )
    db.add(f)
    db.flush()
    me = Ref("finding", f.id)
    set_links(db, project, actor, [(me, "evidence", r) for r in evidence])
    mentions = sync_mentions_safe(db, project.id, actor, me, f.body)
    record_event(
        db,
        project.id,
        actor,
        "finding.created",
        "finding",
        f.id,
        f'Shared result "{f.title}"',
        {
            "stage": f.stage,
            "title": f.title,
            "body": f.body,
            "status": f.status,
            "evidence": ref_strings(evidence),
            **mentions,
        },
    )
    _index(db, f)
    db.commit()
    return finding_out(db, project, f)


_STATUS_KIND = {
    "published": "finding.published",
    "retracted": "finding.retracted",
    "checked": "finding.checked",
}


@router.patch("/{finding_id}", response_model=FindingOut)
def update_finding(
    finding_id: str,
    body: FindingPatch,
    ctx: ProjectContext = Depends(project_dep("editor", "results")),
) -> FindingOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    f = _get(db, project, finding_id)
    data = body.model_dump(exclude_unset=True, exclude={"evidence"})
    for k in ("title", "body", "status"):
        if k in data and data[k] is None:
            data.pop(k)
    if "title" in data:
        data["title"] = data["title"].strip()
    note = data.pop("check_note", None)
    note = note.strip() if isinstance(note, str) else None
    # a check: status becomes "checked", or a new check note on a checked result (re-check)
    checking = data.get("status") == "checked" and (f.status != "checked" or bool(note))
    if checking:
        if (problem := check_refusal(actor, f)) is not None:
            raise HTTPException(403, problem)
        if not note:
            raise HTTPException(
                422, "Add a check note: one line on what you checked (for example a re-run)"
            )
    elif note is not None and f.status == "checked" and note != f.check_note:
        if actor.agent is not None or actor.user_id != f.checked_by_user_id:
            raise HTTPException(403, "Only the person who checked the result can edit the note")
        data["check_note"] = note
    old_status = f.status
    changed = {k: v for k, v in data.items() if getattr(f, k) != v}
    for k, v in changed.items():
        setattr(f, k, v)
    if checking:
        f.checked_by_user_id, f.checked_at, f.check_note = actor.user_id, utcnow(), note or ""
        changed["checked_by_user_id"] = f.checked_by_user_id
    elif "status" in changed and f.status == "draft":
        # back to draft: the old check does not hold any more
        f.checked_by_user_id, f.checked_at, f.check_note = None, None, ""
    payload: dict[str, Any] = {"stage": f.stage, "changed": sorted(changed)}
    if body.evidence is not None:
        refs = resolve_refs(db, project, body.evidence, "Evidence")
        _check_evidence(refs, f.id)
        me = Ref("finding", f.id)
        added, removed = set_links(
            db,
            project,
            actor,
            [(me, "evidence", r) for r in refs],
            keep=_evidence_links(db, [f.id]),
        )
        if added or removed:
            payload["evidence"] = ref_strings(refs)
            payload["changed"] = sorted({*changed, "evidence"})
    if not payload["changed"]:
        return finding_out(db, project, f)
    if "body" in changed:
        payload["body"] = f.body
        payload.update(sync_mentions_safe(db, project.id, actor, ("finding", f.id), f.body))
    kind, summary = "finding.updated", f'Updated result "{f.title}"'
    if "status" in changed:
        payload["status"], payload["from"] = f.status, old_status
        if f.status in _STATUS_KIND:
            kind = _STATUS_KIND[f.status]
            summary = f'Marked result "{f.title}" as {f.status}'
    if checking:
        kind, summary = "finding.checked", f'Checked result "{f.title}"'
        payload.update(
            {"status": "checked", "from": old_status, "check_note": f.check_note},
            checked_by_user_id=f.checked_by_user_id,
        )
    f.updated_at = utcnow()
    record_event(db, project.id, actor, kind, "finding", f.id, summary, payload)
    _index(db, f)
    db.commit()
    return finding_out(db, project, f)


@router.post("/{finding_id}/request-check", response_model=FindingOut)
def post_request_check(
    finding_id: str,
    body: RequestCheckIn,
    ctx: ProjectContext = Depends(project_dep("editor", "results")),
) -> FindingOut:
    """Ask teammates to check the result (agents use this instead of checking it)."""
    db, project = ctx.db, ctx.project
    f = _get(db, project, finding_id)
    request_check(db, project, ctx.actor, f, body.user_ids, body.note.strip())
    db.commit()
    return finding_out(db, project, f)


@router.post("/{finding_id}/evidence", response_model=FindingOut)
def add_evidence(
    finding_id: str, body: RefIn, ctx: ProjectContext = Depends(project_dep("editor", "results"))
) -> FindingOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    f = _get(db, project, finding_id)
    [ref] = resolve_refs(db, project, [body], "Evidence")
    _check_evidence([ref], f.id)
    already = db.scalar(
        select(Link.id).where(
            Link.src_type == "finding",
            Link.src_id == f.id,
            Link.rel == "evidence",
            Link.dst_type == ref.type,
            Link.dst_id == ref.id,
        )
    )
    if already is not None:  # the same evidence again: nothing changes, no second event
        return finding_out(db, project, f)
    try:
        add_link(db, project.id, actor, ("finding", f.id), "evidence", ref, record=False)
    except LinkError as e:
        raise HTTPException(422, str(e)) from e
    record_event(
        db,
        project.id,
        actor,
        "finding.evidence_added",
        "finding",
        f.id,
        f'Added evidence to result "{f.title}"',
        {"stage": f.stage, "evidence": str(ref)},
    )
    db.commit()
    return finding_out(db, project, f)


@router.delete("/{finding_id}/evidence/{entity_type}/{entity_id}", response_model=FindingOut)
def remove_evidence(
    finding_id: str,
    entity_type: str,
    entity_id: str,
    ctx: ProjectContext = Depends(project_dep("editor", "results")),
) -> FindingOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    f = _get(db, project, finding_id)
    row = entities.get_entity(db, project.id, entity_type, entity_id)
    target_id = row.id if row is not None else entity_id
    link = db.scalar(
        select(Link).where(
            Link.src_type == "finding",
            Link.src_id == f.id,
            Link.rel == "evidence",
            Link.dst_type == entity_type,
            Link.dst_id == target_id,
        )
    )
    if link is None:
        raise HTTPException(404, "This evidence is not linked to the result")
    remove_link(db, project.id, actor, link, record=False)
    record_event(
        db,
        project.id,
        actor,
        "finding.evidence_removed",
        "finding",
        f.id,
        f'Removed evidence from result "{f.title}"',
        {"stage": f.stage, "evidence": f"{entity_type}:{target_id}"},
    )
    db.commit()
    return finding_out(db, project, f)


@router.delete("/{finding_id}", status_code=204)
def delete_finding(
    finding_id: str, ctx: ProjectContext = Depends(project_dep("editor", "results"))
) -> None:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    f = _get(db, project, finding_id)
    record_event(
        db,
        project.id,
        actor,
        "finding.deleted",
        "finding",
        f.id,
        f'Deleted result "{f.title}"',
        {"stage": f.stage, "title": f.title},
    )
    files = list(
        db.scalars(
            select(Attachment).where(
                Attachment.project_id == project.id,
                Attachment.target_type == "finding",
                Attachment.target_id == f.id,
            )
        )
    )
    for a in files:
        search.remove_entity(db, "attachment", a.id)
        db.delete(a)
    remove_links_of(db, ("finding", f.id))
    search.remove_entity(db, "finding", f.id)
    db.delete(f)
    db.commit()
    for a in files:
        delete_file(a)
