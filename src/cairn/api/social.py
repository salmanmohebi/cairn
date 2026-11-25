"""Social API (core): follows, attachments, notifications. Prefix: /api.

Reactions have no routes any more (idea votes and comments replace them); their rows stay and
reaction counts still show on old comments.

Routes:
  GET    /api/projects/{slug}/follows?target_type=&target_id=       {following, followers}
  POST   /api/projects/{slug}/follows     {target_type?, target_id?}       toggle (none = project)
  POST   /api/projects/{slug}/attachments  multipart: file, target_type, target_id, caption
  GET    /api/projects/{slug}/attachments?target_type=&target_id=
  GET    /api/projects/{slug}/attachments/{id}
  PATCH  /api/projects/{slug}/attachments/{id}  {caption}
  DELETE /api/projects/{slug}/attachments/{id}
  GET    /api/projects/{slug}/attachments/{id}/download[?download=1]
  PUT    /api/uploads/{token}              raw file bytes: a one-time signed upload URL (MCP
                                           get_upload_url; `curl -T fig.png <url>`), 15 minutes
  GET    /api/notifications?unread=true&project=slug&view=needs|other|saved|done
  GET    /api/notifications/unread_count
  GET    /api/notifications/counts         unread per Inbox tab (+ "to_approve")
  POST   /api/notifications/read          {ids: [...] | null = all}
  POST   /api/notifications/{id}/read
  POST   /api/notifications/{id}/done     {done: true|false}           (M7, Undo = false)
  POST   /api/notifications/{id}/snooze   {preset: later_today|tomorrow|next_week} | {until}
  POST   /api/notifications/{id}/save     {saved: true|false}
  GET    /api/notifications/email          {mode, is_default, available}       (M6)
  PUT    /api/notifications/email          {mode: off|daily|now}
  GET    /api/waiting?project=slug         agent proposals waiting for you (D1, all projects)
  POST   /api/example-project              a new fictional example project (P1 day one)

Inbox (pro round, M7): "Needs you" holds mentions, assignments, check requests, replies and
failed runs (0.2.0: one item per run group, with `group` = its counts and end reasons); "Everything else" holds news about things you follow. Done hides a row (Undo
brings it back), Snooze hides it until a time and then it comes back unread, Save keeps it in
"Saved". These are personal state like read_at: no events, only in the database.

Who may do what: follows need only read access (you may follow a public project); attachments need
the editor role. Attachments record events; follows and notification reads are personal state and
do not.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session

from cairn import attachments as att_service
from cairn import entities, search
from cairn.auth import Actor, current_actor, require_user, require_writer
from cairn.db import PageParams, get_db, page_params, utcnow
from cairn.enums import ENTITY_TYPES
from cairn.events import record_event
from cairn.models.core import Attachment, Follow, Membership, Notification, Project
from cairn.permissions import (
    PROJECT_WIDE,
    require_project_role,
    section_for_entity,
    visibility_for,
    visible_to,
)
from cairn.schemas.core import (
    AttachmentOut,
    EventOut,
    FollowIn,
    FollowOut,
    MarkReadIn,
    NotificationOut,
    Page,
)

router = APIRouter(tags=["social"])


def _target_or_404(db: Session, project: Project, target_type: str, target_id: str) -> Any:
    if target_type not in ENTITY_TYPES:
        raise HTTPException(422, f"Unknown entity type {target_type!r}")
    row = entities.get_entity(db, project.id, target_type, target_id)
    if row is None:
        raise HTTPException(404, "Target not found in this project")
    return row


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


def _own_row(row: Any, actor: Actor) -> bool:
    """The row was made by the actor's person (in the web, by the CLI or by one of the
    person's agents)."""
    return actor.user_id is not None and getattr(row, "created_by_user_id", None) == actor.user_id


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
    if target_type == "run" and actor.log_only and not _own_row(row, actor):
        # a "log" token adds files to its person's runs only: a file named like another
        # person's run file would replace the figure their docs embed (![[run:<id>#file:...]])
        raise HTTPException(403, "This token can only add files to its own person's runs.")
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


async def _upload_body(request: Request) -> bytes:
    """The raw body of an upload, read before the write gate is taken (see ARCHITECTURE)."""
    limit = att_service.max_bytes()
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise HTTPException(
                413,
                f"The file is too large (max {att_service.get_settings().max_attachment_mb:g} MB).",
            )
        chunks.append(chunk)
    return b"".join(chunks)


# attachment ids of signed uploads being saved right now (two PUTs of one URL at once)
_UPLOADS_IN_FLIGHT: set[str] = set()
_UPLOADS_LOCK = threading.Lock()
USED_MESSAGE = "This upload link was used already. Ask for a new one."


def _upload_used(db: Session, att_id: str) -> bool:
    """The signed upload with this attachment id was used: its row exists, or its
    `attachment.added` event does (the file was deleted after; the event log keeps it)."""
    from cairn.models.core import Event

    if db.get(Attachment, att_id) is not None:
        return True
    return (
        db.scalar(
            select(Event.id)
            .where(Event.entity_type == "attachment", Event.entity_id == att_id)
            .limit(1)
        )
        is not None
    )


def _upload_token_ok(db: Session, claim: dict[str, Any], project: Project) -> bool:
    """The API token that asked for the link (claim "k") is still valid for the project: not
    revoked, not expired, not limited to other projects. Links without "k" (made in a web
    session) need nothing more."""
    from cairn.auth import token_usable
    from cairn.models.core import ApiToken

    tid = claim.get("k")
    if not tid:
        return True
    tok = db.get(ApiToken, str(tid))
    if tok is None or not token_usable(tok):
        return False
    ids = list(tok.project_ids or [])
    return not ids or project.id in ids


def _upload_rate_limit(request: Request, kind: str, user_id: str) -> None:
    """The upload limit for a signed upload (it has no Authorization header, so the route
    rules would count it by IP): per person, like POST /attachments."""
    from cairn.auth import check_upload_limit

    check_upload_limit(request, kind, user_id)


@router.put("/uploads/{token}", status_code=201)
def put_upload(
    token: str,
    request: Request,
    data: bytes = Depends(_upload_body),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """One file through a signed upload URL (night build, item 8). No other auth: the token
    holds who asked for it (checked when it was made) and works once, for 15 minutes, while
    the API token that asked for it is still valid."""
    try:
        claim = att_service.verify_upload(token)
    except att_service.AttachmentError as e:
        raise HTTPException(e.status, str(e)) from None
    att_id = str(claim.get("a"))
    with _UPLOADS_LOCK:
        if att_id in _UPLOADS_IN_FLIGHT:
            raise HTTPException(410, USED_MESSAGE)
        _UPLOADS_IN_FLIGHT.add(att_id)
    try:
        return _put_upload(request, claim, att_id, data, db)
    finally:
        with _UPLOADS_LOCK:
            _UPLOADS_IN_FLIGHT.discard(att_id)


def _put_upload(
    request: Request, claim: dict[str, Any], att_id: str, data: bytes, db: Session
) -> dict[str, Any]:
    from sqlalchemy.exc import IntegrityError

    from cairn.models.core import Agent, User

    if _upload_used(db, att_id):
        raise HTTPException(410, USED_MESSAGE)
    project = db.get(Project, str(claim.get("p")))
    user = db.get(User, str(claim.get("u"))) if claim.get("u") else None
    agent = db.get(Agent, str(claim.get("g"))) if claim.get("g") else None
    if project is None or user is None or user.disabled_at is not None:
        raise HTTPException(403, "This upload link is not valid any more.")
    if agent is not None and (agent.archived_at is not None or agent.paused_at is not None):
        raise HTTPException(403, "This agent is paused or removed; the upload link does not work.")
    if not _upload_token_ok(db, claim, project):
        raise HTTPException(403, "The token that made this upload link was revoked or expired.")
    role = db.scalar(
        select(Membership.role).where(
            Membership.project_id == project.id, Membership.user_id == user.id
        )
    )
    from cairn.enums import ROLE_RANK

    if role is None or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"] or project.archived_at:
        raise HTTPException(403, "You may not add files to this project any more.")
    if len(data) > int(claim.get("m") or att_service.max_bytes()):
        raise HTTPException(413, "The file is larger than this upload link allows.")
    target_type, target_id = str(claim.get("t")), str(claim.get("i"))
    row = _target_or_404(db, project, target_type, target_id)
    _upload_rate_limit(request, "run_file" if target_type == "run" else "upload", user.id)
    actor = Actor(user=user, agent=agent, scopes=frozenset({"write"}))
    try:
        a = att_service.save_attachment(
            db,
            project.id,
            actor,
            target_type,
            row.id,
            str(claim.get("n") or "file"),
            data,
            str(claim.get("c") or ""),
            att_id=att_id,
            produced_by_run_id=claim.get("r") or None,
        )
    except att_service.AttachmentError as e:
        raise HTTPException(e.status, str(e)) from e
    except IntegrityError:
        # another PUT of the same link won (another process): drop the bytes this one wrote
        db.rollback()
        _drop_orphan(db, project.id, att_id, str(claim.get("n") or "file"), data)
        raise HTTPException(410, USED_MESSAGE) from None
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
            "sha256": a.sha256,
            "via": "upload_url",
        },
    )
    search.index_entity(db, project.id, "attachment", a.id, a.caption or a.filename, a.filename)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        _drop_orphan(db, project.id, att_id, str(claim.get("n") or "file"), data)
        raise HTTPException(410, USED_MESSAGE) from None
    return {
        "id": a.id,
        "name": a.filename,
        "sha256": a.sha256,
        "size": a.size_bytes,
        "url": f"/api/projects/{project.slug}/attachments/{a.id}/download",
    }


def _drop_orphan(db: Session, project_id: str, att_id: str, filename: str, data: bytes) -> None:
    """Remove the file a failed upload wrote, unless it is the stored file of the row that
    won (the same bytes give the same path)."""
    import hashlib
    from pathlib import Path

    sha = hashlib.sha256(data).hexdigest()
    rel = (Path(project_id) / sha[:2] / f"{att_id}{att_service.file_ext(filename)}").as_posix()
    won = db.get(Attachment, att_id)
    if won is not None and won.storage_path == rel:
        return
    try:
        (att_service.storage_root() / rel).unlink(missing_ok=True)
    except OSError:
        pass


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


# Inbox tabs (M7). "approve" is not a notification list: see GET /waiting.
NEEDS_YOU_REASONS = ("mention", "assigned", "review_requested", "reply", "run")
InboxView = Literal["needs", "other", "saved", "done", "snoozed"]


class RunGroupReasonOut(BaseModel):
    reason: str  # "OOM", "killed", "exit 1", ...
    count: int


class RunGroupOut(BaseModel):
    """0.2.0: the run group a folded "run" item is about (see cairn.notify)."""

    name: str
    text: str  # "12 failed: OOM 9, killed 3" | "sweep finished: 48 done, 12 failed (...)"
    finished: bool
    runs: int
    done: int
    failed: int
    lost: int
    running: int
    reasons: list[RunGroupReasonOut]


class InboxItemOut(NotificationOut):
    done_at: datetime | None = None
    snooze_until: datetime | None = None
    saved_at: datetime | None = None
    needs_you: bool = False
    # 0.2.0: set on a "run" item of a run group (2 runs or more): the text of the folded item.
    # `url` then opens the group's runs and `title` names the group.
    group: RunGroupOut | None = None


def run_group_out(
    db: Session, n: Notification, cache: dict[tuple[str, str], Any] | None = None
) -> RunGroupOut | None:
    """The group summary of a run item (None for other items and runs without a group)."""
    from cairn import notify

    if n.reason != "run":
        return None
    name = notify.run_group_of_event(db, n.event)
    if not name:
        return None
    key = (n.project_id, name)
    if cache is not None and key in cache:
        return cache[key]
    alert = notify.run_group_alert(db, n.project_id, name)
    out = RunGroupOut.model_validate(alert) if alert else None
    if cache is not None:
        cache[key] = out
    return out


def inbox_item_out(
    db: Session,
    n: Notification,
    projects: dict[str, Project],
    groups: dict[tuple[str, str], Any] | None = None,
) -> InboxItemOut:
    from urllib.parse import quote

    base = notification_out(db, n, projects)
    group = run_group_out(db, n, groups)
    extra: dict[str, Any] = {}
    if group is not None:
        extra = {
            "url": f"/p/{base.project_slug}/runs?group={quote(group.name, safe='')}",
            "title": f"Runs in {group.name}",
        }
    return InboxItemOut(
        **{**base.model_dump(), **extra},
        done_at=n.done_at,
        snooze_until=n.snooze_until,
        saved_at=n.saved_at,
        needs_you=n.reason in NEEDS_YOU_REASONS,
        group=group,
    )


def _not_snoozed(now: datetime) -> Any:
    return or_(Notification.snooze_until.is_(None), Notification.snooze_until <= now)


def _open(now: datetime) -> Any:
    """In the Inbox now: not Done and not snoozed."""
    return and_(Notification.done_at.is_(None), _not_snoozed(now))


def _view_filter(view: str | None, now: datetime) -> list[Any]:
    if view == "needs":
        return [_open(now), Notification.reason.in_(NEEDS_YOU_REASONS)]
    if view == "other":
        return [_open(now), Notification.reason.not_in(NEEDS_YOU_REASONS)]
    if view == "saved":
        return [Notification.saved_at.is_not(None)]
    if view == "done":
        return [Notification.done_at.is_not(None)]
    if view == "snoozed":
        return [Notification.done_at.is_(None), Notification.snooze_until > now]
    return [_open(now)]


@router.get("/notifications", response_model=Page[InboxItemOut])
def list_notifications(
    unread: bool = False,
    project: str | None = Query(None, description="project slug"),
    view: InboxView | None = Query(None, description="Inbox tab; empty = everything open"),
    page: PageParams = Depends(page_params),
    actor: Actor = Depends(require_user),
    db: Session = Depends(get_db),
) -> Page[InboxItemOut]:
    now = utcnow()
    stmt = select(Notification).where(
        Notification.user_id == actor.user_id,
        visible_to(Notification.project_id, actor.user_id),
        *_view_filter(view, now),
    )
    if unread:
        stmt = stmt.where(Notification.read_at.is_(None))
    if project:
        stmt = stmt.join(Project, Project.id == Notification.project_id).where(
            Project.slug == project
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    order = {
        "saved": Notification.saved_at.desc(),
        "done": Notification.done_at.desc(),
        "snoozed": Notification.snooze_until,
    }.get(view or "", Notification.created_at.desc())
    rows = db.scalars(
        stmt.order_by(order, Notification.created_at.desc(), Notification.id.desc())
        .limit(page.limit)
        .offset(page.offset)
    )
    cache: dict[str, Project] = {}
    groups: dict[tuple[str, str], Any] = {}
    return Page(items=[inbox_item_out(db, n, cache, groups) for n in rows], total=total)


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
                _open(utcnow()),
                visible_to(Notification.project_id, actor.user_id),
            )
        )
        or 0
    )
    return {"count": count}


class InboxCountsOut(BaseModel):
    needs: int  # unread in "Needs you"
    other: int  # unread in "Everything else"
    saved: int  # all saved
    to_approve: int  # waiting for you (D1), all projects


@router.get("/notifications/counts", response_model=InboxCountsOut)
def inbox_counts(
    project: str | None = Query(None, description="project slug"),
    actor: Actor = Depends(require_user),
    db: Session = Depends(get_db),
) -> InboxCountsOut:
    now = utcnow()
    base = [
        Notification.user_id == actor.user_id,
        visible_to(Notification.project_id, actor.user_id),
    ]
    if project:
        pid = db.scalar(select(Project.id).where(Project.slug == project))
        base.append(Notification.project_id == (pid or ""))

    def count(*conds: Any) -> int:
        return db.scalar(select(func.count()).select_from(Notification).where(*base, *conds)) or 0

    unread = Notification.read_at.is_(None)
    return InboxCountsOut(
        needs=count(unread, *_view_filter("needs", now)),
        other=count(unread, *_view_filter("other", now)),
        saved=count(*_view_filter("saved", now)),
        to_approve=len(_waiting_all(db, actor, project)),
    )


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


def _my_notification(db: Session, actor: Actor, notification_id: str) -> Notification:
    n = db.scalar(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.user_id == actor.user_id,
            visible_to(Notification.project_id, actor.user_id),
        )
    )
    if n is None:
        raise HTTPException(404, "Notification not found")
    return n


@router.post("/notifications/{notification_id}/read", response_model=InboxItemOut)
def mark_one_read(
    notification_id: str, actor: Actor = Depends(require_writer), db: Session = Depends(get_db)
) -> InboxItemOut:
    n = _my_notification(db, actor, notification_id)
    if n.read_at is None:
        n.read_at = utcnow()
        db.commit()
    return inbox_item_out(db, n, {})


class DoneIn(BaseModel):
    done: bool = True


@router.post("/notifications/{notification_id}/done", response_model=InboxItemOut)
def mark_done(
    notification_id: str,
    body: DoneIn | None = None,
    actor: Actor = Depends(require_writer),
    db: Session = Depends(get_db),
) -> InboxItemOut:
    """Done (E): the row leaves the Inbox; it is also read. done=false is the Undo."""
    n = _my_notification(db, actor, notification_id)
    now = utcnow()
    if body is None or body.done:
        n.done_at = n.done_at or now
        n.read_at = n.read_at or now
        n.snooze_until = None
    else:
        n.done_at = None
    db.commit()
    return inbox_item_out(db, n, {})


class SnoozeIn(BaseModel):
    preset: Literal["later_today", "tomorrow", "next_week"] | None = None
    until: datetime | None = None  # a date and time; null with no preset = wake up now


def snooze_time(preset: str, now: datetime, tz: Any) -> datetime:
    """Later today = in 3 hours; tomorrow and next week = 08:00 in the person's time zone."""
    from datetime import UTC

    if preset == "later_today":
        return now + timedelta(hours=3)
    local = now.astimezone(tz)
    if preset == "tomorrow":
        day = local.date() + timedelta(days=1)
    else:  # next week: next Monday
        day = local.date() + timedelta(days=7 - local.weekday())
    at = datetime(day.year, day.month, day.day, 8, 0, tzinfo=tz)
    return at.astimezone(UTC)


@router.post("/notifications/{notification_id}/snooze", response_model=InboxItemOut)
def snooze(
    notification_id: str,
    body: SnoozeIn,
    actor: Actor = Depends(require_writer),
    db: Session = Depends(get_db),
) -> InboxItemOut:
    """Snooze (H): hide the row until a time; then it comes back unread."""
    from cairn.mail import user_tz

    n = _my_notification(db, actor, notification_id)
    now = utcnow()
    if body.preset:
        until = snooze_time(body.preset, now, user_tz(db, actor.user_id or ""))
    elif body.until is not None:
        until = body.until if body.until.tzinfo else body.until.replace(tzinfo=now.tzinfo)
        if until <= now:
            raise HTTPException(422, "Pick a time in the future")
    else:
        until = None
    n.snooze_until = until
    if until is not None:
        n.read_at = None  # it comes back unread
        n.done_at = None
    db.commit()
    return inbox_item_out(db, n, {})


class SaveIn(BaseModel):
    saved: bool = True


@router.post("/notifications/{notification_id}/save", response_model=InboxItemOut)
def save(
    notification_id: str,
    body: SaveIn | None = None,
    actor: Actor = Depends(require_writer),
    db: Session = Depends(get_db),
) -> InboxItemOut:
    """Save (S): keep the row in "Saved" (also after Done)."""
    n = _my_notification(db, actor, notification_id)
    n.saved_at = (n.saved_at or utcnow()) if (body is None or body.saved) else None
    db.commit()
    return inbox_item_out(db, n, {})


# --------------------------------------------------------------------------- e-mail (M6)


class EmailPrefsOut(BaseModel):
    mode: str  # off | daily | now
    is_default: bool
    available: bool  # SMTP is configured on this server


class EmailPrefsIn(BaseModel):
    mode: Literal["off", "daily", "now"]


def _email_out(db: Session, actor: Actor) -> EmailPrefsOut:
    from cairn.config import get_settings
    from cairn.mail import email_mode

    mode, is_default = email_mode(db, actor.user_id or "")
    return EmailPrefsOut(mode=mode, is_default=is_default, available=get_settings().smtp_enabled)


@router.get("/notifications/email", response_model=EmailPrefsOut)
def get_email_prefs(
    actor: Actor = Depends(require_user), db: Session = Depends(get_db)
) -> EmailPrefsOut:
    return _email_out(db, actor)


@router.put("/notifications/email", response_model=EmailPrefsOut)
def put_email_prefs(
    body: EmailPrefsIn, actor: Actor = Depends(require_writer), db: Session = Depends(get_db)
) -> EmailPrefsOut:
    from cairn.mail import set_email_mode

    if actor.agent_id is not None:
        raise HTTPException(403, "Only the person can change their e-mail settings")
    set_email_mode(db, actor.user_id or "", body.mode)
    db.commit()
    return _email_out(db, actor)


# --------------------------------------------------------------------------- waiting (D1)


def _waiting_all(db: Session, actor: Actor, project: str | None = None) -> list[Any]:
    """Waiting-for-you items in all my projects (or one)."""
    from cairn.waiting import waiting_for

    if not actor.user_id:
        return []
    stmt = (
        select(Project, Membership.role)
        .join(Membership, Membership.project_id == Project.id)
        .where(Membership.user_id == actor.user_id, Project.archived_at.is_(None))
    )
    if project:
        stmt = stmt.where(Project.slug == project)
    items: list[Any] = []
    for p, role in db.execute(stmt).all():
        vis = visibility_for(db, p, actor)
        items += waiting_for(db, p, actor, role, visible=None if vis.full else vis.allows)
    from cairn.waiting import _MIN

    items.sort(key=lambda i: i.at or _MIN, reverse=True)
    return items


@router.get("/waiting")
def list_waiting(
    project: str | None = Query(None, description="project slug"),
    actor: Actor = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Agent proposals that wait for me (D1): proposed decisions, suggested edits on my text,
    suggested papers, draft results of my agents, draft rebuttal answers, GitHub issue drafts."""
    items = _waiting_all(db, actor, project)
    return {"items": [i.model_dump(mode="json") for i in items], "total": len(items)}


# --------------------------------------------------------------------------- day one (P1)


@router.post("/example-project", status_code=201)
async def create_example_project(request: Request) -> dict[str, Any]:
    """Make a new fictional example project for me (clearly labelled; delete it any time).

    It is filled through the normal API as the person who asked (same events, files and search
    index as hand-made items). This route takes no database session itself, so the write gate
    is free for the calls it makes."""
    from cairn.example_project import create_example

    return await create_example(request)
