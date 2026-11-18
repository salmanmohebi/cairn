"""Module C (docs): comments on any entity. Prefix: /api/projects/{slug}/comments

Routes:
  GET    ""?target_type=&target_id=&resolved=&anchored=   threads (roots + their replies)
  GET    "/counts"?target_type=&ids=a,b,c                  comment counts per target
  POST   ""     {target_type, target_id, body, parent_id?, anchor?{quote, prefix, suffix}}
  GET    "/{id}"
  PATCH  "/{id}"          {body}           (the author only)
  POST   "/{id}/resolve"                   (the author of the thread, or an editor)
  POST   "/{id}/reopen"
  DELETE "/{id}"                           (the author, or an editor; deletes the replies too)

Who may comment: every project member (viewer, editor, owner) with a write-capable session or
token, like reactions. Anonymous visitors of public projects can read comments.

A thread is a root comment (parent_id = null) and its replies. Replies to a reply are attached to
the root. An anchored comment (on a doc) has anchor = {quote, prefix, suffix}: the selected text
and a few characters around it, so the UI can find and highlight it again.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from cairn import entities, search
from cairn.auth import Actor, current_actor
from cairn.db import get_db, utcnow
from cairn.enums import ENTITY_TYPES, ROLE_RANK
from cairn.events import record_event
from cairn.links import Ref, remove_links_of
from cairn.models.core import Project
from cairn.models.docs import Comment
from cairn.permissions import project_role, refuse_if_archived, require_project_role
from cairn.schemas.core import Page
from cairn.schemas.docs import Anchor, CommentCountsOut, CommentIn, CommentOut, CommentPatch
from cairn.wikilinks import sync_mentions

router = APIRouter(tags=["docs"])


# --------------------------------------------------------------------------- helpers


def _short(text: str, n: int = 80) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def require_commenter(db: Session, slug: str, actor: Actor) -> tuple[Project, str]:
    """Project + role of an actor who may write comments (any member with a write scope)."""
    project = require_project_role(db, slug, actor, "viewer")
    if actor.is_anonymous:
        raise HTTPException(401, "Please log in to comment")
    if "write" not in actor.scopes:
        raise HTTPException(403, "This token is read-only")
    role = project_role(db, project, actor)
    if role is None:
        raise HTTPException(403, "Only project members can comment")
    refuse_if_archived(project)
    return project, role


def _is_author(actor: Actor, c: Comment) -> bool:
    return actor.user_id is not None and actor.user_id == c.created_by_user_id


def _target_or_404(db: Session, project: Project, target_type: str, target_id: str) -> Any:
    if target_type not in ENTITY_TYPES:
        raise HTTPException(422, f"Unknown entity type {target_type!r}")
    row = entities.get_entity(db, project.id, target_type, target_id)
    if row is None:
        raise HTTPException(404, "The thing you comment on was not found in this project")
    return row


def comment_or_404(db: Session, project: Project, comment_id: str) -> Comment:
    c = db.get(Comment, comment_id)
    if c is None or c.project_id != project.id:
        raise HTTPException(404, "Comment not found")
    return c


def comments_out(db: Session, rows: list[Comment]) -> list[CommentOut]:
    root_ids = [c.id for c in rows if c.parent_id is None]
    counts: dict[str, int] = {}
    if root_ids:
        counts = dict(
            db.execute(
                select(Comment.parent_id, func.count())
                .where(Comment.parent_id.in_(root_ids))
                .group_by(Comment.parent_id)
            ).all()
        )
    out = []
    for c in rows:
        o = CommentOut.model_validate(c)
        o.reply_count = counts.get(c.id, 0)
        out.append(o)
    return out


def comment_counts(
    db: Session, project_id: str, target_type: str, ids: list[str]
) -> tuple[dict[str, int], dict[str, int]]:
    """({target_id: all comments}, {target_id: open threads}) for many targets of one type."""
    if not ids:
        return {}, {}
    base = select(Comment.target_id, func.count()).where(
        Comment.project_id == project_id,
        Comment.target_type == target_type,
        Comment.target_id.in_(ids),
    )
    allc = dict(db.execute(base.group_by(Comment.target_id)).all())
    openc = dict(
        db.execute(
            base.where(Comment.parent_id.is_(None), Comment.resolved.is_(False)).group_by(
                Comment.target_id
            )
        ).all()
    )
    return allc, openc


# --------------------------------------------------------------------------- services


def add_comment(
    db: Session,
    project: Project,
    actor: Actor | None,
    *,
    target_type: str,
    target_id: str,
    body: str,
    parent_id: str | None = None,
    anchor: dict[str, Any] | None = None,
) -> Comment:
    """Add a comment (or a reply). Checks the target; does not check permissions or commit."""
    target = _target_or_404(db, project, target_type, target_id)
    parent: Comment | None = None
    if parent_id:
        parent = comment_or_404(db, project, parent_id)
        if parent.target_type != target_type or parent.target_id != target.id:
            raise HTTPException(422, "The reply must be on the same thing as its comment")
        if parent.parent_id:  # replies are always attached to the thread root
            parent = comment_or_404(db, project, parent.parent_id)
        anchor = None
    if anchor is not None:
        anchor = Anchor.model_validate(anchor).model_dump()
    c = Comment(
        project_id=project.id,
        target_type=target_type,
        target_id=target.id,
        parent_id=parent.id if parent else None,
        anchor=anchor,
        body=body,
        resolved=False,
        **(actor.creator_fields() if actor else {}),
    )
    db.add(c)
    db.flush()
    if parent is not None and parent.resolved:
        # A new reply re-opens a resolved thread.
        parent.resolved, parent.resolved_at, parent.resolved_by_user_id = False, None, None
    title = entities.entity_title(target_type, target)
    synced = sync_mentions(db, project.id, actor, Ref("comment", c.id), body)
    payload: dict[str, Any] = {
        "target_type": target_type,
        "target_id": target.id,
        "target_title": title,
        "parent_id": c.parent_id,
        "anchored": anchor is not None,
        "body": body[:2000],
        **synced.as_payload(),
    }
    if anchor:
        payload["quote"] = _short(anchor["quote"], 200)
    if parent is not None:
        payload["reply_to_user_id"] = parent.created_by_user_id
    verb = "Replied on" if parent else "Commented on"
    record_event(
        db,
        project.id,
        actor,
        "comment.added",
        "comment",
        c.id,
        f'{verb} {target_type} "{_short(title, 60)}"',
        payload,
    )
    search.index_entity(db, project.id, "comment", c.id, f"Comment on {title}", body)
    return c


def set_resolved(
    db: Session, project: Project, actor: Actor | None, c: Comment, resolved: bool
) -> Comment:
    root = comment_or_404(db, project, c.parent_id) if c.parent_id else c
    if root.resolved == resolved:
        return root
    root.resolved = resolved
    root.resolved_at = utcnow() if resolved else None
    root.resolved_by_user_id = actor.user_id if (actor and resolved) else None
    target = entities.get_entity(db, project.id, root.target_type, root.target_id)
    title = entities.entity_title(root.target_type, target) if target else root.target_type
    record_event(
        db,
        project.id,
        actor,
        "comment.resolved" if resolved else "comment.reopened",
        "comment",
        root.id,
        f'{"Resolved" if resolved else "Reopened"} a comment on "{_short(title, 60)}"',
        {"target_type": root.target_type, "target_id": root.target_id},
    )
    db.flush()
    return root


# --------------------------------------------------------------------------- routes


@router.get("", response_model=Page[CommentOut])
def list_comments(
    slug: str,
    target_type: str | None = None,
    target_id: str | None = None,
    resolved: bool | None = None,
    anchored: bool | None = None,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Threads, oldest first for one target (newest first for the whole project).

    `total` counts threads; `items` holds the threads on this page followed by their replies.
    """
    project = require_project_role(db, slug, actor, "viewer")
    if (target_type is None) != (target_id is None):
        raise HTTPException(422, "Give both target_type and target_id, or neither")
    roots = select(Comment).where(Comment.project_id == project.id, Comment.parent_id.is_(None))
    if target_type and target_id:
        target = _target_or_404(db, project, target_type, target_id)
        roots = roots.where(Comment.target_type == target_type, Comment.target_id == target.id)
        roots = roots.order_by(Comment.created_at, Comment.id)
    else:
        roots = roots.order_by(Comment.created_at.desc(), Comment.id.desc())
    if resolved is not None:
        roots = roots.where(Comment.resolved.is_(resolved))
    if anchored is not None:
        roots = roots.where(Comment.anchor.is_not(None) if anchored else Comment.anchor.is_(None))
    total = db.scalar(select(func.count()).select_from(roots.order_by(None).subquery())) or 0
    root_rows = list(db.scalars(roots.limit(limit).offset(offset)))
    replies = (
        list(
            db.scalars(
                select(Comment)
                .where(Comment.parent_id.in_([r.id for r in root_rows]))
                .order_by(Comment.created_at, Comment.id)
            )
        )
        if root_rows
        else []
    )
    return {"items": comments_out(db, root_rows + replies), "total": total}


@router.get("/counts", response_model=CommentCountsOut)
def counts(
    slug: str,
    target_type: str,
    ids: str = Query(..., description="Comma-separated target ids"),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> CommentCountsOut:
    project = require_project_role(db, slug, actor, "viewer")
    id_list = [i for i in ids.split(",") if i][:500]
    allc, openc = comment_counts(db, project.id, target_type, id_list)
    return CommentCountsOut(target_type=target_type, counts=allc, open=openc)


@router.post("", response_model=CommentOut, status_code=201)
def create_comment(
    slug: str,
    body: CommentIn,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> CommentOut:
    project, _role = require_commenter(db, slug, actor)
    c = add_comment(
        db,
        project,
        actor,
        target_type=body.target_type,
        target_id=body.target_id,
        body=body.body,
        parent_id=body.parent_id,
        anchor=body.anchor.model_dump() if body.anchor else None,
    )
    db.commit()
    return comments_out(db, [c])[0]


@router.get("/{comment_id}", response_model=CommentOut)
def get_comment(
    slug: str,
    comment_id: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> CommentOut:
    project = require_project_role(db, slug, actor, "viewer")
    return comments_out(db, [comment_or_404(db, project, comment_id)])[0]


@router.patch("/{comment_id}", response_model=CommentOut)
def edit_comment(
    slug: str,
    comment_id: str,
    body: CommentPatch,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> CommentOut:
    project, _role = require_commenter(db, slug, actor)
    c = comment_or_404(db, project, comment_id)
    if not _is_author(actor, c):
        raise HTTPException(403, "Only the author can edit a comment")
    if not body.body.strip():
        raise HTTPException(422, "A comment cannot be empty")
    if body.body != c.body:
        c.body = body.body
        c.edited_at = utcnow()
        synced = sync_mentions(db, project.id, actor, Ref("comment", c.id), c.body)
        target = entities.get_entity(db, project.id, c.target_type, c.target_id)
        title = entities.entity_title(c.target_type, target) if target else c.target_type
        record_event(
            db,
            project.id,
            actor,
            "comment.edited",
            "comment",
            c.id,
            f'Edited a comment on "{_short(title, 60)}"',
            {
                "target_type": c.target_type,
                "target_id": c.target_id,
                "body": c.body[:2000],
                **synced.as_payload(),
            },
        )
        search.index_entity(db, project.id, "comment", c.id, f"Comment on {title}", c.body)
        db.commit()
    return comments_out(db, [c])[0]


def _may_moderate(role: str, actor: Actor, c: Comment) -> bool:
    return _is_author(actor, c) or ROLE_RANK.get(role, 0) >= ROLE_RANK["editor"]


@router.post("/{comment_id}/resolve", response_model=CommentOut)
def resolve_comment(
    slug: str,
    comment_id: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> CommentOut:
    return _resolve(slug, comment_id, True, actor, db)


@router.post("/{comment_id}/reopen", response_model=CommentOut)
def reopen_comment(
    slug: str,
    comment_id: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> CommentOut:
    return _resolve(slug, comment_id, False, actor, db)


def _resolve(slug: str, comment_id: str, value: bool, actor: Actor, db: Session) -> CommentOut:
    project, role = require_commenter(db, slug, actor)
    c = comment_or_404(db, project, comment_id)
    root = comment_or_404(db, project, c.parent_id) if c.parent_id else c
    if not _may_moderate(role, actor, root):
        raise HTTPException(403, "Only the author of the comment or an editor can do this")
    root = set_resolved(db, project, actor, root, value)
    db.commit()
    return comments_out(db, [root])[0]


@router.delete("/{comment_id}", status_code=204)
def delete_comment(
    slug: str,
    comment_id: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> None:
    project, role = require_commenter(db, slug, actor)
    c = comment_or_404(db, project, comment_id)
    if not _may_moderate(role, actor, c):
        raise HTTPException(403, "Only the author of the comment or an editor can delete it")
    ids = [c.id] + list(db.scalars(select(Comment.id).where(Comment.parent_id == c.id)))
    for cid in ids:
        search.remove_entity(db, "comment", cid)
        remove_links_of(db, ("comment", cid))
    record_event(
        db,
        project.id,
        actor,
        "comment.deleted",
        "comment",
        c.id,
        "Deleted a comment" + (f" and {len(ids) - 1} replies" if len(ids) > 1 else ""),
        {"target_type": c.target_type, "target_id": c.target_id, "parent_id": c.parent_id},
    )
    db.execute(
        delete(Comment).where(Comment.id.in_(ids)).execution_options(synchronize_session=False)
    )
    db.commit()
