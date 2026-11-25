"""`cairn_client.run(...)`: record a block of notebook or script code as a run in Cairn.

It makes the same records, through the same REST calls, as `cairn run -- <command>`:

    POST  /api/projects/<p>/runs                  the run (running), code, settings, seed, patch
    POST  /api/projects/<p>/steps/start           the step that ran it (linked to the run)
    PATCH /api/projects/<p>/runs/<id>             heartbeats while it runs (never queued)
    POST  /api/projects/<p>/runs/<id>/attachments r.save(path)
    POST  /api/projects/<p>/steps/<id>/finish     at the end: status, exit code, outcome
    PATCH /api/projects/<p>/runs/<id>             at the end: status, end time, environment...
    POST  /api/projects/<p>/runs/<id>/metrics     at the end: the metrics of r.log(...)

When Cairn cannot be reached, every write goes to the local outbox (see _outbox.py) and
`cairn sync` (or `python -m cairn_client sync`) sends it later.
"""

from __future__ import annotations

import atexit
import mimetypes
import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import TracebackType
from typing import Any

from . import _trail
from ._api import Api, new_client_key
from ._config import CairnError, settings

STAGES = (
    "data",
    "design",
    "code",
    "train",
    "eval",
    "write",
    "submit",
    "review",
    "release",
    "other",
)
HEARTBEAT_SECONDS = 10 * 60  # as `cairn run` (the server marks a run "Lost?" after 30 minutes)
SAVE_MAX_FILES = 20
SAVE_MAX_BYTES = 50 * 1024 * 1024
SAVE_FILE_MAX_BYTES = 10 * 1024 * 1024
# The file types Cairn keeps on a run (cairn/attachments.py ALLOWED + DOWNLOAD_ONLY).
FILE_TYPES = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
    ".pdf",
    ".csv",
    ".tsv",
    ".json",
    ".txt",
    ".log",
    ".md",
    ".yaml",
    ".yml",
    ".ipynb",
    ".parquet",
    ".html",
    ".jsonl.gz",
)
TEXT_TYPES = (
    ".csv",
    ".tsv",
    ".json",
    ".txt",
    ".log",
    ".md",
    ".yaml",
    ".yml",
    ".ipynb",
    ".html",
    ".svg",
)

_ACTIVE: list[Run] = []
_ATEXIT = False


def current() -> Run | None:
    """The run that runs now (the newest one started and not ended), or None."""
    return _ACTIVE[-1] if _ACTIVE else None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _plain(value: Any) -> Any:
    """numpy / torch scalars as plain Python numbers (they have .item())."""
    item = getattr(value, "item", None)
    if callable(item) and not isinstance(value, (str, bytes, dict, list, tuple)):
        try:
            return item()
        except Exception:  # noqa: BLE001, S110 - an array, not a scalar
            pass
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _file_type_ok(name: str) -> bool:
    low = name.lower()
    return any(low.endswith(s) for s in FILE_TYPES)


def _end_all_at_exit() -> None:
    """A script that ends with runs not finished: done, or failed when Python stopped on an
    uncaught exception."""
    err = getattr(sys, "last_value", None)
    for r in list(reversed(_ACTIVE)):
        if err is not None:
            r.finish("failed", reason=f"{type(err).__name__}: {err}", exit_code=1)
        else:
            r.finish("done", exit_code=0)


class Run:
    """One run in Cairn. Use it as `with cairn_client.run(...) as r:`; or call `start()` and
    then `finish()` / `fail(reason)`.

    name     the run's name (default: the script name, or "notebook run")
    group    a group of runs, e.g. a sweep name ($CAIRN_GROUP when empty)
    config   the settings of the run (Compare shows them side by side)
    seed     the random seed (runs that differ only by seed fold into one row)
    why      why you run it (the run's intent and the step's why)
    inputs   what it reads: "dataset:era5", "run:<id>", ...
    stage    the step's stage (default train)
    project, url, token   default: $CAIRN_PROJECT / $CAIRN_URL / $CAIRN_TOKEN or ~/.config/cairn
    offline  True: never call Cairn, write to the local outbox ($CAIRN_OFFLINE=1 too)
    client_key  a key of your own for the run create: the same key never makes a second run
    """

    def __init__(
        self,
        name: str | None = None,
        *,
        group: str = "",
        config: dict[str, Any] | None = None,
        seed: int | None = None,
        why: str = "",
        inputs: list[str] | None = None,
        stage: str = "train",
        project: str | None = None,
        url: str | None = None,
        token: str | None = None,
        offline: bool | None = None,
        client_key: str | None = None,
        heartbeat_s: float = HEARTBEAT_SECONDS,
        quiet: bool = False,
        cwd: str | None = None,
    ):
        if stage not in STAGES:
            raise ValueError(f"Unknown stage {stage!r}. Use one of: {', '.join(STAGES)}")
        if config is not None and not isinstance(config, dict):
            raise TypeError("config must be a dict of settings, e.g. {'lr': 0.1}")
        self.name = (name or "").strip()
        self.group = (group or os.environ.get("CAIRN_GROUP") or "")[:200]
        self.config: dict[str, Any] = _plain(dict(config or {}))
        self.seed = seed
        self.why = why or ""
        self.inputs = list(inputs or [])
        self.stage = stage
        self._args = {"url": url, "token": token, "project": project}
        self._offline = offline
        self._client_key = client_key
        self._heartbeat_s = heartbeat_s
        self.quiet = quiet
        self.cwd = Path(cwd) if cwd else Path.cwd()
        self.id: str | None = None
        self.step_id: str | None = None
        self.status: str | None = None
        self.metrics: dict[str, Any] = {}
        self._pending: dict[str, Any] = {}
        self._note = ""
        self._api: Api | None = None
        self._started_at = ""
        self._t0 = 0.0
        self._trail: dict[str, Any] = {}
        self._step_body: dict[str, Any] = {}
        self._beat: threading.Event | None = None
        self._saved_files = 0
        self._saved_bytes = 0

    # ------------------------------------------------------------------ properties

    @property
    def project(self) -> str:
        return self._api.project if self._api else ""

    @property
    def offline(self) -> bool:
        """True when the run waits in the local outbox (Cairn was not reached)."""
        return bool(self.id and self.id.startswith("local:"))

    @property
    def url(self) -> str | None:
        """The run's page in Cairn (None while it waits in the outbox)."""
        if not self._api or not self.id or self.offline:
            return None
        return f"{self._api.url}/p/{self._api.project}/runs/{self.id}"

    @property
    def ended(self) -> bool:
        return self.status in ("done", "failed")

    def __repr__(self) -> str:
        return f"<cairn run {self.id or '(not started)'} {self.name!r} {self.status or ''}>".strip()

    def _say(self, text: str) -> None:
        if not self.quiet:
            print(f"Cairn: {text}", file=sys.stderr, flush=True)

    # ------------------------------------------------------------------ start

    def start(self) -> Run:
        global _ATEXIT
        if self.id is not None:
            return self
        s = settings(**self._args)
        api = self._api = Api(s.url, s.token, s.project, offline=self._offline)
        if not api.offline and api.box.count(server=api.url, who=api.who):
            # send what waits from earlier runs first (about 2 seconds at most)
            try:
                res = api.sync(budget_s=2.0, wait=False)
            except CairnError:
                res = None
            if res is not None and res.error and res.error.startswith("Cannot reach"):
                api.offline = True  # no second wait for the create
            elif res is not None and res.sent:
                self._say(f"sent {res.sent} record(s) from the local outbox.")
        command, notebook = _trail.where_am_i()
        if not self.name:
            if notebook:
                self.name = Path(notebook).stem
            elif command:
                self.name = Path(sys.argv[0]).name or "script run"
            else:
                self.name = "notebook run"
        self.name = self.name[:300]
        git = _trail.git_info(self.cwd)
        diff = _trail.git_diff(self.cwd) if git.get("dirty") else None
        self._trail = _trail.run_trail(self.cwd, git, diff)
        self._started_at = _now()
        self._t0 = time.monotonic()
        body: dict[str, Any] = {
            "name": self.name,
            "intent": self.why,
            "group": self.group,
            "status": "running",
            "started_at": self._started_at,
            # heartbeats come: a kernel that dies is "Lost?" after 30 minutes, not 48 hours
            "heartbeat_at": self._started_at,
            "inputs": self.inputs,
            "client_key": (self._client_key or new_client_key())[:100],
        }
        if self.config:
            body["config"] = self.config
        if self.seed is not None:
            body["seed"] = self.seed
        if self._trail.get("code"):
            body["code"] = self._trail["code"]
        patch, note = _trail.clean_patch(diff)
        if patch:
            body["patch"] = patch
        if note:
            self._say(note)
        made = api.write("POST", api.proj("/runs"), body)  # CairnError: bad token, project, input
        self.id = str(made["id"])
        self.status = "running"
        how = []
        if git.get("dirty"):
            how.append("The git working tree had uncommitted changes.")
        if notebook:
            how.append(f"Notebook: `{notebook}`")
        self._step_body = {
            "stage": self.stage,
            "title": self.name[:500],
            "why": self.why,
            "how": "\n\n".join(how),
            "command": command,
            "cwd": str(self.cwd),
            "git_repo": git.get("repo", ""),
            "git_commit": git.get("commit", ""),
            "env": {
                **_trail.step_env(),
                **({"git_branch": git["branch"], "git_dirty": git["dirty"]} if git else {}),
            },
            "run_id": self.id,
            "source": "cli",
            "inputs": self.inputs,
            "outputs": [],
        }
        key = body["client_key"]
        try:
            step = api.write(
                "POST",
                api.proj("/steps/start"),
                {
                    **self._step_body,
                    "started_at": self._started_at,
                    "client_key": f"{key[:94]}:step",
                },
            )
            self.step_id = str(step["id"]) if step and step.get("id") else None
        except CairnError as e:
            self._say(f"could not start the step ({e}); the run goes on.")
        if not self.offline and self._heartbeat_s and self._heartbeat_s > 0:
            self._beat = threading.Event()
            path = api.proj(f"/runs/{self.id}")
            t = threading.Thread(target=self._beat_loop, args=(self._beat, path), daemon=True)
            t.start()
        _ACTIVE.append(self)
        if not _ATEXIT:
            atexit.register(_end_all_at_exit)
            _ATEXIT = True
        if self.offline:
            self._say("not reachable: the run is kept in the local outbox.")
        elif made.get("duplicate"):
            self._say(f"joined the run with this client_key: {self.url}")
        else:
            self._say(f"run started: {self.url}")
        return self

    def _beat_loop(self, stop: threading.Event, path: str) -> None:
        while not stop.wait(self._heartbeat_s):
            if self._api is not None:
                self._api.heartbeat(path)

    # ------------------------------------------------------------------ while it runs

    def _need(self) -> Api:
        if self._api is None or self.id is None:
            raise CairnError("The run has not started: use `with cairn_client.run(...) as r:`.")
        return self._api

    def log(self, metrics: dict[str, Any] | None = None, **more: Any) -> None:
        """Keep metrics: r.log(rmse=0.12) or r.log({"val/rmse": 0.12}). A later value of the
        same name wins. They are sent once, when the run ends (or now with r.flush())."""
        data = {**(metrics or {}), **more}
        if not data:
            return
        clean = {str(k): _plain(v) for k, v in data.items()}
        self.metrics.update(clean)
        self._pending.update(clean)
        if self.ended:
            self.flush()  # after the end: send at once

    def flush(self) -> None:
        """Send the metrics kept so far now."""
        api = self._need()
        if not self._pending:
            return
        pending, self._pending = self._pending, {}
        try:
            api.write("POST", api.proj(f"/runs/{self.id}/metrics"), {"metrics": pending})
        except CairnError as e:
            self._pending = {**pending, **self._pending}
            self._say(f"could not save the metrics: {e}")

    def note(self, text: str) -> None:
        """The outcome: what came out of it (saved on the step when the run ends)."""
        self._note = (text or "").strip()

    def save(self, path: Any, caption: str | None = None) -> int:
        """Keep a file the run made (a figure, a small table, a log) on the run. `path` may be a
        glob ("out/*.png"). Text files that look like they hold a secret are skipped. At most
        20 files and 50 MB per run, 10 MB per file. Returns how many files were saved."""
        api = self._need()
        files = _trail.match_files([str(path)], self.cwd)
        if not files:
            self._say(f"save: no file matches {path}.")
            return 0
        saved = 0
        for p in files:
            why = self._refuse(p)
            if why:
                self._say(f"not saved: {p.name} ({why})")
                continue
            data = p.read_bytes()
            if p.suffix.lower() in TEXT_TYPES and _trail.has_secret(data.decode("utf-8", "ignore")):
                self._say(f"not saved: {p.name} looks like it holds a secret.")
                continue
            try:
                rel = str(p.resolve().relative_to(self.cwd.resolve()))
            except ValueError:
                rel = p.name
            name = caption if (caption and len(files) == 1) else rel
            ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            try:
                api.write(
                    "POST",
                    api.proj(f"/runs/{self.id}/attachments"),
                    None,
                    upload={
                        "name": p.name,
                        "data": data,
                        "content_type": ctype,
                        "form": {"caption": name[:500]},
                    },
                )
            except CairnError as e:
                self._say(f"not saved: {p.name} ({e})")
                continue
            saved += 1
            self._saved_files += 1
            self._saved_bytes += len(data)
        return saved

    def _refuse(self, p: Path) -> str:
        if not _file_type_ok(p.name):
            return (
                "Cairn keeps images, PDF, csv, tsv, json, txt, log, md, yaml, ipynb, "
                "parquet, html and jsonl.gz files"
            )
        size = p.stat().st_size
        if size > SAVE_FILE_MAX_BYTES:
            return "over 10 MB"
        if self._saved_files >= SAVE_MAX_FILES:
            return f"more than {SAVE_MAX_FILES} files on this run"
        if self._saved_bytes + size > SAVE_MAX_BYTES:
            return "over 50 MB per run"
        return ""

    # ------------------------------------------------------------------ end

    def fail(self, reason: str = "") -> None:
        """End the run now as failed, with this reason (e.g. "loss diverged")."""
        self.finish("failed", reason=reason or "failed", exit_code=1)

    def finish(
        self,
        status: str = "done",
        *,
        reason: str = "",
        exit_code: int | None = None,
        output: str = "",
    ) -> None:
        """End the run: status done or failed, why it failed (`reason`), the end of its
        output. A second call does nothing."""
        if self.id is None or self.ended or self._api is None:
            return
        if status not in ("done", "failed"):
            raise ValueError("status must be done or failed")
        api = self._api
        if self._beat is not None:
            self._beat.set()
        if self in _ACTIVE:
            _ACTIVE.remove(self)
        self.status = status
        ended = _now()
        wall = max(0.0, time.monotonic() - self._t0)
        reason = " ".join(str(reason or "").split())[:300]
        if exit_code is None:
            exit_code = 0 if status == "done" else None
        outcome = self._note or (f"Failed: {reason}" if status == "failed" and reason else "")
        finish: dict[str, Any] = {"status": status, "exit_code": exit_code, "ended_at": ended}
        if outcome:
            finish["outcome"] = outcome
        try:
            if self.step_id:
                api.write("POST", api.proj(f"/steps/{self.step_id}/finish"), finish)
            else:
                api.write(
                    "POST",
                    api.proj("/steps"),
                    {**self._step_body, **finish, "started_at": self._started_at},
                )
        except CairnError as e:
            self._say(f"could not save the step: {e}")
        body: dict[str, Any] = {k: v for k, v in self._trail.items() if k != "compute"}
        body["compute"] = {**(self._trail.get("compute") or {}), "wall_s": round(wall, 1)}
        body.update(status=status, ended_at=ended, heartbeat_at=ended, end_reason=reason)
        if output.strip():
            body["output_tail"] = _trail.mask(output[-50_000:])
        try:
            api.write("PATCH", api.proj(f"/runs/{self.id}"), body)
        except CairnError as e:
            self._say(f"could not save the end of the run: {e}")
        if self._pending:
            self.flush()
        if api.queued:
            self._say(
                f"not reachable: run {status}, kept in the local outbox ({api.queued} "
                "records). Send it with: cairn sync"
            )
        else:
            self._say(f"run {status} in {wall:.1f}s: {self.url}")

    def __enter__(self) -> Run:  # noqa: PYI034 - typing_extensions.Self is not a dependency
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> bool:
        try:
            if exc_type is None or (exc_type is SystemExit and not getattr(exc, "code", 0)):
                self.finish("done", exit_code=0)
            elif issubclass(exc_type, KeyboardInterrupt):
                self.finish("failed", reason="interrupted (KeyboardInterrupt)", exit_code=130)
            else:
                self.finish("failed", reason=f"{exc_type.__name__}: {exc}", exit_code=1)
        except Exception as e:
            self._say(f"could not record the end of the run: {e}")
            if exc_type is None:
                raise
        return False  # the exception goes on


def run(name: str | None = None, **kw: Any) -> Run:
    """A run to use with `with`: `with cairn_client.run(name="baseline", config={...}) as r:`.
    See Run for the arguments."""
    return Run(name, **kw)


def start(name: str | None = None, **kw: Any) -> Run:
    """Start a run now (without `with`); end it with r.finish() or r.fail(reason)."""
    return Run(name, **kw).start()
