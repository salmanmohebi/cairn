"""MCP tools of module L: the members of a project (SPEC-V2 L).

Agents may read who is in a project. Invites and share links are made by people in the web app
(agents never get an invite or share token).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from cairn.mcp_tools import Actor, Session, project_for, tool
from cairn.models.core import Membership, User
from cairn.permissions import project_role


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


def register(mcp: Any) -> None:
    """Extra MCP resources or prompts of this module (tools need nothing here)."""
    return None
