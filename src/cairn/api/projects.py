"""Projects and members API. Prefix: /api/projects.

Adding a member by email always makes an invite link for that email (PLAN A5): the answer is
the same whether the email has an account or not, so this route cannot be used to find out who
has an account. `GET /{slug}/storage` shows used space and the quotas (PLAN A6).
"""

from __future__ import annotations

import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from cairn import search
from cairn.api.invites import InviteCreated, InviteIn, create_invite
from cairn.attachments import delete_file
from cairn.auth import Actor, current_actor, require_writer
from cairn.db import PageParams, get_db, page_params, utcnow
from cairn.enums import ROLE_RANK, Role
from cairn.events import record_event
from cairn.models.core import Attachment, Membership, Project, User
from cairn.models.sharing import ProjectPin
from cairn.permissions import (
    can,
    guest_scope,
    membership_of,
    normalize_scopes,
    project_role,
    require_project_role,
)
from cairn.schemas.core import (
    MemberOut,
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


class ProjectOutV2(ProjectOut):
    """ProjectOut plus the v2 fields of module L (sharing)."""

    pinned: bool = False
    can_comment: bool = False
    # may vote on ideas and add or vote on brainstorm notes: commenter or higher, a write-capable
    # session, the project not archived (the rule of the "commenter" routes)
    can_contribute: bool = False
    # for guests: the sections and refs they may see (empty for other roles)
    my_scopes: list[str] = Field(default_factory=list)


def project_out(db: Session, project: Project, actor: Actor) -> ProjectOutV2:
    m = membership_of(db, project, actor)
    role = m.role if m is not None else None
    out = ProjectOutV2.model_validate(project)
    out.my_role = role
    out.can_write = role in ("owner", "editor") and actor.can_write and project.archived_at is None
    out.can_comment = can(actor, project, "comment", "project", db=db)
    out.can_contribute = (
        role is not None
        and ROLE_RANK.get(role, 0) >= ROLE_RANK["commenter"]
        and not actor.is_anonymous
        and "write" in actor.scopes
        and project.archived_at is None
    )
    out.member_count = (
        db.scalar(
            select(func.count()).select_from(Membership).where(Membership.project_id == project.id)
        )
        or 0
    )
    if actor.user_id:
        out.pinned = (
            db.scalar(
                select(ProjectPin.id).where(
                    ProjectPin.user_id == actor.user_id, ProjectPin.project_id == project.id
                )
            )
            is not None
        )
    scope = guest_scope(db, project, actor)
    if scope is not None:
        out.my_scopes = scope.as_list()
        if "home" not in scope.sections:
            out.start_here = ""  # Start here is part of the home section
    return out


class MemberOutV2(MemberOut):
    """A member with the v2 fields: guest scopes and the handle used in project files."""

    scopes: list[str] = Field(default_factory=list)
    handle: str | None = None
    # False for a guest in a public project: everyone can read all of it, so the scopes do
    # not limit what this person reads (the UI says so)
    scopes_apply: bool = True


class MemberInV2(BaseModel):
    email: str
    role: Role = "viewer"
    scopes: list[str] = Field(default_factory=list, max_length=200)


class MemberPatchV2(BaseModel):
    role: Role | None = None
    scopes: list[str] | None = Field(None, max_length=200)


def _member_out(m: Membership, show_email: bool = True) -> MemberOutV2:
    from sqlalchemy.orm import object_session

    sess = object_session(m)
    project = sess.get(Project, m.project_id) if sess is not None else None
    public = bool(project is not None and project.visibility == "public")
    return MemberOutV2(
        user=UserRef(id=m.user.id, name=m.user.name),
        email=m.user.email if show_email else "",
        role=m.role,
        created_at=m.created_at,
        scopes=list(m.scopes or []) if m.role == "guest" else [],
        handle=m.handle,
        scopes_apply=not (m.role == "guest" and public),
    )


@router.get("", response_model=Page[ProjectOutV2])
def list_projects(
    scope: str = Query("default", pattern="^(default|mine|public|all|pinned)$"),
    archived: str = Query(
        "all", pattern="^(all|active|archived)$", description="all, only active, only archived"
    ),
    page: PageParams = Depends(page_params),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> Page[ProjectOutV2]:
    """scope: mine (member of), public (everyone can read), all (mine + public), pinned (the
    projects you pinned and can still see). default = mine when logged in, public otherwise.
    Pinned projects come first, then the most recently changed."""
    if scope == "default":
        scope = "public" if actor.is_anonymous else "mine"
    mine = select(Membership.project_id).where(Membership.user_id == actor.user_id)
    pins = select(ProjectPin.project_id).where(ProjectPin.user_id == actor.user_id)
    stmt = select(Project)
    if actor.project_ids is not None:  # a token limited to some projects sees only those
        stmt = stmt.where(Project.id.in_(actor.project_ids))
    if scope == "mine":
        stmt = stmt.where(Project.id.in_(mine))
    elif scope == "public":
        stmt = stmt.where(Project.visibility == "public")
    elif scope == "pinned":
        stmt = stmt.where(
            Project.id.in_(pins), or_(Project.visibility == "public", Project.id.in_(mine))
        )
    else:
        stmt = stmt.where(or_(Project.visibility == "public", Project.id.in_(mine)))
    if archived == "active":
        stmt = stmt.where(Project.archived_at.is_(None))
    elif archived == "archived":
        stmt = stmt.where(Project.archived_at.is_not(None))
    if page.q:
        like = f"%{page.q}%"
        stmt = stmt.where(
            or_(Project.name.ilike(like), Project.description.ilike(like), Project.slug.ilike(like))
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    order = [Project.updated_at.desc()]
    if actor.user_id:
        order.insert(0, case((Project.id.in_(pins), 0), else_=1))
    rows = db.scalars(stmt.order_by(*order).limit(page.limit).offset(page.offset))
    return Page(items=[project_out(db, p, actor) for p in rows], total=total)


@router.post("", response_model=ProjectOutV2, status_code=201)
def create_project(
    body: ProjectIn, actor: Actor = Depends(require_writer), db: Session = Depends(get_db)
) -> ProjectOutV2:
    if actor.project_ids is not None:
        raise HTTPException(403, "This token is limited to some projects and cannot make new ones")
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


@router.get("/{slug}", response_model=ProjectOutV2)
def get_project(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> ProjectOutV2:
    project = require_project_role(db, slug, actor, "viewer", section="project")
    return project_out(db, project, actor)


@router.patch("/{slug}", response_model=ProjectOutV2)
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


@router.get("/{slug}/members", response_model=list[MemberOutV2])
def list_members(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> list[MemberOutV2]:
    project = require_project_role(db, slug, actor, "viewer", section="project")
    # Emails are only for members; visitors of a public project and guests see names and roles.
    role = project_role(db, project, actor)
    show_email = role is not None and role != "guest"
    rows = db.scalars(
        select(Membership).join(User).where(Membership.project_id == project.id).order_by(User.name)
    )
    return [_member_out(m, show_email) for m in rows]


def _set_archived(db: Session, slug: str, actor: Actor, archived: bool) -> ProjectOutV2:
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


@router.post("/{slug}/archive", response_model=ProjectOutV2)
def archive_project(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> ProjectOut:
    """Make the project read-only (owner only). Nothing is deleted; unarchive to write again."""
    return _set_archived(db, slug, actor, True)


@router.post("/{slug}/unarchive", response_model=ProjectOutV2)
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


class MemberInviteOut(InviteCreated):
    """The answer of "add a member": always an invite link for that email."""

    message: str


@router.post("/{slug}/members", response_model=MemberInviteOut, status_code=201)
def add_member(
    slug: str,
    body: MemberInV2,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> MemberInviteOut:
    """Invite someone by email (owner only). This always creates an invite link for that email
    (used once, valid 14 days), whether or not the email has an account, and answers the same
    text, so it never tells who has an account. They join when they open the link (log in or
    create the account there). Guests get `scopes` (sections, refs, and "comment")."""
    project = require_project_role(db, slug, actor, "owner", section="project")
    email = body.email.strip().lower()
    if "@" not in email or email.startswith("@") or email.endswith("@") or len(email) > 320:
        raise HTTPException(422, "Please enter a valid email address")
    member = db.scalar(
        select(Membership.id)
        .join(User, User.id == Membership.user_id)
        .where(Membership.project_id == project.id, User.email == email)
    )
    if member is not None:  # owners see the member list (with emails) anyway
        raise HTTPException(409, "This person is already a member")
    out = create_invite(
        slug,
        InviteIn(role=body.role, email=email, scopes=body.scopes, max_uses=1),
        actor=actor,
        db=db,
    )
    sent = " We also sent it by email." if out.emailed else ""
    return MemberInviteOut(
        **out.model_dump(),
        message=f"Invite created. Send this link: {out.url}{sent}",
    )


# --------------------------------------------------------------------------- storage


class StorageOut(BaseModel):
    """Space used by a project, in bytes, and the quotas in MB (0 = no limit)."""

    attachments_bytes: int
    files_bytes: int  # the project folder (vault), without .git
    used_bytes: int
    max_project_mb: float
    my_bytes: int  # attachments you uploaded in all projects
    max_user_mb: float


@router.get("/{slug}/storage", response_model=StorageOut)
def project_storage(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> StorageOut:
    """How much space this project uses (members only)."""
    from cairn.attachments import project_usage, user_usage
    from cairn.config import get_settings

    project = require_project_role(db, slug, actor, "viewer", section="project")
    if project_role(db, project, actor) in (None, "guest"):
        raise HTTPException(403, "Only members can see the storage use")
    att, files = project_usage(db, project)
    settings = get_settings()
    return StorageOut(
        attachments_bytes=att,
        files_bytes=files,
        used_bytes=att + files,
        max_project_mb=settings.max_project_storage_mb,
        my_bytes=user_usage(db, actor.user_id) if actor.user_id else 0,
        max_user_mb=settings.max_user_storage_mb,
    )


def _membership_or_404(db: Session, project_id: str, user_id: str) -> Membership:
    m = db.scalar(
        select(Membership).where(Membership.project_id == project_id, Membership.user_id == user_id)
    )
    if m is None:
        raise HTTPException(404, "Member not found")
    return m


@router.patch("/{slug}/members/{user_id}", response_model=MemberOutV2)
def update_member(
    slug: str,
    user_id: str,
    body: MemberPatchV2,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> MemberOutV2:
    """Change a member's role and/or guest scopes (owner only)."""
    project = require_project_role(db, slug, actor, "owner", section="project")
    m = _membership_or_404(db, project.id, user_id)
    new_role = body.role or m.role
    if m.role == "owner" and new_role != "owner" and _owner_count(db, project.id) <= 1:
        raise HTTPException(400, "A project needs at least one owner")
    if m.role != new_role:
        old = m.role
        m.role = new_role
        record_event(
            db,
            project.id,
            actor,
            "member.role_changed",
            "project",
            project.id,
            f"Changed {m.user.name} from {old} to {new_role}",
            {"user_id": user_id, "from": old, "to": new_role},
        )
    if new_role != "guest":
        if m.scopes:
            m.scopes = []
    elif body.scopes is not None:
        scopes = normalize_scopes(db, project, body.scopes)
        if scopes != list(m.scopes or []):
            m.scopes = scopes
            record_event(
                db,
                project.id,
                actor,
                "member.scopes_changed",
                "project",
                project.id,
                f"Changed what {m.user.name} can see as a guest",
                {"user_id": user_id, "scopes": scopes},
            )
    db.commit()
    return _member_out(m)


# --------------------------------------------------------------------------- pins


class PinOut(BaseModel):
    pinned: bool
    pinned_at: datetime | None = None


@router.put("/{slug}/pin", response_model=PinOut)
def pin_project(
    slug: str, actor: Actor = Depends(require_writer), db: Session = Depends(get_db)
) -> PinOut:
    """Pin (star) a project: it comes first in your project list. Only for you."""
    project = require_project_role(db, slug, actor, "viewer", section="project")
    row = db.scalar(
        select(ProjectPin).where(
            ProjectPin.user_id == actor.user_id, ProjectPin.project_id == project.id
        )
    )
    if row is None:
        row = ProjectPin(user_id=actor.user_id, project_id=project.id)
        db.add(row)
        db.commit()
    return PinOut(pinned=True, pinned_at=row.created_at)


@router.delete("/{slug}/pin", response_model=PinOut)
def unpin_project(
    slug: str, actor: Actor = Depends(require_writer), db: Session = Depends(get_db)
) -> PinOut:
    project = require_project_role(db, slug, actor, "viewer", section="project")
    row = db.scalar(
        select(ProjectPin).where(
            ProjectPin.user_id == actor.user_id, ProjectPin.project_id == project.id
        )
    )
    if row is not None:
        db.delete(row)
        db.commit()
    return PinOut(pinned=False)


# --------------------------------------------------------------------------- handover
# Release 0.2.0 (functional plan, Later item 1): a member who leaves hands over their open work.
# The rules of what is open and what moves are in cairn/handover.py.


class HandoverItemOut(BaseModel):
    kind: str
    type: str
    id: str
    ref: str
    title: str
    status: str = ""
    url: str = ""
    note: str = ""


class HandoverOut(BaseModel):
    """The open work of one member: what must be handed over before they leave."""

    person: UserRef
    handle: str | None = None
    total: int
    summary: str
    counts: dict[str, int]
    items: dict[str, list[HandoverItemOut]]
    # members who can take over (owners and editors, not the person)
    targets: list[UserRef]
    # the caller may hand over and remove (owner, or the person leaving)
    can_hand_over: bool = False
    text: str = ""


class HandoverIn(BaseModel):
    to: str = Field(min_length=1, max_length=320, description="user id, handle or email")
    stop_steps: bool = False  # mark their running steps abandoned (with a note)
    remove: bool = False  # also remove the person from the project


class HandoverResultOut(BaseModel):
    moved: dict[str, int]
    total: int
    steps_stopped: int = 0
    tokens_revoked: int = 0
    tokens_narrowed: int = 0
    doc: dict[str, str] | None = None
    removed: bool = False
    message: str


def _member_by_key(db: Session, project: Project, key: str) -> Membership:
    from cairn import handover as ho

    m = ho.find_member(db, project, key)
    if m is None:
        raise HTTPException(404, "Member not found")
    return m


def _handover_out(
    db: Session, project: Project, actor: Actor, m: Membership, can_hand_over: bool
) -> HandoverOut:
    from cairn import handover as ho

    work = ho.open_work(db, project, m.user_id, with_tokens=can_hand_over)
    targets = db.scalars(
        select(Membership)
        .join(User, User.id == Membership.user_id)
        .where(
            Membership.project_id == project.id,
            Membership.role.in_(ho.TARGET_ROLES),
            Membership.user_id != m.user_id,
        )
        .order_by(User.name)
    )
    return HandoverOut(
        person=UserRef(id=m.user.id, name=m.user.name),
        handle=m.handle,
        total=work.total,
        summary=work.summary(),
        counts=work.counts,
        items={
            k: [HandoverItemOut(**i.as_dict()) for i in work.items.get(k, [])] for k in ho.KINDS
        },
        targets=[UserRef(id=t.user.id, name=t.user.name) for t in targets],
        can_hand_over=can_hand_over,
        text=ho.as_text(work),
    )


def _may_hand_over(db: Session, project: Project, actor: Actor, m: Membership) -> bool:
    if actor.agent is not None or not actor.can_write:
        return False
    return actor.user_id == m.user_id or project_role(db, project, actor) == "owner"


@router.get("/{slug}/members/{user_id}/handover", response_model=HandoverOut)
def member_handover(
    slug: str, user_id: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> HandoverOut:
    """The open work of a member (tasks, data issues, ideas, running steps, datasets, unchecked
    results, agent tokens): what someone must take over before they leave. Members only; the
    token names only for owners and the person. `user_id` may also be a handle or an email."""
    project = require_project_role(db, slug, actor, "viewer", section="project")
    if project_role(db, project, actor) in (None, "guest"):
        raise HTTPException(403, "Only project members can see this")
    m = _member_by_key(db, project, user_id)
    return _handover_out(db, project, actor, m, _may_hand_over(db, project, actor, m))


def _check_handover_rights(db: Session, project: Project, actor: Actor, m: Membership) -> None:
    from cairn.permissions import agent_token_refused

    if actor.agent is not None:
        raise agent_token_refused("hand over work or remove members")
    if actor.user_id != m.user_id and project_role(db, project, actor) != "owner":
        raise HTTPException(403, "Only owners can hand over the work of another member")
    if project.archived_at is not None and project_role(db, project, actor) != "owner":
        from cairn.permissions import ARCHIVED_MESSAGE

        raise HTTPException(409, ARCHIVED_MESSAGE)


def _do_handover(
    db: Session,
    project: Project,
    actor: Actor,
    m: Membership,
    to: str,
    stop_steps: bool,
    removing: bool = False,
) -> HandoverResultOut:
    from cairn import handover as ho

    target = ho.find_member(db, project, to)
    if target is None:
        raise HTTPException(422, f"{to} is not a member of this project")
    try:
        res = ho.hand_over(db, project, actor, m, target, stop_steps=stop_steps, removing=removing)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    counts = dict(res.moved)
    if res.tokens_revoked or res.tokens_narrowed:
        counts["tokens"] = res.tokens_revoked + res.tokens_narrowed
    words = ho.summary_words(counts)
    msg = (
        f"Handed over {words} of {m.user.name} to {target.user.name}."
        if counts
        else f"{m.user.name} had nothing open."
    )
    return HandoverResultOut(
        moved=res.moved,
        total=res.total,
        steps_stopped=res.steps_stopped,
        tokens_revoked=res.tokens_revoked,
        tokens_narrowed=res.tokens_narrowed,
        doc=(
            {"id": res.doc_id, "title": res.doc_title or "", "url": res.doc_url or ""}
            if res.doc_id
            else None
        ),
        message=msg,
    )


@router.post("/{slug}/members/{user_id}/handover", response_model=HandoverResultOut)
def hand_over_member(
    slug: str,
    user_id: str,
    body: HandoverIn,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> HandoverResultOut:
    """Give the open work of a member to another member in one action (owners, or the person
    themselves): tasks, data issues and ideas get the new assignee or owner; running steps,
    datasets and unchecked results keep their author and the new person follows them
    (`stop_steps` marks the steps abandoned); the person's agent tokens for this project are
    revoked, never moved. Writes a "Handover" doc. With `remove`, the person also leaves."""
    project = require_project_role(db, slug, actor, "viewer", section="project")
    if actor.is_anonymous:
        raise HTTPException(401, "Please log in to make changes")
    if project_role(db, project, actor) in (None, "guest"):
        raise HTTPException(403, "Only project members can do this")
    m = _member_by_key(db, project, user_id)
    _check_handover_rights(db, project, actor, m)
    from cairn.permissions import require_token_write

    require_token_write(db, project, actor)
    if body.remove and m.role == "owner" and _owner_count(db, project.id) <= 1:
        raise HTTPException(400, "A project needs at least one owner")
    out = _do_handover(db, project, actor, m, body.to, body.stop_steps, removing=body.remove)
    if body.remove:
        _delete_membership(db, project, actor, m)
        out.removed = True
        out.message += (
            " You left the project." if actor.user_id == m.user_id else f" Removed {m.user.name}."
        )
    db.commit()
    return out


def _delete_membership(db: Session, project: Project, actor: Actor, m: Membership) -> None:
    leaving = actor.user_id == m.user_id and actor.agent is None
    name, user_id = m.user.name, m.user_id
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


@router.delete("/{slug}/members/{user_id}", status_code=204, response_model=None)
def remove_member(
    slug: str,
    user_id: str,
    handover: str | None = Query(
        None, pattern="^skip$", description="skip: remove even with open work"
    ),
    handover_to: str | None = Query(
        None, max_length=320, description="hand the open work to this member first"
    ),
    stop_steps: bool = False,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> Response | None:
    """Owners can remove anyone; any member can remove themselves (leave).

    A member with open work (cairn.handover) is not removed: the answer is 409 with the list
    (`open_items`, `handover`), unless `handover_to=<member>` hands it over first, or
    `handover=skip` removes the person anyway (their items stay as they are)."""
    leaving = actor.user_id == user_id and actor.agent is None
    project = require_project_role(
        db, slug, actor, "viewer" if leaving else "owner", section="project"
    )
    if leaving and not actor.can_write:
        raise HTTPException(401 if actor.is_anonymous else 403, "Not allowed")
    m = _membership_or_404(db, project.id, user_id)
    if m.role == "owner" and _owner_count(db, project.id) <= 1:
        raise HTTPException(400, "A project needs at least one owner")
    if handover_to:
        _check_handover_rights(db, project, actor, m)
        _do_handover(db, project, actor, m, handover_to, stop_steps, removing=True)
    elif handover != "skip":
        from cairn import handover as ho

        work = ho.open_work(db, project, m.user_id, limit=0)
        if work.total:
            who = "You have" if leaving else f"{m.user.name} has"
            detail = (
                f"{who} open work here: {work.summary()}. Hand it over to another member "
                "first, or remove without a handover."
            )
            out = _handover_out(db, project, actor, m, _may_hand_over(db, project, actor, m))
            db.rollback()
            return JSONResponse(
                status_code=409,
                content={
                    "detail": detail,
                    "open_items": work.counts,
                    "handover": out.model_dump(mode="json"),
                },
            )
    _delete_membership(db, project, actor, m)
    db.commit()
    return None
