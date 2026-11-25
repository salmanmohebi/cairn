"""The local outbox: writes that could not reach Cairn wait here, in the SAME files and folder
as the `cairn` command line tool (cairn/outbox.py in the server package), so `cairn sync` sends
them. This client cannot import that module (it needs Python 3.12 and the server packages), so
this is a small copy of its file format, writer and replay. Keep the two in step.

    ${CAIRN_OUTBOX:-${XDG_CACHE_HOME:-~/.cache}/cairn/outbox}/<project>/<ts>-<id>.json   one call
    .../<project>/<ts>-<id>.blob    the bytes of a file upload
    .../<project>/ids.d/<id>        local:<id> -> server id (one small file per pair)
    .../<project>/ids.json          older map of the same (read only)

One record (one JSON object per file, version 1):
    {"v": 1, "method": "POST", "path": "/api/projects/<slug>/runs", "json": {...},
     "client_key": "...", "local_id": "local:<id>" | null, "server": "https://...",
     "session": "cli-...", "who": "<sha256(token)[:16]>", "project": "<slug>",
     "host": "<short host name>", "created": "<ISO time>",
     "upload": {"field": "file", "name": ..., "content_type": ..., "form": {...},
                "blob": "<ts>-<id>.blob"}}            (only for an upload)

A create that waits gets the id `local:<id>`; later calls that use it wait too and are sent after
it (the replay swaps in the server id). Records never hold the token, only `who`.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ._ids import new_id

LOCAL_ID_RE = re.compile(r"local:[0-9A-HJKMNP-TV-Z]{26}")
VERSION = 1
# a file upload the server refuses for good (wrong type, too large): moved to failed/
UPLOAD_REFUSED = frozenset({400, 413, 415, 422})


def outbox_root() -> Path:
    if os.environ.get("CAIRN_OUTBOX"):
        return Path(os.environ["CAIRN_OUTBOX"]).expanduser()
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "cairn" / "outbox"


def new_local_id() -> str:
    return f"local:{new_id()}"


def token_who(token: str) -> str:
    """A short fingerprint of a token (never the token): who wrote a record."""
    return hashlib.sha256((token or "").strip().encode()).hexdigest()[:16]


def json_safe(value: Any) -> Any:
    """NaN / Infinity floats as the text "nan" / "inf" / "-inf" (JSON has no such numbers)."""
    if isinstance(value, float) and not math.isfinite(value):
        return "nan" if math.isnan(value) else ("inf" if value > 0 else "-inf")
    if isinstance(value, dict):
        return {k: json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    return value


def uses_local_id(path: str, body: Any) -> bool:
    if LOCAL_ID_RE.search(path or ""):
        return True
    if body is None:
        return False
    try:
        return bool(LOCAL_ID_RE.search(json.dumps(body, default=str)))
    except (TypeError, ValueError):
        return False


def _safe_name(project: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", project or "_") or "_"


def _replace_ids(value: Any, ids: dict[str, str]) -> Any:
    if isinstance(value, str):
        return LOCAL_ID_RE.sub(lambda m: ids.get(m.group(0), m.group(0)), value)
    if isinstance(value, list):
        return [_replace_ids(v, ids) for v in value]
    if isinstance(value, dict):
        return {k: _replace_ids(v, ids) for k, v in value.items()}
    return value


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
        fh.flush()
        with contextlib.suppress(OSError):
            os.fsync(fh.fileno())
    os.replace(tmp, path)


@dataclass
class Record:
    file: Path
    data: dict[str, Any]

    @property
    def method(self) -> str:
        return str(self.data.get("method", "POST"))

    @property
    def path(self) -> str:
        return str(self.data.get("path", ""))

    @property
    def label(self) -> str:
        return f"{self.method} {self.path}"


@dataclass
class SyncResult:
    sent: int = 0
    duplicates: int = 0
    parked: int = 0
    other: int = 0  # records of another server or another token (left alone)
    left: int = 0
    error: str | None = None
    stopped_at: str | None = None
    lines: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.error is None


class Outbox:
    """The waiting records of one project."""

    def __init__(self, project: str, root: Path | None = None):
        self.project = project
        self.root = root or outbox_root()
        self.dir = self.root / _safe_name(project)

    # ------------------------------------------------------------------ write

    def add(
        self,
        method: str,
        path: str,
        json_body: Any = None,
        client_key: str | None = None,
        *,
        server: str,
        session: str | None,
        who: str,
        local_id: str | None = None,
        upload: dict[str, Any] | None = None,
    ) -> Path:
        """Write one call to a new file. `upload` = {field, name, content_type, data (bytes),
        form (dict)}: the bytes go to a .blob file next to it."""
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        name = f"{stamp}-{new_id()}"
        rec: dict[str, Any] = {
            "v": VERSION,
            "method": method.upper(),
            "path": path,
            "json": json_safe(json_body),
            "client_key": client_key,
            "local_id": local_id,
            "server": server.rstrip("/"),
            "session": session,
            "who": who,
            "project": self.project,
            "host": socket.gethostname().split(".")[0],
            "created": datetime.now(timezone.utc).isoformat(),
        }
        if upload is not None:
            blob = self.dir / f"{name}.blob"
            _write_atomic(blob, upload["data"])
            rec["upload"] = {
                "field": upload.get("field", "file"),
                "name": upload["name"],
                "content_type": upload.get("content_type") or "application/octet-stream",
                "form": upload.get("form") or {},
                "blob": blob.name,
            }
        out = self.dir / f"{name}.json"
        _write_atomic(out, json.dumps(rec, indent=1, default=str).encode())
        return out

    # ------------------------------------------------------------------ read

    def pending(self) -> list[Record]:
        if not self.dir.is_dir():
            return []
        out: list[Record] = []
        for f in sorted(self.dir.glob("*.json")):
            if f.name == "ids.json":
                continue
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {"broken": True, "method": "?", "path": f.name}
            out.append(Record(f, data))
        return out

    def count(self, server: str | None = None, who: str | None = None) -> int:
        n = 0
        for rec in self.pending():
            if server is not None and (rec.data.get("server") or "") != server.rstrip("/"):
                continue
            if who is not None and rec.data.get("who") and rec.data["who"] != who:
                continue
            n += 1
        return n

    def ids(self) -> dict[str, str]:
        out: dict[str, str] = {}
        try:
            data = json.loads((self.dir / "ids.json").read_text(encoding="utf-8"))
            if isinstance(data, dict):
                out.update(data)
        except (OSError, ValueError):
            pass
        d = self.dir / "ids.d"
        try:
            names = os.listdir(d)
        except OSError:
            names = []
        for name in names:
            if name.startswith("."):
                continue
            try:
                sid = (d / name).read_text(encoding="utf-8").strip()
            except OSError:
                continue
            if sid:
                out[f"local:{name}"] = sid
        return out

    def _save_id(self, local_id: str, server_id: str) -> None:
        d = self.dir / "ids.d"
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        name = local_id.removeprefix("local:")
        _write_atomic(d / name, server_id.encode())

    def park(self, rec: Record, why: str) -> Path:
        """Move a record the server refuses to <dir>/failed/ (kept, never sent again)."""
        dest = self.dir / "failed"
        dest.mkdir(parents=True, exist_ok=True, mode=0o700)
        data = dict(rec.data)
        data["failed"] = why
        _write_atomic(dest / rec.file.name, json.dumps(data, indent=1, default=str).encode())
        up = rec.data.get("upload") or {}
        if up.get("blob") and (self.dir / up["blob"]).exists():
            os.replace(self.dir / up["blob"], dest / up["blob"])
        with contextlib.suppress(OSError):
            rec.file.unlink()
        return dest / rec.file.name

    def _remove(self, rec: Record) -> None:
        with contextlib.suppress(OSError):
            rec.file.unlink()
        up = rec.data.get("upload") or {}
        if up.get("blob"):
            with contextlib.suppress(OSError):
                (self.dir / up["blob"]).unlink()

    @contextlib.contextmanager
    def lock(self, wait: bool) -> Iterator[bool]:
        """The same lock file as `cairn sync` (.lock, flock), so the two never send one file
        at once. Without flock it is a no-op: client keys still prevent doubles."""
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        fh = open(self.dir / ".lock", "a")  # noqa: SIM115
        got = True
        try:
            try:
                import fcntl

                fcntl.flock(fh, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            except BlockingIOError:
                got = False
            except (ImportError, OSError):
                pass
            yield got
        finally:
            fh.close()

    # ------------------------------------------------------------------ replay

    def replay(
        self,
        send: Callable[[Record, Any, dict[str, Any] | None], Any],
        *,
        server: str,
        who: str | None,
        budget_s: float | None = None,
    ) -> SyncResult:
        """Send the waiting records of this server (and token) in time order, like `cairn sync`:
        a 2xx or a 409 removes the file; a network error, 429 or 5xx stops and keeps it; a file
        upload the server refuses for good goes to failed/; any other error stops."""
        res = SyncResult()
        server = server.rstrip("/")
        t0 = time.monotonic()
        ids = self.ids()
        for rec in self.pending():
            if budget_s is not None and time.monotonic() - t0 > budget_s:
                res.stopped_at = rec.label
                break
            data = rec.data
            if data.get("broken"):
                res.error, res.stopped_at = f"{rec.file.name} cannot be read", rec.label
                break
            if (data.get("server") or "") != server or (
                who is not None and data.get("who") and data["who"] != who
            ):
                res.other += 1
                continue
            body = json_safe(_replace_ids(data.get("json"), ids))
            path = _replace_ids(data.get("path", ""), ids)
            if LOCAL_ID_RE.search(json.dumps([path, body], default=str)):
                ids.update(self.ids())  # another process may have sent the create
                body = json_safe(_replace_ids(data.get("json"), ids))
                path = _replace_ids(data.get("path", ""), ids)
            waiting = LOCAL_ID_RE.findall(json.dumps([path, body], default=str))
            if waiting:
                res.error = (
                    f"{rec.label} needs {waiting[0]}, which was not sent yet "
                    "(its record failed, is missing or is on another machine)"
                )
                res.stopped_at = rec.label
                break
            if (
                data.get("method") == "POST"
                and re.search(r"/runs$", path)
                and isinstance(body, dict)
            ):
                body = {**body, "source": "sync"}
            upload = None
            if data.get("upload"):
                up = data["upload"]
                try:
                    blob = (self.dir / up["blob"]).read_bytes()
                except OSError as e:
                    self.park(rec, f"the saved file is missing ({e})")
                    res.parked += 1
                    continue
                upload = {**up, "data": blob}
            try:
                answer = send(Record(rec.file, {**data, "path": path}), body, upload)
            except Exception as e:  # noqa: BLE001 - any failure keeps the file
                status = getattr(e, "status", None)
                if status == 409:
                    res.duplicates += 1
                    self._remove(rec)
                    continue
                if data.get("upload") and status in UPLOAD_REFUSED:
                    self.park(rec, str(e))
                    res.parked += 1
                    res.lines.append(f"refused file, moved to failed/: {up.get('name')} ({e})")
                    continue
                res.error, res.stopped_at = str(e), rec.label
                break
            if data.get("local_id") and isinstance(answer, dict) and answer.get("id"):
                ids[data["local_id"]] = str(answer["id"])
                self._save_id(data["local_id"], str(answer["id"]))
            self._remove(rec)
            res.sent += 1
            res.lines.append(f"sent {data.get('method')} {path}")
        res.left = self.count()
        return res
