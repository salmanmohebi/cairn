"""Folder watcher (SPEC-V2 S.3): picks up files that people change outside Cairn.

Runs in the app lifespan when CAIRN_VAULT_WATCH is on. For each batch of changes (watchfiles
already groups them) it calls `ingest_path` per file, one write transaction per project, behind
the write gate. Files Cairn wrote itself are skipped (their sha256 matches `vault_files`).
`.obsidian/`, `.trash/`, `.git/` and `.cairn/` are ignored. A bad file never stops the watcher.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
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


BUSY_PATH = ".git"  # the Vault health entry while git is busy in the folder

# A removed file is applied only after this many seconds (SPEC-V2 S.5.14 "delete delay"): a
# rename, a git checkout or a sync tool often removes a file and writes it again at once.
DELETE_DELAY = 2.0
# Deletions applied in this window count together for the mass-delete guard, so a script that
# removes files one by one is caught like one big delete.
DELETE_WINDOW = 120.0

_lock = threading.Lock()
_pending: dict[str, dict[str, float]] = {}  # slug -> {path: when it was first seen missing}
_recent: dict[str, list[float]] = {}  # slug -> times of deletions applied lately


def reset() -> None:
    """Forget pending deletions (tests)."""
    with _lock:
        _pending.clear()
        _recent.clear()


def pending_deletes(slug: str) -> set[str]:
    with _lock:
        return set(_pending.get(slug, {}))


def apply_changes(root: Path, paths: set[str], now: float | None = None) -> int:
    """Ingest changed files (absolute paths under `root`). Returns how many changed the DB.

    New and changed files are read at once. A removed file is applied after DELETE_DELAY, and
    only when not too many files are gone at once (the mass-delete guard of reconcile: more
    than 20 files, or more than 10%); else Cairn keeps the items and shows a problem on Vault
    health until the files come back or a person runs a rebuild. Call it with an empty set to
    apply the deletions that are due."""
    from sqlalchemy import func, select

    from cairn.db import session_scope
    from cairn.models import Project, VaultFile
    from cairn.vault import reader

    now = time.monotonic() if now is None else now
    by_slug: dict[str, set[str]] = {}
    for p in paths:
        try:
            rel = Path(p).resolve().relative_to(root)
        except ValueError:
            continue
        if len(rel.parts) < 2 or rel.parts[0].startswith("."):
            continue
        by_slug.setdefault(rel.parts[0], set()).add(Path(*rel.parts[1:]).as_posix())
    with _lock:
        for slug in _pending:
            by_slug.setdefault(slug, set())
    n = 0
    for slug, rels in by_slug.items():
        try:
            with session_scope(write=True) as db:
                project = db.scalar(select(Project).where(Project.slug == slug))
                if project is None:
                    with _lock:
                        _pending.pop(slug, None)
                    continue
                pdir = engine.project_dir(slug)
                from cairn.vault import gitops

                why = gitops.busy(pdir)
                if why is not None:
                    # S.5.14: never read a folder in the middle of a merge or on an old version
                    reader.set_problem(db, project, BUSY_PATH, why)
                    continue
                reader.clear_problem(db, project, BUSY_PATH)
                for rel in sorted(rels):
                    if reader.ignored(rel) or (pdir / rel).is_dir():
                        # a folder event (a new or changed folder) is not a file change: its
                        # files come as their own events
                        continue
                    if (pdir / rel).exists():
                        with _lock:
                            _pending.get(slug, {}).pop(rel, None)
                        result = reader.ingest_path(db, project, rel)
                        if result is not None:
                            n += 1
                            _after_hand_save(project, pdir, rel, result)
                    else:
                        with _lock:
                            _pending.setdefault(slug, {}).setdefault(rel, now)
                n += _apply_deletes(db, project, pdir, now, reader, VaultFile, func, select)
        except Exception:  # noqa: BLE001 - never stop watching
            log.exception("vault: could not apply file changes in %s", slug)
    return n


def _after_hand_save(project, pdir: Path, rel: str, result: dict) -> None:  # noqa: ANN001
    """A person saved `rel` (the watcher read it). Cairn waits HAND_QUIET_SECONDS before it
    writes the file (S.0.6). A hand-made item file gets its `id` and `number` then, so a rename,
    a copy or a rebuild keeps the same item."""
    from cairn.vault import registry
    from cairn.vault.fmt import parse_file

    try:
        text = (pdir / rel).read_text("utf-8")
    except (OSError, UnicodeDecodeError):
        return
    engine.note_hand_save(project.id, rel, text)
    et, eid = result.get("type"), result.get("id")
    if not et or not eid or result.get("action") not in ("created", "edited"):
        return
    if not rel.endswith(".md"):
        return  # a board's .canvas is JSON; its `id:` lives in boards/<slug>.md
    ser = registry.get_serializer(et)
    if ser is None:
        return
    try:
        fm, _body = parse_file(text)
    except ValueError:
        return
    missing_number = bool(ser.options.get("numbered")) and fm.get("number") is None
    if str(fm.get("id") or "") != eid or missing_number:
        # only `id:` / `number:` are added later; the person's text is not rewritten
        engine.defer_stamp(project.id, rel, et, eid)


def _apply_deletes(db, project, pdir, now, reader, VaultFile, func, select) -> int:  # noqa: ANN001, N803
    slug = project.slug
    with _lock:
        pending = dict(_pending.get(slug, {}))
    if not pending:
        return 0
    rows = list(
        db.execute(
            select(VaultFile.path, VaultFile.entity_type, VaultFile.entity_id).where(
                VaultFile.project_id == project.id
            )
        )
    )
    known = {r[0]: (r[1], r[2]) for r in rows}
    lives: dict[tuple[str, str], list[str]] = {}
    for path, et, eid in rows:
        if et and eid:
            lives.setdefault((et, eid), []).append(path)
    missing = {rel: t for rel, t in pending.items() if not (pdir / rel).exists() and rel in known}
    # a renamed or moved file: its item lives on in another file, nothing is deleted
    moved = [
        rel
        for rel in missing
        if known[rel][0]
        and known[rel][1]
        and any(o != rel and (pdir / o).exists() for o in lives.get(known[rel], []))
    ]
    n = 0
    for rel in moved:
        missing.pop(rel, None)
        with _lock:
            _pending.get(slug, {}).pop(rel, None)
        if reader.ingest_path(db, project, rel) is not None:
            n += 1
    with _lock:  # files that came back, or that Cairn does not know: nothing to do
        slot = _pending.get(slug, {})
        for rel in list(slot):
            if rel not in missing:
                slot.pop(rel, None)
        recent = [t for t in _recent.get(slug, []) if now - t < DELETE_WINDOW]
        _recent[slug] = recent
    if not missing:
        reader.clear_problem(db, project, reader.MASS_DELETE_PATH)
        return n
    total = (
        db.scalar(
            select(func.count()).select_from(VaultFile).where(VaultFile.project_id == project.id)
        )
        or 0
    )
    count = len(missing) + len(recent)
    too_many = count > reader.MASS_DELETE_FILES or (
        count >= reader.MASS_DELETE_MIN and count > reader.MASS_DELETE_SHARE * max(1, total)
    )
    if too_many:
        names = sorted(missing)
        reader.set_problem(
            db,
            project,
            reader.MASS_DELETE_PATH,
            f"{len(missing)} files of this project were removed from the folder in a short "
            f"time (for example {', '.join(names[:3])}). Cairn did not delete their items. Put "
            "the files back, or run `cairn vault rebuild` (Settings → Project folder → Rebuild "
            "index) to make the app match the folder.",
        )
        return n
    for rel, t in sorted(missing.items()):
        if now - t < DELETE_DELAY:
            continue
        with _lock:
            _pending.get(slug, {}).pop(rel, None)
            _recent.setdefault(slug, []).append(now)
        if reader.ingest_path(db, project, rel) is not None:
            n += 1
    return n


async def watch(settings: Settings, stop: asyncio.Event) -> None:
    from watchfiles import awatch

    from cairn.db import write_gate

    root = engine.vault_root(settings)
    root.mkdir(parents=True, exist_ok=True)
    async for changes in awatch(
        root,
        stop_event=stop,
        watch_filter=_filter,
        recursive=True,
        rust_timeout=1000,
        yield_on_timeout=True,  # an empty batch every second applies the deletions that are due
    ):
        paths = {p for _c, p in changes}
        if not paths and not any(_pending.values()) and not engine.has_waiting():
            continue
        try:
            async with write_gate():
                if paths or any(_pending.values()):
                    await run_in_threadpool(apply_changes, root, paths)
                if engine.has_waiting():
                    await run_in_threadpool(engine.flush_deferred)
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
