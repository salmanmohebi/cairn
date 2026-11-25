"""The local outbox of the `cairn` CLI: writes that could not reach Cairn wait here.

When Cairn cannot be reached (no network on a compute node, a deploy, a 502/503/504), the CLI
writes each write call (a run, a step, metrics, a note, a result, a wrap-up) to a file instead of
losing it. `cairn sync` sends the files later, in time order, without doubles (every create has a
`client_key`, so a replay of a call that did arrive returns the first row).

    ${CAIRN_OUTBOX:-~/.cache/cairn/outbox}/<project>/<ts>-<id>.json     one file per call
    ${CAIRN_OUTBOX:-~/.cache/cairn/outbox}/<project>/<ts>-<id>.blob     the file of an upload
    ${CAIRN_OUTBOX:-~/.cache/cairn/outbox}/<project>/ids.json           local:<id> -> server id
    ${CAIRN_OUTBOX:-~/.cache/cairn/outbox}/<project>/running/<id>.json  a `cairn run` that runs now

A `cairn run` keeps a small "running" file while its command runs (see RunGuard below): the
records to write when it ends, its last sign of life, the metrics and the end of the output so
far. It writes the file at once, again when the output or the metrics change, then every
GUARD_EVERY seconds, and removes it once its end is recorded. When
Slurm kills the job with SIGKILL before `cairn run` could write anything, the file stays:
`cairn sync` (and a requeued attempt of the same Slurm job) turns it into the end records, so a
run never stays "running" for ever.

One file per call (not one JSONL file), so two jobs on a shared file system never write the same
file. A create that waits gets a placeholder id `local:<id>`; later calls that use it (the step
of the run, the finish PATCH, the metrics) wait too and are never sent before the create.
Records keep the server URL: `cairn sync` sends only the records made for the server it is
logged in to. Records never hold the token; they keep `who`, a short fingerprint of the token
that wrote them, so a record an agent wrote is sent as that agent, never as its person (and
the reverse).

clients/python/src/cairn_client/_outbox.py (the notebook client `cairn-client`) has a copy of
this file format, writer and replay; it cannot import this module (it runs on Python 3.9 without
the server package). Change both together and keep VERSION and LOCAL_ID_RE in step
(tests/test_outbox_client_copy.py checks that).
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
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cairn.ids import new_id

LOCAL_ID_RE = re.compile(r"local:[0-9A-HJKMNP-TV-Z]{26}")
VERSION = 1


def outbox_root() -> Path:
    if os.environ.get("CAIRN_OUTBOX"):
        return Path(os.environ["CAIRN_OUTBOX"]).expanduser()
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "cairn" / "outbox"


def new_local_id() -> str:
    return f"local:{new_id()}"


def uses_local_id(path: str, body: Any) -> bool:
    if LOCAL_ID_RE.search(path or ""):
        return True
    if body is None:
        return False
    try:
        return bool(LOCAL_ID_RE.search(json.dumps(body, default=str)))
    except (TypeError, ValueError):
        return False


def token_who(token: str) -> str:
    """A short fingerprint of a token (never the token): who wrote an outbox record."""
    return hashlib.sha256((token or "").strip().encode()).hexdigest()[:16]


def json_safe(value: Any) -> Any:
    """`value` with every NaN / Infinity float replaced by the text "nan" / "inf" / "-inf".
    JSON has no such numbers: httpx refuses to send them, so one diverged loss would block
    the outbox for ever."""
    if isinstance(value, float) and not math.isfinite(value):
        return "nan" if math.isnan(value) else ("inf" if value > 0 else "-inf")
    if isinstance(value, dict):
        return {k: json_safe(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [json_safe(v) for v in value]
    return value


def has_non_finite(value: Any) -> bool:
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, dict):
        return any(has_non_finite(v) for v in value.values())
    if isinstance(value, list | tuple):
        return any(has_non_finite(v) for v in value)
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


# answers to an upload that never change on a retry: bad request, too large, wrong type
UPLOAD_REFUSED = frozenset({400, 413, 415, 422})


def up_name(data: dict[str, Any]) -> str:
    return str((data.get("upload") or {}).get("name") or "file")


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
    other_server: int = 0
    other_who: int = 0  # records written with another token (an agent's, or the person's)
    parked: int = 0  # records moved to failed/ (with skip_failed)
    error: str | None = None
    stopped_at: str | None = None  # the record that failed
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
        server: str = "",
        session: str | None = None,
        local_id: str | None = None,
        params: dict[str, Any] | None = None,
        upload: dict[str, Any] | None = None,
        who: str | None = None,
        file_name: str | None = None,
        fsync: bool = True,
    ) -> dict[str, Any]:
        """Write one call to a new file. `upload` = {field, name, content_type, data(bytes),
        form(dict)} for a multipart upload (the bytes go to a .blob file next to it). `who` =
        token_who(token) of the writer: only that token sends the record. `file_name` (the
        name of an earlier record, without .json) replaces that record in place, so it keeps
        its place in the order. The answer has the file in "file" (not in the record)."""
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        if file_name:
            name = file_name
        else:
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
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
            "created": datetime.now(UTC).isoformat(),
        }
        if params:
            rec["params"] = params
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
        path = self.dir / f"{name}.json"
        _write_atomic(path, json.dumps(rec, indent=1, default=str).encode(), fsync=fsync)
        return {**rec, "file": str(path)}

    # ------------------------------------------------------------------ running runs

    @property
    def guard_dir(self) -> Path:
        return self.dir / GUARD_DIR

    def write_guard(self, gid: str, data: dict[str, Any]) -> None:
        self.guard_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        _write_atomic(self.guard_dir / f"{gid}.json",
                      json.dumps(data, default=str).encode(), fsync=False)  # fmt: skip

    def drop_guard(self, gid: str) -> None:
        for suffix in (".json", ".alive"):
            with contextlib.suppress(OSError):
                (self.guard_dir / f"{gid}{suffix}").unlink()

    def touch_alive(self, gid: str, when: str, create: bool = False) -> None:
        """The last sign of life of a running `cairn run`, every GUARD_ALIVE seconds: a fixed
        size overwrite in place of the small <id>.alive file next to its running file (no new
        file, no rename, no fsync, so it is cheap on a parallel file system). Without `create`,
        a removed file is never made again."""
        data = when.encode()[: ALIVE_BYTES - 1].ljust(ALIVE_BYTES - 1) + b"\n"
        flags = os.O_WRONLY | (os.O_CREAT if create else 0)
        fd = os.open(self.guard_dir / f"{gid}.alive", flags, 0o600)
        try:
            os.pwrite(fd, data, 0)
        finally:
            os.close(fd)

    def _alive(self, gid: str) -> datetime | None:
        try:
            raw = (self.guard_dir / f"{gid}.alive").read_bytes()[:ALIVE_BYTES]
        except OSError:
            return None
        return _parse_time(raw.decode(errors="replace").strip())

    def guards(self) -> list[dict[str, Any]]:
        """The "running" files (a broken one is skipped: it may be half written)."""
        try:
            names = sorted(os.listdir(self.guard_dir))
        except OSError:
            return []
        out = []
        for name in names:
            if name.startswith(".") or not name.endswith(".json"):
                continue
            try:
                data = json.loads((self.guard_dir / name).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data.get("id") == name[:-5]:
                # the newer of the last full write and the last "alive" stamp
                alive, seen = self._alive(name[:-5]), _parse_time(data.get("last_seen"))
                if alive is not None and (seen is None or alive > seen):
                    data["last_seen"] = alive.isoformat()
                out.append(data)
        return out

    def add_end_records(
        self, guard: dict[str, Any], records: list[tuple[str, str, dict[str, Any]]],
        *, fsync: bool = True,
    ) -> list[str]:  # fmt: skip
        """Write the end records of a guard (as its writer: same server, token and session).
        Returns the file names (without .json)."""
        names = []
        for method, path, body in records:
            rec = self.add(method, path, body, body.get("client_key"),
                           server=str(guard.get("server") or ""), session=guard.get("session"),
                           who=guard.get("who"), fsync=fsync)  # fmt: skip
            names.append(Path(rec["file"]).stem)
        return names

    def close_dead_guards(
        self,
        *,
        now: datetime | None = None,
        stale_s: float | None = None,
        match: Callable[[dict[str, Any]], bool] | None = None,
        requeued: str = "",
    ) -> list[dict[str, Any]]:
        """Turn the "running" files of dead `cairn run` processes into end records: failed,
        "lost (no sign of life after <time>)", with the metrics and output saved so far.

        Dead = its process is gone (same host), or no sign of life for `stale_s` seconds
        (default GUARD_STALE). With `match`, only the files it accepts are closed, whatever
        their age: a requeued Slurm job closes the files of its earlier attempt (`requeued` =
        the restart number). That only finishes the step, because the new attempt joins the run
        and sets it running again."""
        now = now or datetime.now(UTC)
        stale = GUARD_STALE if stale_s is None else stale_s
        here = socket.gethostname().split(".")[0]
        closed = []
        for g in self.guards():
            if g.get("host") == here and g.get("pid") == os.getpid():
                continue  # this process
            if match is not None:
                if not match(g):
                    continue
            else:
                seen = _parse_time(g.get("last_seen")) or _parse_time(g.get("started"))
                gone = g.get("host") == here and not _pid_alive(g.get("pid"))
                old = seen is None or (now - seen).total_seconds() > stale
                if not (gone or old):
                    continue
            last = str(g.get("last_seen") or g.get("started") or now.isoformat())
            when = last[:16].replace("T", " ")
            end = g.get("end") if isinstance(g.get("end"), dict) else None
            if end:
                # the command had ended; the process died while it sent the end: send it again
                records = end_records(
                    g, ended_at=str(end.get("ended_at") or last), status=end.get("status", "failed"),
                    exit_code=end.get("exit_code"), end_reason=str(end.get("end_reason") or ""),
                    outcome=str(end.get("outcome") or ""), wall_s=end.get("wall_s"),
                    run_status=not requeued, metrics=not requeued,
                )  # fmt: skip
                self.add_end_records(g, records)
                self.drop_guard(str(g["id"]))
                closed.append(g)
                continue
            if requeued:
                reason = f"killed: the Slurm job was requeued (restart {requeued})"
                outcome = (f"Stopped: {reason}. The run goes on in the new attempt. Last sign "
                           f"of life: {when} UTC.")  # fmt: skip
            else:
                reason = f"lost (no sign of life after {when} UTC)"
                outcome = (f"Stopped without a record: {reason}. The process was killed "
                           "without warning (SIGKILL, out of memory, node failure, or the "
                           "Slurm job ended before `cairn run` could write its end).")  # fmt: skip
            records = end_records(
                g, ended_at=last, status="failed", exit_code=None, end_reason=reason,
                outcome=outcome, run_status=not requeued, metrics=not requeued,
            )  # fmt: skip
            self.add_end_records(g, records)
            self.drop_guard(str(g["id"]))
            closed.append(g)
        return closed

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

    def count(self) -> int:
        if not self.dir.is_dir():
            return 0
        return sum(1 for f in self.dir.glob("*.json") if f.name != "ids.json")

    def ids(self) -> dict[str, str]:
        """local:<id> -> server id. One small file per pair in ids.d/ (two jobs that replay at
        once on a file system without flock never overwrite each other's pairs), plus the
        older ids.json."""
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
        _write_atomic(d / local_id.removeprefix("local:"), server_id.encode())

    def _prune_ids(self, keep_days: float = 60) -> None:
        """Forget pairs older than `keep_days` (a job may queue a call for a run long after
        its create was sent, so keep them a while)."""
        d = self.dir / "ids.d"
        cutoff = time.time() - keep_days * 86400
        try:
            names = os.listdir(d)
        except OSError:
            return
        for name in names:
            with contextlib.suppress(OSError):
                if (d / name).stat().st_mtime < cutoff:
                    (d / name).unlink()

    def park(self, rec: Record, why: str) -> Path:
        """Move a record that the server refuses to <dir>/failed/ (kept, never sent again)."""
        dest = self.dir / "failed"
        dest.mkdir(parents=True, exist_ok=True, mode=0o700)
        data = dict(rec.data)
        data["failed"] = why
        _write_atomic(dest / rec.file.name, json.dumps(data, indent=1, default=str).encode())
        up = rec.data.get("upload") or {}
        if up.get("blob") and (self.dir / up["blob"]).exists():
            os.replace(self.dir / up["blob"], dest / up["blob"])
        rec.file.unlink(missing_ok=True)
        return dest / rec.file.name

    def _remove(self, rec: Record) -> None:
        rec.file.unlink(missing_ok=True)
        up = rec.data.get("upload") or {}
        if up.get("blob"):
            (self.dir / up["blob"]).unlink(missing_ok=True)

    # ------------------------------------------------------------------ replay

    @contextlib.contextmanager
    def lock(self, wait: bool) -> Iterator[bool]:
        """A lock so two `cairn sync` on one machine do not send the same file at once (on
        file systems without flock it is a no-op: client keys still prevent doubles)."""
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

    def replay(
        self,
        send: Callable[[Record, dict[str, Any] | None, dict[str, Any] | None], Any],
        *,
        server: str,
        dry_run: bool = False,
        budget_s: float | None = None,
        skip_failed: bool = False,
        who: str | None = None,
    ) -> SyncResult:
        """Send the waiting records in time order with `send(record, json, upload)`.

        `send` returns the answer (a dict or None) or raises an exception with a `status`
        attribute (None when Cairn cannot be reached). A 2xx or a 409 (already there) removes the
        file; any other error keeps it and stops (with `skip_failed`, a record the server refuses
        is moved to failed/ and the replay goes on; a network error always stops). A file upload
        the server refuses for good (400, 413, 415, 422) is always moved to failed/, so one bad
        file never blocks the records after it; nor does an upload whose saved file is gone. Records
        for another server are left alone."""
        res = SyncResult()
        server = server.rstrip("/")
        t0 = time.monotonic()
        ids = self.ids()
        planned: dict[str, str] = {}  # dry run: local ids that this replay would create

        def stop_or_park(rec: Record, why: str) -> bool:
            """True = stop the replay."""
            if skip_failed and not dry_run:
                where = self.park(rec, why)
                res.parked += 1
                res.lines.append(f"moved to {where.parent.name}/: {rec.label} ({why})")
                return False
            res.error = why
            res.stopped_at = rec.label
            return True

        for rec in self.pending():
            if budget_s is not None and time.monotonic() - t0 > budget_s:
                res.stopped_at = rec.label
                break
            data = rec.data
            if data.get("broken"):
                if stop_or_park(rec, f"{rec.file.name} cannot be read"):
                    break
                continue
            if (data.get("server") or "") != server:
                res.other_server += 1
                continue
            if who is not None and data.get("who") and data["who"] != who:
                res.other_who += 1
                continue
            body = json_safe(_replace_ids(data.get("json"), ids))
            path = _replace_ids(data.get("path", ""), ids)
            waiting = [m for m in LOCAL_ID_RE.findall(json.dumps([path, body], default=str))
                       if m not in planned]  # fmt: skip
            if waiting:
                # another process may have sent the create since this replay began
                ids.update(self.ids())
                body = json_safe(_replace_ids(data.get("json"), ids))
                path = _replace_ids(data.get("path", ""), ids)
                waiting = [m for m in LOCAL_ID_RE.findall(json.dumps([path, body], default=str))
                           if m not in planned]  # fmt: skip
            if waiting:
                why = (
                    f"{rec.label} needs {waiting[0]}, which was not sent yet "
                    "(its record failed, is missing or is on another machine)"
                )
                if stop_or_park(rec, why):
                    break
                continue
            if (
                data.get("method") == "POST"
                and re.search(r"/runs$", path)
                and isinstance(body, dict)
            ):
                body = {**body, "source": "sync"}
            if dry_run:
                res.lines.append(f"would send {data.get('method')} {path}")
                if data.get("local_id"):
                    planned[data["local_id"]] = "?"
                res.sent += 1
                continue
            upload = None
            if data.get("upload"):
                up = data["upload"]
                try:
                    blob = (self.dir / up["blob"]).read_bytes()
                except OSError as e:
                    # a saved file that is gone (a /scratch cleaner, a manual rm) can never
                    # be sent: move the record aside and go on, like a refused upload
                    where = self.park(rec, f"the saved file is missing ({e})")
                    res.parked += 1
                    res.lines.append(f"saved file missing, moved to {where.parent.name}/: "
                                     f"{up_name(data)}")  # fmt: skip
                    continue
                upload = {**up, "data": blob}
            out_rec = Record(rec.file, {**data, "path": path})
            try:
                answer = send(out_rec, body, upload)
            except Exception as e:  # noqa: BLE001 - any failure keeps the file
                status = getattr(e, "status", None)
                if status == 409:
                    res.duplicates += 1
                    self._remove(rec)
                    res.lines.append(f"already there: {data.get('method')} {path}")
                    continue
                if status in (None, 429, 502, 503, 504):  # try later: stop, keep everything
                    res.error = str(e)
                    res.stopped_at = rec.label
                    break
                if data.get("upload") and status in UPLOAD_REFUSED and not dry_run:
                    # a file the server will never take (type, content, size): move it aside
                    # and go on; a file never blocks the run or the records after it
                    where = self.park(rec, str(e))
                    res.parked += 1
                    res.lines.append(f"refused file, moved to {where.parent.name}/: "
                                     f"{up_name(data)} ({e})")  # fmt: skip
                    continue
                if stop_or_park(rec, str(e)):
                    break
                continue
            if data.get("local_id") and isinstance(answer, dict) and answer.get("id"):
                ids[data["local_id"]] = str(answer["id"])
                self._save_id(data["local_id"], str(answer["id"]))
            self._remove(rec)
            res.sent += 1
            res.lines.append(f"sent {data.get('method')} {path}")
        if res.sent and not dry_run:
            self._prune_ids()
        return res


def _write_atomic(path: Path, data: bytes, fsync: bool = True) -> None:
    """Write a file whole or not at all. Without `fsync` (a signal handler, where every
    millisecond counts) the data is still safe when the process is killed: the kernel keeps it."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
        fh.flush()
        if fsync:
            with contextlib.suppress(OSError):
                os.fsync(fh.fileno())
    os.replace(tmp, path)


# =========================================================================== running runs

GUARD_DIR = "running"
# A "running" file is written when the run starts, again as soon as the output or the metrics
# first change (later changes: at most every GUARD_MIN_GAP s), after GUARD_EARLY seconds, then
# every GUARD_EVERY seconds. The check costs a stat per GUARD_POLL seconds; writes never fsync.
GUARD_POLL = 1.0
# Also every GUARD_ALIVE seconds, without a change: the "alive" stamp (a 40-byte overwrite in
# place), so the end of a lost run is at most GUARD_ALIVE seconds early.
GUARD_ALIVE = 5.0
ALIVE_BYTES = 40
GUARD_MIN_GAP = 5.0
GUARD_EARLY = (5.0, 15.0, 30.0)
GUARD_EVERY = 60.0
# A "running" file of another host not updated for this long belongs to a dead process (five
# missed updates; the same host checks the process itself).
GUARD_STALE = 5 * 60.0


def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def _pid_alive(pid: Any) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:  # EPERM: it runs, as another user
        return True
    return True


def end_records(
    guard: dict[str, Any],
    *,
    ended_at: str,
    status: str,
    exit_code: int | None,
    end_reason: str,
    outcome: str,
    wall_s: float | None = None,
    run_status: bool = True,
    metrics: bool = True,
) -> list[tuple[str, str, dict[str, Any]]]:
    """The calls that record the end of a `cairn run` from its "running" file: the run (status,
    end, reason, code, environment, compute, end of the output), the step, then the metrics.
    The run comes first: when SIGKILL follows at once, the run is what matters most.

    `guard` keys: base (/api/projects/<slug>), key (a stable prefix for client keys), run_id,
    made_run, step_id or step_body, started, trail, tail, metrics."""
    base = str(guard["base"])
    key = str(guard.get("key") or guard.get("id") or "")
    out: list[tuple[str, str, dict[str, Any]]] = []
    run_id = guard.get("run_id")
    if wall_s is None:
        start, end = _parse_time(guard.get("started")), _parse_time(ended_at)
        if start and end:
            wall_s = max(0.0, (end - start).total_seconds())
    if run_id and run_status:
        body: dict[str, Any] = json.loads(json.dumps(guard.get("trail") or {}))
        if wall_s is not None and guard.get("made_run"):
            body.setdefault("compute", {})["wall_s"] = round(wall_s, 1)
        if guard.get("made_run"):
            body.update(status=status, ended_at=ended_at, heartbeat_at=ended_at,
                        end_reason=end_reason)  # fmt: skip
            if str(guard.get("tail") or "").strip():
                body["output_tail"] = guard["tail"]
        if body:
            out.append(("PATCH", f"{base}/runs/{run_id}", body))
    finish: dict[str, Any] = {"exit_code": exit_code, "status": status, "ended_at": ended_at}
    if outcome:
        finish["outcome"] = outcome
    if guard.get("step_id"):
        out.append(("POST", f"{base}/steps/{guard['step_id']}/finish",
                    {**finish, "client_key": f"{key}:finish"}))  # fmt: skip
    elif guard.get("step_body"):
        out.append(("POST", f"{base}/steps", {**guard["step_body"], **finish,
                    "started_at": guard.get("started"), "client_key": f"{key}:step"}))  # fmt: skip
    if run_id and metrics and guard.get("metrics"):
        out.append(("POST", f"{base}/runs/{run_id}/metrics",
                    {"metrics": guard["metrics"], "client_key": f"{key}:metrics"}))  # fmt: skip
    return out


def with_running(root: Path | None = None) -> list[str]:
    """Project folders with "running" files (`cairn run` now, or killed without its end)."""
    base = root or outbox_root()
    if not base.is_dir():
        return []
    return sorted(d.name for d in base.iterdir() if (d / GUARD_DIR).is_dir()
                  and any(f.suffix == ".json" for f in (d / GUARD_DIR).iterdir()))  # fmt: skip


def summary(root: Path | None = None) -> dict[str, int]:
    """Waiting records per project folder."""
    base = root or outbox_root()
    out: dict[str, int] = {}
    if not base.is_dir():
        return out
    for d in sorted(base.iterdir()):
        if d.is_dir():
            n = sum(1 for f in d.glob("*.json") if f.name != "ids.json")
            if n:
                out[d.name] = n
    return out
