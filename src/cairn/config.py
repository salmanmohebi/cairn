"""Settings, read from environment variables with the CAIRN_ prefix (and from .env)."""

from __future__ import annotations

from contextvars import ContextVar, Token
from functools import lru_cache
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CAIRN_", env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./data/cairn.db"
    secret_key: str = "dev-secret-change-me"
    # Final round (PLAN D1): "dev" or "production". Production turns on the safe defaults
    # (sign-up closed unless set) and the startup checks (e.g. a strong secret_key).
    env: Literal["dev", "production"] = "dev"
    # Who may create an account: "open" (anyone) or "closed" (only with an invite link; the
    # first user can always register). Not set = "closed" in production, "open" in dev.
    # Read `signup_open` instead of these fields.
    signup_mode: Literal["closed", "open"] | None = None
    # Old name (v1/v2): CAIRN_ALLOW_SIGNUP=false is the same as CAIRN_SIGNUP_MODE=closed. Used only
    # when signup_mode is not set; after startup it always matches signup_mode.
    allow_signup: bool | None = None
    # The previous secret key, while you change keys: sessions and links signed with it still
    # work until they expire. Empty = none.
    secret_key_previous: str = ""
    # The first admin: when no user exists yet, the account with this e-mail becomes admin.
    admin_email: str = ""
    # Storage quotas for attachments and project folders, in MB (0 = no limit).
    max_project_storage_mb: float = 500.0
    max_user_storage_mb: float = 2000.0
    # Text of the /privacy and /terms pages (Markdown). Empty = a plain default text.
    privacy_md: str = ""
    terms_md: str = ""
    # Public URL of this server, used for links in MCP tool results and the "Connect your agent"
    # page, and https here turns on secure cookies. Empty (the default) = take it from each
    # request (scheme and Host header; behind a proxy, uvicorn --proxy-headers gives the scheme).
    base_url: str = ""
    # Comma-separated list of allowed origins for CORS. Empty = no CORS headers.
    cors: str = ""
    session_days: int = 14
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

    # ---- v2 (SPEC-V2)
    # S: project folders ("vault"). One folder per project: <vault_dir>/<project-slug>/.
    vault_dir: str = "./data/vault"
    # S: watch the folders for edits made outside Cairn (off in tests: they call ingest_path).
    vault_watch: bool = True
    # S: keep each project folder in git and auto-commit (off in tests unless a test turns it on).
    vault_git: bool = True
    # S: wait this long after the last write before one git commit for the burst of writes.
    vault_git_commit_seconds: float = 3.0
    # S: push to the project's git remote after every commit. Off: owners use "Push now"
    # (SPEC-V2 S.5.13: auto-push only for a remote that is known to be private).
    vault_auto_push: bool = False
    # S: also allow ssh, file:// and local path remotes. They push with the server's own ssh
    # keys or into its disk, so turn this on only when you trust every project owner.
    vault_local_remotes: bool = False
    # S.5.14: get the team's pushed changes (hand edits in Obsidian) from each project's git
    # remote every this many minutes (0 = off; needs background_jobs). "Pull now" works always.
    vault_pull_minutes: float = 5.0
    # S.5.16: Cairn refuses a vault folder inside iCloud Drive, Dropbox, OneDrive or Google
    # Drive (sync tools and git in one folder break files). Set true only if you know why.
    vault_allow_synced_dir: bool = False
    # K: background sync of connected GitHub repos, in minutes (0 = off; needs background_jobs).
    github_sync_minutes: float = 10.0
    # K: GitHub API base URL (change only for GitHub Enterprise).
    github_api_url: str = "https://api.github.com"
    # O: W&B GraphQL endpoint.
    wandb_api_url: str = "https://api.wandb.ai"
    # L, O: e-mail for invites and the weekly digest. Empty host = no e-mail (copy links instead).
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_tls: bool = True

    @model_validator(mode="after")
    def _resolve_signup(self) -> Settings:
        """Fill signup_mode from the old allow_signup or from env, and keep both in step."""
        if self.signup_mode is None:
            if self.allow_signup is not None:
                self.signup_mode = "open" if self.allow_signup else "closed"
            else:
                self.signup_mode = "closed" if self.env == "production" else "open"
        self.allow_signup = self.signup_mode == "open"
        return self

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def signup_open(self) -> bool:
        """True when anyone may register (the first user may always register). Both fields
        must say "open", so code or tests that set either one to closed close sign-up."""
        return self.signup_mode == "open" and bool(self.allow_signup)

    @property
    def cors_origins(self) -> list[str]:
        # "*" is refused in production and dropped in dev by app.cors_origins (credentials are on)
        return [o.strip() for o in self.cors.split(",") if o.strip()]

    @property
    def smtp_enabled(self) -> bool:
        return bool(self.smtp_host.strip())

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
