"""Projects and members API. Prefix: /api/projects."""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from cairn import search
from cairn.attachments import delete_file
from cairn.auth import Actor, current_actor, require_writer
from cairn.db import PageParams, get_db, page_params, utcnow
from cairn.events import record_event
from cairn.models.core import Attachment, Membership, Project, User
from cairn.permissions import project_role, require_project_role
from cairn.schemas.core import (
    MemberIn,
    MemberOut,
    MemberPatch,
    Page,
    ProjectIn,
    ProjectOut,
    ProjectPatch,
    UserRef,
)

router = APIRouter(tags=["projects"])


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60].strip("-")
    return slug if len(slug) >= 3 else (slug + "-project")[:60]


def unique_slug(db: Session, base: str) -> str:
    slug, n = base, 2
    while db.scalar(select(Project.id).where(Project.slug == slug)) is not None:
        slug = f"{base}-{n}"
        n += 1
    return slug


def project_out(db: Session, project: Project, actor: Actor) -> ProjectOut:
    role = project_role(db, project, actor)
    out = ProjectOut.model_validate(project)
    out.my_role = role
    out.can_write = role in ("owner", "editor") and actor.can_write and project.archived_at is None
    out.member_count = (
        db.scalar(
            select(func.count()).select_from(Membership).where(Membership.project_id == project.id)
        )
        or 0
    )
    return out


def _member_out(m: Membership, show_email: bool = True) -> MemberOut:
    return MemberOut(
        user=UserRef(id=m.user.id, name=m.user.name),
        email=m.user.email if show_email else "",
        role=m.role,
        created_at=m.created_at,
    )


@router.get("", response_model=Page[ProjectOut])
def list_projects(
    scope: str = Query("default", pattern="^(default|mine|public|all)$"),
    page: PageParams = Depends(page_params),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> Page[ProjectOut]:
    """scope: mine (member of), public (everyone can read), all (mine + public).
    default = mine when logged in, public otherwise."""
    if scope == "default":
        scope = "public" if actor.is_anonymous else "mine"
    mine = select(Membership.project_id).where(Membership.user_id == actor.user_id)
    stmt = select(Project)
    if scope == "mine":
        stmt = stmt.where(Project.id.in_(mine))
    elif scope == "public":
        stmt = stmt.where(Project.visibility == "public")
    else:
        stmt = stmt.where(or_(Project.visibility == "public", Project.id.in_(mine)))
    if page.q:
        like = f"%{page.q}%"
        stmt = stmt.where(or_(Project.name.ilike(like), Project.description.ilike(like)))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(Project.updated_at.desc()).limit(page.limit).offset(page.offset)
    )
    return Page(items=[project_out(db, p, actor) for p in rows], total=total)


@router.post("", response_model=ProjectOut, status_code=201)
def create_project(
    body: ProjectIn, actor: Actor = Depends(require_writer), db: Session = Depends(get_db)
) -> ProjectOut:
    if body.slug:
        if db.scalar(select(Project.id).where(Project.slug == body.slug)) is not None:
            raise HTTPException(409, "This short name (slug) is already taken")
        slug = body.slug
    else:
        slug = unique_slug(db, slugify(body.name))
    project = Project(
        slug=slug,
        name=body.name.strip(),
        description=body.description,
        visibility=body.visibility,
        start_here=body.start_here,
        created_by_user_id=actor.user_id,
    )
    db.add(project)
    db.flush()
    db.add(Membership(project_id=project.id, user_id=actor.user_id, role="owner"))
    record_event(
        db,
        project.id,
        actor,
        "project.created",
        "project",
        project.id,
        f'Created project "{project.name}"',
    )
    search.index_entity(
        db,
        project.id,
        "project",
        project.id,
        project.name,
        f"{project.description}\n{project.start_here}",
    )
    db.commit()
    return project_out(db, project, actor)


@router.get("/{slug}", response_model=ProjectOut)
def get_project(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> ProjectOut:
    project = require_project_role(db, slug, actor, "viewer", section="project")
    return project_out(db, project, actor)


@router.patch("/{slug}", response_model=ProjectOut)
def update_project(
    slug: str,
    body: ProjectPatch,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> ProjectOut:
    """Editors can change start_here (the Overview text). Settings (name, description, slug,
    visibility) need the owner role (SPEC §5: owner = members/settings/delete)."""
    changes = body.model_dump(exclude_unset=True)
    needs_owner = bool({"name", "description", "slug", "visibility"} & set(changes))
    project = require_project_role(
        db, slug, actor, "owner" if needs_owner else "editor", section="project"
    )
    if "slug" in changes and changes["slug"] != project.slug:
        if db.scalar(select(Project.id).where(Project.slug == changes["slug"])) is not None:
            raise HTTPException(409, "This short name (slug) is already taken")
    old = {k: getattr(project, k) for k in changes}
    for key, value in changes.items():
        if value is not None:
            setattr(project, key, value)
    changed = [k for k in changes if old[k] != getattr(project, k)]
    if changed:
        kind = "project.visibility_changed" if changed == ["visibility"] else "project.updated"
        record_event(
            db,
            project.id,
            actor,
            kind,
            "project",
            project.id,
            f"Changed project {', '.join(changed)}",
            {"fields": changed},
        )
        search.index_entity(
            db,
            project.id,
            "project",
            project.id,
            project.name,
            f"{project.description}\n{project.start_here}",
        )
    db.commit()
    return project_out(db, project, actor)


@router.delete("/{slug}", status_code=204)
def delete_project(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> None:
    """Delete the project and everything in it (owner only). This cannot be undone."""
    project = require_project_role(db, slug, actor, "owner", section="project")
    for att in db.scalars(select(Attachment).where(Attachment.project_id == project.id)):
        delete_file(att)
    search.remove_project(db, project.id)
    db.delete(project)
    db.commit()


# --------------------------------------------------------------------------- members


@router.get("/{slug}/members", response_model=list[MemberOut])
def list_members(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> list[MemberOut]:
    project = require_project_role(db, slug, actor, "viewer", section="project")
    # Emails are only for members; visitors of a public project see names and roles.
    show_email = project_role(db, project, actor) is not None
    rows = db.scalars(
        select(Membership).join(User).where(Membership.project_id == project.id).order_by(User.name)
    )
    return [_member_out(m, show_email) for m in rows]


def _set_archived(db: Session, slug: str, actor: Actor, archived: bool) -> ProjectOut:
    project = require_project_role(db, slug, actor, "owner", section="project")
    if (project.archived_at is not None) != archived:
        project.archived_at = utcnow() if archived else None
        verb = "archived" if archived else "unarchived"
        record_event(
            db,
            project.id,
            actor,
            f"project.{verb}",
            "project",
            project.id,
            f'{verb.capitalize()} project "{project.name}"',
        )
        search.index_entity(
            db,
            project.id,
            "project",
            project.id,
            project.name,
            f"{project.description}\n{project.start_here}",
        )
        db.commit()
    return project_out(db, project, actor)


@router.post("/{slug}/archive", response_model=ProjectOut)
def archive_project(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> ProjectOut:
    """Make the project read-only (owner only). Nothing is deleted; unarchive to write again."""
    return _set_archived(db, slug, actor, True)


@router.post("/{slug}/unarchive", response_model=ProjectOut)
def unarchive_project(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> ProjectOut:
    return _set_archived(db, slug, actor, False)


def _owner_count(db: Session, project_id: str) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(Membership)
            .where(Membership.project_id == project_id, Membership.role == "owner")
        )
        or 0
    )


@router.post("/{slug}/members", response_model=MemberOut, status_code=201)
def add_member(
    slug: str, body: MemberIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> MemberOut:
    """Add an existing user by email (owner only)."""
    project = require_project_role(db, slug, actor, "owner", section="project")
    user = db.scalar(select(User).where(User.email == body.email.strip().lower()))
    if user is None:
        raise HTTPException(404, "No user with this email. Ask them to sign up first.")
    if db.scalar(
        select(Membership).where(Membership.project_id == project.id, Membership.user_id == user.id)
    ):
        raise HTTPException(409, "This user is already a member")
    m = Membership(project_id=project.id, user_id=user.id, role=body.role)
    db.add(m)
    db.flush()
    record_event(
        db,
        project.id,
        actor,
        "member.added",
        "project",
        project.id,
        f"Added {user.name} as {body.role}",
        {"user_id": user.id, "role": body.role},
    )
    db.commit()
    db.refresh(m)
    return _member_out(m)


def _membership_or_404(db: Session, project_id: str, user_id: str) -> Membership:
    m = db.scalar(
        select(Membership).where(Membership.project_id == project_id, Membership.user_id == user_id)
    )
    if m is None:
        raise HTTPException(404, "Member not found")
    return m


@router.patch("/{slug}/members/{user_id}", response_model=MemberOut)
def update_member(
    slug: str,
    user_id: str,
    body: MemberPatch,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> MemberOut:
    project = require_project_role(db, slug, actor, "owner", section="project")
    m = _membership_or_404(db, project.id, user_id)
    if m.role == "owner" and body.role != "owner" and _owner_count(db, project.id) <= 1:
        raise HTTPException(400, "A project needs at least one owner")
    if m.role != body.role:
        old = m.role
        m.role = body.role
        record_event(
            db,
            project.id,
            actor,
            "member.role_changed",
            "project",
            project.id,
            f"Changed {m.user.name} from {old} to {body.role}",
            {"user_id": user_id, "from": old, "to": body.role},
        )
    db.commit()
    return _member_out(m)


@router.delete("/{slug}/members/{user_id}", status_code=204)
def remove_member(
    slug: str, user_id: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> None:
    """Owners can remove anyone; any member can remove themselves (leave)."""
    leaving = actor.user_id == user_id and actor.agent is None
    project = require_project_role(
        db, slug, actor, "viewer" if leaving else "owner", section="project"
    )
    if leaving and not actor.can_write:
        raise HTTPException(401 if actor.is_anonymous else 403, "Not allowed")
    m = _membership_or_404(db, project.id, user_id)
    if m.role == "owner" and _owner_count(db, project.id) <= 1:
        raise HTTPException(400, "A project needs at least one owner")
    name = m.user.name
    db.delete(m)
    record_event(
        db,
        project.id,
        actor,
        "member.removed",
        "project",
        project.id,
        f"{name} left the project" if leaving else f"Removed {name}",
        {"user_id": user_id},
    )
    db.commit()
