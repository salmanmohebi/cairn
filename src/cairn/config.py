"""Settings, read from environment variables with the CAIRN_ prefix (and from .env)."""

from __future__ import annotations

from contextvars import ContextVar, Token
from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CAIRN_", env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./data/cairn.db"
    secret_key: str = "dev-secret-change-me"
    allow_signup: bool = True
    # Public URL of this server, used for links in MCP tool results and the "Connect your agent"
    # page, and https here turns on secure cookies. Empty (the default) = take it from each
    # request (scheme and Host header; behind a proxy, uvicorn --proxy-headers gives the scheme).
    base_url: str = ""
    # Comma-separated list of allowed origins for CORS. Empty = no CORS headers.
    cors: str = ""
    session_days: int = 30
    # How the database schema is prepared on startup:
    #   create_all - SQLAlchemy create_all (default; good for dev and tests)
    #   migrate    - alembic upgrade head, then create_all as a safety net
    #   none       - do nothing
    db_init: Literal["create_all", "migrate", "none"] = "create_all"
    # Folder with the built frontend. Served as an SPA when it exists.
    web_dist: str = "web/dist"
    # Background jobs (literature radar). Off in tests.
    background_jobs: bool = True
    # Literature radar: run saved queries on a schedule (needs background_jobs too).
    radar_enabled: bool = False
    # How often the radar looks for due queries, in seconds (minimum 30).
    radar_tick_seconds: float = 3600.0
    # Attachments: small figures/PDFs on results, ideas, discussions, docs (SPEC intro).
    attachments_enabled: bool = True
    attachments_dir: str = "./data/attachments"
    max_attachment_mb: float = 10.0
    # The largest request body the server reads, in MB (counted while it streams in, so a body
    # without Content-Length is limited too). Imports and attachment uploads have their own,
    # larger limits (the import text limit, and max_attachment_mb).
    max_body_mb: float = 2.0

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors.split(",") if o.strip()]

    @property
    def secure_cookies(self) -> bool:
        """True when cookies must be Secure: the public URL (set, or from the request) is https."""
        return public_base_url(self).startswith("https://")


_override: Settings | None = None


@lru_cache
def _from_env() -> Settings:
    return Settings()


def get_settings() -> Settings:
    """The active settings: the ones given to create_app()/set_settings(), else from env."""
    return _override if _override is not None else _from_env()


def set_settings(settings: Settings | None) -> None:
    """Use these settings everywhere (create_app does this; tests use it)."""
    global _override
    _override = settings


# --------------------------------------------------------------------------- public base URL

# Used when CAIRN_BASE_URL is empty and there is no request (scripts, tests): the dev server.
FALLBACK_BASE_URL = "http://localhost:8810"
_request_base_url: ContextVar[str | None] = ContextVar("cairn_request_base_url", default=None)


def set_request_base_url(url: str | None) -> Token:
    """Remember the base URL of the current request (scheme://host). Returns a reset token."""
    return _request_base_url.set(url.rstrip("/") if url else None)


def reset_request_base_url(token: Token) -> None:
    _request_base_url.reset(token)


def public_base_url(settings: Settings | None = None) -> str:
    """The public URL of this server, without a trailing slash: CAIRN_BASE_URL when it is set,
    else the URL of the current request, else FALLBACK_BASE_URL."""
    configured = (settings or get_settings()).base_url.strip().rstrip("/")
    return configured or _request_base_url.get() or FALLBACK_BASE_URL
