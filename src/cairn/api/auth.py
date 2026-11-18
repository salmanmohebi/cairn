"""Auth API: register, login, logout, me. Prefix: /api."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cairn.auth import (
    SESSION_COOKIE,
    Actor,
    clear_session_cookie,
    create_session,
    current_actor,
    delete_session,
    hash_password,
    require_user,
    set_session_cookie,
    verify_password,
)
from cairn.config import get_settings
from cairn.db import get_db
from cairn.models.core import User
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


@router.post("/auth/register", response_model=MeOut, status_code=201)
def register(body: RegisterIn, response: Response, db: Session = Depends(get_db)) -> MeOut:
    """Create an account and log in. The first user becomes admin."""
    user_count = db.scalar(select(func.count()).select_from(User)) or 0
    if user_count > 0 and not get_settings().allow_signup:
        raise HTTPException(403, "Sign-up is turned off on this server. Ask an admin.")
    if db.scalar(select(User).where(User.email == body.email)) is not None:
        raise HTTPException(409, "An account with this email already exists")
    user = User(
        email=body.email,
        name=body.name.strip(),
        password_hash=hash_password(body.password),
        is_admin=user_count == 0,
    )
    db.add(user)
    db.flush()
    raw = create_session(db, user)
    db.commit()
    set_session_cookie(response, raw)
    return _me(Actor(user=user, scopes=frozenset({"read", "write"})))


@router.post("/auth/login", response_model=MeOut)
def login(body: LoginIn, response: Response, db: Session = Depends(get_db)) -> MeOut:
    user = db.scalar(select(User).where(User.email == body.email.strip().lower()))
    if user is None or not verify_password(user.password_hash, body.password):
        raise HTTPException(401, "Wrong email or password")
    raw = create_session(db, user)
    db.commit()
    set_session_cookie(response, raw)
    return _me(Actor(user=user, scopes=frozenset({"read", "write"})))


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
    body: MePatch, actor: Actor = Depends(require_user), db: Session = Depends(get_db)
) -> MeOut:
    if actor.agent is not None:
        raise HTTPException(403, "Agents cannot change the user's account")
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
    db.commit()
    return _me(Actor(user=user, scopes=actor.scopes))
