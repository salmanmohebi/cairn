"""Module L: invites and sharing settings (SPEC-V2 L). Prefix: /api.

Routes:
  POST   /api/projects/{slug}/invites               create an invite (token shown once)
  GET    /api/projects/{slug}/invites?status=       pending (default) or all invites
  DELETE /api/projects/{slug}/invites/{invite_id}   revoke an invite
  GET    /api/projects/{slug}/sharing               who may invite and share (+ my rights)
  PATCH  /api/projects/{slug}/sharing               owners: change those settings
  GET    /api/invites/{token}                       what an invite link is for (no login needed)
  POST   /api/invites/{token}/accept                join the project (logged-in person)

Registering with an invite (also when sign-up is turned off) is POST /api/auth/register-invite
(cairn.api.auth). Tokens are stored only as sha256 hashes. Invites are instance state (DB only,
not in the project folder).

Who may invite: owners; editors too when the project setting `editors_can_invite` is on.
Editors may not invite owners.
"""

from __future__ import annotations

import logging
import secrets
import smtplib
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn.auth import Actor, current_actor, sha256_hex
from cairn.config import get_settings, public_base_url
from cairn.db import get_db, released_write_lock, utcnow
from cairn.enums import Role
from cairn.events import record_event
from cairn.models.core import Membership, Project, User
from cairn.models.sharing import Invite
from cairn.permissions import (
    membership_of,
    normalize_scopes,
    project_role,
    require_project_role,
)
from cairn.schemas.core import ActorOut

log = logging.getLogger(__name__)

router = APIRouter(tags=["sharing"])

DEFAULT_INVITE_DAYS = 14

# Project.settings keys of module L (defaults when missing)
SHARING_DEFAULTS: dict[str, bool] = {"editors_can_invite": False, "editors_can_share": True}


def sharing_settings(project: Project) -> dict[str, bool]:
    raw = project.settings or {}
    return {k: bool(raw.get(k, v)) for k, v in SHARING_DEFAULTS.items()}


# --------------------------------------------------------------------------- schemas


class InviteIn(BaseModel):
    role: Role = "viewer"
    email: str | None = Field(None, max_length=320)
    # guests: sections ("results"), refs ("doc:<id>") and "comment"; ignored for other roles
    scopes: list[str] = Field(default_factory=list, max_length=200)
    expires_in_days: int | None = Field(DEFAULT_INVITE_DAYS, ge=1, le=365)
    max_uses: int | None = Field(1, ge=1, le=1000)
    send_email: bool = True

    @field_validator("email")
    @classmethod
    def _email(cls, v: str | None) -> str | None:
        v = (v or "").strip().lower()
        if not v:
            return None
        if "@" not in v or v.startswith("@") or v.endswith("@"):
            raise ValueError("Please enter a valid email address")
        return v


class InviteOut(BaseModel):
    id: str
    role: str
    email: str | None
    scopes: list[str]
    expires_at: datetime | None
    max_uses: int | None
    uses: int
    revoked_at: datetime | None
    status: Literal["pending", "used", "expired", "revoked"]
    created_at: datetime
    created_by: ActorOut


class InviteCreated(InviteOut):
    token: str  # shown once
    url: str
    emailed: bool = False
    email_error: str | None = None
    warning: str | None = None  # e.g. a guest invite to a public project


PUBLIC_GUEST_WARNING = (
    "This project is public: everyone can read all of it. The parts you chose do not limit "
    "what a guest reads. Make the project private to share only some parts."
)


class InvitePublicOut(BaseModel):
    """What the invite page shows before you join. No member list, no emails."""

    project_name: str
    project_slug: str
    project_description: str
    role: str
    invited_by: str | None
    expires_at: datetime | None
    status: Literal["pending", "used", "expired", "revoked"]
    valid: bool
    email_hint: str | None  # "l***@example.org" when the invite is for one email
    logged_in: bool
    already_member: bool
    my_role: str | None
    signup_open: bool
    project_public: bool = False  # a public project: a guest reads all of it anyway


class AcceptOut(BaseModel):
    project_slug: str
    role: str
    already_member: bool


class SharingSettingsOut(BaseModel):
    editors_can_invite: bool
    editors_can_share: bool
    can_invite: bool  # the caller
    can_share: bool  # the caller
    smtp_enabled: bool
    roles_i_can_invite: list[str]
    # a public project: everyone reads everything, guest scopes do not limit reading
    project_public: bool = False


class SharingSettingsPatch(BaseModel):
    editors_can_invite: bool | None = None
    editors_can_share: bool | None = None


# --------------------------------------------------------------------------- helpers


def _aware(ts: datetime | None) -> datetime | None:
    from datetime import UTC

    if ts is None:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def invite_status(inv: Invite) -> Literal["pending", "used", "expired", "revoked"]:
    if inv.revoked_at is not None:
        return "revoked"
    if inv.max_uses is not None and inv.uses >= inv.max_uses:
        return "used"
    exp = _aware(inv.expires_at)
    if exp is not None and exp <= utcnow():
        return "expired"
    return "pending"


def invite_out(inv: Invite) -> InviteOut:
    return InviteOut(
        id=inv.id,
        role=inv.role,
        email=inv.email,
        scopes=list(inv.scopes or []),
        expires_at=inv.expires_at,
        max_uses=inv.max_uses,
        uses=inv.uses,
        revoked_at=inv.revoked_at,
        status=invite_status(inv),
        created_at=inv.created_at,
        created_by=ActorOut.model_validate(inv.created_by),
    )


def invite_url(token: str) -> str:
    return f"{public_base_url()}/invite/{token}"


def roles_can_invite(db: Session, project: Project, actor: Actor) -> list[str]:
    """Roles the actor may hand out with an invite ([] = may not invite)."""
    if actor.is_anonymous or not actor.can_write or project.archived_at is not None:
        return []
    role = project_role(db, project, actor)
    if role == "owner":
        return ["owner", "editor", "commenter", "viewer", "guest"]
    if role == "editor" and sharing_settings(project)["editors_can_invite"]:
        return ["editor", "commenter", "viewer", "guest"]
    return []


def can_share(db: Session, project: Project, actor: Actor) -> bool:
    """Owners, and editors when `editors_can_share` is on (default), may make share links."""
    if actor.is_anonymous or not actor.can_write or project.archived_at is not None:
        return False
    role = project_role(db, project, actor)
    return role == "owner" or (role == "editor" and sharing_settings(project)["editors_can_share"])


def _invite_by_token(db: Session, token: str) -> Invite:
    inv = db.scalar(select(Invite).where(Invite.token_hash == sha256_hex(token.strip())))
    if inv is None:
        raise HTTPException(404, "This invite link does not work. Ask for a new one.")
    return inv


def mask_email(email: str | None) -> str | None:
    if not email or "@" not in email:
        return None
    name, domain = email.split("@", 1)
    return f"{name[:1]}***@{domain}"


def check_invite_usable(inv: Invite) -> None:
    status = invite_status(inv)
    if status == "revoked":
        raise HTTPException(410, "This invite was cancelled. Ask for a new one.")
    if status == "expired":
        raise HTTPException(410, "This invite has expired. Ask for a new one.")
    if status == "used":
        raise HTTPException(410, "This invite was already used. Ask for a new one.")


def accept_invite(db: Session, inv: Invite, user: User) -> tuple[Membership, bool]:
    """Join the invite's project as `user` (no commit). Returns (membership, already_member).

    An existing member keeps their role (an invite never lowers or raises a role) and the use
    is not counted (also when the invite is used up: they are in already). Raises 410 when the
    invite cannot be used, 403 for the wrong email.
    """
    project = db.get(Project, inv.project_id)
    if project is None:
        raise HTTPException(404, "This project does not exist any more.")
    m = db.scalar(
        select(Membership).where(Membership.project_id == project.id, Membership.user_id == user.id)
    )
    if m is not None:
        return m, True
    check_invite_usable(inv)
    if inv.email and inv.email.lower() != user.email.lower():
        raise HTTPException(
            403, "This invite is for another email address. Log in with that account."
        )
    m = Membership(
        project_id=project.id,
        user_id=user.id,
        role=inv.role,
        scopes=list(inv.scopes or []) if inv.role == "guest" else [],
    )
    db.add(m)
    inv.uses = (inv.uses or 0) + 1
    db.flush()
    from cairn.auth import FULL_SCOPES

    record_event(
        db,
        project.id,
        Actor(user=user, scopes=FULL_SCOPES),
        "member.joined",
        "project",
        project.id,
        f"{user.name} joined as {inv.role} (invite)",
        {"user_id": user.id, "role": inv.role, "invite_id": inv.id},
    )
    return m, False


def send_invite_email(
    to: str, project: Project, inviter: str, role: str, url: str
) -> tuple[bool, str | None]:
    """Send the invite by email when CAIRN_SMTP_* is set. Returns (sent, error)."""
    s = get_settings()
    if not s.smtp_enabled:
        return False, None
    msg = EmailMessage()
    msg["Subject"] = f'{inviter} invited you to "{project.name}" on Cairn'
    msg["From"] = s.smtp_from or s.smtp_user or f"cairn@{s.smtp_host}"
    msg["To"] = to
    msg.set_content(
        f'Hello,\n\n{inviter} invited you to join the project "{project.name}" on Cairn '
        f"as {role}.\n\nOpen this link to join (you can log in or create an account):\n{url}\n\n"
        "If you did not expect this email, you can ignore it.\n"
    )
    try:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as smtp:
            if s.smtp_tls:
                smtp.starttls()
            if s.smtp_user:
                smtp.login(s.smtp_user, s.smtp_password)
            smtp.send_message(msg)
    except (OSError, smtplib.SMTPException) as e:
        log.warning("invite email failed: %s", e)
        return False, "The email could not be sent. Copy the link and send it yourself."
    return True, None


# --------------------------------------------------------------------------- project routes


@router.post("/projects/{slug}/invites", response_model=InviteCreated, status_code=201)
def create_invite(
    slug: str, body: InviteIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> InviteCreated:
    """Create an invite link. The token is in this answer only (it is stored hashed)."""
    project = require_project_role(db, slug, actor, "editor", section="project")
    allowed = roles_can_invite(db, project, actor)
    if not allowed:
        raise HTTPException(403, "Only owners can invite people to this project")
    if body.role not in allowed:
        raise HTTPException(403, f"You cannot invite people as {body.role}")
    scopes = normalize_scopes(db, project, body.scopes) if body.role == "guest" else []
    if body.role == "guest" and not [s for s in scopes if s != "comment"]:
        raise HTTPException(422, "Choose at least one part of the project the guest may see")
    token = secrets.token_urlsafe(24)
    inv = Invite(
        project_id=project.id,
        token_hash=sha256_hex(token),
        role=body.role,
        email=body.email,
        scopes=scopes,
        expires_at=utcnow() + timedelta(days=body.expires_in_days)
        if body.expires_in_days
        else None,
        max_uses=body.max_uses,
        uses=0,
        **actor.creator_fields(),
    )
    db.add(inv)
    db.flush()
    who = f" ({body.email})" if body.email else ""
    record_event(
        db,
        project.id,
        actor,
        "invite.created",
        "project",
        project.id,
        f"Invited someone{who} as {body.role}",
        {"invite_id": inv.id, "role": body.role, "scopes": scopes},
    )
    db.commit()
    url = invite_url(token)
    out = InviteCreated(**invite_out(inv).model_dump(), token=token, url=url)
    if body.role == "guest" and project.visibility == "public":
        out.warning = PUBLIC_GUEST_WARNING
    if body.email and body.send_email and get_settings().smtp_enabled:
        inviter = actor.display
        with released_write_lock(db):  # never hold the write lock during network calls
            out.emailed, out.email_error = send_invite_email(
                body.email, project, inviter, body.role, url
            )
    return out


@router.get("/projects/{slug}/invites", response_model=list[InviteOut])
def list_invites(
    slug: str,
    status: str = Query("pending", pattern="^(pending|all)$"),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> list[InviteOut]:
    """Invites of the project (people who may invite see them)."""
    project = require_project_role(db, slug, actor, "editor", section="project")
    if not roles_can_invite(db, project, actor) and project_role(db, project, actor) != "owner":
        raise HTTPException(403, "Only owners can see invites")
    rows = db.scalars(
        select(Invite).where(Invite.project_id == project.id).order_by(Invite.created_at.desc())
    )
    out = [invite_out(i) for i in rows]
    return [i for i in out if i.status == "pending"] if status == "pending" else out


@router.delete("/projects/{slug}/invites/{invite_id}", status_code=204)
def revoke_invite(
    slug: str, invite_id: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> None:
    """Cancel an invite: its link stops working."""
    project = require_project_role(db, slug, actor, "editor", section="project")
    if not roles_can_invite(db, project, actor):
        raise HTTPException(403, "Only owners can cancel invites")
    inv = db.scalar(select(Invite).where(Invite.id == invite_id, Invite.project_id == project.id))
    if inv is None:
        raise HTTPException(404, "Invite not found")
    if inv.revoked_at is None:
        inv.revoked_at = utcnow()
        record_event(
            db,
            project.id,
            actor,
            "invite.revoked",
            "project",
            project.id,
            f"Cancelled an invite ({inv.role})",
            {"invite_id": inv.id},
        )
        db.commit()


@router.get("/projects/{slug}/sharing", response_model=SharingSettingsOut)
def get_sharing_settings(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> SharingSettingsOut:
    project = require_project_role(db, slug, actor, "viewer", section="project")
    return _settings_out(db, project, actor)


def _settings_out(db: Session, project: Project, actor: Actor) -> SharingSettingsOut:
    st = sharing_settings(project)
    roles = roles_can_invite(db, project, actor)
    return SharingSettingsOut(
        **st,
        can_invite=bool(roles),
        can_share=can_share(db, project, actor),
        smtp_enabled=get_settings().smtp_enabled,
        roles_i_can_invite=roles,
        project_public=project.visibility == "public",
    )


@router.patch("/projects/{slug}/sharing", response_model=SharingSettingsOut)
def update_sharing_settings(
    slug: str,
    body: SharingSettingsPatch,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> SharingSettingsOut:
    """Owners decide if editors may invite people and make share links."""
    project = require_project_role(db, slug, actor, "owner", section="project")
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    current = dict(project.settings or {})
    changed = [k for k, v in changes.items() if sharing_settings(project)[k] != v]
    if changed:
        current.update(changes)
        project.settings = current
        record_event(
            db,
            project.id,
            actor,
            "project.sharing_changed",
            "project",
            project.id,
            "Changed who can invite and share",
            {k: changes[k] for k in changed},
        )
        db.commit()
    return _settings_out(db, project, actor)


# --------------------------------------------------------------------------- invite link


@router.get("/invites/{token}", response_model=InvitePublicOut)
def open_invite(
    token: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> InvitePublicOut:
    """What this invite is for. Anyone with the link may ask (the token is the secret)."""
    inv = _invite_by_token(db, token)
    project = db.get(Project, inv.project_id)
    if project is None:
        raise HTTPException(404, "This invite link does not work. Ask for a new one.")
    inviter = db.get(User, inv.created_by_user_id) if inv.created_by_user_id else None
    status = invite_status(inv)
    m = membership_of(db, project, actor) if actor.user else None
    first_user = db.scalar(select(User.id).limit(1)) is None
    settings = get_settings()
    return InvitePublicOut(
        project_name=project.name,
        project_slug=project.slug,
        project_description=project.description or "",
        role=inv.role,
        invited_by=inviter.name if inviter else None,
        expires_at=inv.expires_at,
        status=status,
        valid=status == "pending",
        email_hint=mask_email(inv.email),
        logged_in=actor.user is not None,
        already_member=m is not None,
        my_role=m.role if m is not None else None,
        signup_open=settings.signup_open or (first_user and _first_user_allowed()),
        project_public=project.visibility == "public",
    )


@router.post("/invites/{token}/accept", response_model=AcceptOut)
def accept(
    token: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> AcceptOut:
    """Join the project of this invite as the logged-in person."""
    if actor.is_anonymous:
        raise HTTPException(401, "Please log in or create an account to join")
    if actor.agent is not None or actor.token is not None:
        raise HTTPException(403, "Open the invite link in your browser to join")
    inv = _invite_by_token(db, token)
    m, already = accept_invite(db, inv, actor.user)  # type: ignore[arg-type]
    project = db.get(Project, inv.project_id)
    db.commit()
    assert project is not None
    return AcceptOut(project_slug=project.slug, role=m.role, already_member=already)


def _first_user_allowed() -> bool:
    from cairn.api.auth import first_user_allowed

    return first_user_allowed(get_settings())


def invite_for_register(db: Session, token: str, email: str) -> Invite:
    """Check an invite before an account is made with it (read only)."""
    inv = _invite_by_token(db, token)
    check_invite_usable(inv)
    if inv.email and inv.email.lower() != email.lower():
        raise HTTPException(403, "This invite is for another email address")
    return inv
