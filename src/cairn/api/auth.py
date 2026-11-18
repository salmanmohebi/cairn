"""Auth API: register, login, logout, me. Prefix: /api."""

from __future__ import annotations

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from cairn.auth import (
    FULL_SCOPES,
    SESSION_COOKIE,
    Actor,
    LoginThrottle,
    clear_session_cookie,
    create_session,
    current_actor,
    delete_session,
    hash_limiter,
    hash_password,
    require_writer,
    set_session_cookie,
    sha256_hex,
    verify_password,
)
from cairn.config import get_settings
from cairn.db import SessionLocal, begin_write, get_db, utcnow, write_gate
from cairn.models.core import ApiToken, User, UserSession
from cairn.schemas.core import AgentRef, LoginIn, MeOut, MePatch, RegisterIn, UserOut

router = APIRouter(tags=["auth"])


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


def _signup_check_in(db: Session, email: str) -> bool:
    user_count = db.scalar(select(func.count()).select_from(User)) or 0
    if user_count > 0 and not get_settings().allow_signup:
        raise HTTPException(403, "Sign-up is turned off on this server. Ask an admin.")
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise HTTPException(409, "An account with this email already exists")
    return user_count == 0


@router.post("/auth/register", response_model=MeOut, status_code=201)
async def register(body: RegisterIn, response: Response) -> MeOut:
    """Create an account and log in. The first user becomes admin."""
    await anyio.to_thread.run_sync(_signup_check, body.email)  # fail fast, before hashing
    password_hash = await anyio.to_thread.run_sync(
        hash_password, body.password, limiter=hash_limiter()
    )
    async with write_gate():
        raw, me = await anyio.to_thread.run_sync(_create_account, body, password_hash)
    set_session_cookie(response, raw)
    return me


def _check_login(email: str, password: str) -> str | None:
    """The user id when email and password are right, else None. No transaction is open while
    the password is checked."""
    with SessionLocal() as db:
        row = db.execute(select(User.id, User.password_hash).where(User.email == email)).first()
    if row is None or not verify_password(row.password_hash, password):
        return None
    return row.id


def _open_session(user_id: str) -> tuple[str, MeOut]:
    with SessionLocal() as db:
        begin_write(db)
        user = db.get(User, user_id)
        if user is None:
            raise HTTPException(401, "Wrong email or password")
        raw = create_session(db, user)
        db.commit()
        return raw, _me(Actor(user=user, scopes=FULL_SCOPES))


def _throttle(request: Request) -> LoginThrottle:
    throttle = getattr(request.app.state, "login_throttle", None)
    if throttle is None:
        throttle = request.app.state.login_throttle = LoginThrottle()
    return throttle


@router.post("/auth/login", response_model=MeOut)
async def login(body: LoginIn, request: Request, response: Response) -> MeOut:
    email = body.email.strip().lower()
    address = request.client.host if request.client else ""
    throttle = _throttle(request)
    if not throttle.start(email, address):
        raise HTTPException(429, "Too many failed logins. Please wait a few minutes and try again.")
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
    raw = request.cookies.get(SESSION_COOKIE)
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
        user.password_hash = hash_password(body.password)
        # A changed password must end other logins (e.g. after a leak): keep only this session.
        current = request.cookies.get(SESSION_COOKIE)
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
