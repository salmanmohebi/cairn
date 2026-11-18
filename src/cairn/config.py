"""Settings, read from environment variables with the CAIRN_ prefix (and from .env)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CAIRN_", env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./data/cairn.db"
    secret_key: str = "dev-secret-change-me"
    allow_signup: bool = True
    base_url: str = "http://localhost:8810"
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

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors.split(",") if o.strip()]

    @property
    def secure_cookies(self) -> bool:
        return self.base_url.startswith("https://")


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
