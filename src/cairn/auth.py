"""Passwords, browser sessions, API tokens and the `current_actor` dependency.

Every request has an Actor:
- browser: session cookie `cairn_session` (`__Host-cairn_session` when the server uses https)
  -> Actor(user, None, {"read", "write"})
- CLI/agents/MCP: `Authorization: Bearer cairn_...` -> Actor(token.user, token.agent, token.scopes)
- nobody: Actor(None, None, {"read"}) (anonymous; may read public projects only)

Token scopes (PLAN D6): "read", "write" (full) and "log" (add work: steps, runs, draft results,
comments, ideas, issues, notes; cairn.permissions decides which writes). A token may be limited
to some projects (`ApiToken.project_ids`) and may expire (`ApiToken.expires_at`).
Disabled users (`User.disabled_at`) cannot log in, and their sessions and tokens stop working.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import random
import re
import secrets
import threading
import time
import weakref
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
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

log = logging.getLogger(__name__)

SESSION_COOKIE = "cairn_session"
# With https the cookie gets the __Host- prefix: the browser then only accepts it from this host,
# with Secure and Path=/, so a sub-domain cannot set or overwrite it.
SECURE_SESSION_COOKIE = "__Host-cairn_session"
SESSION_COOKIES = (SECURE_SESSION_COOKIE, SESSION_COOKIE)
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


# Passwords that are refused although they have 8+ characters (the most common ones).
COMMON_PASSWORDS = frozenset(
    """
    password password1 password12 password123 password1234 passw0rd p@ssword p@ssw0rd
    12345678 123456789 1234567890 0123456789 87654321 11111111 00000000 12341234 11223344
    qwertyui qwertyuiop qwerty123 qwerty12 1q2w3e4r 1q2w3e4r5t q1w2e3r4 asdfghjk zxcvbnm1
    iloveyou iloveyou1 sunshine princess football baseball welcome1 welcome123 abc12345
    abcd1234 letmein1 trustno1 dragon12 monkey12 superman batman12 starwars computer
    changeme changeme1 secret12 secret123 administrator admin123 admin1234 cairn123
    research research1 science1 password! aa123456 a1b2c3d4 whatever internet
    """.split()
)


def password_problem(password: str, email: str | None = None) -> str | None:
    """A simple message when a new password is too weak, else None."""
    if len(password) < 8:
        return "The password needs at least 8 characters."
    low = password.strip().lower()
    if low in COMMON_PASSWORDS or len(set(low)) <= 2:
        return "This password is too common. Choose another one."
    if email:
        e = email.strip().lower()
        if low == e or low == e.split("@", 1)[0]:
            return "The password cannot be your email address."
    return None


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


class LoginLimiter:
    """Limits for the login form (PLAN A4).

    - per (email, IP): at most `per_pair` failed tries in `window_s` (hard limit, 429)
    - per IP: at most `per_address` tries in `window_s` over all emails (hard limit, 429)
    - per email over all IPs: after `per_email` tries in `email_window_s`, every new try waits
      1-3 s first. This never blocks a correct password, so an attacker on other IPs cannot
      lock a person out.

    `start()` counts the try and returns the delay in seconds, or None when refused. A good
    login calls `succeeded()`: it clears the (email, IP) count and takes the IP try back.
    A WARNING with a hash of the email and the IP is logged when a bucket fills.
    """

    def __init__(
        self,
        per_pair: int = 10,
        per_address: int = 50,
        window_s: float = 900.0,
        per_email: int = 100,
        email_window_s: float = 3600.0,
        slow_s: tuple[float, float] = (1.0, 3.0),
    ) -> None:
        self.per_pair, self.per_address, self.window_s = per_pair, per_address, window_s
        self.per_email, self.email_window_s, self.slow_s = per_email, email_window_s, slow_s
        self._tries: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _count(self, key: str, now: float, window: float) -> int:
        q = self._tries.get(key)
        if not q:
            return 0
        while q and q[0] <= now - window:
            q.popleft()
        if not q:
            del self._tries[key]
            return 0
        return len(q)

    def start(self, email: str, address: str) -> float | None:
        now = time.monotonic()
        pair, addr, mail = f"p:{email}|{address}", f"a:{address}", f"e:{email}"
        with self._lock:
            if len(self._tries) > 50_000:  # keep memory bounded under a flood of new keys
                for key in list(self._tries):
                    window = self.email_window_s if key.startswith("e:") else self.window_s
                    self._count(key, now, window)
            if self._count(pair, now, self.window_s) >= self.per_pair:
                return None
            if self._count(addr, now, self.window_s) >= self.per_address:
                return None
            slow = self._count(mail, now, self.email_window_s) >= self.per_email
            for key in (pair, addr, mail):
                self._tries.setdefault(key, deque()).append(now)
            for key, limit, window in (
                (pair, self.per_pair, self.window_s),
                (addr, self.per_address, self.window_s),
                (mail, self.per_email, self.email_window_s),
            ):
                if self._count(key, now, window) == limit:
                    log.warning(
                        "login limit reached: %s email=%s ip=%s",
                        key.split(":", 1)[0],
                        sha256_hex(email)[:12],
                        address,
                    )
        return random.uniform(*self.slow_s) if slow else 0.0

    def succeeded(self, email: str, address: str) -> None:
        with self._lock:
            self._tries.pop(f"p:{email}|{address}", None)
            q = self._tries.get(f"a:{address}")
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
        """Full write access ("write" scope). Log-only tokens are False here; see can_log."""
        return self.user is not None and "write" in self.scopes

    @property
    def can_log(self) -> bool:
        """May add work (the "log" writes of PLAN D6): a "write" or a "log" token."""
        return self.user is not None and bool({"write", "log"} & self.scopes)

    @property
    def log_only(self) -> bool:
        """A token with the "log" scope and without "write"."""
        return "log" in self.scopes and "write" not in self.scopes

    @property
    def project_ids(self) -> list[str] | None:
        """The projects this token is limited to (None = every project of the user)."""
        if self.token is None or not self.token.project_ids:
            return None
        return list(self.token.project_ids)

    def allows_project(self, project_id: str) -> bool:
        ids = self.project_ids
        return ids is None or project_id in ids

    @property
    def is_paused(self) -> bool:
        """The agent of this token was paused by its owner (PLAN A10)."""
        return self.agent is not None and getattr(self.agent, "paused_at", None) is not None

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


def session_cookie_name() -> str:
    """`__Host-cairn_session` when cookies are Secure (https), else `cairn_session`."""
    return SECURE_SESSION_COOKIE if get_settings().secure_cookies else SESSION_COOKIE


def session_cookie_value(request: Request) -> str | None:
    """The raw session token of the request (either cookie name), or None."""
    for name in SESSION_COOKIES:
        value = request.cookies.get(name)
        if value:
            return value
    return None


def set_session_cookie(response: Response, raw: str) -> None:
    settings = get_settings()
    secure = settings.secure_cookies
    response.set_cookie(
        SECURE_SESSION_COOKIE if secure else SESSION_COOKIE,
        raw,
        max_age=settings.session_days * 86400,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(SECURE_SESSION_COOKIE, path="/", secure=True, httponly=True)


def delete_session(db: Session, raw: str) -> None:
    row = db.scalar(select(UserSession).where(UserSession.token_hash == sha256_hex(raw)))
    if row is not None:
        db.delete(row)


def _aware(ts: datetime | None) -> datetime | None:
    if ts is None:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def session_row(db: Session, raw: str) -> UserSession | None:
    """The live session of a raw cookie value (not expired), else None."""
    row = db.scalar(select(UserSession).where(UserSession.token_hash == sha256_hex(raw)))
    if row is None or _aware(row.expires_at) < utcnow():
        return None
    return row


def user_for_session(db: Session, raw: str) -> User | None:
    """The user of a live session. None for an expired session or a disabled user."""
    row = session_row(db, raw)
    if row is None or row.user.disabled_at is not None:
        return None
    return row.user


# A session is extended (sliding expiry) at most once in this time.
SESSION_RENEW_AFTER = timedelta(days=1)


def session_needs_renewal(row: UserSession) -> bool:
    days = get_settings().session_days
    left = _aware(row.expires_at) - utcnow()
    return left < timedelta(days=days) - SESSION_RENEW_AFTER


def renew_session(row: UserSession, *, separate: bool) -> None:
    """Move the expiry to now + session_days. `separate`: in its own short write transaction
    (read requests), else on the row (saved when the caller commits)."""
    new_exp = utcnow() + timedelta(days=get_settings().session_days)
    if not separate:
        row.expires_at = new_exp
        return
    from sqlalchemy import update

    from cairn.db import SessionLocal, begin_write

    try:
        with SessionLocal() as s:
            begin_write(s)
            s.execute(
                update(UserSession).where(UserSession.id == row.id).values(expires_at=new_exp)
            )
            s.commit()
    except Exception:  # noqa: BLE001 - a missed renewal is harmless
        return


def purge_expired_sessions(db: Session) -> int:
    """Delete expired sessions (and sessions of disabled users). Returns how many."""
    from sqlalchemy import delete

    disabled = select(User.id).where(User.disabled_at.is_not(None))
    res = db.execute(
        delete(UserSession).where(
            (UserSession.expires_at < utcnow()) | UserSession.user_id.in_(disabled)
        )
    )
    return int(res.rowcount or 0)


# --------------------------------------------------------------------------- API tokens


def normalize_token_scopes(scopes: list[str] | tuple[str, ...] | set[str]) -> list[str]:
    """Clean scopes: always "read"; "write" includes "log", so it is not stored twice."""
    clean = {s for s in scopes if s in ("read", "write", "log")}
    if "write" in clean:
        clean.discard("log")
    clean.add("read")
    return sorted(clean)


def create_api_token(
    db: Session,
    user: User,
    name: str,
    scopes: list[str] | tuple[str, ...] = ("read", "write"),
    agent: Agent | None = None,
    *,
    project_ids: list[str] | None = None,
    expires_at: datetime | None = None,
) -> tuple[ApiToken, str]:
    """Create an API token. Returns (row, raw_token). Show raw_token to the user once only.

    project_ids: limit the token to these projects (None or [] = all projects of the user).
    expires_at: the token stops working then (None = never).
    """
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    row = ApiToken(
        user_id=user.id,
        agent_id=agent.id if agent else None,
        name=name,
        token_hash=sha256_hex(raw),
        prefix=raw[:12],
        scopes=normalize_token_scopes(scopes),
        project_ids=list(project_ids) if project_ids else None,
        expires_at=expires_at,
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
    if tok is None or not token_usable(tok):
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


def token_usable(tok: ApiToken) -> bool:
    """Not revoked, not expired, and its user is not disabled."""
    if tok.revoked_at is not None:
        return False
    exp = _aware(tok.expires_at)
    if exp is not None and exp <= utcnow():
        return False
    return tok.user is not None and tok.user.disabled_at is None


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


DISABLED_MESSAGE = "This account is turned off. Ask an admin."
TOKEN_REFUSED_MESSAGE = "Invalid, expired or revoked API token"


def _agent_write_limit(request: Request, actor: Actor) -> None:
    """The per-token agent write limits (30 a minute, 500 a day) for REST too, like MCP: an
    agent that works through the CLI or a shell gets the same limit as over MCP. People's
    browser sessions and tokens without an agent are not limited here. Run capture of
    `cairn run` (a Slurm sweep) is never refused per minute (agent_safety.rest_write_kind)."""
    from cairn import agent_safety as safety

    wait = safety.check_rest_write(
        actor.token.id,  # type: ignore[union-attr]
        request.method,
        request.url.path,
    )
    if wait:
        retry = re.search(r"in (\d+) s", wait)
        raise HTTPException(429, wait, headers={"Retry-After": retry.group(1)} if retry else None)


# Run files (POST .../runs/<id>/attachments, and signed upload URLs to a run): not counted by
# the agent write limit (a sweep sends many), but limited per person like other uploads, with
# a larger bucket, so a looping agent cannot fill the project's storage quota in minutes.
RUN_FILE_LIMIT = (600, 3600)  # (count, seconds)
_RUN_FILE_PATH = re.compile(r"^/api/projects/[^/]+/runs/[^/]+/attachments/?$")


def check_upload_limit(request: Request, kind: str, user_id: str | None) -> None:
    """429 when the person (`u:<user id>`) is over the `kind` upload limit ("upload" or
    "run_file") of this app's rate limiter."""
    from cairn.ratelimit import Limit, RateLimited, limiter_of, message

    if not user_id:
        return
    lim = limiter_of(request.app)
    if kind == "run_file":
        lim.limits.setdefault("run_file", Limit(*RUN_FILE_LIMIT))
    try:
        lim.check(kind, f"u:{user_id}")
    except RateLimited as e:
        raise HTTPException(
            429, message(e.retry_after), headers={"Retry-After": str(int(e.retry_after) + 1)}
        ) from None


def _run_file_limit(request: Request, actor: Actor) -> None:
    if request.method == "POST" and _RUN_FILE_PATH.match(request.url.path):
        check_upload_limit(request, "run_file", actor.user_id)


def current_actor(request: Request, db: Session = Depends(get_db)) -> Actor:
    """FastAPI dependency. Never fails for anonymous visitors; fails 401 on a bad bearer token
    and on the session of a disabled account.

    Sessions slide: a session used more than a day after its last renewal gets the full
    `session_days` again (app.py then sends the cookie again)."""
    read = request.method in ("GET", "HEAD", "OPTIONS")
    raw = bearer_from_header(request.headers.get("authorization"))
    if raw is not None:
        # Write requests already hold the write transaction: touch in it. Reads: separate txn.
        actor = actor_for_token(db, raw, touch="separate" if read else "session")
        if actor is None:
            raise HTTPException(401, TOKEN_REFUSED_MESSAGE)
        if not read and actor.agent_id is not None and actor.token is not None:
            _agent_write_limit(request, actor)
        if not read:
            _run_file_limit(request, actor)
        return actor
    cookie = session_cookie_value(request)
    if cookie:
        row = session_row(db, cookie)
        if row is not None:
            if row.user.disabled_at is not None:
                raise HTTPException(401, DISABLED_MESSAGE)
            if session_needs_renewal(row):
                renew_session(row, separate=read)
                request.state.renew_session_cookie = cookie
            actor = Actor(user=row.user, agent=None, scopes=FULL_SCOPES)
            if not read:
                _run_file_limit(request, actor)
            return actor
    return Actor(user=None, agent=None, scopes=ANONYMOUS_SCOPES)


def require_user(actor: Actor = Depends(current_actor)) -> Actor:
    """Dependency: any logged-in actor (user or agent token)."""
    if actor.is_anonymous:
        raise HTTPException(401, "Please log in")
    return actor


def require_writer(actor: Actor = Depends(require_user)) -> Actor:
    """Dependency: logged-in actor whose token allows writes."""
    if "write" not in actor.scopes:
        if "log" in actor.scopes:
            raise HTTPException(
                403, "This token can only log work. Ask its owner for a token with full access."
            )
        raise HTTPException(403, "This token is read-only")
    if actor.is_paused:
        raise HTTPException(403, "This agent is paused by its owner.")
    return actor
