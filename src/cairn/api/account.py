"""Account self-service (PLAN C6): sessions, data export, delete account, password reset by
e-mail, privacy and terms pages. Prefix: /api.

Routes:
  GET    /api/me/sessions                 my browser sessions (newest first; `current` marks this one)
  POST   /api/me/sessions/revoke-all      log out everywhere else (this browser stays logged in)
  DELETE /api/me/sessions/{id}            end one session
  GET    /api/me/export                   download my data as JSON
  DELETE /api/me  {password}              delete my account (also POST /api/me/delete)
  POST   /api/auth/forgot  {email}        send a reset link (only when e-mail is set up);
                                          the answer is the same for every address
  POST   /api/auth/reset   {token, password}   set a new password with the link; ends all sessions
  GET    /api/legal/privacy | /api/legal/terms  Markdown for the /privacy and /terms pages

Account routes need a browser session: an agent or an API token cannot read sessions, export,
or delete the account.

Delete account: refused while you are the only owner of a project. Otherwise your sessions end,
your tokens are revoked, your agents are archived, you leave every project, and your name and
e-mail are replaced ("Former member", deleted-<id>@invalid). Events stay (the event log is
hash-chained), so your past work stays in the projects under the name "Former member".

Password reset links are not stored at all: the link is signed with the server secret and tied
to the current password hash, so it works once (a new password changes the hash) and for 30
minutes.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import time
from datetime import datetime
from typing import Any

import anyio
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from cairn.auth import (
    Actor,
    clear_session_cookie,
    hash_limiter,
    hash_password,
    password_problem,
    require_user,
    session_cookie_value,
    sha256_hex,
    verify_password,
)
from cairn.config import get_settings, public_base_url
from cairn.db import Base, SessionLocal, begin_write, get_db, utcnow, write_gate
from cairn.events import record_event
from cairn.models.account import CalendarFeed
from cairn.models.core import (
    Agent,
    ApiToken,
    Event,
    Follow,
    Membership,
    Notification,
    Project,
    User,
    UserSession,
)
from cairn.ratelimit import Limit, RateLimited, client_ip, limiter_of, message

log = logging.getLogger(__name__)

router = APIRouter(tags=["account"])

FORMER_MEMBER = "Former member"
RESET_MINUTES = 30
FORGOT_ANSWER = (
    "If this address has an account, we sent a link to reset the password. "
    "The link works for 30 minutes, once."
)
NO_EMAIL_MESSAGE = "This server cannot send e-mail. Ask an admin to reset your password."
BAD_RESET_LINK = "This link is not valid any more. Ask for a new one."

# Limits for the public account routes (kept here; app.state.rate_limiter holds the buckets).
ACCOUNT_LIMITS: dict[str, Limit] = {
    "forgot_ip": Limit(10, 3600),  # reset e-mails asked per IP
    "forgot_email": Limit(3, 3600),  # reset e-mails sent per address
    "reset_ip": Limit(20, 3600),  # reset tries per IP
    "account_delete": Limit(10, 900),  # delete tries (password checks) per user
}


def _limit(request: Request, kind: str, key: str, *, silent: bool = False) -> bool:
    """Take one request from the bucket. False (silent) or 429 when it is empty."""
    lim = limiter_of(request.app)
    if kind not in lim.limits and kind in ACCOUNT_LIMITS:
        lim.limits[kind] = ACCOUNT_LIMITS[kind]
    try:
        lim.check(kind, key)
    except RateLimited as e:
        if silent:
            return False
        raise HTTPException(
            429, message(e.retry_after), headers={"Retry-After": str(int(e.retry_after) + 1)}
        ) from None
    return True


def require_browser_user(actor: Actor = Depends(require_user)) -> Actor:
    """A person in the browser (not an agent, not an API token)."""
    if actor.agent is not None or actor.token is not None:
        raise HTTPException(
            403, "Do this in the browser, logged in as yourself (not with a token)."
        )
    return actor


# --------------------------------------------------------------------------- sessions


class SessionOut(BaseModel):
    id: str
    created_at: datetime
    expires_at: datetime
    current: bool


@router.get("/me/sessions", response_model=list[SessionOut])
def my_sessions(
    request: Request,
    actor: Actor = Depends(require_browser_user),
    db: Session = Depends(get_db),
) -> list[SessionOut]:
    """Your browser sessions that have not expired. `current` is this browser."""
    raw = session_cookie_value(request)
    mine = sha256_hex(raw) if raw else ""
    rows = db.scalars(
        select(UserSession)
        .where(UserSession.user_id == actor.user_id, UserSession.expires_at > utcnow())
        .order_by(UserSession.created_at.desc())
    )
    return [
        SessionOut(
            id=r.id, created_at=r.created_at, expires_at=r.expires_at, current=r.token_hash == mine
        )
        for r in rows
    ]


@router.post("/me/sessions/revoke-all")
def revoke_other_sessions(
    request: Request,
    actor: Actor = Depends(require_browser_user),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    """Log out in every other browser. This browser stays logged in."""
    raw = session_cookie_value(request)
    stmt = delete(UserSession).where(UserSession.user_id == actor.user_id)
    if raw:
        stmt = stmt.where(UserSession.token_hash != sha256_hex(raw))
    ended = int(db.execute(stmt).rowcount or 0)
    db.commit()
    return {"ended": ended}


@router.delete("/me/sessions/{session_id}", status_code=204)
def end_session(
    session_id: str,
    request: Request,
    response: Response,
    actor: Actor = Depends(require_browser_user),
    db: Session = Depends(get_db),
) -> Response:
    """End one of your sessions (ending this browser's session logs you out here)."""
    row = db.get(UserSession, session_id)
    if row is None or row.user_id != actor.user_id:
        raise HTTPException(404, "Session not found")
    raw = session_cookie_value(request)
    current = bool(raw) and row.token_hash == sha256_hex(raw or "")
    db.delete(row)
    db.commit()
    if current:
        clear_session_cookie(response)
    response.status_code = 204
    return response


# --------------------------------------------------------------------------- export

# Tables that are exported in their own section, or never (secrets, hashes, other people's data).
_EXPORT_SKIP = {
    "users",
    "sessions",
    "api_tokens",
    "agents",
    "memberships",
    "events",
    "user_secrets",
    "calendar_feeds",
    "alembic_version",
}
_OWNER_COLUMNS = ("created_by_user_id", "author_user_id", "user_id")
_SECRET_WORDS = ("hash", "secret", "token", "password", "ciphertext")
EXPORT_EVENT_LIMIT = 5000


def _safe_columns(table: Any) -> list[Any]:
    return [c for c in table.columns if not any(w in c.name.lower() for w in _SECRET_WORDS)]


def build_export(db: Session, user: User) -> dict[str, Any]:
    """Everything Cairn keeps about you and what you (and your agents) made, as plain data.

    Items are taken only from projects you are a member of now."""
    memberships = list(
        db.execute(
            select(Membership, Project)
            .join(Project, Project.id == Membership.project_id)
            .where(Membership.user_id == user.id)
            .order_by(Project.slug)
        )
    )
    project_ids = [p.id for _m, p in memberships]
    slugs = {p.id: p.slug for _m, p in memberships}
    items: dict[str, list[dict[str, Any]]] = {}
    for mapper in sorted(Base.registry.mappers, key=lambda m: m.local_table.name):
        table = mapper.local_table
        if table.name in _EXPORT_SKIP:
            continue
        owner_cols = [table.c[n] for n in _OWNER_COLUMNS if n in table.c]
        if not owner_cols:
            continue
        cond = owner_cols[0] == user.id
        for c in owner_cols[1:]:
            cond = cond | (c == user.id)
        stmt = select(*_safe_columns(table)).where(cond)
        if "project_id" in table.c:
            if not project_ids:
                continue
            stmt = stmt.where(table.c.project_id.in_(project_ids))
        rows = [dict(r._mapping) for r in db.execute(stmt)]
        for r in rows:
            if "project_id" in r:
                r["project"] = slugs.get(r["project_id"])
        if rows:
            items[table.name] = rows
    events = []
    if project_ids:
        events = [
            {
                "project": slugs.get(e.project_id),
                "seq": e.seq,
                "kind": e.kind,
                "entity_type": e.entity_type,
                "entity_id": e.entity_id,
                "summary": e.summary,
                "created_at": e.created_at,
            }
            for e in db.scalars(
                select(Event)
                .where(Event.actor_user_id == user.id, Event.project_id.in_(project_ids))
                .order_by(Event.created_at.desc())
                .limit(EXPORT_EVENT_LIMIT)
            )
        ]
    agents = db.scalars(select(Agent).where(Agent.owner_user_id == user.id))
    tokens = db.scalars(select(ApiToken).where(ApiToken.user_id == user.id))
    data = {
        "format": "cairn-account-export/1",
        "exported_at": utcnow(),
        "server": public_base_url(),
        "profile": {
            "id": user.id,
            "name": user.name,
            "email": user.email,
            "is_admin": user.is_admin,
            "created_at": user.created_at,
        },
        "memberships": [
            {
                "project": p.slug,
                "project_name": p.name,
                "role": m.role,
                "handle": m.handle,
                "joined_at": m.created_at,
            }
            for m, p in memberships
        ],
        "agents": [
            {
                "id": a.id,
                "name": a.name,
                "kind": a.kind,
                "description": a.description,
                "created_at": a.created_at,
                "archived_at": a.archived_at,
                "paused_at": a.paused_at,
            }
            for a in agents
        ],
        "api_tokens": [
            {
                "name": t.name,
                "prefix": t.prefix,
                "scopes": t.scopes,
                "agent_id": t.agent_id,
                "created_at": t.created_at,
                "last_used_at": t.last_used_at,
                "expires_at": t.expires_at,
                "revoked_at": t.revoked_at,
            }
            for t in tokens
        ],
        "items": items,
        "events": events,
        "events_note": f"Your newest {EXPORT_EVENT_LIMIT} actions at most.",
    }
    return jsonable_encoder(data)


@router.get("/me/export")
def export_my_data(
    request: Request,
    actor: Actor = Depends(require_browser_user),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Download your data as one JSON file: profile, memberships, agents, tokens (no secrets),
    the items you and your agents made, and your actions."""
    _limit_export(request, actor)
    user = db.get(User, actor.user_id)
    assert user is not None
    stamp = utcnow().strftime("%Y-%m-%d")
    return JSONResponse(
        build_export(db, user),
        headers={
            "Content-Disposition": f'attachment; filename="cairn-my-data-{stamp}.json"',
            "Cache-Control": "no-store",
        },
    )


def _limit_export(request: Request, actor: Actor) -> None:
    _limit(request, "export", f"u:{actor.user_id}")


# --------------------------------------------------------------------------- delete account


class DeleteAccountIn(BaseModel):
    password: str = Field(min_length=1, max_length=1000)


def only_owner_projects(db: Session, user_id: str) -> list[Project]:
    """Projects where this user is the only owner (they must hand them over first)."""
    owned = list(
        db.scalars(
            select(Project)
            .join(Membership, Membership.project_id == Project.id)
            .where(Membership.user_id == user_id, Membership.role == "owner")
            .order_by(Project.name)
        )
    )
    out = []
    for p in owned:
        others = db.scalar(
            select(func.count())
            .select_from(Membership)
            .where(
                Membership.project_id == p.id,
                Membership.role == "owner",
                Membership.user_id != user_id,
            )
        )
        if not others:
            out.append(p)
    return out


def _only_owner_error(projects: list[Project]) -> HTTPException:
    names = ", ".join(f'"{p.name}"' for p in projects[:10])
    return HTTPException(
        409,
        "You are the only owner of "
        + names
        + ". Make another member an owner, or delete the project, then try again.",
    )


def delete_account(db: Session, user: User) -> None:
    """Remove the account's personal data and access (does not commit). See the module doc."""
    now = utcnow()
    projects = list(
        db.scalars(
            select(Project)
            .join(Membership, Membership.project_id == Project.id)
            .where(Membership.user_id == user.id)
        )
    )
    user.name = FORMER_MEMBER
    user.email = f"deleted-{user.id.lower()}@invalid"
    user.password_hash = "!deleted"  # never matches: verify_password() is False for it
    user.is_admin = False
    user.disabled_at = now
    db.execute(delete(UserSession).where(UserSession.user_id == user.id))
    db.execute(
        update(ApiToken)
        .where(ApiToken.user_id == user.id, ApiToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    db.execute(
        update(Agent)
        .where(Agent.owner_user_id == user.id, Agent.archived_at.is_(None))
        .values(archived_at=now)
    )
    db.execute(delete(CalendarFeed).where(CalendarFeed.user_id == user.id))
    db.execute(delete(Follow).where(Follow.user_id == user.id))
    db.execute(delete(Notification).where(Notification.user_id == user.id))
    from cairn.models.github import UserSecret
    from cairn.models.sharing import ProjectPin

    db.execute(delete(UserSecret).where(UserSecret.user_id == user.id))
    db.execute(delete(ProjectPin).where(ProjectPin.user_id == user.id))
    db.execute(delete(Membership).where(Membership.user_id == user.id))
    db.flush()
    from cairn.auth import FULL_SCOPES

    actor = Actor(user=user, scopes=FULL_SCOPES)
    for p in projects:
        record_event(
            db,
            p.id,
            actor,
            "member.removed",
            "project",
            p.id,
            "A member deleted their account and left the project",
            {"user_id": user.id, "account_deleted": True},
        )


def _delete_checks(user_id: str) -> str:
    """Read-only checks before the password check. Returns the password hash."""
    with SessionLocal() as db:
        user = db.get(User, user_id)
        if user is None:
            raise HTTPException(404, "Account not found")
        blocked = only_owner_projects(db, user_id)
        if blocked:
            raise _only_owner_error(blocked)
        return user.password_hash


def _delete_write(user_id: str) -> None:
    with SessionLocal() as db:
        begin_write(db)
        user = db.get(User, user_id)
        if user is None:
            raise HTTPException(404, "Account not found")
        blocked = only_owner_projects(db, user_id)  # again, inside the write transaction
        if blocked:
            raise _only_owner_error(blocked)
        delete_account(db, user)
        db.commit()


async def _delete_me(
    body: DeleteAccountIn, request: Request, response: Response, actor: Actor
) -> Response:
    user_id = actor.user_id
    assert user_id is not None
    _limit(request, "account_delete", f"u:{user_id}")
    pw_hash = await anyio.to_thread.run_sync(_delete_checks, user_id)
    ok = await anyio.to_thread.run_sync(
        verify_password, pw_hash, body.password, limiter=hash_limiter()
    )
    if not ok:
        raise HTTPException(400, "The password is wrong")
    async with write_gate():
        await anyio.to_thread.run_sync(_delete_write, user_id)
    clear_session_cookie(response)
    response.status_code = 204
    return response


def _browser_actor_no_db(request: Request) -> Actor:
    """require_browser_user without holding a database session (the password check is slow)."""
    from cairn.auth import current_actor

    with SessionLocal() as db:
        actor = current_actor(request, db)
    return require_browser_user(require_user(actor))


@router.delete("/me", status_code=204)
async def delete_me(body: DeleteAccountIn, request: Request, response: Response) -> Response:
    """Delete your account. Needs your password. Refused while you are the only owner of a
    project. Your past work stays in the projects under the name "Former member"."""
    actor = await anyio.to_thread.run_sync(_browser_actor_no_db, request)
    return await _delete_me(body, request, response, actor)


@router.post("/me/delete", status_code=204)
async def delete_me_post(body: DeleteAccountIn, request: Request, response: Response) -> Response:
    """The same as DELETE /api/me (for clients that cannot send a body with DELETE)."""
    actor = await anyio.to_thread.run_sync(_browser_actor_no_db, request)
    return await _delete_me(body, request, response, actor)


# --------------------------------------------------------------------------- password reset


class ForgotIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)


class ResetIn(BaseModel):
    token: str = Field(min_length=10, max_length=500)
    password: str = Field(min_length=1, max_length=1000)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _reset_sig(user: User, issued: int) -> str:
    key = (get_settings().secret_key or "").encode()
    msg = f"cairn-reset|{user.id}|{issued}|{user.email}|{user.password_hash}".encode()
    return _b64(hmac.new(key, msg, hashlib.sha256).digest())


def make_reset_token(user: User, now: float | None = None) -> str:
    """A signed link token: user id, time, and an HMAC over the current password hash."""
    issued = int(now if now is not None else time.time())
    return f"{_b64(user.id.encode())}.{issued:x}.{_reset_sig(user, issued)}"


def user_for_reset_token(db: Session, token: str, now: float | None = None) -> User | None:
    """The user of a valid reset token, else None (bad, old, used, or disabled account)."""
    try:
        uid_part, ts_part, sig = token.strip().split(".")
        user_id = _unb64(uid_part).decode()
        issued = int(ts_part, 16)
    except (ValueError, UnicodeDecodeError):
        return None
    age = (now if now is not None else time.time()) - issued
    if age < -60 or age > RESET_MINUTES * 60:
        return None
    user = db.get(User, user_id)
    if user is None or user.disabled_at is not None:
        return None
    if not hmac.compare_digest(sig, _reset_sig(user, issued)):
        return None
    return user


def _send_reset_email(to: str, link: str) -> None:
    from cairn.api.digest import send_email

    text = (
        "Someone asked to reset the password of your Cairn account.\n\n"
        f"Open this link to choose a new password (it works for {RESET_MINUTES} minutes, once):\n"
        f"{link}\n\n"
        "If you did not ask for this, you can ignore this e-mail. Your password stays the same.\n"
    )
    try:
        send_email(to, "Reset your Cairn password", text)
    except Exception:  # noqa: BLE001 - the answer is the same either way; log for the admin
        log.warning("could not send the password reset e-mail", exc_info=True)


def _forgot_lookup(email: str) -> tuple[str, str] | None:
    """(address, link) when this email has an active account, else None."""
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        if user is None or user.disabled_at is not None:
            return None
        link = f"{public_base_url()}/reset?token={make_reset_token(user)}"
        return user.email, link


@router.post("/auth/forgot", status_code=202)
async def forgot_password(
    body: ForgotIn, request: Request, background: BackgroundTasks
) -> dict[str, str]:
    """E-mail a link to choose a new password. The answer is the same whether the address has
    an account or not. Only works when the server can send e-mail (CAIRN_SMTP_HOST)."""
    if not get_settings().smtp_enabled:
        raise HTTPException(400, NO_EMAIL_MESSAGE)
    _limit(request, "forgot_ip", client_ip(request))
    email = body.email.strip().lower()
    if _limit(request, "forgot_email", sha256_hex(email), silent=True):
        hit = await anyio.to_thread.run_sync(_forgot_lookup, email)
        if hit is not None:
            background.add_task(_send_reset_email, hit[0], hit[1])
    return {"detail": FORGOT_ANSWER}


def _reset_check(token: str) -> str:
    with SessionLocal() as db:
        user = user_for_reset_token(db, token)
        if user is None:
            raise HTTPException(400, BAD_RESET_LINK)
        return user.email


def _reset_write(token: str, new_hash: str) -> None:
    with SessionLocal() as db:
        begin_write(db)
        user = user_for_reset_token(db, token)  # again: the link may have been used meanwhile
        if user is None:
            raise HTTPException(400, BAD_RESET_LINK)
        user.password_hash = new_hash
        db.execute(delete(UserSession).where(UserSession.user_id == user.id))
        db.commit()


@router.post("/auth/reset")
async def reset_password(body: ResetIn, request: Request) -> dict[str, str]:
    """Set a new password with the link from the e-mail. Ends all sessions of the account;
    then log in with the new password. The link works once."""
    _limit(request, "reset_ip", client_ip(request))
    email = await anyio.to_thread.run_sync(_reset_check, body.token)
    problem = password_problem(body.password, email)
    if problem:
        raise HTTPException(422, problem)
    new_hash = await anyio.to_thread.run_sync(hash_password, body.password, limiter=hash_limiter())
    async with write_gate():
        await anyio.to_thread.run_sync(_reset_write, body.token, new_hash)
    return {"detail": "Your password is changed. Log in with the new password."}


# --------------------------------------------------------------------------- privacy and terms


def _operator() -> tuple[str, str]:
    s = get_settings()
    from urllib.parse import urlsplit

    host = urlsplit(public_base_url(s)).hostname or "this server"
    contact = s.admin_email.strip()
    return host, contact


def default_privacy_md() -> str:
    host, contact = _operator()
    days = get_settings().session_days
    contact_line = (
        f"Write to **{contact}**." if contact else "Ask the person who invited you to this server."
    )
    return f"""# Privacy

This Cairn server at **{host}** is run by its admin for a small research group. It is not a
public service.

## What we keep

- **Your account:** name, e-mail address and a hash of your password (never the password).
- **What you write:** ideas, discussions, results, docs, comments, steps and everything else you or
  your agents add to a project. Project members can see it. It is also stored as Markdown files
  in the project folder.
- **The project log:** who did what and when. It is kept as long as the project exists, so the
  history of the work stays complete.
- **Sessions and tokens:** a login cookie ({days} days, renewed when you use Cairn) and the API tokens
  you create for agents. We store only hashes of them.

We use no ads, no trackers and no analytics. We do not sell or share your data.

## Server logs

The web server keeps access logs (address, time, page) for at most **14 days**, to find
errors and stop abuse. Secret links are masked in the logs.

## Your choices

- **Download your data:** Account settings → Download my data.
- **Log out everywhere:** Account settings → Sessions.
- **Delete your account:** Account settings → Delete account. Your name and e-mail are removed. Your
  past work stays in the projects under the name "Former member", because the project log is
  hash-chained and cannot be changed.

## Contact

{contact_line}
"""


def default_terms_md() -> str:
    host, contact = _operator()
    contact_line = (
        f"Questions: **{contact}**." if contact else "Questions: ask the person who runs it."
    )
    return f"""# Terms of use

This Cairn server at **{host}** is for invited members of a research group.

- Use it for your research work. Do not upload content you have no right to share.
- Do not put passwords, API keys or personal data of other people (for example patient data) into
  projects. Cairn masks some secrets, but not all.
- Keep your account and your agent tokens safe. You are responsible for what your agents do.
- The admin may turn off accounts that break these rules, and may change the server or these
  terms. There is no guarantee that the service is always available; keep your own copies (each
  project folder is a git repository you can clone).

{contact_line}
"""


class LegalOut(BaseModel):
    page: str
    title: str
    markdown: str
    is_default: bool


def custom_text(value: str | None) -> str:
    """The Markdown of CAIRN_PRIVACY_MD / CAIRN_TERMS_MD: the text itself, or the path of a .md
    file (easier in a .env file), e.g. CAIRN_PRIVACY_MD=/data/privacy.md."""
    value = (value or "").strip()
    if value and "\n" not in value and value.lower().endswith(".md"):
        from pathlib import Path

        path = Path(value).expanduser()
        try:
            if path.is_file():
                return path.read_text(encoding="utf-8").strip()
        except OSError:
            log.warning("could not read %s", value)
    return value


@router.get("/legal/{page}", response_model=LegalOut)
def legal_page(page: str) -> LegalOut:
    """The privacy or terms page: CAIRN_PRIVACY_MD / CAIRN_TERMS_MD when set (Markdown, or the
    path of a .md file), else a plain default text. No login needed."""
    s = get_settings()
    if page == "privacy":
        custom = custom_text(s.privacy_md)
        return LegalOut(
            page=page,
            title="Privacy",
            markdown=custom or default_privacy_md(),
            is_default=not custom,
        )
    if page == "terms":
        custom = custom_text(s.terms_md)
        return LegalOut(
            page=page,
            title="Terms of use",
            markdown=custom or default_terms_md(),
            is_default=not custom,
        )
    raise HTTPException(404, "Not found")
