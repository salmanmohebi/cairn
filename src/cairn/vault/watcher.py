"""Folder watcher (SPEC-V2 S.3): picks up files that people change outside Cairn.

Runs in the app lifespan when CAIRN_VAULT_WATCH is on. For each batch of changes (watchfiles
already groups them) it calls `ingest_path` per file, one write transaction per project, behind
the write gate. Files Cairn wrote itself are skipped (their sha256 matches `vault_files`).
`.obsidian/`, `.trash/`, `.git/` and `.cairn/` are ignored. A bad file never stops the watcher.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from starlette.concurrency import run_in_threadpool

from cairn.config import Settings
from cairn.vault import engine

log = logging.getLogger(__name__)


def _filter(_change: object, path: str) -> bool:
    parts = Path(path).parts
    return not any(p in engine.IGNORED_DIRS for p in parts) and not Path(path).name.startswith(
        ".cairn-"
    )


def apply_changes(root: Path, paths: set[str]) -> int:
    """Ingest changed files (absolute paths under `root`). Returns how many changed the DB."""
    from sqlalchemy import select

    from cairn.db import session_scope
    from cairn.models import Project
    from cairn.vault import reader

    by_slug: dict[str, set[str]] = {}
    for p in paths:
        try:
            rel = Path(p).resolve().relative_to(root)
        except ValueError:
            continue
        if len(rel.parts) < 2 or rel.parts[0].startswith("."):
            continue
        by_slug.setdefault(rel.parts[0], set()).add(Path(*rel.parts[1:]).as_posix())
    n = 0
    for slug, rels in by_slug.items():
        try:
            with session_scope(write=True) as db:
                project = db.scalar(select(Project).where(Project.slug == slug))
                if project is None:
                    continue
                pdir = engine.project_dir(slug)
                # new and changed files first, so a rename (new + deleted) keeps the item
                for rel in sorted(rels, key=lambda r: (not (pdir / r).exists(), r)):
                    if reader.ignored(rel):
                        continue
                    if reader.ingest_path(db, project, rel) is not None:
                        n += 1
        except Exception:  # noqa: BLE001 - never stop watching
            log.exception("vault: could not apply file changes in %s", slug)
    return n


async def watch(settings: Settings, stop: asyncio.Event) -> None:
    from watchfiles import awatch

    from cairn.db import write_gate

    root = engine.vault_root(settings)
    root.mkdir(parents=True, exist_ok=True)
    async for changes in awatch(root, stop_event=stop, watch_filter=_filter, recursive=True):
        paths = {p for _c, p in changes}
        try:
            async with write_gate():
                await run_in_threadpool(apply_changes, root, paths)
        except Exception:  # noqa: BLE001
            log.exception("vault: watcher batch failed")


# How often the whole folder is compared with the index while the server runs (SPEC-V2 S.5.14):
# catches changes the watcher missed (a sleeping laptop, a sync tool, a full event queue).
RECONCILE_SECONDS = 300.0


async def reconcile_loop(stop: asyncio.Event) -> None:
    from cairn.db import write_gate
    from cairn.vault import reader

    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=RECONCILE_SECONDS)
            return
        except TimeoutError:
            pass
        try:
            async with write_gate():
                await run_in_threadpool(reader.reconcile_all)
        except Exception:  # noqa: BLE001
            log.exception("vault: reconcile failed")
