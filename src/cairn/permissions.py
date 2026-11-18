"""Project access rules.

Role ladder (SPEC-V2 L): guest < viewer < commenter < editor < owner (enums.ROLE_RANK).
- viewer = read, commenter = read + comment-like actions (comments, reactions, idea votes,
  brainstorm notes, discussion posts), editor = write, owner = members, settings, delete.
- guest = a viewer limited to the sections/refs in Membership.scopes. For now a guest is treated
  exactly like a viewer; module L adds the scope checks in `_check_section` and `can`.
- Public projects can be read by everyone, also anonymous visitors.
- Private projects you cannot see give 404 (never 403), so their existence is not leaked.
- A token with only the `read` scope can never write.
- An agent has the same role as the user it acts for.
- An archived project is read-only: commenter/editor writes give 409 (owners can still manage
  it). Member writes that need only the viewer role (comments, discussions, reactions) call
  `refuse_if_archived` and give 409 too.

Every check names the part of the project it is about with `section=` (one of enums.SECTIONS, or
PROJECT_WIDE for things that span the whole project: settings, members, links, search, graph,
events). See `section_for_entity` for the section of an entity type.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from typing import Any

from fastapi import Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, object_session

from cairn.auth import Actor, current_actor
from cairn.db import get_db
from cairn.enums import ROLE_RANK, SECTIONS
from cairn.models.core import Membership, Project


def get_project_by_slug(db: Session, slug: str) -> Project | None:
    return db.scalar(select(Project).where(Project.slug == slug))


def project_role(db: Session, project: Project, actor: Actor) -> str | None:
    """The actor's role in the project (owner/editor/commenter/viewer/guest), None if no member."""
    if actor.user is None:
        return None
    return db.scalar(
        select(Membership.role).where(
            Membership.project_id == project.id, Membership.user_id == actor.user.id
        )
    )


# --------------------------------------------------------------------------- sections

# Section for checks that span the whole project (settings, members, links, search, graph,
# events, entity lookup). Guests never get it as a scope; module L filters their results instead.
PROJECT_WIDE = "project"
KNOWN_SECTIONS: frozenset[str] = frozenset((*SECTIONS, PROJECT_WIDE))

# entity type -> section (SPEC-V2 L scopes). Comments, reactions, attachments and links take the
# section of the entity they are on.
ENTITY_SECTIONS: dict[str, str] = {
    "project": "home",
    "idea": "ideas",
    "board": "boards",
    "note": "boards",
    "thread": "discussions",
    "post": "discussions",
    "paper": "literature",
    "suggestion": "literature",
    "finding": "results",
    "task": "tasks",
    "meeting": "meetings",
    "decision": "decisions",
    "doc": "docs",
    "file": "files",
    "location": "data",
    "dataset": "data",
    "pointer": "data",
    "annotation": "data",
    "issue": "issues",
    "run": "runs",
    "step": "steps",
    "chapter": "story",
    "repo": "repos",
    "github_issue": "repos",
    "submission": "submissions",
    "review_point": "submissions",
}


def section_for_entity(entity_type: str | None) -> str:
    """The section an entity type belongs to (PROJECT_WIDE when unknown or not given)."""
    return ENTITY_SECTIONS.get(entity_type or "", PROJECT_WIDE)


def _check_section(
    db: Session,
    project: Project,
    actor: Actor,
    actual_role: str | None,
    role: str,
    section: str | None,
) -> None:
    """Hook for module L: refuse guests outside their scopes (raise 404 like a private project).

    Foundation: no extra rule yet (a guest is treated like a viewer).
    """
    return None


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


def require_project_role(
    db: Session, slug: str, actor: Actor, role: str = "viewer", *, section: str | None = None
) -> Project:
    """Return the project if `actor` has at least `role` in it, else raise.

    `section`: the part of the project the request is about (enums.SECTIONS or PROJECT_WIDE);
    module L uses it to limit guests to their scopes. None = not said (old callers).

    404 if the project does not exist or is private and the actor is not a member.
    401 if anonymous and role > viewer. 403 if logged in but the role or token scope is too low.
    409 for commenter/editor writes in an archived project.
    """
    if section is not None and section not in KNOWN_SECTIONS:
        raise ValueError(f"Unknown section {section!r}")
    project = get_project_by_slug(db, slug)
    if project is None:
        raise HTTPException(404, "Project not found")
    actual = project_role(db, project, actor)
    if actual is None and project.visibility != "public":
        raise HTTPException(404, "Project not found")
    _check_section(db, project, actor, actual, role, section)
    if ROLE_RANK[role] <= ROLE_RANK["viewer"]:
        return project
    if actor.is_anonymous:
        raise HTTPException(401, "Please log in to make changes")
    if "write" not in actor.scopes:
        raise HTTPException(403, "This token is read-only")
    if actual is None or ROLE_RANK[actual] < ROLE_RANK[role]:
        raise HTTPException(403, f"You need the {role} role in this project")
    if project.archived_at is not None and role in ("commenter", "editor"):
        raise HTTPException(409, ARCHIVED_MESSAGE)
    return project


# The lowest role that may write comments, react, follow-up in discussions. v1 let every member
# (also viewers) do this and v1 tests rely on it, so it stays "viewer" for now. Module L may raise
# it to "commenter" (SPEC-V2: viewer = read only) together with the v1 tests that need it.
COMMENT_ROLE = "viewer"


def require_comment_access(
    db: Session,
    slug: str,
    actor: Actor,
    *,
    section: str | None,
    login_message: str = "Please log in to comment",
    member_message: str = "Only project members can comment",
) -> tuple[Project, str]:
    """Project + role of a member who may write comments, reactions or discussion posts.

    Needs a logged-in member with at least COMMENT_ROLE and a write-capable token, in a project
    that is not archived. Returns (project, role).
    """
    project = require_project_role(db, slug, actor, "viewer", section=section)
    if actor.is_anonymous:
        raise HTTPException(401, login_message)
    if "write" not in actor.scopes:
        raise HTTPException(403, "This token is read-only")
    role = project_role(db, project, actor)
    if role is None:
        raise HTTPException(403, member_message)
    if ROLE_RANK.get(role, 0) < ROLE_RANK[COMMENT_ROLE]:
        raise HTTPException(403, f"You need the {COMMENT_ROLE} role in this project")
    refuse_if_archived(project)
    return project, role


# --------------------------------------------------------------------------- can()

# action -> the lowest role that may do it
ACTION_ROLES: dict[str, str] = {
    "read": "viewer",
    "comment": COMMENT_ROLE,
    "write": "editor",
    "manage": "owner",
}


def can(
    actor: Actor,
    project: Project,
    action: str,
    ref_or_section: str | tuple[str, str] | None = None,
    *,
    db: Session | None = None,
) -> bool:
    """May `actor` do `action` ("read" | "comment" | "write" | "manage") on a section
    ("results", ...) or an entity ref (("doc", id) or "doc:<id>") of `project`?

    Foundation version: role ladder only (a guest is a viewer everywhere). Module L adds the
    guest scopes and share rules here; every router, the feed, search, graph, overview, activity,
    entity resolver, impact and MCP will call it to filter what guests see.
    """
    db = db or object_session(project)
    if db is None:
        raise ValueError("can() needs a session: pass db=")
    if action not in ACTION_ROLES:
        raise ValueError(f"Unknown action {action!r}")
    needed = ACTION_ROLES[action]
    actual = project_role(db, project, actor)
    if ROLE_RANK[needed] <= ROLE_RANK["viewer"]:
        return actual is not None or project.visibility == "public"
    if actor.is_anonymous or actual is None or "write" not in actor.scopes:
        return False
    if project.archived_at is not None and action != "manage":
        return False
    return ROLE_RANK.get(actual, 0) >= ROLE_RANK[needed]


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


def _ctx_dependency(min_role: str, section: str | None = None):
    def dep(
        slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
    ) -> ProjectContext:
        project = require_project_role(db, slug, actor, min_role, section=section)
        return ProjectContext(
            project=project, actor=actor, role=project_role(db, project, actor), db=db
        )

    dep.__name__ = f"project_{min_role}" + (f"_{section}" if section else "")
    return dep


@cache
def project_dep(min_role: str, section: str | None = None):  # noqa: ANN201
    """FastAPI dependency giving a ProjectContext for `min_role` in `section`.

    Use as: ctx: ProjectContext = Depends(project_dep("editor", "ideas"))
    (the route path must contain {slug}). Cached, so each (role, section) is one function.
    """
    if section is not None and section not in KNOWN_SECTIONS:
        raise ValueError(f"Unknown section {section!r}")
    return _ctx_dependency(min_role, section)


# Without a section (old style). New code uses project_dep(role, section).
project_viewer = _ctx_dependency("viewer")
project_editor = _ctx_dependency("editor")
project_owner = _ctx_dependency("owner")
