"""MCP tools of module L: members, invites and share links (SPEC-V2 L).

Agents may read who is in a project and which share links exist. The only write is
`create_invite`, with the same rules as the web app (owners; editors when the project allows).
Share links are made by people in the web app (agents never get a share token).
"""

from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Any

from sqlalchemy import select

from cairn.api.invites import (
    DEFAULT_INVITE_DAYS,
    invite_status,
    invite_url,
    roles_can_invite,
)
from cairn.api.shares import share_status
from cairn.auth import sha256_hex
from cairn.db import utcnow
from cairn.events import record_event
from cairn.mcp_tools import Actor, Session, ToolFailed, absolute_url, iso, project_for, tool
from cairn.models.core import Membership, User
from cairn.models.sharing import Invite, Share
from cairn.permissions import normalize_scopes, project_role


@tool(write=False, title="List project members")
def list_members(db: Session, actor: Actor, project: str) -> dict[str, Any]:
    """Members of a project with their roles (owner, editor, commenter, viewer, guest).

    Guests only see what their scopes allow; emails are never returned to agents.
    """
    p = project_for(db, actor, project, "viewer", section="project")
    me = project_role(db, p, actor)
    rows = db.scalars(
        select(Membership).join(User).where(Membership.project_id == p.id).order_by(User.name)
    )
    members = [
        {
            "user_id": m.user_id,
            "name": m.user.name,
            "handle": m.handle,
            "role": m.role,
            **({"scopes": list(m.scopes or [])} if m.role == "guest" and me == "owner" else {}),
        }
        for m in rows
    ]
    return {"project": p.slug, "my_role": me, "members": members, "total": len(members)}


@tool(write=False, title="List share links")
def list_share_links(
    db: Session, actor: Actor, project: str, include_stopped: bool = False
) -> dict[str, Any]:
    """Share links of a project (owners and editors): what each shows, status, views.
    The links themselves are secret and only shown once, when a person makes them."""
    p = project_for(db, actor, project, "editor", section="project")
    rows = db.scalars(
        select(Share).where(Share.project_id == p.id).order_by(Share.created_at.desc())
    )
    items = []
    for s in rows:
        status = share_status(s)
        if status != "active" and not include_stopped:
            continue
        items.append(
            {
                "id": s.id,
                "title": s.title,
                "target": dict(s.target or {}),
                "status": status,
                "allow_comments": s.allow_comments,
                "has_password": s.password_hash is not None,
                "expires_at": iso(s.expires_at),
                "views": s.views or 0,
                "last_viewed_at": iso(s.last_viewed_at),
            }
        )
    return {
        "project": p.slug,
        "share_links": items,
        "total": len(items),
        "manage_url": absolute_url(f"/p/{p.slug}/settings/sharing"),
    }


@tool(write=False, title="List pending invites")
def list_invites(db: Session, actor: Actor, project: str) -> dict[str, Any]:
    """Pending invites of a project (people who may invite see them)."""
    p = project_for(db, actor, project, "editor", section="project")
    if not roles_can_invite(db, p, actor) and project_role(db, p, actor) != "owner":
        raise ToolFailed("Only owners can see invites in this project.")
    rows = db.scalars(
        select(Invite).where(Invite.project_id == p.id).order_by(Invite.created_at.desc())
    )
    items = [
        {
            "id": i.id,
            "role": i.role,
            "email": i.email,
            "scopes": list(i.scopes or []),
            "expires_at": iso(i.expires_at),
            "uses": i.uses,
            "max_uses": i.max_uses,
        }
        for i in rows
        if invite_status(i) == "pending"
    ]
    return {"project": p.slug, "invites": items, "total": len(items)}


@tool(write=True, title="Create an invite link")
def create_invite(
    db: Session,
    actor: Actor,
    project: str,
    role: str = "viewer",
    email: str | None = None,
    scopes: list[str] | None = None,
    expires_in_days: int = DEFAULT_INVITE_DAYS,
    max_uses: int = 1,
) -> dict[str, Any]:
    """Create an invite link to join the project (owners; editors only if the project allows
    it). role: editor, commenter, viewer or guest (owner only for owners). For a guest, scopes
    lists what they may see: sections like "results" or "story", items like "doc:<id>", and
    "comment" to let them comment. Give the link to your user; it is shown only once."""
    p = project_for(db, actor, project, "editor", section="project")
    allowed = roles_can_invite(db, p, actor)
    if not allowed:
        raise ToolFailed("Only owners can invite people to this project.")
    if role not in allowed:
        raise ToolFailed(f"You cannot invite people as {role}. Allowed: {', '.join(allowed)}.")
    if not 1 <= int(expires_in_days) <= 365:
        raise ToolFailed("expires_in_days must be between 1 and 365.")
    if not 1 <= int(max_uses) <= 1000:
        raise ToolFailed("max_uses must be between 1 and 1000.")
    clean = normalize_scopes(db, p, scopes or []) if role == "guest" else []
    if role == "guest" and not [s for s in clean if s != "comment"]:
        raise ToolFailed("A guest needs at least one section or item in scopes.")
    mail = (email or "").strip().lower() or None
    if mail is not None and "@" not in mail:
        raise ToolFailed("Please give a valid email address (or none).")
    token = secrets.token_urlsafe(24)
    inv = Invite(
        project_id=p.id,
        token_hash=sha256_hex(token),
        role=role,
        email=mail,
        scopes=clean,
        expires_at=utcnow() + timedelta(days=int(expires_in_days)),
        max_uses=int(max_uses),
        uses=0,
        **actor.creator_fields(),
    )
    db.add(inv)
    db.flush()
    record_event(
        db,
        p.id,
        actor,
        "invite.created",
        "project",
        p.id,
        f"Invited someone as {role}",
        {"invite_id": inv.id, "role": role, "scopes": clean},
    )
    return {
        "project": p.slug,
        "invite_id": inv.id,
        "role": role,
        "scopes": clean,
        "url": invite_url(token),
        "expires_at": iso(inv.expires_at),
        "note": "This link is shown only once. Give it to the person you invite.",
    }


def register(mcp: Any) -> None:
    """Extra MCP resources or prompts of this module (tools need nothing here)."""
    return None
