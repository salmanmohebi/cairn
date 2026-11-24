"""Module L: share links of a project (SPEC-V2 L). Prefix: /api/projects/{slug}/shares.

Routes:
  GET    ""?target_type=&target_id=&status=   share links (owners and editors)
  POST   ""                                   create a link (token and URL in this answer only)
  GET    /{share_id}
  PATCH  /{share_id}                          title, comments, expiry, password
  POST   /{share_id}/revoke                   the link stops working (kept in the list)
  DELETE /{share_id}                          remove the link for good (owners)

A share is one entity ({"kind": "entity", "refs": ["doc:<id>"]}), a section ({"kind":
"section", "section": "results"}) or a hand-picked collection ({"kind": "collection", "refs":
[...]}). Tokens are stored as sha256 hashes, passwords with argon2. The settings (never the
token or the password hash) are also written to the project folder as shares/<id>.md.

Who: owners, and editors when the project setting `editors_can_share` is on (the default).
Editors need the editor role in each shared section.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn import entities
from cairn.api.invites import can_share
from cairn.auth import Actor, current_actor, hash_limiter, hash_password, sha256_hex
from cairn.config import public_base_url
from cairn.db import get_db, utcnow
from cairn.enums import SECTIONS
from cairn.events import record_event
from cairn.models.core import Project
from cairn.models.sharing import Share
from cairn.permissions import (
    GuestScope,
    Visibility,
    generated_file,
    project_role,
    require_project_role,
    section_for_entity,
)
from cairn.schemas.core import ActorOut, EntityInfoOut
from cairn.vault import reader

router = APIRouter(tags=["sharing"])

# The main entity type(s) of each section: what a section share lists.
SECTION_TYPES: dict[str, tuple[str, ...]] = {
    "home": ("project",),
    "ideas": ("idea",),
    "boards": ("board",),
    "discussions": ("thread",),
    "literature": ("paper",),
    "results": ("finding",),
    "tasks": ("task",),
    "meetings": ("meeting",),
    "decisions": ("decision",),
    "docs": ("doc",),
    "files": ("file",),
    "data": ("dataset",),
    "issues": ("issue",),
    "runs": ("run",),
    "steps": ("step",),
    "story": ("chapter",),
    "repos": ("repo",),
    "submissions": ("submission",),
}
# Entity types that can be shared one by one.
SHAREABLE_TYPES: frozenset[str] = frozenset(t for ts in SECTION_TYPES.values() for t in ts) - {
    "project"
}
MAX_REFS = 100


# --------------------------------------------------------------------------- schemas


class ShareTarget(BaseModel):
    kind: Literal["entity", "section", "collection"]
    refs: list[str] = Field(default_factory=list, max_length=MAX_REFS)
    section: str | None = None


class ShareIn(BaseModel):
    title: str = Field("", max_length=300)
    target: ShareTarget
    allow_comments: bool = False
    expires_in_days: int | None = Field(None, ge=1, le=3650)  # None = never
    password: str | None = Field(None, max_length=200)

    @field_validator("password")
    @classmethod
    def _pw(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        if len(v) < 4:
            raise ValueError("Use at least 4 characters for the password")
        return v


class SharePatch(BaseModel):
    title: str | None = Field(None, max_length=300)
    allow_comments: bool | None = None
    # days from now; 0 = never expires; None = keep
    expires_in_days: int | None = Field(None, ge=0, le=3650)
    # "" removes the password; None keeps it
    password: str | None = Field(None, max_length=200)

    @field_validator("password")
    @classmethod
    def _pw(cls, v: str | None) -> str | None:
        if v and len(v) < 4:
            raise ValueError("Use at least 4 characters for the password")
        return v


class ShareOut(BaseModel):
    id: str
    title: str
    target: dict[str, Any]
    items: list[EntityInfoOut]  # the shared things (resolved; deleted ones are left out)
    allow_comments: bool
    has_password: bool
    expires_at: datetime | None
    revoked_at: datetime | None
    status: Literal["active", "expired", "revoked"]
    views: int
    last_viewed_at: datetime | None
    created_at: datetime
    created_by: ActorOut


class ShareCreated(ShareOut):
    token: str  # shown once
    url: str


# --------------------------------------------------------------------------- helpers


def _now_s() -> datetime:
    """Now, to the second (share times are written to the project folder in seconds)."""
    return utcnow().replace(microsecond=0)


def _aware(ts: datetime | None) -> datetime | None:
    if ts is None:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def share_status(share: Share) -> Literal["active", "expired", "revoked"]:
    if share.revoked_at is not None:
        return "revoked"
    exp = _aware(share.expires_at)
    if exp is not None and exp <= utcnow():
        return "expired"
    return "active"


def share_scope(share: Share) -> GuestScope:
    """What a share link shows, as a guest scope (sections + refs + comment flag)."""
    target = share.target or {}
    sections = (
        {target["section"]} if target.get("kind") == "section" and target.get("section") else set()
    )
    refs = set()
    for r in target.get("refs") or []:
        if ":" in r:
            t, i = r.split(":", 1)
            refs.add((t, i))
    return GuestScope(frozenset(sections), frozenset(refs), bool(share.allow_comments))


def share_visibility(db: Session, project: Project, share: Share) -> Visibility:
    return Visibility(db, project, share_scope(share))


def share_items(
    db: Session, project: Project, share: Share, limit: int = 500
) -> list[EntityInfoOut]:
    """The things a share shows, resolved (title, status, ...). URLs are the app URLs."""
    target = share.target or {}
    refs: list[tuple[str, str]] = []
    if target.get("kind") == "section":
        section = target.get("section") or ""
        for t in SECTION_TYPES.get(section, ()):
            if t == "project":
                refs.append(("project", project.id))
                continue
            kind = entities.REGISTRY[t]
            model = kind.model
            order = model.created_at.desc()
            if hasattr(model, "number"):
                order = model.number.desc()
            stmt = select(model).where(model.project_id == project.id)
            if t == "finding":
                # a section link is for outside readers: draft results (also agent drafts)
                # are not listed; share one by itself to show it
                stmt = stmt.where(model.status != "draft")
            if t == "file":
                stmt = stmt.where(model.path.like("%.md"))
            for row in db.scalars(stmt.order_by(order).limit(limit)):
                if t == "file" and (
                    reader.kind_of(row.path)[0] != "free" or generated_file(row.path)
                ):
                    continue  # only free notes; item and comment files stay private (P9)
                refs.append((t, row.path if t == "file" else row.id))
    else:
        for r in target.get("refs") or []:
            if ":" in r:
                t, i = r.split(":", 1)
                refs.append((t, i))
    infos = entities.resolve_many(db, project, refs)
    return [EntityInfoOut(**infos[r].as_dict()) for r in refs if r in infos]


def share_out(db: Session, project: Project, share: Share) -> ShareOut:
    return ShareOut(
        id=share.id,
        title=share.title or "",
        target=dict(share.target or {}),
        items=share_items(db, project, share, limit=50),
        allow_comments=share.allow_comments,
        has_password=share.password_hash is not None,
        expires_at=share.expires_at,
        revoked_at=share.revoked_at,
        status=share_status(share),
        views=share.views or 0,
        last_viewed_at=share.last_viewed_at,
        created_at=share.created_at,
        created_by=ActorOut.model_validate(share.created_by),
    )


def share_url(token: str) -> str:
    return f"{public_base_url()}/s/{token}"


def clean_target(db: Session, project: Project, target: ShareTarget) -> dict[str, Any]:
    """Check a share target and store refs as "type:<id>" ("file:<path>")."""
    from cairn.wikilinks import normalize_type

    if target.kind == "section":
        if target.section not in SECTIONS:
            raise HTTPException(422, f"Unknown section {target.section!r}")
        return {"kind": "section", "section": target.section}
    refs: list[str] = []
    for raw in target.refs:
        if ":" not in raw:
            raise HTTPException(422, f"Use type:id for shared items, not {raw!r}")
        t, key = raw.split(":", 1)
        etype = normalize_type(t)
        if etype is None or etype not in SHAREABLE_TYPES:
            raise HTTPException(422, f"This kind of item cannot be shared: {t!r}")
        row = entities.get_entity(db, project.id, etype, key.strip())
        if row is None:
            raise HTTPException(422, f"Not found in this project: {raw!r}")
        norm = f"file:{row.path}" if etype == "file" else f"{etype}:{row.id}"
        if norm not in refs:
            refs.append(norm)
    if not refs:
        raise HTTPException(422, "Choose something to share")
    if target.kind == "entity" and len(refs) != 1:
        raise HTTPException(422, "A link to one item shares exactly one item")
    return {"kind": target.kind, "refs": refs}


def target_sections(target: dict[str, Any]) -> set[str]:
    if target.get("kind") == "section":
        return {target["section"]}
    return {section_for_entity(r.split(":", 1)[0]) for r in target.get("refs") or []}


def default_title(db: Session, project: Project, target: dict[str, Any]) -> str:
    if target.get("kind") == "section":
        return f"{project.name}: {target['section']}"
    refs = target.get("refs") or []
    if len(refs) == 1:
        t, i = refs[0].split(":", 1)
        info = entities.resolve(db, project, t, i)
        if info is not None:
            return info.title
    return f"{len(refs)} items from {project.name}"


def _require_sharer(db: Session, slug: str, actor: Actor, sections: set[str]) -> Project:
    project = None
    for section in sorted(sections) or ["project"]:
        project = require_project_role(db, slug, actor, "editor", section=section)
    assert project is not None
    if not can_share(db, project, actor):
        raise HTTPException(403, "Only owners can make share links in this project")
    return project


def _share_or_404(db: Session, project: Project, share_id: str) -> Share:
    share = db.scalar(select(Share).where(Share.id == share_id, Share.project_id == project.id))
    if share is None:
        raise HTTPException(404, "Share link not found")
    return share


async def _hash_new_password(body: ShareIn) -> tuple[ShareIn, str | None]:
    """Dependency (runs before the write gate): hash the password with argon2 off the gate."""
    if not body.password:
        return body, None
    return body, await anyio.to_thread.run_sync(
        hash_password, body.password, limiter=hash_limiter()
    )


async def _hash_patch_password(body: SharePatch) -> tuple[SharePatch, str | None]:
    if not body.password:
        return body, None
    return body, await anyio.to_thread.run_sync(
        hash_password, body.password, limiter=hash_limiter()
    )


# --------------------------------------------------------------------------- routes


@router.get("", response_model=list[ShareOut])
def list_shares(
    slug: str,
    target_type: str | None = None,
    target_id: str | None = None,
    status: str = Query("all", pattern="^(all|active)$"),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> list[ShareOut]:
    """Share links of the project (owners and editors). With target_type/target_id: only the
    links that show that item (as one item or in a collection)."""
    project = require_project_role(db, slug, actor, "editor", section="project")
    rows = list(
        db.scalars(
            select(Share).where(Share.project_id == project.id).order_by(Share.created_at.desc())
        )
    )
    if target_type and target_id:
        row = entities.get_entity(db, project.id, target_type, target_id)
        key = (row.path if target_type == "file" else row.id) if row is not None else target_id
        ref = f"{target_type}:{key}"
        rows = [s for s in rows if ref in ((s.target or {}).get("refs") or [])]
    out = [share_out(db, project, s) for s in rows]
    return [s for s in out if s.status == "active"] if status == "active" else out


@router.post("", response_model=ShareCreated, status_code=201)
def create_share(
    slug: str,
    prepared: tuple[ShareIn, str | None] = Depends(_hash_new_password),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> ShareCreated:
    """Make a share link. The token and URL are in this answer only."""
    body, password_hash = prepared
    project = require_project_role(db, slug, actor, "editor", section="project")
    target = clean_target(db, project, body.target)
    project = _require_sharer(db, slug, actor, target_sections(target))
    token = secrets.token_urlsafe(24)
    share = Share(
        project_id=project.id,
        token_hash=sha256_hex(token),
        title=body.title.strip() or default_title(db, project, target),
        target=target,
        allow_comments=body.allow_comments,
        password_hash=password_hash,
        expires_at=_now_s() + timedelta(days=body.expires_in_days)
        if body.expires_in_days
        else None,
        views=0,
        **actor.creator_fields(),
    )
    db.add(share)
    db.flush()
    record_event(
        db,
        project.id,
        actor,
        "share.created",
        "project",
        project.id,
        f'Made a share link "{share.title}"',
        {"share_id": share.id, "target": target, "allow_comments": body.allow_comments},
    )
    db.commit()
    return ShareCreated(
        **share_out(db, project, share).model_dump(), token=token, url=share_url(token)
    )


@router.get("/{share_id}", response_model=ShareOut)
def get_share(
    slug: str, share_id: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> ShareOut:
    project = require_project_role(db, slug, actor, "editor", section="project")
    return share_out(db, project, _share_or_404(db, project, share_id))


@router.patch("/{share_id}", response_model=ShareOut)
def update_share(
    slug: str,
    share_id: str,
    prepared: tuple[SharePatch, str | None] = Depends(_hash_patch_password),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> ShareOut:
    body, password_hash = prepared
    project = require_project_role(db, slug, actor, "editor", section="project")
    share = _share_or_404(db, project, share_id)
    project = _require_sharer(db, slug, actor, target_sections(share.target or {}))
    changed: list[str] = []
    if body.title is not None and body.title.strip() and body.title.strip() != share.title:
        share.title = body.title.strip()
        changed.append("title")
    if body.allow_comments is not None and body.allow_comments != share.allow_comments:
        share.allow_comments = body.allow_comments
        changed.append("comments")
    if body.expires_in_days is not None:
        share.expires_at = (
            _now_s() + timedelta(days=body.expires_in_days) if body.expires_in_days else None
        )
        changed.append("expiry")
    if body.password is not None:
        share.password_hash = password_hash if body.password else None
        changed.append("password")
    if changed:
        record_event(
            db,
            project.id,
            actor,
            "share.updated",
            "project",
            project.id,
            f'Changed the share link "{share.title}" ({", ".join(changed)})',
            {"share_id": share.id, "fields": changed},
        )
        db.commit()
    return share_out(db, project, share)


@router.post("/{share_id}/revoke", response_model=ShareOut)
def revoke_share(
    slug: str, share_id: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> ShareOut:
    """Stop the link. People who open it see "This link does not work"."""
    project = require_project_role(db, slug, actor, "editor", section="project")
    share = _share_or_404(db, project, share_id)
    if not can_share(db, project, actor) and project_role(db, project, actor) != "owner":
        raise HTTPException(403, "Only owners can stop share links in this project")
    if share.revoked_at is None:
        share.revoked_at = _now_s()
        record_event(
            db,
            project.id,
            actor,
            "share.revoked",
            "project",
            project.id,
            f'Stopped the share link "{share.title}"',
            {"share_id": share.id},
        )
        db.commit()
    return share_out(db, project, share)


@router.delete("/{share_id}", status_code=204)
def delete_share(
    slug: str, share_id: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> None:
    """Remove a share link for good (owners). Comments made through it stay."""
    project = require_project_role(db, slug, actor, "owner", section="project")
    share = _share_or_404(db, project, share_id)
    title = share.title
    db.delete(share)
    record_event(
        db,
        project.id,
        actor,
        "share.deleted",
        "project",
        project.id,
        f'Deleted the share link "{title}"',
        {"share_id": share_id},
    )
    db.commit()
