"""Module B (log): findings router (shown in the UI as **Results**). Prefix: /api/projects/{slug}/findings.

A result is a claim (title) with a Markdown body, figures (attachments) and evidence links
(finding -evidence-> run / dataset / idea / step / paper ...).

Routes:
  GET    ""                       list (?status=&stage=&evidence=type:id&has_figures=&actor=&q=)
  POST   ""                       share a result {title, body, status, stage?, evidence: [refs]}
  GET    "/{finding_id}"
  PATCH  "/{finding_id}"          `evidence` replaces the evidence set when given
  POST   "/{finding_id}/evidence"            add one evidence ref {type, id}
  DELETE "/{finding_id}/evidence/{type}/{id}" remove one evidence ref
  DELETE "/{finding_id}"

Figures are uploaded with the core attachments API (target_type "finding").
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from cairn import entities, search
from cairn.api.steps import (
    fixed_issues,
    infos,
    known_issues,
    ref_strings,
    resolve_refs,
    set_links,
    split_csv,
)
from cairn.attachments import delete_file
from cairn.db import PageParams, page_params, utcnow
from cairn.events import record_event
from cairn.links import LinkError, Ref, add_link, remove_link, remove_links_of
from cairn.models.core import Attachment, Link, Project
from cairn.models.log import Finding
from cairn.permissions import ProjectContext, project_dep
from cairn.schemas.core import Page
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
    links = _evidence_links(db, ids)
    info = infos(db, project, [(link.dst_type, link.dst_id) for link in links])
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
    issues = known_issues(db, project, [Ref("finding", i) for i in ids])
    old_issues = fixed_issues(db, project, [Ref("finding", i) for i in ids])
    out = []
    for r in rows:
        o = FindingOut.model_validate(r)
        o.evidence = ev.get(r.id, [])
        o.figures = figs.get(r.id, [])
        o.open_issues = issues.get(Ref("finding", r.id), [])
        o.fixed_issues = old_issues.get(Ref("finding", r.id), [])
        out.append(o)
    return out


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
    evidence = resolve_refs(db, project, body.evidence, "Evidence")
    f = Finding(
        project_id=project.id,
        title=body.title.strip(),
        body=body.body,
        status=body.status,
        stage=body.stage,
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
    old_status = f.status
    changed = {k: v for k, v in data.items() if getattr(f, k) != v}
    for k, v in changed.items():
        setattr(f, k, v)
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
    f.updated_at = utcnow()
    record_event(db, project.id, actor, kind, "finding", f.id, summary, payload)
    _index(db, f)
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
