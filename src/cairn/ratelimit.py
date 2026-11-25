"""Simple in-memory rate limits (PLAN A6).

One token bucket per (kind, key). The key is the user id of a logged-in person (or agent token),
else the client IP (correct behind Caddy thanks to `uvicorn --proxy-headers`). Share-link
password tries and guest comments use (link, IP).

Two ways to use it:
- `RateLimitMiddleware` (installed by app.py) checks the routes in `ROUTE_RULES` before the
  route runs. Routers do not need to change.
- `rate_limit("kind")` is a FastAPI dependency for new routes:
  `@router.post(..., dependencies=[Depends(rate_limit("upload"))])`.

A refused request gets 429 with "Too many requests. Try again in N s." and a Retry-After header.

The state is per process and per app (app.state.rate_limiter), so tests get a fresh limiter with
each app. Tests change limits with `app.state.rate_limiter.set_limit("search", 2, 60)`.
Cairn runs exactly one worker (PLAN D3), so in-memory state is enough.
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, Request
from starlette.responses import JSONResponse

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Limit:
    """`count` requests per `window_s` seconds (a bucket of `count` that refills over the
    window)."""

    count: int
    window_s: float


# kind -> limit. Keep the numbers in one place (PLAN A6).
DEFAULT_LIMITS: dict[str, Limit] = {
    "register": Limit(5, 3600),  # per IP
    "register_invite": Limit(30, 3600),  # per IP; sign-up with an invite link
    "project_create": Limit(10, 86400),  # per user
    "token_create": Limit(20, 86400),  # agents and tokens, per user
    "upload": Limit(60, 3600),
    "comment": Limit(120, 3600),  # comments, discussion posts, new discussions
    "search": Limit(60, 60),
    "fetch": Limit(30, 3600),  # paper metadata lookup and radar runs (outgoing requests)
    "share_password": Limit(10, 900),  # per (share link, IP)
    "guest_comment": Limit(10, 900),  # per (share link, IP)
    "export": Limit(10, 3600),  # export.zip
}


class RateLimited(Exception):
    def __init__(self, retry_after: float):
        super().__init__(f"retry after {retry_after:.0f}s")
        self.retry_after = retry_after


def message(retry_after: float) -> str:
    return f"Too many requests. Try again in {max(1, math.ceil(retry_after))} s."


class RateLimiter:
    """Token buckets in memory. Thread-safe."""

    MAX_KEYS = 50_000

    def __init__(self, limits: dict[str, Limit] | None = None, enabled: bool = True) -> None:
        self.limits: dict[str, Limit] = dict(limits or DEFAULT_LIMITS)
        self.enabled = enabled
        # (kind, key) -> (tokens, last refill time)
        self._buckets: dict[tuple[str, str], tuple[float, float]] = {}
        self._lock = threading.Lock()

    def set_limit(self, kind: str, count: int, window_s: float) -> None:
        with self._lock:
            self.limits[kind] = Limit(count, window_s)
            for k in [k for k in self._buckets if k[0] == kind]:
                del self._buckets[k]

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()

    def hit(self, kind: str, key: str, cost: float = 1.0) -> float | None:
        """Take one request from the bucket. None when allowed, else the seconds to wait."""
        limit = self.limits.get(kind)
        if not self.enabled or limit is None or limit.count <= 0:
            return None
        rate = limit.count / limit.window_s  # tokens per second
        now = time.monotonic()
        with self._lock:
            if len(self._buckets) > self.MAX_KEYS:
                self._prune(now)
            tokens, last = self._buckets.get((kind, key), (float(limit.count), now))
            tokens = min(float(limit.count), tokens + (now - last) * rate)
            if tokens < cost:
                self._buckets[(kind, key)] = (tokens, now)
                return (cost - tokens) / rate
            self._buckets[(kind, key)] = (tokens - cost, now)
            return None

    def check(self, kind: str, key: str) -> None:
        """Raise RateLimited when the bucket is empty."""
        wait = self.hit(kind, key)
        if wait is not None:
            log.warning("rate limit %s reached for %s", kind, _short(key))
            raise RateLimited(wait)

    def _prune(self, now: float) -> None:
        """Drop buckets that are full again (they hold no information)."""
        for (kind, key), (tokens, last) in list(self._buckets.items()):
            limit = self.limits.get(kind)
            if limit is None or tokens + (now - last) * limit.count / limit.window_s >= limit.count:
                del self._buckets[(kind, key)]


def _short(key: str) -> str:
    """Keys hold IPs or user ids; never log share tokens in full."""
    return key if len(key) <= 48 else key[:12] + "…"


def client_ip(scope_or_request: Any) -> str:
    client = getattr(scope_or_request, "client", None)
    if client is None and isinstance(scope_or_request, dict):
        client = scope_or_request.get("client")
    if client is None:
        return "unknown"
    host = client[0] if isinstance(client, (tuple, list)) else getattr(client, "host", None)
    return str(host or "unknown")


def limiter_of(app: Any) -> RateLimiter:
    state = app.state
    lim = getattr(state, "rate_limiter", None)
    if lim is None:
        lim = state.rate_limiter = RateLimiter()
    return lim


# --------------------------------------------------------------------------- who is asking


def actor_key(request: Request) -> str:
    """The bucket key: `u:<user id>` for a logged-in person or token, else `ip:<address>`.
    Does a small DB lookup (session or token hash); a bad credential counts by IP."""
    from sqlalchemy import select

    from cairn.auth import TOKEN_PREFIX, bearer_from_header, session_cookie_value, sha256_hex
    from cairn.db import SessionLocal
    from cairn.models.core import ApiToken, UserSession

    raw = bearer_from_header(request.headers.get("authorization"))
    cookie = session_cookie_value(request)
    user_id: str | None = None
    if raw or cookie:
        try:
            with SessionLocal() as db:
                if raw and raw.startswith(TOKEN_PREFIX):
                    user_id = db.scalar(
                        select(ApiToken.user_id).where(ApiToken.token_hash == sha256_hex(raw))
                    )
                elif cookie:
                    user_id = db.scalar(
                        select(UserSession.user_id).where(
                            UserSession.token_hash == sha256_hex(cookie)
                        )
                    )
        except Exception:  # noqa: BLE001 - never fail a request because of the limiter
            user_id = None
    return f"u:{user_id}" if user_id else f"ip:{client_ip(request)}"


def rate_limit(kind: str, *, by: str = "actor"):  # noqa: ANN201
    """FastAPI dependency: 429 when `kind` is over its limit for this user (or IP).

    by: "actor" (user id, else IP) or "ip".
    """

    def dep(request: Request) -> None:
        key = client_ip(request) if by == "ip" else actor_key(request)
        try:
            limiter_of(request.app).check(kind, key)
        except RateLimited as e:
            raise HTTPException(
                429, message(e.retry_after), headers={"Retry-After": str(math.ceil(e.retry_after))}
            ) from None

    dep.__name__ = f"rate_limit_{kind}"
    return dep


# --------------------------------------------------------------------------- route rules

_SLUG = r"[^/]+"


@dataclass(frozen=True)
class RouteRule:
    methods: frozenset[str]
    pattern: re.Pattern[str]
    kind: str
    by: str = "actor"  # "actor" | "ip" | "link_ip" (first group of the pattern + IP)


def _rule(methods: str, pattern: str, kind: str, by: str = "actor") -> RouteRule:
    return RouteRule(frozenset(methods.split(",")), re.compile("^" + pattern + "$"), kind, by)


# The routes that are limited, and how. First match wins.
ROUTE_RULES: tuple[RouteRule, ...] = (
    _rule("POST", r"/api/auth/register", "register", "ip"),
    # the invite is the permission already: a lab behind one address can join together
    _rule("POST", r"/api/auth/register-invite", "register_invite", "ip"),
    _rule("POST", r"/api/projects", "project_create"),
    _rule("POST", r"/api/projects/import-folder", "project_create"),
    _rule("POST", r"/api/agents", "token_create"),
    _rule("POST", r"/api/tokens", "token_create"),
    _rule("POST", rf"/api/agents/{_SLUG}/tokens", "token_create"),
    _rule("POST", rf"/api/projects/{_SLUG}/attachments", "upload"),
    _rule("POST", rf"/api/projects/{_SLUG}/files/upload", "upload"),
    _rule("POST", rf"/api/projects/{_SLUG}/comments", "comment"),
    _rule("POST", rf"/api/projects/{_SLUG}/threads", "comment"),
    _rule("POST", rf"/api/projects/{_SLUG}/threads/{_SLUG}/posts", "comment"),
    _rule("POST", rf"/api/projects/{_SLUG}/feed", "comment"),
    _rule("GET", rf"/api/projects/{_SLUG}/search", "search"),
    _rule("GET", r"/api/search", "search"),
    _rule("GET", rf"/api/projects/{_SLUG}/papers/lookup", "fetch"),
    _rule("POST", rf"/api/projects/{_SLUG}/radar/{_SLUG}/run", "fetch"),
    _rule("POST", r"/api/share/([^/]+)/unlock", "share_password", "link_ip"),
    _rule("POST", r"/api/share/([^/]+)/comments", "guest_comment", "link_ip"),
    _rule("GET,HEAD", rf"/api/projects/{_SLUG}/export\.zip", "export"),
    _rule("POST", rf"/api/projects/{_SLUG}/vault/export", "export"),
)


def match_rule(method: str, path: str) -> tuple[RouteRule, re.Match[str]] | None:
    for rule in ROUTE_RULES:
        if method in rule.methods:
            m = rule.pattern.match(path)
            if m is not None:
                return rule, m
    return None


class RateLimitMiddleware:
    """ASGI middleware: apply ROUTE_RULES before the route runs (pure ASGI, so streaming
    responses are not touched)."""

    def __init__(self, app: Any, fastapi_app: Any):
        self.app = app
        self.fastapi_app = fastapi_app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        found = match_rule(scope.get("method", "GET"), scope.get("path", ""))
        if found is None:
            await self.app(scope, receive, send)
            return
        rule, m = found
        limiter = limiter_of(self.fastapi_app)
        if not limiter.enabled or rule.kind not in limiter.limits:
            await self.app(scope, receive, send)
            return
        ip = client_ip(scope)
        if rule.by == "ip":
            key = f"ip:{ip}"
        elif rule.by == "link_ip":
            key = f"link:{m.group(1)}|ip:{ip}"
        else:
            from starlette.concurrency import run_in_threadpool

            key = await run_in_threadpool(actor_key, Request(scope))
        try:
            limiter.check(rule.kind, key)
        except RateLimited as e:
            response = JSONResponse(
                {"detail": message(e.retry_after)},
                status_code=429,
                headers={"Retry-After": str(math.ceil(e.retry_after))},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
