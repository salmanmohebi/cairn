"""Vault engine (module S): DB -> files on commit, files -> DB on change, git auto-commit.

Foundation stub: the names below are the contract other code calls. Module S implements them.

- install_hooks(session_factory): install the SQLAlchemy session hooks (before_commit: write the
  changed entities' files atomically, append events to .cairn/events.jsonl, update vault_files).
  Called by cairn.db.init_engine for every engine; must be idempotent.
- flush_commits(project_id=None): run pending debounced git commits now (tests call it).
- ingest_path(db, project, path): read one changed/new/deleted file and update the DB.
- project_dir(slug): the folder of a project.
- lifespan(settings): async context manager run in the app lifespan (watcher + git committer).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from cairn.config import Settings, get_settings


def vault_root(settings: Settings | None = None) -> Path:
    """CAIRN_VAULT_DIR as an absolute path."""
    return Path((settings or get_settings()).vault_dir).expanduser().resolve()


def project_dir(slug: str, settings: Settings | None = None) -> Path:
    """<CAIRN_VAULT_DIR>/<project-slug>."""
    return vault_root(settings) / slug


def install_hooks(session_factory: sessionmaker) -> None:
    """Install the write-path hooks on `session_factory`. Foundation: no-op."""
    return None


def flush_commits(project_id: str | None = None) -> None:
    """Make the pending git commits now (one project, or all). Foundation: no-op."""
    return None


def ingest_path(db: Session, project: Any, path: str) -> Any:
    """Apply one file change (path relative to the project folder) to the DB. Foundation: no-op."""
    return None


@asynccontextmanager
async def lifespan(settings: Settings) -> AsyncIterator[None]:
    """Background work for the app lifespan: folder watcher (CAIRN_VAULT_WATCH) and the git
    committer. Foundation: nothing runs."""
    yield
