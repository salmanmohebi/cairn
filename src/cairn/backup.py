"""Backups of a Cairn server: the database, the attachments and the project folders.

    python -m cairn.backup run /backups            # one backup, keep the last 14
    python -m cairn.backup run /backups --keep 30
    python -m cairn.backup list /backups
    python -m cairn.backup restore /backups/cairn-backup-20261118T020000Z   # server stopped
    python -m cairn.backup loop /backups --every-hours 24                   # the compose service

One backup is one folder `cairn-backup-<UTC time>/` with:

- `cairn.db`: a copy of the SQLite database made with `VACUUM INTO` (safe while the server runs,
  also in WAL mode), checked with `PRAGMA integrity_check`;
- `attachments.tar.gz`: the attachments folder (figures, PDFs);
- `vault.tar.gz`: the project folders, with their `.git` history;
- `manifest.json`: what is in the backup, with a SHA-256 for each file.

A backup is first written to a hidden `.partial` folder and renamed when it is complete, so an
interrupted backup never counts as one. Only complete backups are kept or deleted by `keep`.

The backup holds password hashes and the encrypted GitHub/W&B tokens. It does NOT hold
CAIRN_SECRET_KEY: keep that key in a password manager, not next to the backups.

`restore` writes a backup into the paths of the current settings (CAIRN_DATABASE_URL,
CAIRN_ATTACHMENTS_DIR, CAIRN_VAULT_DIR). Stop the server first. It refuses to write over existing
data unless `--force` is given; then the old data is moved aside (`<path>.before-restore-<time>`),
never deleted.

Only SQLite is supported. For Postgres, use pg_dump for the database (see docs/DEPLOY.md).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import shutil
import signal
import sqlite3
import tarfile
import tempfile
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote

import typer

from cairn.config import Settings, get_settings

log = logging.getLogger("cairn.backup")

PREFIX = "cairn-backup-"
FORMAT = 1
DB_FILE = "cairn.db"
ATTACHMENTS_FILE = "attachments.tar.gz"
VAULT_FILE = "vault.tar.gz"
MANIFEST_FILE = "manifest.json"
# a .partial folder older than this is left over from a crashed run and is removed
STALE_PARTIAL_SECONDS = 6 * 3600


class BackupError(RuntimeError):
    """A backup or restore could not be done. The message says why, in plain words."""


# --------------------------------------------------------------------------- helpers


def sqlite_path(database_url: str) -> Path:
    """The file of a sqlite:/// URL. Raises BackupError for other databases."""
    from sqlalchemy.engine import make_url

    url = make_url(database_url)
    if url.get_backend_name() != "sqlite":
        raise BackupError(
            f"Only SQLite databases can be backed up with this command (this server uses "
            f"{url.get_backend_name()}). For Postgres, use pg_dump; see docs/DEPLOY.md."
        )
    if not url.database or url.database == ":memory:":
        raise BackupError("The database is in memory; there is nothing to back up.")
    return Path(url.database).expanduser().resolve()


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _now_stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _connect_existing(path: Path, *, readonly: bool = False) -> sqlite3.Connection:
    """Open an existing SQLite file. Never creates an empty database by mistake."""
    if not path.is_file():
        raise BackupError(f"There is no database file at {path}.")
    mode = "ro" if readonly else "rw"
    conn = sqlite3.connect(f"file:{quote(str(path))}?mode={mode}", uri=True, timeout=60)
    conn.execute("PRAGMA busy_timeout = 60000")
    return conn


def _integrity_check(path: Path) -> None:
    conn = _connect_existing(path, readonly=True)
    try:
        rows = [r[0] for r in conn.execute("PRAGMA integrity_check").fetchall()]
    finally:
        conn.close()
    if rows != ["ok"]:
        raise BackupError(f"The database copy failed the integrity check: {'; '.join(rows[:5])}")


def _db_facts(path: Path) -> dict[str, Any]:
    """Small facts for the manifest (they help to pick the right backup). Never fails."""
    facts: dict[str, Any] = {}
    conn = _connect_existing(path, readonly=True)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "alembic_version" in tables:
            row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
            facts["alembic_revision"] = row[0] if row else None
        for table in ("users", "projects"):
            if table in tables:
                facts[table] = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608
    except sqlite3.Error:
        pass
    finally:
        conn.close()
    return facts


def _copy_database(src: Path, dest: Path) -> None:
    conn = _connect_existing(src)
    try:
        conn.execute("VACUUM INTO ?", (str(dest),))
    except sqlite3.Error as e:
        raise BackupError(f"Could not copy the database: {e}") from e
    finally:
        conn.close()
    _integrity_check(dest)


def _tar_folder(src: Path, dest: Path, arcname: str) -> dict[str, Any]:
    """Write src into dest (tar.gz) under `arcname/`. Files that disappear while the folder is
    read (a git lock file, a replaced temp file) are skipped. Symlinks are stored as links."""
    count = 0
    with tarfile.open(dest, "w:gz", compresslevel=6) as tar:
        root = tarfile.TarInfo(arcname)
        root.type = tarfile.DIRTYPE
        root.mode = 0o755
        root.mtime = int(time.time())
        tar.addfile(root)
        if src.is_dir():
            for dirpath, dirnames, filenames in os.walk(src):
                dirnames.sort()
                rel_dir = Path(dirpath).relative_to(src)
                for name in [*dirnames, *sorted(filenames)]:
                    full = Path(dirpath) / name
                    member = Path(arcname) / rel_dir / name
                    try:
                        if full.is_dir() and not full.is_symlink():
                            tar.add(full, arcname=str(member), recursive=False)
                        elif full.is_symlink() or full.is_file():
                            tar.add(full, arcname=str(member), recursive=False)
                            count += 1
                        # sockets, fifos and devices are skipped
                    except FileNotFoundError:
                        continue
    return {"present": src.is_dir(), "files": count}


def _write_private(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.chmod(0o600)


def list_backups(dest: str | os.PathLike[str]) -> list[Path]:
    """Complete backups in dest (oldest first)."""
    folder = Path(dest)
    if not folder.is_dir():
        return []
    return sorted(
        p
        for p in folder.iterdir()
        if p.is_dir() and p.name.startswith(PREFIX) and (p / MANIFEST_FILE).is_file()
    )


def read_manifest(backup: Path) -> dict[str, Any]:
    try:
        data = json.loads((backup / MANIFEST_FILE).read_text("utf-8"))
    except (OSError, ValueError) as e:
        raise BackupError(f"{backup} has no readable {MANIFEST_FILE}: {e}") from e
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise BackupError(f"{backup} is not a Cairn backup this version can read.")
    return data


def _remove_stale_partials(folder: Path) -> None:
    cutoff = time.time() - STALE_PARTIAL_SECONDS
    for p in folder.glob(f".{PREFIX}*.partial"):
        with contextlib.suppress(OSError):
            if p.stat().st_mtime < cutoff:
                shutil.rmtree(p)


def _prune(folder: Path, keep: int) -> list[Path]:
    backups = list_backups(folder)
    old = backups[:-keep] if keep > 0 else []
    for p in old:
        shutil.rmtree(p, ignore_errors=True)
    return old


# --------------------------------------------------------------------------- backup


def run(dest: str | os.PathLike[str], keep: int = 14, settings: Settings | None = None) -> Path:
    """Make one backup in dest and keep only the last `keep` complete backups.
    Returns the folder of the new backup. Raises BackupError with a plain message."""
    from cairn import __version__

    if keep < 1:
        raise BackupError("keep must be 1 or more.")
    settings = settings or get_settings()
    db_path = sqlite_path(settings.database_url)
    folder = Path(dest).expanduser()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise BackupError(f"Cannot create the backup folder {folder}: {e}") from e
    if not os.access(folder, os.W_OK):
        raise BackupError(f"Cannot write to the backup folder {folder} (check its owner).")
    _remove_stale_partials(folder)

    stamp = _now_stamp()
    name = f"{PREFIX}{stamp}"
    n = 2
    while (folder / name).exists():
        name = f"{PREFIX}{stamp}-{n}"
        n += 1
    work = folder / f".{name}.partial"
    work.mkdir(mode=0o700)
    try:
        started = time.monotonic()
        _copy_database(db_path, work / DB_FILE)
        attachments = _tar_folder(
            Path(settings.attachments_dir).expanduser(), work / ATTACHMENTS_FILE, "attachments"
        )
        vault = _tar_folder(Path(settings.vault_dir).expanduser(), work / VAULT_FILE, "vault")
        manifest: dict[str, Any] = {
            "format": FORMAT,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "cairn_version": __version__,
            "seconds": round(time.monotonic() - started, 2),
            "database": {"file": DB_FILE, "integrity": "ok", **_db_facts(work / DB_FILE)},
            "attachments": {"file": ATTACHMENTS_FILE, **attachments},
            "vault": {"file": VAULT_FILE, **vault},
        }
        for part in ("database", "attachments", "vault"):
            p = work / manifest[part]["file"]
            manifest[part]["bytes"] = p.stat().st_size
            manifest[part]["sha256"] = _sha256(p)
            _write_private(p)
        (work / MANIFEST_FILE).write_text(json.dumps(manifest, indent=2) + "\n", "utf-8")
        _write_private(work / MANIFEST_FILE)
        work.rename(folder / name)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    _prune(folder, keep)
    return folder / name


# --------------------------------------------------------------------------- restore


def _resolve_backup(src: Path) -> Path:
    if (src / MANIFEST_FILE).is_file():
        return src
    backups = list_backups(src)
    if not backups:
        raise BackupError(f"No complete Cairn backup found in {src}.")
    return backups[-1]


def _verify(backup: Path, manifest: dict[str, Any]) -> None:
    for part in ("database", "attachments", "vault"):
        info = manifest.get(part) or {}
        p = backup / str(info.get("file", ""))
        if not p.is_file():
            raise BackupError(f"The backup is missing {info.get('file') or part}.")
        if info.get("sha256") and _sha256(p) != info["sha256"]:
            raise BackupError(f"{p.name} does not match its checksum: the backup is damaged.")


def _has_data(path: Path) -> bool:
    if path.is_file():
        return path.stat().st_size > 0
    if path.is_dir():
        return any(path.iterdir())
    return False


def _move_aside(path: Path, stamp: str) -> Path | None:
    if not path.exists():
        return None
    target = path.with_name(f"{path.name}.before-restore-{stamp}")
    path.rename(target)
    return target


def _sqlite_sidecars(db: Path) -> list[Path]:
    return [db.with_name(db.name + suffix) for suffix in ("-wal", "-shm", "-journal")]


def _extract_folder(archive: Path, arcname: str, target: Path) -> int:
    """Unpack `arcname/` from archive into target (which must not hold data). Uses the tarfile
    "data" filter: no absolute paths, no `..`, no links that leave the folder, no devices."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".{target.name}.restore-", dir=target.parent))
    try:
        with tarfile.open(archive, "r:gz") as tar:
            members = []
            for m in tar.getmembers():
                parts = Path(m.name).parts
                if not parts or parts[0] != arcname:
                    raise BackupError(f"{archive.name} has an unexpected entry: {m.name}")
                members.append(m)
            try:
                tar.extractall(tmp, members=members, filter="data")
            except tarfile.FilterError as e:
                raise BackupError(f"{archive.name} has an unsafe entry: {e}") from e
        unpacked = tmp / arcname
        unpacked.mkdir(exist_ok=True)
        if target.is_dir():
            target.rmdir()  # empty (checked by the caller)
        unpacked.rename(target)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    # lock files of a git command that ran while the backup was made
    for lock in target.glob("**/.git/**/*.lock"):
        with contextlib.suppress(OSError):
            lock.unlink()
    for lock in target.glob("**/.git/*.lock"):
        with contextlib.suppress(OSError):
            lock.unlink()
    return sum(1 for p in target.rglob("*") if p.is_file())


def restore(
    src: str | os.PathLike[str], settings: Settings | None = None, force: bool = False
) -> dict[str, Any]:
    """Restore a backup (a backup folder, or a folder of backups: then the newest one) into the
    database, attachments and vault paths of the settings. The server must be stopped.

    Without force, refuses when any target already holds data. With force, existing data is
    moved aside to `<path>.before-restore-<time>` (never deleted). Returns a summary."""
    settings = settings or get_settings()
    backup = _resolve_backup(Path(src).expanduser())
    manifest = read_manifest(backup)
    _verify(backup, manifest)

    db_path = sqlite_path(settings.database_url)
    attachments_dir = Path(settings.attachments_dir).expanduser().resolve()
    vault_dir = Path(settings.vault_dir).expanduser().resolve()
    targets = {"database": db_path, "attachments": attachments_dir, "vault": vault_dir}
    busy = [f"{k} ({p})" for k, p in targets.items() if _has_data(p)]
    busy += [f"database ({p})" for p in _sqlite_sidecars(db_path) if p.exists()]
    stamp = _now_stamp()
    moved: list[str] = []
    if busy:
        if not force:
            raise BackupError(
                "These already hold data: " + ", ".join(busy) + ". Stop the server and run "
                "again with --force to move them aside (they are kept, not deleted)."
            )
        for p in [db_path, *_sqlite_sidecars(db_path), attachments_dir, vault_dir]:
            if p.exists() and (p.is_file() or _has_data(p)):
                aside = _move_aside(p, stamp)
                if aside is not None:
                    moved.append(str(aside))
    for p in _sqlite_sidecars(db_path):
        with contextlib.suppress(FileNotFoundError):
            p.unlink()

    # database: copy next to the target, check it, then rename into place
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_db = db_path.with_name(f".{db_path.name}.restore-{stamp}")
    shutil.copyfile(backup / manifest["database"]["file"], tmp_db)
    try:
        _integrity_check(tmp_db)
        _write_private(tmp_db)
        tmp_db.replace(db_path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            tmp_db.unlink()

    files = {
        "attachments": _extract_folder(
            backup / manifest["attachments"]["file"], "attachments", attachments_dir
        ),
        "vault": _extract_folder(backup / manifest["vault"]["file"], "vault", vault_dir),
    }
    return {
        "backup": str(backup),
        "created_at": manifest.get("created_at"),
        "database": str(db_path),
        "attachments_files": files["attachments"],
        "vault_files": files["vault"],
        "moved_aside": moved,
    }


# --------------------------------------------------------------------------- loop (service)


@contextlib.contextmanager
def _exit_on_sigterm() -> Iterator[None]:
    """As PID 1 in a container, SIGTERM is ignored unless we handle it."""

    def _stop(_signum: int, _frame: Any) -> None:
        raise SystemExit(0)

    old = signal.signal(signal.SIGTERM, _stop)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, old)


def loop(dest: str, keep: int = 14, every_hours: float = 24.0) -> None:
    """Make a backup now and then every `every_hours`. Errors are logged; the loop goes on."""
    with _exit_on_sigterm():
        while True:
            try:
                path = run(dest, keep=keep)
                log.info("backup done: %s", path)
                typer.echo(f"{datetime.now(UTC):%Y-%m-%d %H:%M} backup done: {path}")
            except Exception as e:  # noqa: BLE001 - keep the service alive, report the problem
                log.exception("backup failed")
                typer.secho(
                    f"{datetime.now(UTC):%Y-%m-%d %H:%M} backup FAILED: {e}",
                    fg=typer.colors.RED,
                    err=True,
                )
            time.sleep(max(60.0, every_hours * 3600))


# --------------------------------------------------------------------------- CLI

cli = typer.Typer(help="Back up and restore a Cairn server (SQLite).", no_args_is_help=True)


def _fail(e: BackupError) -> None:
    typer.secho(str(e), fg=typer.colors.RED, err=True)
    raise typer.Exit(1)


@cli.command("run")
def run_cmd(
    dest: Annotated[str, typer.Argument(help="Folder for the backups, e.g. /backups")],
    keep: Annotated[int, typer.Option(help="How many backups to keep")] = 14,
) -> None:
    """Make one backup now (safe while the server runs)."""
    try:
        path = run(dest, keep=keep)
    except BackupError as e:
        _fail(e)
        return
    m = read_manifest(path)
    size = sum(m[k]["bytes"] for k in ("database", "attachments", "vault")) / 1e6
    typer.echo(f"Backup done: {path} ({size:.1f} MB, {m['vault']['files']} vault files).")


@cli.command("list")
def list_cmd(dest: Annotated[str, typer.Argument(help="Folder with the backups")]) -> None:
    """List the complete backups in a folder (oldest first)."""
    backups = list_backups(dest)
    if not backups:
        typer.echo("No backups.")
    for p in backups:
        try:
            m = read_manifest(p)
        except BackupError:
            typer.echo(f"{p.name}  (unreadable manifest)")
            continue
        db = m.get("database", {})
        typer.echo(
            f"{p.name}  {m.get('created_at')}  users={db.get('users', '?')} "
            f"projects={db.get('projects', '?')} vault_files={m.get('vault', {}).get('files')}"
        )


@cli.command("restore")
def restore_cmd(
    src: Annotated[str, typer.Argument(help="A backup folder, or a folder of backups (newest)")],
    force: Annotated[
        bool, typer.Option("--force", help="Move existing data aside instead of stopping")
    ] = False,
) -> None:
    """Restore a backup. Stop the server first."""
    try:
        out = restore(src, force=force)
    except BackupError as e:
        _fail(e)
        return
    typer.echo(
        f"Restored {out['backup']} (made {out['created_at']}): database, "
        f"{out['attachments_files']} attachment files, {out['vault_files']} vault files."
    )
    for p in out["moved_aside"]:
        typer.echo(f"Old data kept at {p} (delete it when the restored server works).")


@cli.command("loop")
def loop_cmd(
    dest: Annotated[str, typer.Argument(help="Folder for the backups")],
    keep: Annotated[int, typer.Option(help="How many backups to keep")] = 14,
    every_hours: Annotated[float, typer.Option(help="Hours between backups")] = 24.0,
) -> None:
    """Make a backup now and then every N hours (for the backup service in docker-compose)."""
    loop(dest, keep=keep, every_hours=every_hours)


if __name__ == "__main__":
    cli()
