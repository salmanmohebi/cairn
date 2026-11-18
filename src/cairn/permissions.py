"""Project access rules.

- viewer = read, editor = write, owner = members, settings, delete.
- Public projects can be read by everyone, also anonymous visitors.
- Private projects you cannot see give 404 (never 403), so their existence is not leaked.
- A token with only the `read` scope can never write.
- An agent has the same role as the user it acts for.
- An archived project is read-only: editor writes give 409 (owners can still manage it).
  Member writes that need only the viewer role (comments, discussions, reactions) call
  `refuse_if_archived` and give 409 too.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from cairn.auth import Actor, current_actor
from cairn.db import get_db
from cairn.enums import ROLE_RANK
from cairn.models.core import Membership, Project


def get_project_by_slug(db: Session, slug: str) -> Project | None:
    return db.scalar(select(Project).where(Project.slug == slug))


def project_role(db: Session, project: Project, actor: Actor) -> str | None:
    """The actor's role in the project ('owner'/'editor'/'viewer') or None if not a member."""
    if actor.user is None:
        return None
    return db.scalar(
        select(Membership.role).where(
            Membership.project_id == project.id, Membership.user_id == actor.user.id
        )
    )


def can_see(db: Session, project: Project, actor: Actor) -> bool:
    return project.visibility == "public" or project_role(db, project, actor) is not None


def visible_to(project_id_col: Any, user_id: str | None) -> Any:
    """SQL condition: the project in `project_id_col` is public, or `user_id` is a member.

    Use it to filter rows that outlive access (follows, notifications) by what the user may
    still see: after a project turns private or the user leaves it, they must not leak.
    """
    cond = project_id_col.in_(select(Project.id).where(Project.visibility == "public"))
    if user_id:
        member_of = select(Membership.project_id).where(Membership.user_id == user_id)
        cond = or_(cond, project_id_col.in_(member_of))
    return cond


def require_project_role(db: Session, slug: str, actor: Actor, role: str = "viewer") -> Project:
    """Return the project if `actor` has at least `role` in it, else raise.

    404 if the project does not exist or is private and the actor is not a member.
    401 if anonymous and role > viewer. 403 if logged in but the role or token scope is too low.
    """
    project = get_project_by_slug(db, slug)
    if project is None:
        raise HTTPException(404, "Project not found")
    actual = project_role(db, project, actor)
    if actual is None and project.visibility != "public":
        raise HTTPException(404, "Project not found")
    if ROLE_RANK[role] <= ROLE_RANK["viewer"]:
        return project
    if actor.is_anonymous:
        raise HTTPException(401, "Please log in to make changes")
    if "write" not in actor.scopes:
        raise HTTPException(403, "This token is read-only")
    if actual is None or ROLE_RANK[actual] < ROLE_RANK[role]:
        raise HTTPException(403, f"You need the {role} role in this project")
    if project.archived_at is not None and role == "editor":
        raise HTTPException(409, ARCHIVED_MESSAGE)
    return project


ARCHIVED_MESSAGE = "This project is archived. An owner can unarchive it in Settings."


def refuse_if_archived(project: Project) -> None:
    """409 for writes to an archived project (it is read-only)."""
    if project.archived_at is not None:
        raise HTTPException(409, ARCHIVED_MESSAGE)


@dataclass
class ProjectContext:
    """What project-scoped endpoints get from the `project_viewer/editor/owner` dependencies."""

    project: Project
    actor: Actor
    role: str | None  # the actor's membership role, None for non-members of public projects
    db: Session


def _ctx_dependency(min_role: str):
    def dep(
        slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
    ) -> ProjectContext:
        project = require_project_role(db, slug, actor, min_role)
        return ProjectContext(
            project=project, actor=actor, role=project_role(db, project, actor), db=db
        )

    dep.__name__ = f"project_{min_role}"
    return dep


# Use as: ctx: ProjectContext = Depends(project_editor)  (the route path must contain {slug})
project_viewer = _ctx_dependency("viewer")
project_editor = _ctx_dependency("editor")
project_owner = _ctx_dependency("owner")
