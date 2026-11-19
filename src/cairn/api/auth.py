"""Auth API: register, login, logout, me, instance info. Prefix: /api.

Sign-up (PLAN D1, A5): CAIRN_SIGNUP_MODE=open lets anyone register; closed (the default in
production) lets people join only with an invite link (POST /auth/register-invite). The first
account: while there are no users, only CAIRN_ADMIN_EMAIL may register when it is set (it becomes
admin); without it, open mode (and closed mode outside production) let the first person in as
admin, and in production the first admin is made with `python -m cairn.manage add-user --admin`.
"""

from __future__ import annotations

import logging

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from cairn import __version__
from cairn.auth import (
    DISABLED_MESSAGE,
    FULL_SCOPES,
    Actor,
    LoginLimiter,
    clear_session_cookie,
    create_session,
    current_actor,
    delete_session,
    hash_limiter,
    hash_password,
    password_problem,
    require_writer,
    session_cookie_value,
    set_session_cookie,
    sha256_hex,
    verify_password,
)
from cairn.config import Settings, get_settings
from cairn.db import SessionLocal, begin_write, get_db, utcnow, write_gate
from cairn.models.core import ApiToken, Project, User, UserSession
from cairn.schemas.core import AgentRef, LoginIn, MeOut, MePatch, RegisterIn, UserOut

log = logging.getLogger(__name__)

router = APIRouter(tags=["auth"])

# The same answer whether or not the email has an account (no account enumeration).
EMAIL_TAKEN_MESSAGE = (
    "We could not create an account with this email. If you already have one, log in instead."
)
SIGNUP_CLOSED_MESSAGE = (
    "This Cairn server is invite-only. Open the invite link you got, or ask the person who runs it."
)
FIRST_ADMIN_MESSAGE = (
    "No account exists yet. The person who runs this server creates the first admin with "
    "`python -m cairn.manage add-user <email> --name <name> --admin`."
)


def _me(actor: Actor) -> MeOut:
    return MeOut(
        user=UserOut.model_validate(actor.user) if actor.user else None,
        agent=AgentRef(id=actor.agent.id, name=actor.agent.name, kind=actor.agent.kind)
        if actor.agent
        else None,
        scopes=sorted(actor.scopes),
    )


# Login and register do not use get_db: the slow password hash runs first, outside any
# database transaction and on a few threads only (auth.hash_limiter); then a short write
# transaction passes the write gate like every other write (see cairn.db.write_gate).


def _signup_check(email: str) -> bool:
    """Raise if this sign-up cannot work (read only). True when this is the first user."""
    with SessionLocal() as db:
        return _signup_check_in(db, email)


def _create_account(body: RegisterIn, password_hash: str) -> tuple[str, MeOut]:
    with SessionLocal() as db:
        begin_write(db)
        first = _signup_check_in(db, body.email)
        user = User(
            email=body.email,
            name=body.name.strip(),
            password_hash=password_hash,
            is_admin=first,
        )
        db.add(user)
        db.flush()
        raw = create_session(db, user)
        db.commit()
        return raw, _me(Actor(user=user, scopes=FULL_SCOPES))


def first_user_allowed(settings: Settings, email: str | None = None) -> bool:
    """While there are no users: may this email (any email when None) make the first account?"""
    admin = settings.admin_email.strip().lower()
    if admin:
        return email is None or email.strip().lower() == admin
    return settings.signup_open or not settings.is_production


def _signup_check_in(db: Session, email: str) -> bool:
    settings = get_settings()
    user_count = db.scalar(select(func.count()).select_from(User)) or 0
    if user_count == 0:
        if not first_user_allowed(settings, email):
            if settings.admin_email.strip():
                raise HTTPException(
                    403, "The first account on this server must use the admin email."
                )
            raise HTTPException(403, FIRST_ADMIN_MESSAGE)
    elif not settings.signup_open:
        raise HTTPException(403, SIGNUP_CLOSED_MESSAGE)
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise HTTPException(409, EMAIL_TAKEN_MESSAGE)
    return user_count == 0


def _signup_open_now(db: Session) -> bool:
    settings = get_settings()
    if (db.scalar(select(func.count()).select_from(User)) or 0) == 0:
        return first_user_allowed(settings)
    return settings.signup_open


@router.get("/auth/options")
def auth_options(db: Session = Depends(get_db)) -> dict[str, bool]:
    """What the login page needs to know: can people sign up here (else: invite links only)."""
    return {"signup_open": _signup_open_now(db)}


@router.get("/instance")
def instance(db: Session = Depends(get_db)) -> dict[str, object]:
    """Public facts about this server for the login and sign-up pages (no login needed)."""
    settings = get_settings()
    return {
        "signup_mode": settings.signup_mode,
        "instance_name": "Cairn",
        "version": __version__,
        "smtp_enabled": settings.smtp_enabled,
        # can someone register without an invite right now (the first account counts too)
        "signup_open": _signup_open_now(db),
    }


def _check_password(password: str, email: str) -> None:
    problem = password_problem(password, email)
    if problem:
        raise HTTPException(422, problem)


@router.post("/auth/register", response_model=MeOut, status_code=201)
async def register(body: RegisterIn, response: Response) -> MeOut:
    """Create an account and log in. The first user becomes admin. In closed mode only with an
    invite (use /auth/register-invite)."""
    _check_password(body.password, body.email)
    await anyio.to_thread.run_sync(_signup_check, body.email)  # fail fast, before hashing
    password_hash = await anyio.to_thread.run_sync(
        hash_password, body.password, limiter=hash_limiter()
    )
    async with write_gate():
        raw, me = await anyio.to_thread.run_sync(_create_account, body, password_hash)
    set_session_cookie(response, raw)
    return me


# --------------------------------------------------------------------------- register with an invite


class RegisterInviteIn(RegisterIn):
    """Create an account with an invite link (module L). Works also when sign-up is off."""

    token: str = Field(min_length=10, max_length=200)


def _invite_check(body: RegisterInviteIn) -> None:
    """Raise if this invite cannot make this account (read only)."""
    from cairn.api.invites import invite_for_register

    with SessionLocal() as db:
        invite_for_register(db, body.token, body.email)
        if db.scalar(select(User.id).where(User.email == body.email)) is not None:
            raise HTTPException(
                409, EMAIL_TAKEN_MESSAGE.rstrip(".") + ", then open the link again."
            )


def _create_account_with_invite(
    body: RegisterInviteIn, password_hash: str
) -> tuple[str, MeOut, str]:
    from cairn.api.invites import accept_invite, invite_for_register

    with SessionLocal() as db:
        begin_write(db)
        inv = invite_for_register(db, body.token, body.email)
        if db.scalar(select(User.id).where(User.email == body.email)) is not None:
            raise HTTPException(409, EMAIL_TAKEN_MESSAGE)
        first = (db.scalar(select(func.count()).select_from(User)) or 0) == 0
        user = User(
            email=body.email, name=body.name.strip(), password_hash=password_hash, is_admin=first
        )
        db.add(user)
        db.flush()
        m, _already = accept_invite(db, inv, user)
        project = db.get(Project, m.project_id)
        slug = project.slug if project is not None else ""
        raw = create_session(db, user)
        db.commit()
        return raw, _me(Actor(user=user, scopes=FULL_SCOPES)), slug


@router.post("/auth/register-invite", response_model=MeOut, status_code=201)
async def register_with_invite(body: RegisterInviteIn, response: Response) -> MeOut:
    """Create an account with an invite token, join the project and log in.

    Works also with CAIRN_SIGNUP_MODE=closed: the invite is the permission. When the invite is
    for one email, the account must use that email.
    """
    _check_password(body.password, body.email)
    await anyio.to_thread.run_sync(_invite_check, body)  # fail fast, before hashing
    password_hash = await anyio.to_thread.run_sync(
        hash_password, body.password, limiter=hash_limiter()
    )
    async with write_gate():
        raw, me, _slug = await anyio.to_thread.run_sync(
            _create_account_with_invite, body, password_hash
        )
    set_session_cookie(response, raw)
    return me


# Checked against when the email is unknown, so a wrong email takes as long as a wrong password.
_DUMMY_HASH: str | None = None


def _dummy_hash() -> str:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("cairn-no-such-user")
    return _DUMMY_HASH


def _check_login(email: str, password: str) -> str | None:
    """The user id when email and password are right, else None. No transaction is open while
    the password is checked. A disabled account with the right password gets 403."""
    with SessionLocal() as db:
        row = db.execute(
            select(User.id, User.password_hash, User.disabled_at).where(User.email == email)
        ).first()
    if row is None:
        verify_password(_dummy_hash(), password)
        return None
    if not verify_password(row.password_hash, password):
        return None
    if row.disabled_at is not None:
        raise HTTPException(403, DISABLED_MESSAGE)
    return row.id


def _open_session(user_id: str) -> tuple[str, MeOut]:
    with SessionLocal() as db:
        begin_write(db)
        user = db.get(User, user_id)
        if user is None:
            raise HTTPException(401, "Wrong email or password")
        if user.disabled_at is not None:
            raise HTTPException(403, DISABLED_MESSAGE)
        raw = create_session(db, user)
        db.commit()
        return raw, _me(Actor(user=user, scopes=FULL_SCOPES))


def _throttle(request: Request) -> LoginLimiter:
    throttle = getattr(request.app.state, "login_throttle", None)
    if not isinstance(throttle, LoginLimiter):
        throttle = request.app.state.login_throttle = LoginLimiter()
    return throttle


@router.post("/auth/login", response_model=MeOut)
async def login(body: LoginIn, request: Request, response: Response) -> MeOut:
    email = body.email.strip().lower()
    address = request.client.host if request.client else ""
    throttle = _throttle(request)
    delay = throttle.start(email, address)
    if delay is None:
        raise HTTPException(429, "Too many failed logins. Please wait a few minutes and try again.")
    if delay > 0:  # many tries for this email from many places: slow down, never block
        await anyio.sleep(delay)
    user_id = await anyio.to_thread.run_sync(
        _check_login, email, body.password, limiter=hash_limiter()
    )
    if user_id is None:
        raise HTTPException(401, "Wrong email or password")
    throttle.succeeded(email, address)
    async with write_gate():
        raw, me = await anyio.to_thread.run_sync(_open_session, user_id)
    set_session_cookie(response, raw)
    return me


@router.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> Response:
    raw = session_cookie_value(request)
    if raw:
        delete_session(db, raw)
        db.commit()
    clear_session_cookie(response)
    response.status_code = 204
    return response


@router.get("/me", response_model=MeOut)
def me(actor: Actor = Depends(current_actor)) -> MeOut:
    """The current actor. Anonymous visitors get {user: null, scopes: ["read"]} (status 200)."""
    return _me(actor)


@router.patch("/me", response_model=MeOut)
def update_me(
    body: MePatch,
    request: Request,
    actor: Actor = Depends(require_writer),
    db: Session = Depends(get_db),
) -> MeOut:
    """Change your name or password. Needs write access (a read-only token cannot do it); a new
    password can only be set from a browser session, and it logs out every other session."""
    if actor.agent is not None:
        raise HTTPException(403, "Agents cannot change the user's account")
    if body.password is not None and actor.token is not None:
        raise HTTPException(403, "Change your password in the browser, not with an API token")
    user = db.get(User, actor.user_id)
    assert user is not None
    if body.name is not None:
        user.name = body.name.strip()
    if body.password is not None:
        if not body.current_password or not verify_password(
            user.password_hash, body.current_password
        ):
            raise HTTPException(400, "The current password is wrong")
        _check_password(body.password, user.email)
        user.password_hash = hash_password(body.password)
        # A changed password must end other logins (e.g. after a leak): keep only this session.
        current = session_cookie_value(request)
        others = delete(UserSession).where(UserSession.user_id == user.id)
        if current:
            others = others.where(UserSession.token_hash != sha256_hex(current))
        db.execute(others)
        if body.revoke_tokens:
            db.execute(
                update(ApiToken)
                .where(ApiToken.user_id == user.id, ApiToken.revoked_at.is_(None))
                .values(revoked_at=utcnow())
            )
    db.commit()
    return _me(Actor(user=user, scopes=actor.scopes))
