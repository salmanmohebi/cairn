"""Social API (core): reactions, follows, attachments, notifications. Prefix: /api.

Routes:
  GET    /api/projects/{slug}/reactions?target_type=&target_id=     counts per kind (+ mine)
  POST   /api/projects/{slug}/reactions   {target_type, target_id, kind}   toggle; returns counts
  GET    /api/projects/{slug}/follows?target_type=&target_id=       {following, followers}
  POST   /api/projects/{slug}/follows     {target_type?, target_id?}       toggle (none = project)
  GET    /api/follows                                                my follows (all projects)
  POST   /api/projects/{slug}/attachments  multipart: file, target_type, target_id, caption
  GET    /api/projects/{slug}/attachments?target_type=&target_id=
  GET    /api/projects/{slug}/attachments/{id}
  PATCH  /api/projects/{slug}/attachments/{id}  {caption}
  DELETE /api/projects/{slug}/attachments/{id}
  GET    /api/projects/{slug}/attachments/{id}/download[?download=1]
  GET    /api/notifications?unread=true&project=slug
  GET    /api/notifications/unread_count
  POST   /api/notifications/read          {ids: [...] | null = all}
  POST   /api/notifications/{id}/read

Who may do what: reactions need project membership (any role) and a write token; follows need only
read access (you may follow a public project); attachments need the editor role. Reactions and
attachments record events; follows and notification reads are personal state and do not.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import and_, func, select, update
from sqlalchemy.orm import Session

from cairn import attachments as att_service
from cairn import entities, search
from cairn.auth import Actor, current_actor, require_user, require_writer
from cairn.db import PageParams, get_db, page_params, utcnow
from cairn.enums import ENTITY_TYPES
from cairn.events import record_event
from cairn.models.core import Attachment, Follow, Notification, Project, Reaction, actor_dict
from cairn.permissions import (
    PROJECT_WIDE,
    require_comment_access,
    require_project_role,
    section_for_entity,
    visibility_for,
    visible_to,
)
from cairn.schemas.core import (
    ActorOut,
    AttachmentOut,
    EventOut,
    FollowIn,
    FollowOut,
    MarkReadIn,
    NotificationOut,
    Page,
    ReactionCount,
    ReactionIn,
    ReactionsOut,
)

router = APIRouter(tags=["social"])


def _target_or_404(db: Session, project: Project, target_type: str, target_id: str) -> Any:
    if target_type not in ENTITY_TYPES:
        raise HTTPException(422, f"Unknown entity type {target_type!r}")
    row = entities.get_entity(db, project.id, target_type, target_id)
    if row is None:
        raise HTTPException(404, "Target not found in this project")
    return row


# --------------------------------------------------------------------------- words (PLAN B4)

# The names people see in the UI for entity types (the same as typeLabel() in EntityLink.tsx).
TYPE_LABELS: dict[str, str] = {
    "finding": "Result",
    "thread": "Discussion",
    "post": "Feed post",
    "note": "Sticky note",
    "pointer": "Data file",
    "location": "Data location",
    "github_issue": "GitHub issue",
    "review_point": "Review point",
}

# "Lena liked Result “…”": one verb per reaction kind.
REACTION_VERBS: dict[str, str] = {
    "like": "liked",
    "agree": "agreed with",
    "disagree": "disagreed with",
    "celebrate": "celebrated",
    "question": "has a question about",
    "idea": "got an idea from",
}


def type_label(entity_type: str | None) -> str:
    """The UI name of an entity type: finding -> "Result", thread -> "Discussion"."""
    if not entity_type:
        return ""
    return TYPE_LABELS.get(entity_type, entity_type.replace("_", " ").capitalize())


def reaction_summary(kind: str, entity_type: str, title: str, *, removed: bool = False) -> str:
    """Event summary for a reaction, e.g. 'Liked Result "Loss drops with masks"' or
    'Has a question about Discussion "#4 Which loss?"'. Used by the API and the MCP tools."""
    what = f'{type_label(entity_type)} "{title}"' if title else type_label(entity_type)
    verb = REACTION_VERBS.get(kind, f"reacted {kind} to")
    if removed:
        return f"Removed the {kind} reaction from {what}"
    return f"{verb[:1].upper()}{verb[1:]} {what}"


# --------------------------------------------------------------------------- reactions


def reaction_counts(
    db: Session, project_id: str, target_type: str, target_id: str, actor: Actor
) -> ReactionsOut:
    """Counts per kind for one target, with `mine` for the current actor (user + agent)."""
    rows = list(
        db.scalars(
            select(Reaction)
            .where(
                Reaction.project_id == project_id,
                Reaction.target_type == target_type,
                Reaction.target_id == target_id,
            )
            .order_by(Reaction.created_at)
        )
    )
    from cairn.models.core import Agent, User

    users = (
        {u.id: u for u in db.scalars(select(User).where(User.id.in_({r.user_id for r in rows})))}
        if rows
        else {}
    )
    agent_ids = {r.agent_id for r in rows if r.agent_id}
    agents = (
        {a.id: a for a in db.scalars(select(Agent).where(Agent.id.in_(agent_ids)))}
        if agent_ids
        else {}
    )
    by_kind: dict[str, ReactionCount] = {}
    for r in rows:
        c = by_kind.setdefault(r.kind, ReactionCount(kind=r.kind, count=0, mine=False, actors=[]))
        c.count += 1
        c.actors.append(
            ActorOut.model_validate(
                actor_dict(users.get(r.user_id), agents.get(r.agent_id) if r.agent_id else None)
            )
        )  # type: ignore[arg-type]
        if actor.user_id and r.user_id == actor.user_id and r.agent_id == actor.agent_id:
            c.mine = True
    return ReactionsOut(target_type=target_type, target_id=target_id, counts=list(by_kind.values()))


@router.get("/projects/{slug}/reactions", response_model=ReactionsOut)
def get_reactions(
    slug: str,
    target_type: str,
    target_id: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> ReactionsOut:
    project = require_project_role(
        db, slug, actor, "viewer", section=section_for_entity(target_type)
    )
    row = _target_or_404(db, project, target_type, target_id)
    return reaction_counts(db, project.id, target_type, row.id, actor)


@router.post("/projects/{slug}/reactions", response_model=ReactionsOut)
def toggle_reaction(
    slug: str,
    body: ReactionIn,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> ReactionsOut:
    """Add the reaction, or remove it if the actor already has it."""
    project, _role = require_comment_access(
        db,
        slug,
        actor,
        section=section_for_entity(body.target_type),
        login_message="Please log in to react",
        member_message="Only project members can react",
        ref=(body.target_type, body.target_id),
    )
    row = _target_or_404(db, project, body.target_type, body.target_id)
    agent_cond = (
        Reaction.agent_id.is_(None)
        if actor.agent_id is None
        else Reaction.agent_id == actor.agent_id
    )
    existing = db.scalar(
        select(Reaction).where(
            Reaction.target_type == body.target_type,
            Reaction.target_id == row.id,
            Reaction.kind == body.kind,
            Reaction.user_id == actor.user_id,
            agent_cond,
        )
    )
    title = entities.entity_title(body.target_type, row)
    if existing is not None:
        db.delete(existing)
        record_event(
            db,
            project.id,
            actor,
            "reaction.removed",
            body.target_type,
            row.id,
            reaction_summary(body.kind, body.target_type, title, removed=True),
            {"kind": body.kind},
        )
    else:
        db.add(
            Reaction(
                project_id=project.id,
                target_type=body.target_type,
                target_id=row.id,
                kind=body.kind,
                user_id=actor.user_id,
                agent_id=actor.agent_id,
            )
        )
        db.flush()
        record_event(
            db,
            project.id,
            actor,
            "reaction.added",
            body.target_type,
            row.id,
            reaction_summary(body.kind, body.target_type, title),
            {"kind": body.kind},
        )
    db.commit()
    return reaction_counts(db, project.id, body.target_type, row.id, actor)


# --------------------------------------------------------------------------- follows


def _follow_query(
    user_id: str | None, project_id: str, target_type: str | None, target_id: str | None
) -> Any:
    tcond = (
        and_(Follow.target_type.is_(None), Follow.target_id.is_(None))
        if target_type is None
        else and_(Follow.target_type == target_type, Follow.target_id == target_id)
    )
    stmt = select(Follow).where(Follow.project_id == project_id, tcond)
    return stmt.where(Follow.user_id == user_id) if user_id is not None else stmt


def _follow_state(
    db: Session, project_id: str, actor: Actor, target_type: str | None, target_id: str | None
) -> FollowOut:
    followers = (
        db.scalar(
            select(func.count()).select_from(
                _follow_query(None, project_id, target_type, target_id).subquery()
            )
        )
        or 0
    )
    following = (
        actor.user_id is not None
        and db.scalar(_follow_query(actor.user_id, project_id, target_type, target_id)) is not None
    )
    return FollowOut(following=following, followers=followers)


@router.get("/projects/{slug}/follows", response_model=FollowOut)
def get_follow(
    slug: str,
    target_type: str | None = None,
    target_id: str | None = None,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> FollowOut:
    project = require_project_role(
        db, slug, actor, "viewer", section=section_for_entity(target_type or "project")
    )
    if target_type is not None:
        target_id = _target_or_404(db, project, target_type, target_id or "").id
    return _follow_state(db, project.id, actor, target_type, target_id)


@router.post("/projects/{slug}/follows", response_model=FollowOut)
def toggle_follow(
    slug: str, body: FollowIn, actor: Actor = Depends(require_user), db: Session = Depends(get_db)
) -> FollowOut:
    project = require_project_role(
        db, slug, actor, "viewer", section=section_for_entity(body.target_type or "project")
    )
    if not actor.can_write:
        raise HTTPException(403, "This token is read-only")
    target_id = body.target_id
    if body.target_type is not None:
        target_id = _target_or_404(db, project, body.target_type, body.target_id or "").id
    existing = db.scalar(_follow_query(actor.user_id, project.id, body.target_type, target_id))
    if existing is not None:
        db.delete(existing)
    else:
        db.add(
            Follow(
                user_id=actor.user_id,
                project_id=project.id,
                target_type=body.target_type,
                target_id=target_id,
            )
        )
    db.commit()
    return _follow_state(db, project.id, actor, body.target_type, target_id)


class MyFollowOut(BaseModel):
    id: str
    project_slug: str
    target_type: str | None
    target_id: str | None
    title: str
    url: str


@router.get("/follows", response_model=list[MyFollowOut])
def my_follows(
    actor: Actor = Depends(require_user), db: Session = Depends(get_db)
) -> list[MyFollowOut]:
    out: list[MyFollowOut] = []
    for f in db.scalars(
        select(Follow)
        .where(Follow.user_id == actor.user_id, visible_to(Follow.project_id, actor.user_id))
        .order_by(Follow.created_at.desc())
    ):
        project = db.get(Project, f.project_id)
        if project is None:
            continue
        if f.target_type is None:
            title, url = project.name, f"/p/{project.slug}"
        else:
            info = entities.resolve(db, project, f.target_type, f.target_id or "")
            if info is None:
                continue
            title, url = info.title, info.url
        out.append(
            MyFollowOut(
                id=f.id,
                project_slug=project.slug,
                target_type=f.target_type,
                target_id=f.target_id,
                title=title,
                url=url,
            )
        )
    return out


# --------------------------------------------------------------------------- attachments


def attachment_out(slug: str, a: Attachment) -> AttachmentOut:
    out = AttachmentOut.model_validate(a)
    out.url = f"/api/projects/{slug}/attachments/{a.id}/download"
    return out


def _attachment_or_404(db: Session, project: Project, att_id: str) -> Attachment:
    a = db.scalar(
        select(Attachment).where(Attachment.id == att_id, Attachment.project_id == project.id)
    )
    if a is None:
        raise HTTPException(404, "Attachment not found")
    return a


@router.post("/projects/{slug}/attachments", response_model=AttachmentOut, status_code=201)
async def upload_attachment(
    slug: str,
    file: UploadFile = File(...),
    target_type: str = Form(...),
    target_id: str = Form(...),
    caption: str = Form(""),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> AttachmentOut:
    project = require_project_role(
        db, slug, actor, "editor", section=section_for_entity(target_type)
    )
    row = _target_or_404(db, project, target_type, target_id)
    limit = att_service.max_bytes()
    data = await file.read(limit + 1)
    try:
        a = att_service.save_attachment(
            db, project.id, actor, target_type, row.id, file.filename or "file", data, caption
        )
    except att_service.AttachmentError as e:
        raise HTTPException(e.status, str(e)) from e
    record_event(
        db,
        project.id,
        actor,
        "attachment.added",
        "attachment",
        a.id,
        f'Attached "{a.filename}" to {entities.entity_title(target_type, row)}',
        {
            "target_type": target_type,
            "target_id": row.id,
            "filename": a.filename,
            "size_bytes": a.size_bytes,
        },
    )
    search.index_entity(db, project.id, "attachment", a.id, a.caption or a.filename, a.filename)
    db.commit()
    return attachment_out(project.slug, a)


@router.get("/projects/{slug}/attachments", response_model=Page[AttachmentOut])
def list_attachments(
    slug: str,
    target_type: str | None = None,
    target_id: str | None = None,
    page: PageParams = Depends(page_params),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> Page[AttachmentOut]:
    project = require_project_role(
        db, slug, actor, "viewer", section=section_for_entity(target_type)
    )
    stmt = select(Attachment).where(Attachment.project_id == project.id)
    if target_type:
        stmt = stmt.where(Attachment.target_type == target_type)
    if target_id:
        row = entities.get_entity(db, project.id, target_type, target_id) if target_type else None
        stmt = stmt.where(Attachment.target_id == (row.id if row is not None else target_id))
    if page.q:
        stmt = stmt.where(
            Attachment.filename.ilike(f"%{page.q}%") | Attachment.caption.ilike(f"%{page.q}%")
        )
    vis = visibility_for(db, project, actor)
    if not vis.full:  # a guest: only attachments of items they can see
        allowed = [
            a
            for a in db.scalars(stmt.order_by(Attachment.created_at))
            if vis.allows(a.target_type, a.target_id)
        ]
        rows_g = allowed[page.offset : page.offset + page.limit]
        return Page(items=[attachment_out(project.slug, a) for a in rows_g], total=len(allowed))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(Attachment.created_at).limit(page.limit).offset(page.offset))
    return Page(items=[attachment_out(project.slug, a) for a in rows], total=total)


@router.get("/projects/{slug}/attachments/{att_id}", response_model=AttachmentOut)
def get_attachment(
    slug: str, att_id: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> AttachmentOut:
    project = require_project_role(db, slug, actor, "viewer", section=PROJECT_WIDE)
    return attachment_out(project.slug, _attachment_or_404(db, project, att_id))


class AttachmentPatch(BaseModel):
    caption: str


@router.patch("/projects/{slug}/attachments/{att_id}", response_model=AttachmentOut)
def update_attachment(
    slug: str,
    att_id: str,
    body: AttachmentPatch,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> AttachmentOut:
    project = require_project_role(db, slug, actor, "editor", section=PROJECT_WIDE)
    a = _attachment_or_404(db, project, att_id)
    a.caption = body.caption
    record_event(
        db,
        project.id,
        actor,
        "attachment.updated",
        "attachment",
        a.id,
        f'Changed caption of "{a.filename}"',
    )
    search.index_entity(db, project.id, "attachment", a.id, a.caption or a.filename, a.filename)
    db.commit()
    return attachment_out(project.slug, a)


@router.delete("/projects/{slug}/attachments/{att_id}", status_code=204)
def delete_attachment(
    slug: str, att_id: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> None:
    project = require_project_role(db, slug, actor, "editor", section=PROJECT_WIDE)
    a = _attachment_or_404(db, project, att_id)
    record_event(
        db,
        project.id,
        actor,
        "attachment.removed",
        "attachment",
        a.id,
        f'Removed attachment "{a.filename}"',
        {"target_type": a.target_type, "target_id": a.target_id, "sha256": a.sha256},
    )
    search.remove_entity(db, "attachment", a.id)
    db.delete(a)
    db.commit()
    att_service.delete_file(a)


@router.get("/projects/{slug}/attachments/{att_id}/download")
def download_attachment(
    slug: str,
    att_id: str,
    download: bool = False,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> FileResponse:
    project = require_project_role(db, slug, actor, "viewer", section=PROJECT_WIDE)
    a = _attachment_or_404(db, project, att_id)
    try:
        path = att_service.file_path(a)
    except att_service.AttachmentError as e:
        raise HTTPException(500, str(e)) from e
    if not path.is_file():
        raise HTTPException(404, "The file is missing on the server")
    return FileResponse(
        path, media_type=a.content_type, headers=att_service.download_headers(a, download=download)
    )


# --------------------------------------------------------------------------- notifications


def notification_out(db: Session, n: Notification, projects: dict[str, Project]) -> NotificationOut:
    project = projects.get(n.project_id) or db.get(Project, n.project_id)
    assert project is not None
    projects[project.id] = project
    ev = n.event
    info = (
        entities.resolve(db, project, ev.entity_type, ev.entity_id)
        if ev.entity_type in ENTITY_TYPES
        else None
    )
    return NotificationOut(
        id=n.id,
        project_id=n.project_id,
        project_slug=project.slug,
        reason=n.reason,
        read_at=n.read_at,
        created_at=n.created_at,
        event=EventOut.model_validate(ev),
        url=info.url if info else f"/p/{project.slug}",
        title=info.title if info else ev.summary,
    )


@router.get("/notifications", response_model=Page[NotificationOut])
def list_notifications(
    unread: bool = False,
    project: str | None = Query(None, description="project slug"),
    page: PageParams = Depends(page_params),
    actor: Actor = Depends(require_user),
    db: Session = Depends(get_db),
) -> Page[NotificationOut]:
    stmt = select(Notification).where(
        Notification.user_id == actor.user_id,
        visible_to(Notification.project_id, actor.user_id),
    )
    if unread:
        stmt = stmt.where(Notification.read_at.is_(None))
    if project:
        stmt = stmt.join(Project, Project.id == Notification.project_id).where(
            Project.slug == project
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(page.limit)
        .offset(page.offset)
    )
    cache: dict[str, Project] = {}
    return Page(items=[notification_out(db, n, cache) for n in rows], total=total)


@router.get("/notifications/unread_count")
def unread_count(
    actor: Actor = Depends(require_user), db: Session = Depends(get_db)
) -> dict[str, int]:
    count = (
        db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(
                Notification.user_id == actor.user_id,
                Notification.read_at.is_(None),
                visible_to(Notification.project_id, actor.user_id),
            )
        )
        or 0
    )
    return {"count": count}


@router.post("/notifications/read")
def mark_read(
    body: MarkReadIn, actor: Actor = Depends(require_writer), db: Session = Depends(get_db)
) -> dict[str, int]:
    stmt = update(Notification).where(
        Notification.user_id == actor.user_id, Notification.read_at.is_(None)
    )
    if body.ids is not None:
        stmt = stmt.where(Notification.id.in_(body.ids))
    result = db.execute(stmt.values(read_at=utcnow()))
    db.commit()
    return {"marked": result.rowcount or 0}  # type: ignore[attr-defined]


@router.post("/notifications/{notification_id}/read", response_model=NotificationOut)
def mark_one_read(
    notification_id: str, actor: Actor = Depends(require_writer), db: Session = Depends(get_db)
) -> NotificationOut:
    n = db.scalar(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.user_id == actor.user_id,
            visible_to(Notification.project_id, actor.user_id),
        )
    )
    if n is None:
        raise HTTPException(404, "Notification not found")
    if n.read_at is None:
        n.read_at = utcnow()
        db.commit()
    return notification_out(db, n, {})
