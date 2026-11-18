"""Passwords, browser sessions, API tokens and the `current_actor` dependency.

Every request has an Actor:
- browser: session cookie `cairn_session` -> Actor(user, None, {"read", "write"})
- CLI/agents/MCP: `Authorization: Bearer cairn_...` -> Actor(token.user, token.agent, token.scopes)
- nobody: Actor(None, None, {"read"}) (anonymous; may read public projects only)
"""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import threading
import time
import weakref
from collections import deque
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import anyio
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn.config import get_settings
from cairn.db import get_db, utcnow
from cairn.models.core import Agent, ApiToken, User, UserSession, actor_dict

SESSION_COOKIE = "cairn_session"
TOKEN_PREFIX = "cairn_"

_hasher = PasswordHasher()


# --------------------------------------------------------------------------- passwords


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


# Password hashing is slow on purpose (argon2). At most this many hashes run at once, so a flood
# of logins cannot take all worker threads. Never hash inside a database transaction.
MAX_PARALLEL_HASHES = 4
_hash_limiters: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, anyio.CapacityLimiter] = (
    weakref.WeakKeyDictionary()
)


def hash_limiter() -> anyio.CapacityLimiter:
    """The CapacityLimiter for password hashing threads (one per event loop)."""
    loop = asyncio.get_running_loop()
    limiter = _hash_limiters.get(loop)
    if limiter is None:
        limiter = _hash_limiters[loop] = anyio.CapacityLimiter(MAX_PARALLEL_HASHES)
    return limiter


class LoginThrottle:
    """Limits login attempts per email and per client address in a time window.

    Every attempt counts when it starts (so a burst of parallel attempts is limited too); a good
    login takes its attempt back and clears the email's count. When a count is at its limit, new
    logins for that email/address are refused (429) before any password is checked.
    """

    def __init__(self, per_email: int = 10, per_address: int = 50, window_s: float = 900.0) -> None:
        self.per_email, self.per_address, self.window_s = per_email, per_address, window_s
        self._tries: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _count(self, key: str, now: float) -> int:
        q = self._tries.get(key)
        if not q:
            return 0
        while q and q[0] <= now - self.window_s:
            q.popleft()
        if not q:
            del self._tries[key]
            return 0
        return len(q)

    def start(self, email: str, address: str) -> bool:
        """Count one attempt. False (and nothing counted) when the limit is reached."""
        now = time.monotonic()
        with self._lock:
            if len(self._tries) > 50_000:  # keep memory bounded under a flood of new keys
                for key in list(self._tries):
                    self._count(key, now)
            if (
                self._count("e:" + email, now) >= self.per_email
                or self._count("a:" + address, now) >= self.per_address
            ):
                return False
            for key in ("e:" + email, "a:" + address):
                self._tries.setdefault(key, deque()).append(now)
            return True

    def succeeded(self, email: str, address: str) -> None:
        with self._lock:
            self._tries.pop("e:" + email, None)
            q = self._tries.get("a:" + address)
            if q:
                q.pop()


# --------------------------------------------------------------------------- actor


@dataclass
class Actor:
    """Who is doing this request. `agent` is set when an agent acts for `user`."""

    user: User | None
    agent: Agent | None = None
    scopes: frozenset[str] = field(default_factory=lambda: frozenset({"read"}))
    token: ApiToken | None = None

    @property
    def user_id(self) -> str | None:
        return self.user.id if self.user else None

    @property
    def agent_id(self) -> str | None:
        return self.agent.id if self.agent else None

    @property
    def is_anonymous(self) -> bool:
        return self.user is None

    @property
    def can_write(self) -> bool:
        return self.user is not None and "write" in self.scopes

    def creator_fields(self) -> dict[str, str | None]:
        """Use as Model(..., **actor.creator_fields())."""
        return {"created_by_user_id": self.user_id, "created_by_agent_id": self.agent_id}

    def as_dict(self) -> dict[str, Any]:
        return actor_dict(self.user, self.agent)

    @property
    def display(self) -> str:
        if self.user is None:
            return "anonymous"
        if self.agent is not None:
            return f"{self.agent.name} (for {self.user.name})"
        return self.user.name


ANONYMOUS_SCOPES = frozenset({"read"})
FULL_SCOPES = frozenset({"read", "write"})


# --------------------------------------------------------------------------- sessions


def create_session(db: Session, user: User) -> str:
    """Create a browser session. Returns the raw token for the cookie."""
    raw = secrets.token_urlsafe(32)
    days = get_settings().session_days
    db.add(
        UserSession(
            user_id=user.id, token_hash=sha256_hex(raw), expires_at=utcnow() + timedelta(days=days)
        )
    )
    return raw


def set_session_cookie(response: Response, raw: str) -> None:
    settings = get_settings()
    response.set_cookie(
        SESSION_COOKIE,
        raw,
        max_age=settings.session_days * 86400,
        httponly=True,
        samesite="lax",
        secure=settings.secure_cookies,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")


def delete_session(db: Session, raw: str) -> None:
    row = db.scalar(select(UserSession).where(UserSession.token_hash == sha256_hex(raw)))
    if row is not None:
        db.delete(row)


def user_for_session(db: Session, raw: str) -> User | None:
    row = db.scalar(select(UserSession).where(UserSession.token_hash == sha256_hex(raw)))
    if row is None or row.expires_at < utcnow():
        return None
    return row.user


# --------------------------------------------------------------------------- API tokens


def create_api_token(
    db: Session,
    user: User,
    name: str,
    scopes: list[str] | tuple[str, ...] = ("read", "write"),
    agent: Agent | None = None,
) -> tuple[ApiToken, str]:
    """Create an API token. Returns (row, raw_token). Show raw_token to the user once only."""
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    scopes = sorted({s for s in scopes if s in ("read", "write")} or {"read"})
    if "write" in scopes and "read" not in scopes:
        scopes = ["read", "write"]
    row = ApiToken(
        user_id=user.id,
        agent_id=agent.id if agent else None,
        name=name,
        token_hash=sha256_hex(raw),
        prefix=raw[:12],
        scopes=scopes,
    )
    db.add(row)
    db.flush()
    return row, raw


def actor_for_token(db: Session, raw: str, *, touch: str | None = "session") -> Actor | None:
    """Resolve a raw bearer token to an Actor, or None if invalid/revoked.

    touch (update last_used_at, at most once a minute):
      "session"  - set it on the row in `db` (saved when the caller commits; use in write code)
      "separate" - save it in its own short transaction (use in read-only code)
      None       - do not touch
    """
    if not raw.startswith(TOKEN_PREFIX):
        return None
    tok = db.scalar(select(ApiToken).where(ApiToken.token_hash == sha256_hex(raw)))
    if tok is None or tok.revoked_at is not None:
        return None
    if touch == "session":
        now = utcnow()
        if tok.last_used_at is None or (now - tok.last_used_at) > timedelta(minutes=1):
            tok.last_used_at = now
    elif touch == "separate":
        _touch_token(tok)
    return Actor(
        user=tok.user, agent=tok.agent, scopes=frozenset(tok.scopes or ["read"]), token=tok
    )


def _touch_token(tok: ApiToken) -> None:
    """Update last_used_at (at most once a minute) in its own short write transaction, so a
    read request never turns into a write. Failures are ignored."""
    now = utcnow()
    if tok.last_used_at is not None and (now - tok.last_used_at) <= timedelta(minutes=1):
        return
    from sqlalchemy import update

    from cairn.db import SessionLocal, begin_write

    try:
        with SessionLocal() as s:
            begin_write(s)
            s.execute(update(ApiToken).where(ApiToken.id == tok.id).values(last_used_at=now))
            s.commit()
    except Exception:  # noqa: BLE001
        return


def bearer_from_header(value: str | None) -> str | None:
    if not value:
        return None
    parts = value.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


# --------------------------------------------------------------------------- dependencies


def current_actor(request: Request, db: Session = Depends(get_db)) -> Actor:
    """FastAPI dependency. Never fails for anonymous visitors; fails 401 on a bad bearer token."""
    raw = bearer_from_header(request.headers.get("authorization"))
    if raw is not None:
        # Write requests already hold the write transaction: touch in it. Reads: separate txn.
        actor = actor_for_token(
            db, raw, touch="separate" if request.method in ("GET", "HEAD", "OPTIONS") else "session"
        )
        if actor is None:
            raise HTTPException(401, "Invalid or revoked API token")
        return actor
    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie:
        user = user_for_session(db, cookie)
        if user is not None:
            return Actor(user=user, agent=None, scopes=FULL_SCOPES)
    return Actor(user=None, agent=None, scopes=ANONYMOUS_SCOPES)


def require_user(actor: Actor = Depends(current_actor)) -> Actor:
    """Dependency: any logged-in actor (user or agent token)."""
    if actor.is_anonymous:
        raise HTTPException(401, "Please log in")
    return actor


def require_writer(actor: Actor = Depends(require_user)) -> Actor:
    """Dependency: logged-in actor whose token allows writes."""
    if "write" not in actor.scopes:
        raise HTTPException(403, "This token is read-only")
    return actor
