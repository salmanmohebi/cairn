"""Module H: the `cairn` command line tool (Typer). Talks to the Cairn API with a token.

    cairn login --url https://cairn.example.org --token cairn_... [--project my-project]
    cairn whoami | cairn logout | cairn use <project>
    cairn run -m "why" --title "Baseline" --in dataset:era5 -- python train.py   # a run in Experiments
    cairn run --run <run-id> --note "RMSE 0.81" -- python train.py   # attach to an existing run
    cairn run --no-run -m "why" --stage data --out out/ -- cmd ...   # only log a step
    cairn rerun <run-id> [--patch]    # how to run a run again (or its saved uncommitted changes)
    cairn step log --title "..." --stage train -m "why"
    cairn log                         # print the project timeline
    cairn trace result:<id> [--down]  # what an item rests on (or what depends on it)
    cairn issue report "Title" --affects dataset:era5
    cairn import minutes|papers|manifest <file>    cairn import git <repo>    cairn import hydra <dir>
    cairn pointers export -o pointers.json
    cairn check [--location NAME]     cairn check apply-report report.json    cairn check script
    cairn sync [--status|--dry-run|--watch]   # send what waits in the local outbox (no network)
    cairn rerun --affected-by issue:7 -o commands.txt | cairn rerun <run-id> --exec
    cairn note | search | task | result add | decide | step start/finish | open  (cli_daily.py)

The config lives in ~/.config/cairn/config.toml (or the file in $CAIRN_CONFIG). $CAIRN_URL,
$CAIRN_TOKEN and $CAIRN_PROJECT override it. See docs/cli.md.
"""

from __future__ import annotations

if __name__ == "__main__":
    # `python -m cairn.cli` runs this file as __main__, while the command modules (cli_daily,
    # cli_agent, ...) import `cairn.cli`: a second copy. Run the real `cairn.cli` app instead, so
    # every command (step start, result add, ...) is on the app in use and there is one module state.
    import sys as _sys

    from cairn.cli import app as _cairn_app

    _sys.exit(_cairn_app())

import contextlib
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, NoReturn

import httpx
import typer

from cairn import __version__
from cairn import checker as checker_mod
from cairn.cli_vault import vault_app

app = typer.Typer(
    help="Cairn: a shared space for research teams and their agents.", no_args_is_help=True
)
step_app = typer.Typer(help="Log steps (what was done, why and how).", no_args_is_help=True)
issue_app = typer.Typer(help="Report data bugs, code bugs and questions.", no_args_is_help=True)
pointers_app = typer.Typer(help="Data pointers (where data lives).", no_args_is_help=True)
check_app = typer.Typer(
    help="Check data pointers on this machine and send the results to Cairn.",
    invoke_without_command=True,
)
app.add_typer(step_app, name="step")
app.add_typer(issue_app, name="issue")
app.add_typer(pointers_app, name="pointers")
app.add_typer(check_app, name="check")
# v2 sub-app (SPEC-V2): project folders (S)
app.add_typer(vault_app, name="vault")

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
IMPORT_KINDS = ("minutes", "papers", "manifest", "git", "hydra", "runs")
ENTITY_TYPES = (
    "project location dataset pointer issue annotation step run finding decision task meeting doc "
    "comment paper suggestion idea board note thread post attachment"
).split()
SAFE_ENV = (
    "SLURM_JOB_ID",
    "SLURM_JOB_NAME",
    "SLURM_ARRAY_JOB_ID",
    "SLURM_ARRAY_TASK_ID",
    "SLURM_RESTART_COUNT",
    "SLURM_CLUSTER_NAME",
    "SLURM_JOB_PARTITION",
    "SLURM_NNODES",
    "SLURM_NTASKS",
    "SLURM_GPUS",
    "SLURM_GPUS_ON_NODE",
    "CUDA_VISIBLE_DEVICES",
    "CONDA_DEFAULT_ENV",
    "VIRTUAL_ENV",
)
SECRET_RE = re.compile(r"token|secret|passw|pwd|key|credential|auth|cookie|session", re.I)
MAX_FILE_BYTES = 5 * 1024 * 1024

# One work session per CLI process (D6): every call of this process sends the same header, so
# the Agents page shows it as one session ("cairn CLI (Sara)", or the agent's own session).
# `$CAIRN_SESSION` (set by `cairn hook session-start` or by hand) joins one agent window's CLI
# calls and MCP calls into one session.
SESSION_ID = os.environ.get("CAIRN_SESSION") or f"cli-{uuid.uuid4().hex[:16]}"

# Tests set this to route requests to the app: (base_url, headers) -> httpx.Client-like object.
CLIENT_FACTORY: Callable[[str, dict[str, str]], httpx.Client] | None = None


class CliError(Exception):
    """An API call failed. `status` is the HTTP status (None when Cairn could not be reached)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def fail(message: str, code: int = 1) -> NoReturn:
    typer.secho(f"error: {message}", fg=typer.colors.RED, err=True)
    raise typer.Exit(code)


# --------------------------------------------------------------------------- config


def config_path() -> Path:
    if os.environ.get("CAIRN_CONFIG"):
        return Path(os.environ["CAIRN_CONFIG"]).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "cairn" / "config.toml"


def load_config() -> dict[str, Any]:
    path = config_path()
    if not path.is_file():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, OSError) as e:
        fail(f"Cannot read the config file {path}: {e}")


def save_config(cfg: dict[str, Any]) -> Path:
    import tomli_w

    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    data = {k: v for k, v in cfg.items() if v not in (None, "")}
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        tomli_w.dump(data, fh)
    os.replace(tmp, path)
    os.chmod(path, 0o600)
    return path


# Writes that go to the local outbox when Cairn cannot be reached (paths after
# /api/projects/<slug>). Any other write that uses a `local:<id>` waits there too.
OUTBOX_PATHS = tuple(
    re.compile(p)
    for p in (
        r"^/runs$",
        r"^/runs/[^/]+$",
        r"^/runs/[^/]+/metrics$",
        r"^/runs/[^/]+/attachments$",
        r"^/steps$",
        r"^/steps/start$",
        r"^/steps/[^/]+$",
        r"^/steps/[^/]+/finish$",
        r"^/findings$",
        r"^/findings/[^/]+/evidence$",
        r"^/findings/[^/]+/request-check$",
        r"^/tasks$",
        r"^/decisions$",
        r"^/agent-sessions/current/wrap-up$",
    )
)
_PROJECT_PATH = re.compile(r"^/api/projects/([^/]+)(/.*)?$")
RETRY_LATER = (429, 502, 503, 504)  # 429: the agent write limit; `cairn sync` sends it later
CONNECT_TIMEOUT = 10.0  # seconds to open a connection (the whole call may take longer)


def offline_forced() -> bool:
    return os.environ.get("CAIRN_OFFLINE", "").strip().lower() in ("1", "true", "yes", "on")


def new_client_key() -> str:
    from cairn.ids import new_id

    return f"cli:{new_id()}"


class Api:
    """A small JSON client for the Cairn API.

    Writes (POST/PATCH) of runs, steps, metrics, results, tasks, decisions and wrap-ups go to the
    local outbox (cairn.outbox) when Cairn cannot be reached, or always with `offline=True`
    ($CAIRN_OFFLINE=1, `cairn run --offline`). They then answer `{"id": "local:<id>",
    "offline": true}`. Reads still fail. `queued` counts the records this client wrote."""

    def __init__(self, url: str, token: str, *, timeout: float = 120, offline: bool | None = None):
        from cairn.outbox import token_who

        self.url = url.rstrip("/")
        # who wrote a queued record (a fingerprint, never the token): only this token sends it
        self.who = token_who(token)
        headers = {
            "Authorization": f"Bearer {token}",
            "User-Agent": f"cairn-cli/{__version__}",
            "Accept": "application/json",
            "X-Cairn-Session": SESSION_ID,
        }
        if CLIENT_FACTORY is not None:
            self.client = CLIENT_FACTORY(self.url, headers)
        else:
            # a short connect timeout: a server that drops packets is "not reachable" in
            # seconds, so the write goes to the outbox before Slurm's SIGKILL
            self.client = httpx.Client(
                base_url=self.url,
                headers=headers,
                timeout=httpx.Timeout(timeout, connect=min(timeout, CONNECT_TIMEOUT)),
            )
        self.offline = offline_forced() if offline is None else offline
        self.queued = 0
        self.use_outbox = True
        # True: after the first "cannot reach", every later write goes straight to the outbox
        # (the end of a killed job has only seconds left)
        self.offline_after_fail = False

    def hurry(self, seconds: float = 5.0) -> None:
        """The job was killed (SIGTERM; SIGKILL follows soon): short timeouts, and after one
        network failure the rest goes to the outbox at once."""
        self.offline_after_fail = True
        with contextlib.suppress(Exception):
            self.client.timeout = httpx.Timeout(seconds)

    def text(self, path: str, **kw: Any) -> str:
        """GET a plain-text answer (a patch)."""
        r = self._send("GET", path, **kw)
        return r.text

    def _send(self, method: str, path: str, **kw: Any) -> Any:
        if self.offline:
            raise CliError(f"Offline mode: {self.url} was not called")
        try:
            r = self.client.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise CliError(f"Cannot reach {self.url}: {e}") from None
        except (ValueError, TypeError) as e:  # the body cannot be encoded (never a network error)
            raise CliError(f"Cannot send {method} {path}: {e}", 400) from None
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail")
            except (ValueError, AttributeError):
                detail = None
            if isinstance(detail, list):  # validation errors
                detail = "; ".join(
                    f"{'.'.join(str(x) for x in d.get('loc', [])[1:])}: {d.get('msg')}"
                    for d in detail
                    if isinstance(d, dict)
                )
            raise CliError(f"{r.status_code}: {detail or r.reason_phrase}", r.status_code)
        return r

    # ------------------------------------------------------------------ outbox

    @staticmethod
    def _outbox_target(path: str) -> tuple[str, bool] | None:
        """(project slug, queueable path) for a project path, else None."""
        m = _PROJECT_PATH.match(path.split("?", 1)[0])
        if not m:
            return None
        tail = m.group(2) or ""
        return m.group(1), any(p.match(tail) for p in OUTBOX_PATHS)

    def _queue(self, slug: str, method: str, path: str, kw: dict[str, Any]) -> dict[str, Any]:
        from cairn.outbox import Outbox, new_local_id

        body = kw.get("json")
        local_id = new_local_id() if method == "POST" else None
        upload = kw.pop("_upload", None)
        Outbox(slug).add(
            method,
            path,
            body,
            (body or {}).get("client_key") if isinstance(body, dict) else None,
            server=self.url,
            session=SESSION_ID,
            local_id=local_id,
            params=kw.get("params"),
            upload=upload,
            who=self.who,
        )
        self.queued += 1
        out: dict[str, Any] = {"offline": True, "queued": True}
        if local_id:
            out["id"] = local_id
        return out

    def request(self, method: str, path: str, **kw: Any) -> Any:
        method = method.upper()
        body = kw.get("json")
        if body is not None:
            from cairn.outbox import has_non_finite, json_safe

            if has_non_finite(body):  # NaN / Infinity: JSON has no such numbers
                body = kw["json"] = json_safe(body)
        if method == "POST" and isinstance(body, dict) and not body.get("client_key"):
            # a retry or a replay from the outbox never makes a second row
            body = kw["json"] = {**body, "client_key": new_client_key()}
        target = self._outbox_target(path) if self.use_outbox else None
        heartbeat = isinstance(body, dict) and set(body) == {"heartbeat"}
        if method in ("POST", "PATCH", "PUT", "DELETE") and target and not heartbeat:
            from cairn.outbox import uses_local_id

            slug, queueable = target
            if uses_local_id(path, body):
                return self._queue(slug, method, path, kw)  # never before its create
            if queueable and self.offline:
                return self._queue(slug, method, path, kw)
            if queueable:
                upload = kw.pop("_upload", None)
                try:
                    r = self._send(method, path, **kw)
                except CliError as e:
                    if e.status is None or (
                        e.status in RETRY_LATER and method in ("POST", "PATCH")
                    ):
                        if upload is not None:
                            kw["_upload"] = upload
                        if e.status is None and self.offline_after_fail:
                            self.offline = True
                        return self._queue(slug, method, path, kw)
                    raise
                return None if r.status_code == 204 or not r.content else r.json()
        elif method == "GET":
            from cairn.outbox import uses_local_id

            if uses_local_id(path, None):
                raise CliError(f"{path}: this item waits in the local outbox (run: cairn sync)")
        kw.pop("_upload", None)
        r = self._send(method, path, **kw)
        if r.status_code == 204 or not r.content:
            return None
        return r.json()

    def upload(
        self,
        path: str,
        name: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
        form: dict[str, Any] | None = None,
    ) -> Any:
        """POST one file as multipart (field `file`); waits in the outbox like other writes."""
        files = {"file": (name, data, content_type)}
        upload = {"field": "file", "name": name, "data": data, "content_type": content_type,
                  "form": form or {}}  # fmt: skip
        return self.request("POST", path, files=files, data=form or {}, _upload=upload)

    def send_record(self, rec: Any, body: Any, upload: dict[str, Any] | None) -> Any:
        """Send one outbox record (no outbox on the way: a failure raises)."""
        headers = {"X-Cairn-Session": rec.data["session"]} if rec.data.get("session") else None
        kw: dict[str, Any] = {}
        if headers:
            kw["headers"] = headers
        if rec.data.get("params"):
            kw["params"] = rec.data["params"]
        if upload is not None:
            kw["files"] = {
                upload.get("field", "file"): (
                    upload["name"],
                    upload["data"],
                    upload.get("content_type"),
                )
            }
            kw["data"] = upload.get("form") or {}
        elif body is not None:
            kw["json"] = body
        r = self._send(rec.method, rec.path, **kw)
        if r.status_code == 204 or not r.content:
            return None
        try:
            return r.json()
        except ValueError:
            return None

    def get(self, path: str, **kw: Any) -> Any:
        return self.request("GET", path, **kw)

    def post(self, path: str, **kw: Any) -> Any:
        return self.request("POST", path, **kw)


_QUIET_SYNC_DONE = False


def quiet_sync(url: str, token: str, slug: str) -> None:
    """Before a command: send what waits in the outbox, quietly, in about 2 seconds."""
    global _QUIET_SYNC_DONE
    if _QUIET_SYNC_DONE or not slug or offline_forced():
        return
    _QUIET_SYNC_DONE = True
    from cairn.outbox import Outbox

    box = Outbox(slug)
    with contextlib.suppress(Exception):
        # a `cairn run` killed before it wrote its end: its running file becomes the end
        box.close_dead_guards()
    if not box.count():
        return
    try:
        api = Api(url, token, timeout=2.0)
        with box.lock(wait=False) as got:
            if not got:
                return
            # only this token's records: an agent's records are sent as the agent, never as its
            # person (and the reverse); `cairn sync` sends the others with their own token
            res = box.replay(api.send_record, server=api.url, budget_s=2.0, who=api.who)
    except Exception:  # noqa: BLE001 - never break the command
        return
    if res.sent:
        left = box.count()
        more = f"; {left} still waiting (cairn sync)" if left else ""
        typer.secho(f"Sent {res.sent} record(s) from the local outbox{more}.",
                    fg=typer.colors.BLUE, err=True)  # fmt: skip
    if res.parked:
        typer.secho(f"{res.parked} file(s) in the local outbox were refused by Cairn; moved to "
                    f"{box.dir / 'failed'}.", fg=typer.colors.YELLOW, err=True)  # fmt: skip


def connection(project: str | None = None, need_project: bool = True) -> tuple[Api, str]:
    cfg = load_config()
    url = os.environ.get("CAIRN_URL") or cfg.get("url")
    token = os.environ.get("CAIRN_TOKEN") or cfg.get("token")
    if not url or not token:
        fail("Not logged in. Run: cairn login --url URL --token TOKEN")
    slug = project or os.environ.get("CAIRN_PROJECT") or cfg.get("project") or ""
    if need_project and not slug:
        fail("No project. Pass --project SLUG or run: cairn use SLUG")
    if os.environ.get("CAIRN_AGENT") and not os.environ.get("CAIRN_TOKEN"):
        # in an agent's shell (the SessionStart hook sets CAIRN_AGENT): act as that agent, so
        # `cairn step/run/note ...` join its session instead of being the person's writes
        try:
            from cairn.cli_agent import agent_token_for

            token = agent_token_for(url, slug) or token
        except ImportError:  # pragma: no cover
            pass
    if slug:
        quiet_sync(url, token, slug)
    return Api(url, token), slug


def call(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except CliError as e:
        fail(str(e))


def proj(slug: str, tail: str = "") -> str:
    return f"/api/projects/{slug}{tail}"


def link(api: Api, path: str) -> str:
    return f"{api.url}{path}" if path.startswith("/") else path


ProjectOpt = Annotated[
    str | None, typer.Option("--project", "-p", help="Project slug (default: from config)")
]


@app.callback()
def _each_command() -> None:
    # one quiet outbox sync per command (tests run many commands in one process)
    global _QUIET_SYNC_DONE
    _QUIET_SYNC_DONE = False


# --------------------------------------------------------------------------- account


@app.command()
def version() -> None:
    """Print the Cairn version."""
    typer.echo(__version__)


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8810, reload: bool = False) -> None:
    """Run the Cairn server."""
    import uvicorn

    uvicorn.run("cairn.app:create_app", factory=True, host=host, port=port, reload=reload)


@app.command()
def login(
    url: Annotated[str, typer.Option(help="Cairn server URL, e.g. https://cairn.example.org")],
    token: Annotated[
        str | None, typer.Option(help="API token (cairn_...). Asked for when not given.")
    ] = None,
    project: ProjectOpt = None,
) -> None:
    """Save the server URL and your API token in the config file.

    Make a personal token in Cairn: open the project, then "Agents & tokens" in the sidebar,
    then "New personal token". $CAIRN_URL and $CAIRN_TOKEN, when set, win over the saved ones.
    """
    if not re.match(r"^https?://", url):
        fail("The URL must start with http:// or https://")
    if not token:
        token = typer.prompt("API token", hide_input=True)
    token = token.strip()
    api = Api(url, token)
    me = call(lambda: api.get("/api/me"))
    if not me or not me.get("user"):
        fail("The token was not accepted.")
    if project:
        call(lambda: api.get(proj(project)))
    cfg = load_config()
    cfg.update(url=url.rstrip("/"), token=token)
    if project:
        cfg["project"] = project
    path = save_config(cfg)
    who = me["user"]["name"]
    if me.get("agent"):
        who = f"{me['agent']['name']} (for {who})"
    typer.echo(f"Logged in to {url} as {who}. Config saved in {path}.")
    scopes = me.get("scopes") or []
    if "write" not in scopes and "log" not in scopes:
        typer.secho("Note: this token can only read.", fg=typer.colors.YELLOW)
    elif "write" not in scopes:
        typer.echo("This token can log work (steps, runs, draft results, issues, comments).")


@app.command()
def logout() -> None:
    """Forget the API token."""
    cfg = load_config()
    if "token" not in cfg:
        typer.echo("You are not logged in.")
        return
    cfg.pop("token", None)
    save_config(cfg)
    typer.echo("Logged out. The token was removed from the config (revoke it in Cairn if needed).")


@app.command()
def whoami() -> None:
    """Show who you are logged in as."""
    api, slug = connection(need_project=False)
    me = call(lambda: api.get("/api/me"))
    user = (me or {}).get("user")
    if not user:
        fail("The token was not accepted.")
    agent = me.get("agent")
    typer.echo(f"{user['name']} <{user['email']}>")
    if agent:
        typer.echo(f"agent: {agent['name']}")
    typer.echo(f"server: {api.url}")
    typer.echo(f"scopes: {', '.join(me.get('scopes') or [])}")
    if slug:
        source = " (from $CAIRN_PROJECT)" if os.environ.get("CAIRN_PROJECT") else ""
        typer.echo(f"project: {slug}{source}")
    for line in env_override_warnings():
        typer.secho(line, fg=typer.colors.YELLOW, err=True)


@app.command()
def use(project: Annotated[str, typer.Argument(help="Project slug")]) -> None:
    """Set the default project for other commands (saved in the config file).

    If $CAIRN_PROJECT is set, it wins over this: `cairn use` says so; `unset CAIRN_PROJECT`.
    """
    api, _ = connection(need_project=False)
    p = call(lambda: api.get(proj(project)))
    cfg = load_config()
    cfg["project"] = project
    save_config(cfg)
    typer.echo(f"Using project {p.get('name', project)} ({project}).")
    for line in env_override_warnings(cfg):
        typer.secho(line, fg=typer.colors.YELLOW, err=True)


# env var -> config key: what `connection()` reads first
ENV_OVERRIDES = (("CAIRN_PROJECT", "project"), ("CAIRN_URL", "url"), ("CAIRN_TOKEN", "token"))


def env_override_warnings(cfg: dict[str, Any] | None = None) -> list[str]:
    """Warnings for the CAIRN_* env vars that are set and differ from the config file: the env
    var wins, so `cairn use` (or `cairn login`) alone does not change what commands use."""
    cfg = load_config() if cfg is None else cfg
    out: list[str] = []
    for var, key in ENV_OVERRIDES:
        value = (os.environ.get(var) or "").strip()
        saved = str(cfg.get(key) or "").strip()
        if not value or value.rstrip("/") == saved.rstrip("/"):
            continue
        shown = "(a different token)" if key == "token" else f"{value!r}"
        saved_shown = "" if key == "token" else f" (config: {saved or 'none'})"
        out.append(
            f"Warning: ${var} is set to {shown}{saved_shown}; it wins over the config file. "
            f"Run `unset {var}` (and remove it from your shell profile or .env) to use the config."
        )
    return out


# --------------------------------------------------------------------------- run & steps


def _git(cwd: Path, *args: str) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=20
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def git_info(cwd: Path) -> dict[str, Any]:
    """git repo (remote URL without credentials), commit, branch and dirty flag; {} outside git."""
    from cairn.importers.git_log import clean_remote

    commit = _git(cwd, "rev-parse", "HEAD")
    if not commit:
        return {}
    remote = _git(cwd, "config", "--get", "remote.origin.url") or ""
    top = _git(cwd, "rev-parse", "--show-toplevel") or str(cwd)
    status = _git(cwd, "status", "--porcelain", "--untracked-files=no")
    return {
        "repo": clean_remote(remote) if remote else Path(top).name,
        "commit": commit,
        "branch": _git(cwd, "rev-parse", "--abbrev-ref", "HEAD") or "",
        "dirty": bool(status),
    }


def git_diff(cwd: Path) -> str | None:
    """`git diff HEAD`: the uncommitted changes of tracked files (None outside git)."""
    return _git_raw(cwd, "diff", "HEAD")


def _git_raw(cwd: Path, *args: str) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=60
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


LOCKFILES = ("uv.lock", "pixi.lock", "poetry.lock", "environment.yml", "environment.yaml")
CONTAINER_ENV = ("APPTAINER_CONTAINER", "SINGULARITY_CONTAINER", "CONTAINER_IMAGE", "ENROOT_IMAGE")
UENV_ENV = ("UENV_VIEW", "UENV_MOUNT_LIST", "UENV")
CUDA_ENV = ("CUDA_VERSION", "CUDA_HOME", "CUDA_PATH")


def _sha256_file(path: Path) -> str | None:
    try:
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def find_lockfile(cwd: Path) -> dict[str, str] | None:
    """{name, sha256} of the first lock file found here or at the git top folder: uv.lock,
    pixi.lock, poetry.lock, environment.yml, then requirements*.txt."""
    folders = [cwd]
    top = _git(cwd, "rev-parse", "--show-toplevel")
    if top and Path(top) != cwd:
        folders.append(Path(top))
    for folder in folders:
        candidates = [folder / n for n in LOCKFILES] + sorted(folder.glob("requirements*.txt"))
        for path in candidates:
            if path.is_file():
                digest = _sha256_file(path)
                if digest:
                    return {"name": path.name, "sha256": digest}
    return None


def gpu_name() -> str | None:
    """The GPU model from nvidia-smi (None when there is no NVIDIA GPU or tool)."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    names = [line.strip() for line in out.stdout.splitlines() if line.strip()]
    if out.returncode != 0 or not names:
        return None
    return names[0] if len(set(names)) == 1 and len(names) == 1 else f"{len(names)}x {names[0]}"


_PY_VERSION_RE = re.compile(r"Python (\d+\.\d+(?:\.\d+)?\S*)")
_PYTHON_NAME_RE = re.compile(r"^python(\d+(\.\d+)?)?$")


def _python_version_of(executable: str | Path) -> str | None:
    """`<executable> --version` -> "3.12.7" (None when it does not run)."""
    try:
        out = subprocess.run(
            [str(executable), "--version"], capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return None
    m = _PY_VERSION_RE.search(f"{out.stdout}\n{out.stderr}")
    return m.group(1)[:100] if m and out.returncode == 0 else None


def _up_to_git_top(cwd: Path) -> list[Path]:
    """cwd and its parents up to the git top folder (only cwd outside a git repo)."""
    folders = [cwd]
    top = _git(cwd, "rev-parse", "--show-toplevel")
    if not top:
        return folders
    top_path, here = Path(top).resolve(), cwd.resolve()
    if top_path == here or top_path not in here.parents:
        return folders
    for parent in here.parents:
        folders.append(parent)
        if parent == top_path:
            break
    return folders


# Commands that run their arguments in the project's own environment (.venv first).
_ENV_RUNNERS = {"uv", "poetry", "pdm", "hatch", "rye", "pipenv", "pixi"}


def _command_tokens(command: list[str]) -> list[str]:
    """The words of a command, also inside shell strings (`bash -c "python3 train.py"`)."""
    out: list[str] = []
    for part in command:
        if " " in part.strip():
            try:
                out.extend(shlex.split(part))
                continue
            except ValueError:
                pass
        out.append(part)
    return out


def _shebang_python(exe: str) -> str | None:
    """The interpreter of a Python console script (torchrun, accelerate, ...), or None."""
    try:
        with open(exe, "rb") as f:
            first = f.readline(300).decode(errors="replace").strip()
    except OSError:
        return None
    if not first.startswith("#!") or "python" not in first:
        return None
    parts = first[2:].split()
    if parts and Path(parts[0]).name == "env":
        parts = [p for p in parts[1:] if not p.startswith("-")]
        return shutil.which(parts[0]) if parts else None
    return parts[0] if parts else None


def experiment_python(cwd: Path, command: list[str]) -> str | None:
    """The Python version the command itself runs with, not the one of this CLI.

    In this order: a Python inside the command (`python3 train.py`, `srun python train.py`,
    `bash -c "python3 train.py"`), the project's `.venv` for `uv run` and similar runners, the
    interpreter of a Python console script (`torchrun train.py`), the active $VIRTUAL_ENV or
    $CONDA_PREFIX, the project's `.venv`, a `.python-version` file, then the first python on PATH.
    None when no Python is found."""
    tokens = _command_tokens(command)
    folders = _up_to_git_top(cwd)

    def venv_version() -> str | None:
        for folder in folders:
            exe = folder / ".venv" / "bin" / "python"
            if exe.exists() and (version := _python_version_of(exe)):
                return version
        return None

    if tokens and Path(tokens[0]).name in _ENV_RUNNERS:
        if version := venv_version():
            return version
    else:
        for tok in tokens:
            if _PYTHON_NAME_RE.match(Path(tok).name):
                exe = shutil.which(tok) if "/" not in tok else str(cwd / tok)
                if exe and (version := _python_version_of(exe)):
                    return version
        for tok in tokens:
            if tok.startswith("-") or "=" in tok:
                continue
            exe = shutil.which(tok) if "/" not in tok else str(cwd / tok)
            interpreter = _shebang_python(exe) if exe else None
            if interpreter and (version := _python_version_of(interpreter)):
                return version
    for var in ("VIRTUAL_ENV", "CONDA_PREFIX"):
        env_dir = os.environ.get(var)
        if env_dir and (version := _python_version_of(Path(env_dir) / "bin" / "python")):
            return version
    if version := venv_version():
        return version
    for folder in folders:
        pin = folder / ".python-version"
        if pin.is_file():
            try:
                text = pin.read_text(errors="replace").strip().splitlines()
            except OSError:
                text = []
            if text and text[0].strip():
                return text[0].strip()[:100]
    for name in ("python3", "python"):
        exe = shutil.which(name)
        if exe and (version := _python_version_of(exe)):
            return version
    return None


def run_trail(
    cwd: Path,
    git: dict[str, Any],
    wall_s: float | None = None,
    python: str | None = None,
) -> dict[str, Any]:
    """code / environment / compute of a run, from this machine (never secrets).

    `python` is the version of the experiment's Python (see experiment_python)."""
    code: dict[str, Any] = {}
    if git:
        code = {k: git[k] for k in ("repo", "commit", "branch", "dirty") if git.get(k) is not None}
        if git.get("dirty"):
            diff = git_diff(cwd)
            if diff is not None:
                code["diff_sha256"] = hashlib.sha256(diff.encode()).hexdigest()
    env: dict[str, Any] = {"host": socket.gethostname().split(".")[0]}
    if python:
        env["python"] = python
    lock = find_lockfile(cwd)
    if lock:
        env["lockfile"] = lock
    for key, names in (("container_image", CONTAINER_ENV), ("uenv", UENV_ENV), ("cuda", CUDA_ENV)):
        value = next((os.environ[n] for n in names if os.environ.get(n)), None)
        if value:
            env[key] = value[:300]
    if os.environ.get("SLURM_JOB_ID"):
        env["slurm_job_id"] = os.environ["SLURM_JOB_ID"][:100]
    gpu = gpu_name()
    if gpu:
        env["gpu"] = gpu
    compute: dict[str, Any] = {}
    if wall_s is not None:
        compute["wall_s"] = round(wall_s, 1)
    nodes = os.environ.get("SLURM_NNODES") or os.environ.get("SLURM_JOB_NUM_NODES")
    if nodes and nodes.isdigit():
        compute["nodes"] = int(nodes)
    if _slurm_restart() > 0:
        # a requeued job: wall_s is the time of this (last) attempt; the run's duration is
        # then wall_s, not the time from the first start (queue waits, earlier attempts)
        compute["attempts"] = _slurm_restart() + 1
    out: dict[str, Any] = {"environment": env}
    if code:
        out["code"] = code
    if compute:
        out["compute"] = compute
    return out


def env_subset(
    extra: list[str] | None = None, python: str | None = None
) -> tuple[dict[str, Any], list[str]]:
    """A safe subset of the environment (never anything that looks like a secret).

    `python` is the version of the experiment's Python (not the one of this CLI)."""
    env: dict[str, Any] = {
        "host": socket.gethostname().split(".")[0],
        "platform": platform.platform(terse=True),
    }
    if python:
        env["python"] = python
    refused: list[str] = []
    for name in [*SAFE_ENV, *(extra or [])]:
        if SECRET_RE.search(name):
            refused.append(name)
            continue
        if name in os.environ:
            env[name] = os.environ[name][:500]
    return env, refused


def resolve_io(api: Api, slug: str, values: list[str]) -> tuple[list[dict[str, str]], list[str]]:
    """'type:key' -> ref. A path -> the pointer with that path, if Cairn knows it."""
    refs: list[dict[str, str]] = []
    paths: list[str] = []
    for v in values or []:
        kind, sep, key = v.partition(":")
        if sep and kind in ENTITY_TYPES and key and not key.startswith("//"):
            refs.append({"type": kind, "id": key})
            continue
        found = _find_pointer(api, slug, v)
        if found:
            refs.append({"type": "pointer", "id": found})
        else:
            paths.append(v)
    return refs, paths


def _find_pointer(api: Api, slug: str, path: str) -> str | None:
    name = path.rstrip("/").split("/")[-1] or path
    try:
        page = api.get(proj(slug, "/pointers"), params={"q": name, "limit": 100})
    except CliError:
        return None
    absolute = str(Path(path).expanduser().resolve()) if "://" not in path else path
    for p in (page or {}).get("items", []):
        if path in (p.get("path"), p.get("full_path")) or absolute == p.get("full_path"):
            return p["id"]
    return None


def _now() -> str:
    return datetime.now(UTC).isoformat()


_SEED_TOKEN = re.compile(r"^(?:--)?(?:random_)?seed[=:](-?\d+)$", re.I)


def seed_from_command(command: list[str]) -> int | None:
    """The seed a command sets: `SEED=1 python …`, `env SEED=1 …`, `--seed 1`, `--seed=1`,
    `seed=1` (Hydra). None when it sets none."""
    for i, tok in enumerate(command):
        if m := _SEED_TOKEN.match(tok):
            return int(m.group(1))
        if tok.lower() in ("--seed", "--random-seed", "--random_seed") and i + 1 < len(command):
            nxt = command[i + 1]
            if re.fullmatch(r"-?\d+", nxt):
                return int(nxt)
    return None


def _value(text: str) -> Any:
    """'0.001' -> 0.001, '64' -> 64, 'true' -> True, anything else stays text."""
    try:
        return json.loads(text)
    except ValueError:
        return text


def parse_config(items: list[str]) -> dict[str, Any]:
    """--config lr=0.001 --config model=unet, or --config settings.json (a JSON object)."""
    out: dict[str, Any] = {}
    for item in items:
        if "=" in item:
            k, _, v = item.partition("=")
            if k.strip():
                out[k.strip()] = _value(v.strip())
            continue
        path = Path(item).expanduser()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            fail(f"--config {item}: give KEY=VALUE or a JSON file ({e})")
        if not isinstance(data, dict):
            fail(f"--config {item}: the JSON file must hold an object of settings")
        out.update(data)
    return out


# --------------------------------------------------------------------------- sweeps (item 3)

_SCRIPT_SUFFIXES = (".py", ".sh", ".jl", ".r", ".R", ".lua", ".ipynb")
_SKIP_CONFIG_KEY = re.compile(r"^(config[-_]?name|config[-_]?path|output.*|out[-_]?dir|log.*|m|hydra\..*)$",
                              re.I)  # fmt: skip
_SEED_KEY = re.compile(r"^(random[-_]?)?seed$", re.I)
_CONFIG_KEY = re.compile(r"^[A-Za-z_][\w.\-/@]*$")
_ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
MAX_AUTO_CONFIG = 50


def _script_start(tokens: list[str]) -> int:
    """Index of the first argument of the experiment script (after `train.py` or `-m pkg`)."""
    for i, tok in enumerate(tokens):
        if tok.endswith(_SCRIPT_SUFFIXES) and not tok.startswith("-"):
            return i + 1
    for i, tok in enumerate(tokens[:-1]):
        if tok == "-m":
            return i + 2
    for i, tok in enumerate(tokens):  # the program itself (after env assignments)
        if not _ENV_ASSIGN.match(tok) and tok != "env":
            return i + 1
    return len(tokens)


def _is_path(value: str) -> bool:
    if not value or len(value) > 1000 or value.startswith("-"):
        return False
    if "/" not in value and "." not in value:
        return False
    try:
        return Path(value).expanduser().exists()
    except (OSError, ValueError):
        return False


def _is_number(text: str) -> bool:
    return bool(re.fullmatch(r"-?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?", text))


def config_from_command(command: list[str]) -> dict[str, Any]:
    """The settings a command sets: `--lr 0.1`, `--lr=0.1`, `--fp16` (true) and Hydra
    `model.lr=0.001`, `+x=1`, `++x=1`, after the script name. Values that are existing paths,
    the seed (it has its own field) and keys like config-name, output*, log* are skipped.
    At most 50 keys."""
    tokens = _command_tokens(command)
    start = _script_start(tokens)
    out: dict[str, Any] = {}
    i = start
    while i < len(tokens) and len(out) < MAX_AUTO_CONFIG:
        tok = tokens[i]
        i += 1
        key: str | None = None
        raw: str | None = None
        if tok.startswith("--") and len(tok) > 2:
            body = tok[2:]
            if "=" in body:
                key, _, raw = body.partition("=")
            else:
                key = body
                nxt = tokens[i] if i < len(tokens) else None
                hydra_next = nxt is not None and re.match(r"^\+{0,2}[A-Za-z_][\w.\-/@]*=", nxt)
                if (
                    nxt is not None
                    and not hydra_next
                    and (not nxt.startswith("-") or _is_number(nxt))
                ):
                    raw = nxt
                    i += 1
                else:
                    raw = None  # a flag
        elif tok.startswith("-"):
            continue  # short options are too ambiguous
        elif "=" in tok:
            key, _, raw = tok.lstrip("+").partition("=")
        else:
            continue
        key = (key or "").strip()
        if not key or not _CONFIG_KEY.match(key) or _SKIP_CONFIG_KEY.match(key):
            continue
        if _SEED_KEY.match(key) or SECRET_RE.search(key):
            continue
        if raw is None:
            out[key] = True
            continue
        if _is_path(raw):
            continue
        out[key] = _value(raw)
    return out


def default_group(group: str) -> str:
    """--group, else $CAIRN_GROUP, else <SLURM_JOB_NAME>-<SLURM_ARRAY_JOB_ID> in a Slurm array."""
    if group:
        return group
    if os.environ.get("CAIRN_GROUP"):
        return os.environ["CAIRN_GROUP"][:200]
    array = os.environ.get("SLURM_ARRAY_JOB_ID")
    if array:
        name = os.environ.get("SLURM_JOB_NAME") or "array"
        return f"{name}-{array}"[:200]
    return ""


def slurm_client_key() -> str | None:
    """One key per Slurm job (and array task), so a requeued job joins its run."""
    job = os.environ.get("SLURM_JOB_ID")
    if not job:
        return None
    cluster = os.environ.get("SLURM_CLUSTER_NAME") or "-"
    task = os.environ.get("SLURM_ARRAY_TASK_ID") or "-"
    return f"slurm:{cluster}:{job}:{task}"[:100]


_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")
_WANDB_URL = re.compile(r"https?://[^\s]*wandb\.ai/[^/\s]+/[^/\s]+/runs/[A-Za-z0-9]+")
_MLFLOW_URL = re.compile(r"View run .* at: (https?://\S+)")


class _LinkScanner:
    """Finds the first tracker link (a W&B or MLflow run URL) in the output, line by line."""

    def __init__(self, on_found: Callable[[str], None] | None = None) -> None:
        self.buf = b""
        self.url: str | None = None
        self.on_found = on_found
        self.lock = threading.Lock()

    def feed(self, data: bytes) -> None:
        if self.url is not None:
            return
        with self.lock:
            self.buf += data
            *lines, self.buf = re.split(rb"\r\n|\r|\n", self.buf)
            if len(self.buf) > 8192:
                self.buf = self.buf[-8192:]
        for raw in lines:
            if self.url is None:
                self._line(raw.decode("utf-8", errors="replace"))

    def flush(self) -> None:
        if self.buf and self.url is None:
            self._line(self.buf.decode("utf-8", errors="replace"))
        self.buf = b""

    def _line(self, line: str) -> None:
        line = _ANSI.sub("", line)
        m = _WANDB_URL.search(line)
        url = m.group(0) if m else None
        if url is None and (m2 := _MLFLOW_URL.search(line)):
            url = m2.group(1).rstrip(".,;")
        if url and self.url is None:
            self.url = url
            if self.on_found is not None:
                try:
                    self.on_found(url)
                except Exception:  # noqa: BLE001 - never break the output copy
                    pass


_WANDB_RUN_DIR = re.compile(r"^run-\d{8}_\d{6}-([A-Za-z0-9]+)$")


def _wandb_same_host(meta: dict[str, Any]) -> bool:
    host = str(meta.get("host") or "")
    return not host or host.split(".")[0] == socket.gethostname().split(".")[0]


def _wandb_same_args(meta: dict[str, Any], command: list[str] | None) -> bool:
    """The run's arguments (wandb-metadata.json `args`) appear in this command, in order."""
    args = meta.get("args")
    if not command or not isinstance(args, list):
        return False
    want, tokens = [str(a) for a in args], [str(t) for t in command]
    n = len(want)
    return any(tokens[i : i + n] == want for i in range(len(tokens) - n + 1))


def wandb_url_from_files(cwd: Path, since: float, command: list[str] | None = None) -> str | None:
    """After the run: the W&B run folder this command made (+ $WANDB_ENTITY/$WANDB_PROJECT).

    `wandb/latest-run` is shared by every job in the folder, so it is not trusted alone: the
    run folders made after `since` on this host count (wandb-metadata.json); when there are
    several, only the one with this command's arguments. No single match gives no link, rather
    than another job's run."""
    entity, wproject = os.environ.get("WANDB_ENTITY"), os.environ.get("WANDB_PROJECT")
    if not entity or not wproject:
        return None
    base = Path(os.environ.get("WANDB_DIR") or cwd)
    for root in (base / "wandb", base):
        try:
            if not root.is_dir():
                continue
            folders = [d for d in root.iterdir() if _WANDB_RUN_DIR.match(d.name) and d.is_dir()]
        except OSError:
            continue
        found: list[tuple[str, dict[str, Any]]] = []
        for d in folders:
            meta_file = d / "files" / "wandb-metadata.json"
            try:
                if not meta_file.is_file() or meta_file.stat().st_mtime < since - 5:
                    continue
                meta = json.loads(meta_file.read_text(encoding="utf-8") or "{}")
            except (OSError, ValueError):
                continue
            m = _WANDB_RUN_DIR.match(d.name)
            if m and isinstance(meta, dict) and _wandb_same_host(meta):
                found.append((m.group(1), meta))
        if len(found) > 1:
            found = [f for f in found if _wandb_same_args(f[1], command)]
        if len(found) == 1:
            return f"https://wandb.ai/{entity}/{wproject}/runs/{found[0][0]}"
        if found:
            return None  # more than one: not sure which one is ours
    return None


def tracker_env(env: dict[str, str], group: str, run_url: str | None) -> None:
    """Tell W&B about the Cairn run (only what is not set already)."""
    if group and not env.get("WANDB_RUN_GROUP"):
        env["WANDB_RUN_GROUP"] = group
    if run_url and not env.get("WANDB_NOTES"):
        env["WANDB_NOTES"] = f"cairn: {run_url}"
    tags = [t for t in (env.get("WANDB_TAGS") or "").split(",") if t.strip()]
    if "cairn" not in tags:
        env["WANDB_TAGS"] = ",".join([*tags, "cairn"])


# --------------------------------------------------------------------------- run files (item 8)

SAVE_MAX_FILES = 20
SAVE_MAX_BYTES = 50 * 1024 * 1024
SAVE_FILE_MAX_BYTES = 10 * 1024 * 1024
_TEXT_SUFFIXES = {".csv", ".tsv", ".json", ".txt", ".log", ".md", ".yaml", ".yml", ".ipynb",
                  ".html", ".jsonl", ".svg", ".tex", ".py", ".cfg", ".toml", ".ini"}  # fmt: skip


def save_matches(cwd: Path, patterns: list[str]) -> list[Path]:
    """The files the --save globs match (relative to cwd; absolute globs work too), in order."""
    import glob

    seen: set[Path] = set()
    out: list[Path] = []
    for pat in patterns:
        full = pat if os.path.isabs(pat) else str(cwd / pat)
        for hit in sorted(glob.glob(full, recursive=True)):
            p = Path(hit)
            if p.is_file() and p.resolve() not in seen:
                seen.add(p.resolve())
                out.append(p)
    return out


def _content_type(path: Path) -> str:
    import mimetypes

    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def attachment_refusal(name: str, data: bytes) -> str | None:
    """Why the server would refuse this file as an attachment (type or content), else None."""
    from cairn.attachments import AttachmentError, detect_type

    try:
        detect_type(name, data)
    except AttachmentError as e:
        return str(e)
    return None


def save_run_files(api: Api, slug: str, run_id: str, cwd: Path, patterns: list[str]) -> int:
    """Upload the files the --save globs match to the run (caption = the path). Text files
    with a secret in them are skipped. Returns how many were saved (or queued)."""
    from cairn.vault.secretscan import has_secret

    files = save_matches(cwd, patterns)
    if not files:
        typer.secho(f"--save matched no file ({', '.join(patterns)}).", fg=typer.colors.YELLOW,
                    err=True)  # fmt: skip
        return 0
    saved, total, skipped = 0, 0, []
    queued_before = api.queued
    for path in files:
        if saved >= SAVE_MAX_FILES:
            skipped.append(f"{path.name} (more than {SAVE_MAX_FILES} files)")
            continue
        try:
            size = path.stat().st_size
        except OSError as e:
            skipped.append(f"{path.name} ({e})")
            continue
        if size > SAVE_FILE_MAX_BYTES:
            skipped.append(f"{path.name} (over {SAVE_FILE_MAX_BYTES // (1024 * 1024)} MB)")
            continue
        if total + size > SAVE_MAX_BYTES:
            skipped.append(f"{path.name} (over {SAVE_MAX_BYTES // (1024 * 1024)} MB per run)")
            continue
        data = path.read_bytes()
        is_text = path.suffix.lower() in _TEXT_SUFFIXES or b"\x00" not in data[:8192]
        if is_text and has_secret(data):
            typer.secho(f"Not saved: {path.name} looks like it holds a secret.",
                        fg=typer.colors.YELLOW, err=True)  # fmt: skip
            continue
        try:
            rel = str(path.resolve().relative_to(cwd.resolve()))
        except ValueError:
            rel = path.name
        # the server's type check (extension + content), here too: offline, a refused file
        # would wait in the outbox and stop `cairn sync` for the whole project
        why_not = attachment_refusal(path.name, data)
        if why_not:
            skipped.append(f"{rel} ({why_not})")
            continue
        try:
            api.upload(
                proj(slug, f"/runs/{run_id}/attachments"),
                path.name,
                data,
                content_type=_content_type(path),
                form={"caption": rel},
            )
        except CliError as e:
            skipped.append(f"{path.name} ({e})")
            continue
        saved += 1
        total += size
    for why in skipped:
        typer.secho(f"Not saved: {why}", fg=typer.colors.YELLOW, err=True)
    if saved:
        offline = api.queued > queued_before
        word = "Kept" if offline else "Saved"
        where = " in the local outbox" if offline else ""
        typer.secho(f"{word} {saved} file{'s' if saved != 1 else ''}{where}",
                    fg=typer.colors.BLUE, err=True)  # fmt: skip

    return saved


@app.command(
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def run(
    command: Annotated[list[str], typer.Argument(help="The command, after --", metavar="-- CMD")],
    why: Annotated[str, typer.Option("--why", "-m", help="Why you run this")] = "",
    title: Annotated[
        str,
        typer.Option(
            "--title", "--name", help="Name of the run and the step (default: the command)"
        ),
    ] = "",
    stage: Annotated[
        str,
        typer.Option(help="Lifecycle stage of the step (default: train, or other with --no-run)"),
    ] = "",
    group: Annotated[
        str,
        typer.Option(
            help="Group of the new run, e.g. a sweep name (default: $CAIRN_GROUP, or "
            "<job name>-<array id> in a Slurm array)"
        ),
    ] = "",
    inputs: Annotated[
        list[str] | None, typer.Option("--in", help="Input: type:key or a path (repeat)")
    ] = None,
    outputs: Annotated[
        list[str] | None, typer.Option("--out", help="Output: type:key or a path (repeat)")
    ] = None,
    run_id: Annotated[
        str | None,
        typer.Option(
            "--run",
            help="Attach to this existing run instead of making a new one.",
        ),
    ] = None,
    no_run: Annotated[
        bool,
        typer.Option("--no-run", help="Only log a step; make no run (for data or code jobs)."),
    ] = False,
    metrics_file: Annotated[
        Path | None,
        typer.Option(
            "--metrics",
            help="A JSON file of metrics the command writes, e.g. metrics.json. The command can "
            "also write to the file in $CAIRN_METRICS_FILE.",
        ),
    ] = None,
    env_names: Annotated[
        list[str] | None, typer.Option("--env", help="Also record this env variable (repeat)")
    ] = None,
    note: Annotated[
        str, typer.Option("--note", help="The outcome: what came out of it (saved on the step)")
    ] = "",
    no_output: Annotated[
        bool,
        typer.Option("--no-output", help="Do not keep the last lines of the output on the run."),
    ] = False,
    force: Annotated[
        bool,
        typer.Option("--force", help="Run even when a run with the same code and data exists."),
    ] = False,
    seed: Annotated[
        int | None,
        typer.Option(
            "--seed",
            help="The random seed of the run (default: from the command, e.g. SEED=1 or "
            "--seed 1). Runs that differ only by seed fold into one row.",
        ),
    ] = None,
    config_items: Annotated[
        list[str] | None,
        typer.Option(
            "--config",
            help="A setting of the run, KEY=VALUE (repeat), or a JSON file of settings. "
            "Compare shows them side by side. It wins over settings read from the command.",
        ),
    ] = None,
    no_auto_config: Annotated[
        bool,
        typer.Option(
            "--no-auto-config",
            help="Do not read settings from the command (--lr 0.1, model.lr=0.001).",
        ),
    ] = False,
    no_tracker_link: Annotated[
        bool,
        typer.Option(
            "--no-tracker-link",
            help="Do not look for a W&B or MLflow run link in the output, and do not set "
            "WANDB_RUN_GROUP / WANDB_NOTES / WANDB_TAGS.",
        ),
    ] = False,
    save: Annotated[
        list[str] | None,
        typer.Option(
            "--save",
            help="After the command: keep these files on the run (a glob, repeat), e.g. "
            '"out/*.png". At most 20 files, 50 MB.',
        ),
    ] = None,
    redo_of: Annotated[
        str | None,
        typer.Option("--redo-of", help="This run redoes run ID (after a fix or a failure)."),
    ] = None,
    reproduces: Annotated[
        str | None,
        typer.Option("--reproduces", help="This run reproduces run ID (an independent rerun)."),
    ] = None,
    offline: Annotated[
        bool,
        typer.Option(
            "--offline",
            help="Do not call Cairn: keep the run in the local outbox; send it with cairn sync.",
        ),
    ] = False,
    project: ProjectOpt = None,
) -> None:
    """Run a command and record it as a run in Experiments, with the step that ran it.

    The run gets the status (done or failed, from the exit code), the code (git commit and the
    uncommitted changes), the environment (the command's Python, lock file, container, GPU), the
    wall time, the settings from the command (--lr 0.1, model.lr=0.001), the metrics the command
    writes, the last lines of its output and the W&B / MLflow run link it prints. A run stopped
    by SIGTERM (time limit, preemption, requeue, scancel) is marked failed: "killed (time limit
    or preempted)"; the record is written before the signal goes on to the command. The command
    gets $CAIRN_RUN_ID, $CAIRN_SEED, $CAIRN_CONFIG_JSON and $CAIRN_METRICS_FILE.
    Before a new run, Cairn looks for a run with the same code and data and asks first.
    When Cairn cannot be reached, the run is kept in the local outbox: send it with cairn sync.
    Use --run ID to attach to an existing run, or --no-run to log only a step.
    """
    global LAST_RUN_ID, _QUIET_SYNC_DONE
    if offline:
        _QUIET_SYNC_DONE = True  # --offline: no network try at all
    stage = stage or ("other" if no_run else "train")
    if stage not in STAGES:
        fail(f"Unknown stage {stage!r}. Use one of: {', '.join(STAGES)}")
    if not command:
        fail("Give the command after --, for example: cairn run -m 'why' -- python train.py")
    if run_id and no_run:
        fail("Use either --run ID or --no-run, not both.")
    if redo_of and reproduces:
        fail("Use either --redo-of or --reproduces, not both.")
    if (redo_of or reproduces) and (run_id or no_run):
        fail("--redo-of and --reproduces make a new run: leave out --run and --no-run.")
    if save and no_run:
        fail("--save keeps files on a run: leave out --no-run.")
    api, slug = connection(project)
    if offline:
        api.offline = True
    if run_id:
        # fail before the command runs: a wrong id would lose the step
        try:
            api.get(proj(slug, f"/runs/{run_id}"))
        except CliError as e:
            if e.status == 404:
                fail(
                    f"Run {run_id} was not found in project {slug}. Check the id, or leave out --run."
                )
            if not api.offline:
                typer.secho(f"Could not check the run ({e}); running anyway.",
                            fg=typer.colors.YELLOW, err=True)  # fmt: skip
    cwd = Path.cwd()
    git = git_info(cwd)
    python = experiment_python(cwd, command)
    env, refused = env_subset(env_names, python=python)
    for name in refused:
        typer.secho(f"Not recording ${name}: it looks like a secret.", fg=typer.colors.YELLOW)
    if git.get("branch"):
        env["git_branch"] = git["branch"]
    if git:
        env["git_dirty"] = git["dirty"]
    in_refs, in_paths = resolve_io(api, slug, inputs or [])
    out_refs, out_paths = resolve_io(api, slug, outputs or [])
    cmd_text = shlex.join(command)
    name = (title or " ".join(command))[:300]
    diff = git_diff(cwd) if git.get("dirty") else None
    group = default_group(group)
    run_config = parse_config(config_items or [])
    if not no_auto_config and not no_run:
        auto = config_from_command(command)
        if auto:
            run_config = {**auto, **run_config}  # --config wins
    if run_config and not no_run and not run_id:
        shown = ", ".join(f"{k}={v}" for k, v in list(run_config.items())[:12])
        more = f" (+{len(run_config) - 12} more)" if len(run_config) > 12 else ""
        typer.secho(f"Settings: {shown}{more}", fg=typer.colors.BLUE, err=True)
    run_seed = seed if seed is not None else seed_from_command(command)
    if not run_id and not no_run and not force and not api.offline:
        _ask_if_same_run(api, slug, git, cmd_text, in_refs, diff, config=run_config, seed=run_seed)
    how_parts = []
    if in_paths:
        how_parts.append("Inputs (not in Cairn):\n" + "\n".join(f"- `{p}`" for p in in_paths))
    if out_paths:
        how_parts.append("Outputs (not in Cairn):\n" + "\n".join(f"- `{p}`" for p in out_paths))
    if git.get("dirty"):
        how_parts.append("The git working tree had uncommitted changes.")
        typer.secho(
            "Warning: the git working tree has uncommitted changes, so this commit alone does not "
            "say which code ran. Commit first to make the run reproducible.",
            fg=typer.colors.YELLOW,
            err=True,
        )
    _close_earlier_attempts(api, slug)
    started = _now()
    made_run = False
    if not run_id and not no_run:
        made_run = True
        rerun_ref, rerun_kind = (redo_of, "redo") if redo_of else (reproduces, "reproduce")
        run_id, requeued = _start_run(
            api, slug, name, why, group, in_refs, started, git, diff,
            config=run_config, seed=run_seed,
            client_key=slurm_client_key_for(cmd_text, config=run_config, seed=run_seed,
                                            name=name, group=group),
            rerun_of=rerun_ref, rerun_kind=rerun_kind if rerun_ref else None,
        )  # fmt: skip
        if requeued:
            restart = os.environ.get("SLURM_RESTART_COUNT") or "?"
            how_parts.append(f"Requeued (restart {restart}): this attempt joins the same run.")
    LAST_RUN_ID = run_id
    local_run = bool(run_id and run_id.startswith("local:"))
    body: dict[str, Any] = {
        "stage": stage,
        "title": name[:500],
        "why": why,
        "how": "\n\n".join(how_parts),
        "command": cmd_text,
        "cwd": str(cwd),
        "git_repo": git.get("repo", ""),
        "git_commit": git.get("commit", ""),
        "env": env,
        "run_id": run_id,
        "source": "cli",
        "inputs": in_refs,
        "outputs": out_refs,
    }
    step_id = None
    try:
        step = api.post(proj(slug, "/steps/start"), json={**body, "started_at": started})
        step_id = step["id"]
        _warn_open_issues(api, step)
    except CliError as e:
        typer.secho(
            f"Could not start the step in Cairn ({e}); running anyway.",
            fg=typer.colors.YELLOW,
            err=True,
        )
    # The command can write its metrics (a JSON object) to this file.
    metrics_tmp: Path | None = None
    child_env = dict(os.environ)
    if run_id:
        fd, tmp_name = tempfile.mkstemp(prefix="cairn-metrics-", suffix=".json")
        os.close(fd)
        metrics_tmp = Path(tmp_name)
        child_env["CAIRN_METRICS_FILE"] = str(metrics_tmp)
        child_env["CAIRN_RUN_ID"] = run_id
    # the seed and the settings of this run, for the command (never those of an outer run)
    child_env.pop("CAIRN_SEED", None)
    child_env.pop("CAIRN_CONFIG_JSON", None)
    if run_seed is not None and not no_run:
        child_env["CAIRN_SEED"] = str(run_seed)
    if run_config and not no_run:
        child_env["CAIRN_CONFIG_JSON"] = json.dumps(run_config, default=str)
    # Not $CAIRN_STEP: `cairn step finish` inside the command would finish this run's step (or
    # an outer step of the shell) instead of the step the command started itself.
    child_env.pop("CAIRN_STEP", None)
    if step_id:
        child_env["CAIRN_PARENT_STEP"] = str(step_id)
    child_env["CAIRN_SESSION"] = SESSION_ID  # a `cairn note` inside joins this session
    scanner: _LinkScanner | None = None
    t_start = time.time()
    if made_run and run_id and not no_tracker_link:
        run_url = None if local_run else link(api, f"/p/{slug}/runs/{run_id}")
        tracker_env(child_env, group, run_url)

        def on_link(url: str) -> None:
            if local_run:
                return
            path = proj(slug, f"/runs/{run_id}")
            threading.Thread(target=_patch_quietly, args=(api, path, {"tracker_url": url}),
                             daemon=True).start()  # fmt: skip

        scanner = _LinkScanner(on_link)
    # what the end of the run needs, known now: the end can be written in a signal handler
    trail = run_trail(cwd, git, None, python=python) if run_id else {}
    live_tail = _Tail()
    guard = _RunGuard(
        api, slug, run_id=run_id, made_run=made_run, step_id=step_id,
        step_body=body, started=started, trail=trail, tail=live_tail,
        metrics_paths=[metrics_tmp, metrics_file],
    )  # fmt: skip
    guard.start()
    t0 = time.monotonic()
    beat = _Heartbeat(api, slug, run_id) if made_run and run_id and not local_run else None
    tail, sig = "", None
    try:
        code, tail, sig = _run_child(
            command, env=child_env, capture=not no_output, scanner=scanner, tail=live_tail,
            on_signal=guard.on_signal,
        )  # fmt: skip
    except FileNotFoundError:
        code = 127
        typer.secho(f"Command not found: {command[0]}", fg=typer.colors.RED, err=True)
    finally:
        guard.stop()
        if beat is not None:
            beat.stop()
    duration = time.monotonic() - t0
    ended = _now()
    # a stop signal always ends the run as killed; a warning signal only when the command failed
    killed = sig is not None and (sig not in WARN_SIGNALS or code != 0)
    status = "done" if code == 0 and not killed else "failed"
    outcome = note.strip()
    end_reason = ""
    ignored: dict[int, Any] = {}
    if sig is not None:
        # SIGKILL may follow: short timeouts, the outbox after one failure, and another
        # signal does not stop the saving of the end
        api.hurry()
        for s_ in (*STOP_SIGNALS, *WARN_SIGNALS):
            if s_ != getattr(signal, "SIGINT", None):
                with contextlib.suppress(ValueError, OSError):
                    ignored[s_] = signal.signal(s_, signal.SIG_IGN)
    if killed:
        end_reason = stop_reason(sig)
        outcome = outcome or f"Stopped: {end_reason}. Metrics written so far are kept."
        typer.secho(f"The command was stopped by {signal.Signals(sig).name}: {end_reason}.",
                    fg=typer.colors.YELLOW, err=True)  # fmt: skip
    elif code != 0:
        end_reason = f"exit code {code}"  # the run keeps why it failed (the step keeps the code)
    metrics = _read_metrics([metrics_tmp, metrics_file]) if run_id else {}
    tracker_url = None
    if run_id and made_run and not no_tracker_link:
        if scanner is not None:
            scanner.flush()
            tracker_url = scanner.url
        tracker_url = tracker_url or wandb_url_from_files(cwd, t_start, command)
    if guard.records:
        # the end was written to the outbox at the signal: replace it with the real end, then
        # send it (online) in a few seconds
        guard.finalize(ended_at=ended, status=status, exit_code=code, end_reason=end_reason,
                       outcome=outcome, wall_s=duration, metrics=metrics, tail=tail,
                       tracker_url=tracker_url)  # fmt: skip
        sent = _flush_outbox(api, slug, budget_s=10.0)
        if save and run_id:
            save_run_files(api, slug, run_id, cwd, save)
        what = "Run" if made_run else "Step"
        if sent and not any((guard.box.dir / f"{n}.json").exists() for _m, _p, n in guard.records):
            where = link(api, f"/p/{slug}/runs/{run_id}") if run_id else "sent"
            typer.secho(f"{what} {status} in {duration:.1f}s (exit code {code}): {where}",
                        fg=typer.colors.RED if status == "failed" else typer.colors.GREEN,
                        err=True)  # fmt: skip
        else:
            typer.secho(f"{what} {status} in {duration:.1f}s (exit code {code}); its end is "
                        "saved in the local outbox. Send it with: cairn sync",
                        fg=typer.colors.YELLOW, err=True)  # fmt: skip
        if metrics_tmp is not None:
            metrics_tmp.unlink(missing_ok=True)
        _restore_signals(ignored)
        raise typer.Exit(code)
    guard.update(metrics=metrics, tail=guard.clean(tail) if tail.strip() else "")
    guard.ended(ended_at=ended, status=status, exit_code=code, end_reason=end_reason,
                outcome=outcome, wall_s=duration)  # fmt: skip
    finish: dict[str, Any] = {"exit_code": code, "status": status, "ended_at": ended}
    if outcome:
        finish["outcome"] = outcome
    try:
        if step_id:
            api.post(proj(slug, f"/steps/{step_id}/finish"), json=finish)
        else:
            step = api.post(
                proj(slug, "/steps"),
                json={
                    **body,
                    "status": status,
                    "exit_code": code,
                    "started_at": started,
                    "ended_at": ended,
                    **({"outcome": outcome} if outcome else {}),
                },
            )
            step_id = step["id"]
            _warn_open_issues(api, step)
        if not run_id and not api.queued:
            typer.secho(
                f"Step {status} in {duration:.1f}s (exit code {code}): "
                f"{link(api, f'/p/{slug}/steps/{step_id}')}",
                fg=typer.colors.GREEN if code == 0 else typer.colors.RED,
                err=True,
            )
    except CliError as e:
        typer.secho(f"Could not log the step: {e}", fg=typer.colors.RED, err=True)
        typer.echo(json.dumps({**body, "exit_code": code, "status": status}), err=True)
    if run_id and step_id is None and not made_run:
        typer.secho(
            f"Ran in {duration:.1f}s (exit code {code}), but the step was not saved in Cairn.",
            fg=typer.colors.RED,
            err=True,
        )
    elif run_id:
        # a run made here gets done/failed; an existing run (--run) keeps its status, because
        # it may have more steps
        _finish_run(
            api,
            slug,
            run_id,
            cwd,
            git,
            duration,
            python,
            status if made_run else None,
            metrics,
            output_tail=tail if made_run else "",
            # always for a run made here ("" when it ended well): a requeued attempt that ends
            # well clears the "killed" of the attempt before, also when both waited offline
            end_reason=end_reason if made_run else None,
            ended_at=ended if made_run else None,
            tracker_url=tracker_url,
            trail=trail,
        )
        if save:
            save_run_files(api, slug, run_id, cwd, save)
        if not api.queued:
            what = "Run" if made_run else "Step"
            typer.secho(
                f"{what} {status} in {duration:.1f}s (exit code {code}): "
                f"{link(api, f'/p/{slug}/runs/{run_id}')}",
                fg=typer.colors.GREEN if code == 0 else typer.colors.RED,
                err=True,
            )
    guard.close()
    if api.queued:
        what = "run" if made_run else "step"
        typer.secho(
            f"Cairn not reachable: {what} saved locally ({api.queued} records). "
            "Send it with: cairn sync",
            fg=typer.colors.YELLOW,
            err=True,
        )
    if metrics_tmp is not None:
        metrics_tmp.unlink(missing_ok=True)
    _restore_signals(ignored)
    raise typer.Exit(code)


def _restore_signals(old: dict[int, Any]) -> None:
    for s_, handler in old.items():
        with contextlib.suppress(ValueError, OSError, TypeError):
            signal.signal(s_, handler)


# the run id of the last `cairn run` in this process (cairn rerun --exec reads it)
LAST_RUN_ID: str | None = None


def _slurm_restart() -> int:
    raw = os.environ.get("SLURM_RESTART_COUNT", "").strip()
    return int(raw) if raw.isdigit() else 0


def _slurm_ordinal(job_key: str, identity: str) -> int:
    """How many `cairn run` calls with this identity this job attempt made before (1 for the
    first). A requeued job (a new attempt) counts from 1 again, so its n-th call joins the n-th
    run of the first attempt; two calls in one attempt (a seed loop with $SEED, the same eval
    twice) get 1 and 2 and stay two runs. One file per call, made with O_EXCL: safe on a shared
    file system."""
    from cairn.outbox import outbox_root

    attempt = f"{job_key}:r{_slurm_restart()}"
    folder = outbox_root().parent / "slurm" / re.sub(r"[^A-Za-z0-9._-]", "_", attempt)
    try:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        _prune_slurm_counters(folder.parent)
    except OSError:
        return 1
    for n in range(1, 1000):
        try:
            fd = os.open(folder / f"{identity}.{n}", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        except OSError:
            return n
        os.close(fd)
        return n
    return 1000


def _prune_slurm_counters(root: Path, keep_days: float = 30) -> None:
    cutoff = time.time() - keep_days * 86400
    for d in root.iterdir():
        try:
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            continue


def slurm_client_key_for(
    command: str,
    *,
    config: dict[str, Any] | None = None,
    seed: int | None = None,
    name: str = "",
    group: str = "",
    count: bool = True,
) -> str | None:
    """The Slurm key of this job, plus a short hash of what the run is (command, settings,
    seed, name, group) and the number of the call in this job attempt (count=True). A
    requeued job runs the same lines again and each one joins its own run; two different
    `cairn run` lines in one job, or the same line twice (`SEED=$s cairn run ...` in a loop),
    stay two runs."""
    key = slurm_client_key()
    if key is None:
        return None
    ident = json.dumps(
        [command, config or {}, seed, name, group], sort_keys=True, default=str
    )  # fmt: skip
    h = hashlib.sha1(ident.encode()).hexdigest()[:8]
    n = _slurm_ordinal(key, h) if count else 1
    return f"{key[:80]}:{h}" + (f":{n}" if n > 1 else "")


def _patch_quietly(api: Api, path: str, body: dict[str, Any]) -> None:
    try:
        api.request("PATCH", path, json=body)
    except CliError:
        pass


def _start_run(
    api: Api,
    slug: str,
    name: str,
    why: str,
    group: str,
    inputs: list[dict[str, str]],
    started: str,
    git: dict[str, Any] | None = None,
    diff: str | None = None,
    *,
    config: dict[str, Any] | None = None,
    seed: int | None = None,
    client_key: str | None = None,
    rerun_of: str | None = None,
    rerun_kind: str | None = None,
) -> tuple[str | None, bool]:
    """Register a new run (status running) with its code and the uncommitted changes (so they
    are kept even when the job is killed). Returns (run id, requeued): the id is None when the
    run could not be made, `local:<id>` when it waits in the outbox; `requeued` is True when a
    requeued Slurm job joined its earlier run."""
    body: dict[str, Any] = {
        "name": name,
        "intent": why,
        "group": group,
        "status": "running",
        "started_at": started,
        # `cairn run` sends heartbeats: say so from the start, so a job killed (SIGKILL, OOM)
        # before its first heartbeat is "Lost?" after 30 minutes, not after 48 hours
        "heartbeat_at": started,
        "inputs": inputs,
    }
    if client_key:
        body["client_key"] = client_key
    if config:
        body["config"] = config
    if seed is not None:
        body["seed"] = seed
    if rerun_of:
        body["rerun_of"] = rerun_of
        body["rerun_kind"] = rerun_kind or "redo"
    if git:
        code = {k: git[k] for k in ("repo", "commit", "branch", "dirty") if git.get(k) is not None}
        if diff is not None:
            code["diff_sha256"] = hashlib.sha256(diff.encode()).hexdigest()
        body["code"] = code
    if diff:
        from cairn.experiments import clean_patch

        patch, note = clean_patch(diff)
        if patch:
            body["patch"] = patch
        if note:
            typer.secho(note, fg=typer.colors.YELLOW, err=True)
    try:
        made = api.post(proj(slug, "/runs"), json=body)
    except CliError as e:
        typer.secho(
            f"Could not register the run in Cairn ({e}); logging only a step.",
            fg=typer.colors.YELLOW,
            err=True,
        )
        return None, False
    restart = os.environ.get("SLURM_RESTART_COUNT", "")
    if made.get("offline"):
        rid = str(made["id"])
        if not (client_key and _slurm_restart() > 0):
            return rid, False
        # a requeued attempt that waits offline: like online, the run (found by its key when
        # cairn sync sends the create) becomes running again, without the end of the attempt
        # before; this PATCH waits for the create
        try:
            api.request("PATCH", proj(slug, f"/runs/{rid}"), json={
                "status": "running", "end_reason": "", "ended_at": None, "heartbeat_at": started,
            })  # fmt: skip
        except CliError as e:
            typer.secho(f"Could not set the run running again: {e}", fg=typer.colors.YELLOW,
                        err=True)  # fmt: skip
        typer.secho(f"Requeued job (restart {restart}): joins the run of the earlier attempt "
                    "(when cairn sync sends it).", fg=typer.colors.BLUE, err=True)  # fmt: skip
        return rid, True
    if client_key and made.get("duplicate") and _slurm_restart() == 0:
        # the first attempt of the job (not a requeue) found a run with this key: another
        # `cairn run` of this attempt made it (e.g. the call counter is not shared between the
        # nodes). It is a different run: never overwrite it.
        body["client_key"] = f"{client_key[:80]}:{uuid.uuid4().hex[:8]}"
        try:
            made = api.post(proj(slug, "/runs"), json=body)
        except CliError as e:
            typer.secho(f"Could not register the run in Cairn ({e}); logging only a step.",
                        fg=typer.colors.YELLOW, err=True)  # fmt: skip
            return None, False
        if made.get("offline"):
            return str(made["id"]), False
        client_key = None  # a new run, not a requeue
    rid = str(made["id"])
    requeued = bool(client_key) and (
        bool(made.get("duplicate"))
        or (restart.isdigit() and int(restart) > 0)
        or made.get("status") not in (None, "running")
    )
    if requeued:
        # the same Slurm job again (requeue): the run is running again
        try:
            api.request("PATCH", proj(slug, f"/runs/{rid}"),
                        json={"status": "running", "end_reason": "", "ended_at": None})  # fmt: skip
        except CliError as e:
            typer.secho(f"Could not set the run running again: {e}", fg=typer.colors.YELLOW,
                        err=True)  # fmt: skip
        typer.secho(
            f"Requeued job (restart {restart or '?'}): joins run {link(api, f'/p/{slug}/runs/{rid}')}",
            fg=typer.colors.BLUE,
            err=True,
        )
        return rid, True
    typer.secho(
        f"Run started: {link(api, f'/p/{slug}/runs/{rid}')}",
        fg=typer.colors.BLUE,
        err=True,
    )
    return rid, False


def _read_metrics(paths: list[Path | None], quiet: bool = False) -> dict[str, Any]:
    """Metrics from JSON files the command wrote (a JSON object; later files win). `quiet`:
    no warnings (a read while the command runs may see a half-written file)."""
    out: dict[str, Any] = {}
    for path in paths:
        if path is None or not path.is_file():
            continue
        try:
            text = path.read_text(errors="replace")
            if not text.strip():
                continue
            data = json.loads(text)
        except (OSError, ValueError) as e:
            if not quiet:
                typer.secho(f"Could not read metrics from {path}: {e}", fg=typer.colors.YELLOW,
                            err=True)  # fmt: skip
            continue
        if isinstance(data, dict):
            out.update(data)
        elif not quiet:
            typer.secho(f"Metrics in {path} must be a JSON object; skipped.",
                        fg=typer.colors.YELLOW, err=True)  # fmt: skip
    from cairn.outbox import has_non_finite, json_safe

    bad = [k for k, v in out.items() if has_non_finite(v)]
    if bad and quiet:
        return json_safe(out)
    if bad:
        typer.secho(f"Metric(s) {', '.join(bad[:5])} are NaN or Infinity; saved as text "
                    "(nan / inf).", fg=typer.colors.YELLOW, err=True)  # fmt: skip
        out = json_safe(out)
    return out


def _finish_run(
    api: Api,
    slug: str,
    run_id: str,
    cwd: Path,
    git: dict[str, Any],
    duration: float,
    python: str | None,
    status: str | None,
    metrics: dict[str, Any],
    output_tail: str = "",
    end_reason: str | None = None,
    ended_at: str | None = None,
    tracker_url: str | None = None,
    trail: dict[str, Any] | None = None,
) -> None:
    """PATCH the run: status (when given) with the real end time, code, environment and compute
    of this machine, the end of the output, why it ended early and the tracker link; then the
    metrics. Both wait in the outbox when Cairn cannot be reached. `trail` = run_trail(...)
    made before the command started (then only the wall time is set here)."""
    if trail is None:
        trail = run_trail(cwd, git, duration, python=python)
    else:
        trail = {**trail, "compute": {**(trail.get("compute") or {}), "wall_s": round(duration, 1)}}
    try:
        body = {**trail, **({"status": status} if status else {})}
        if status and ended_at:
            # the real end (also when the record is sent later by cairn sync); the last sign
            # of life is the end, so a late sync is never "Lost?"
            body["ended_at"] = ended_at
            body["heartbeat_at"] = ended_at
        if output_tail.strip():
            from cairn.experiments import clean_output

            body["output_tail"] = clean_output(output_tail)
        if end_reason is not None:
            body["end_reason"] = end_reason
        if tracker_url:
            body["tracker_url"] = tracker_url
        out = api.request("PATCH", proj(slug, f"/runs/{run_id}"), json=body)
    except CliError as e:
        typer.secho(f"Could not save the status, code and environment on the run: {e}",
                    fg=typer.colors.YELLOW, err=True)  # fmt: skip
    else:
        if not (out or {}).get("offline"):
            commit = (trail.get("code") or {}).get("commit", "")
            typer.secho(
                f"Run {run_id}: saved code {commit[:12] or '(no git)'} and environment "
                f"({', '.join(sorted(trail['environment']))}).",
                fg=typer.colors.BLUE,
                err=True,
            )
            if tracker_url:
                typer.secho(f"Run {run_id}: tracker link {tracker_url}", fg=typer.colors.BLUE,
                            err=True)  # fmt: skip
    if metrics:
        try:
            out = api.post(proj(slug, f"/runs/{run_id}/metrics"), json={"metrics": metrics})
        except CliError as e:
            typer.secho(f"Could not save the metrics on the run: {e}", fg=typer.colors.YELLOW,
                        err=True)  # fmt: skip
        else:
            if not (out or {}).get("offline"):
                typer.secho(f"Run {run_id}: saved {len(metrics)} metric(s).",
                            fg=typer.colors.BLUE, err=True)  # fmt: skip


def _warn_open_issues(api: Api, step: dict[str, Any] | None) -> None:
    """Print the known open issues that may affect this step (from its inputs or upstream)."""
    for hit in (step or {}).get("open_issues") or []:
        issue, via = hit.get("issue") or {}, hit.get("via") or {}
        where = "this step" if hit.get("depth") == 0 else f"{via.get('type')} {via.get('title')!r}"
        typer.secho(
            f"Warning: issue #{issue.get('number')} ({issue.get('status')}) affects {where}: "
            f"{issue.get('title')}  {link(api, str(issue.get('url') or ''))}",
            fg=typer.colors.YELLOW,
            err=True,
        )


TAIL_BYTES = 64 * 1024  # how much of the output is kept to find its last lines


class _Tail:
    """The last TAIL_BYTES of the output (thread-safe)."""

    def __init__(self) -> None:
        self.buf = bytearray()
        self.lock = threading.Lock()
        self.total = 0  # bytes seen so far (tells the running file that the output changed)

    def add(self, data: bytes) -> None:
        with self.lock:
            self.total += len(data)
            self.buf += data
            if len(self.buf) > TAIL_BYTES:
                del self.buf[: len(self.buf) - TAIL_BYTES]

    def text(self) -> str:
        with self.lock:
            return bytes(self.buf).decode("utf-8", errors="replace")


def _write_out(stream: Any, data: bytes) -> None:
    try:
        target = getattr(stream, "buffer", None)
        if target is not None:
            target.write(data)
        else:
            stream.write(data.decode("utf-8", errors="replace"))
        stream.flush()
    except (OSError, ValueError):
        pass


def _pump(src: Any, stream: Any, tail: _Tail, scanner: _LinkScanner | None = None) -> None:
    """Copy a pipe of the child to our stream and keep its end (and look for a tracker link)."""
    while True:
        try:
            data = src.read1(65536) if hasattr(src, "read1") else src.read(65536)
        except (OSError, ValueError):
            break
        if not data:
            break
        tail.add(data)
        if scanner is not None:
            scanner.feed(data)
        _write_out(stream, data)


def _pty_pump(
    master: int, tail: _Tail, proc: subprocess.Popen, scanner: _LinkScanner | None = None
) -> None:
    """Copy the child's terminal to ours and keep its end (stops when the child closes it)."""
    import select

    while True:
        try:
            ready, _w, _x = select.select([master], [], [], 0.25)
        except KeyboardInterrupt:
            continue
        except (OSError, ValueError):
            break
        if not ready:
            if proc.poll() is not None:
                # the child ended; read what is left without waiting
                try:
                    ready, _w, _x = select.select([master], [], [], 0)
                except (OSError, ValueError):
                    break
                if not ready:
                    break
            else:
                continue
        try:
            data = os.read(master, 65536)
        except OSError:  # EIO: the child closed its terminal
            break
        if not data:
            break
        tail.add(data)
        if scanner is not None:
            scanner.feed(data)
        _write_out(sys.stdout, data)


def _copy_winsize(fd: int) -> None:
    try:
        import fcntl
        import termios

        size = fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, b"\0" * 8)
        fcntl.ioctl(fd, termios.TIOCSWINSZ, size)
    except (OSError, ValueError, ImportError, AttributeError):
        pass


def _is_tty(stream: Any) -> bool:
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError):
        return False


# Signals that stop a run. At the first one, `cairn run` writes the "killed" end of the run to
# the outbox at once (a local file, no network), then passes the signal on to the command.
STOP_SIGNALS: tuple[int, ...] = tuple(
    getattr(signal, n) for n in ("SIGTERM", "SIGINT", "SIGHUP") if hasattr(signal, n)
)
# Warnings (`sbatch --signal=USR1@120`): recorded the same way first, but the run is still done
# when the command then ends with exit code 0.
WARN_SIGNALS: tuple[int, ...] = tuple(
    getattr(signal, n) for n in ("SIGUSR1", "SIGUSR2") if hasattr(signal, n)
)


def stop_reason(signum: int) -> str:
    """Why a run ended early, for its end_reason."""
    from cairn.experiments import KILLED_REASON

    if signum == signal.SIGTERM:
        return KILLED_REASON
    try:
        name = signal.Signals(signum).name
    except ValueError:
        name = f"signal {signum}"
    if name == "SIGINT":
        return "stopped by SIGINT (Ctrl-C)"
    if name == "SIGHUP":
        return "stopped by SIGHUP (the terminal or session closed)"
    return f"killed after {name} (a warning signal, e.g. sbatch --signal)"


def _run_child(
    command: list[str],
    env: dict[str, str] | None = None,
    capture: bool = True,
    scanner: _LinkScanner | None = None,
    tail: _Tail | None = None,
    on_signal: Callable[[int], None] | None = None,
) -> tuple[int, str, int | None]:
    """Run the command; its output goes to our terminal as usual. Returns (exit code, the end of
    the output, the signal that stopped it or None). SIGTERM (a time limit, a preemption, a
    requeue, scancel), SIGINT, SIGHUP, SIGUSR1 and SIGUSR2: first `on_signal(signum)` (it writes
    the record, at once), then the signal goes on to the command, and we wait for it to end. A
    signal that was ignored when we started (nohup) stays ignored."""
    sig: int | None = None
    tail = tail if tail is not None else _Tail()
    proc: subprocess.Popen | None = None
    master = -1
    threads: list[threading.Thread] = []
    use_pty = capture and os.name == "posix" and _is_tty(sys.stdout)
    if capture and use_pty:
        import pty

        master, slave = pty.openpty()
        _copy_winsize(slave)
        try:
            proc = subprocess.Popen(command, env=env, stdout=slave, stderr=slave)
        finally:
            os.close(slave)
        threads.append(
            threading.Thread(target=_pty_pump, args=(master, tail, proc, scanner), daemon=True)
        )
    elif capture:
        proc = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        threads += [
            threading.Thread(
                target=_pump, args=(proc.stdout, sys.stdout, tail, scanner), daemon=True
            ),
            threading.Thread(
                target=_pump, args=(proc.stderr, sys.stderr, tail, scanner), daemon=True
            ),
        ]
    else:
        proc = subprocess.Popen(command, env=env)

    def on_sig(signum: int, _frame: Any) -> None:
        nonlocal sig
        if sig is None or (sig in WARN_SIGNALS and signum not in WARN_SIGNALS):
            sig = signum
        if on_signal is not None:
            try:
                on_signal(signum)  # the record first: SIGKILL may follow in milliseconds
            except Exception:  # noqa: BLE001 - the signal must still reach the command
                pass
        try:
            proc.send_signal(signum)
        except OSError:
            pass

    old: dict[int, Any] = {}
    for s_ in (*STOP_SIGNALS, *WARN_SIGNALS):
        try:
            if signal.getsignal(s_) == signal.SIG_IGN:
                continue  # nohup, or a background job of a shell: keep ignoring it
            old[s_] = signal.signal(s_, on_sig)
        except (ValueError, OSError):  # not the main thread
            pass
    for t in threads:
        t.start()
    try:
        while True:
            try:
                code = proc.wait()
                break
            except KeyboardInterrupt:  # SIGINT without our handler
                try:
                    proc.send_signal(signal.SIGINT)
                except OSError:
                    pass
        for t in threads:
            t.join(timeout=5)
    finally:
        for s_, handler in old.items():
            with contextlib.suppress(ValueError, OSError, TypeError):
                signal.signal(s_, handler)
        if master >= 0:
            try:
                os.close(master)
            except OSError:
                pass
    if sig is None and code < 0 and -code in STOP_SIGNALS:
        sig = -code  # the command got the signal directly (e.g. Slurm signals every process)
    return (128 + -code if code < 0 else code), tail.text() if capture else "", sig


class _RunGuard:
    """The "running" file of this `cairn run` (see cairn.outbox) and the record of a signal.

    Slurm (time limit, scancel, requeue, preemption) sends SIGTERM to every process of the job.
    In a plain bash batch script, bash dies at once, and Slurm then SIGKILLs the rest of the
    batch step within milliseconds. So at the first signal the end records ("killed": the run,
    the step, the metrics so far, the end of the output) are written to the outbox first, as a
    plain local file write without network, and only then the signal goes on to the command.
    When the process is killed before even that, the running file stays, and `cairn sync` (or the
    requeued attempt of the job) turns it into the end records."""

    def __init__(
        self,
        api: Api,
        slug: str,
        *,
        run_id: str | None,
        made_run: bool,
        step_id: str | None,
        step_body: dict[str, Any] | None,
        started: str,
        trail: dict[str, Any],
        tail: _Tail,
        metrics_paths: list[Path | None],
        every: float | None = None,
    ) -> None:
        from cairn import outbox as ob
        from cairn.experiments import clean_output
        from cairn.ids import new_id

        # import and compile now: a signal handler has no time to spare
        stop_reason(signal.SIGTERM)
        clean_output("warm up: token=x\r")
        self.ob, self.clean = ob, clean_output
        self.box = ob.Outbox(slug)
        self.gid = new_id()
        self.state: dict[str, Any] = {
            "v": 1,
            "id": self.gid,
            "key": f"cli:{self.gid}",
            "base": proj(slug),
            "server": api.url,
            "who": api.who,
            "session": SESSION_ID,
            "host": socket.gethostname().split(".")[0],
            "pid": os.getpid(),
            "started": started,
            "last_seen": started,
            "run_id": run_id,
            "made_run": made_run,
            "step_id": step_id,
            "step_body": None if step_id else step_body,
            "trail": trail,
            "tail": "",
            "metrics": {},
            "slurm_job": slurm_client_key(),
            "restart": _slurm_restart(),
        }
        self.tail, self.metrics_paths = tail, metrics_paths
        self.t0 = time.monotonic()
        self.every = every if every is not None else ob.GUARD_EVERY
        self.poll = ob.GUARD_POLL
        self.signalled = False
        # (method, path, outbox file name) of the records written at the signal
        self.records: list[tuple[str, str, str]] = []
        self.closed = False
        self.lock = threading.RLock()  # RLock: the signal handler runs in the main thread
        self.done = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        try:
            self.box.write_guard(self.gid, self.state)
            self.box.touch_alive(self.gid, str(self.state["started"]), create=True)
        except OSError:
            self.closed = True  # no writable outbox: the run works as before
            return
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _refresh(self) -> None:
        metrics = _read_metrics(self.metrics_paths, quiet=True)
        text = self.tail.text()[-16384:]  # enough for the last 40 lines, and fast
        with self.lock:
            self.state["last_seen"] = _now()
            self.state["metrics"] = metrics
            self.state["tail"] = self.clean(text) if text.strip() else ""

    def _changes(self) -> tuple[Any, ...]:
        """Cheap: the output size and the size and time of each metrics file."""
        files = []
        for path in self.metrics_paths:
            try:
                st = path.stat() if path is not None else None
            except OSError:
                st = None
            files.append((st.st_size, st.st_mtime_ns) if st else None)
        return (self.tail.total, *files)

    def _loop(self) -> None:
        """Update the running file (no fsync, no network): at the first change of the output or
        the metrics, at once; at later changes at most every GUARD_MIN_GAP seconds; and after
        GUARD_EARLY seconds, then every `every` seconds, also without a change (last sign of
        life). So a job killed seconds after it started keeps its metrics and output."""
        from cairn.outbox import GUARD_ALIVE, GUARD_EARLY, GUARD_MIN_GAP

        due = [*GUARD_EARLY]
        seen, wrote_change, last, alive = self._changes(), False, 0.0, 0.0
        while not self.done.wait(self.poll):
            try:
                now = time.monotonic() - self.t0
                cur = self._changes()
                changed = cur != seen
                on_time = now >= (due[0] if due else last + self.every)
                if not (on_time or (changed and (not wrote_change or now - last >= GUARD_MIN_GAP))):
                    if now - max(alive, last) >= GUARD_ALIVE and not self.signalled:
                        # no change: only the last sign of life, a cheap overwrite in place
                        self.box.touch_alive(self.gid, _now())
                        alive = now
                    continue
                self._refresh()
                with self.lock:
                    if self.closed or self.records or self.signalled:
                        return
                    self.box.write_guard(self.gid, self.state)
                seen, last = cur, now
                wrote_change = wrote_change or changed
                while due and due[0] <= now:
                    due.pop(0)
            except Exception:  # noqa: BLE001 - a sign of life must never break the run
                continue

    def on_signal(self, signum: int) -> None:
        """The first signal: write the "killed" end records to the outbox now (no network, no
        fsync), then remove the running file."""
        if self.signalled:  # a second signal (it may even run inside this handler): done
            return
        self.signalled = True
        with self.lock:
            if self.closed or self.records:
                return
            with contextlib.suppress(Exception):
                self._refresh()
            reason = stop_reason(signum)
            recs = self.ob.end_records(
                self.state, ended_at=_now(), status="failed", exit_code=128 + signum,
                end_reason=reason, outcome=f"Stopped: {reason}. Metrics written so far are kept.",
                wall_s=time.monotonic() - self.t0,
            )  # fmt: skip
            names = self.box.add_end_records(self.state, recs, fsync=False)
            self.records = [(m, p, n) for (m, p, _b), n in zip(recs, names, strict=True)]
            self.box.drop_guard(self.gid)
        with contextlib.suppress(Exception):
            sys.stderr.write(f"cairn: got {signal.Signals(signum).name}: the end of the run is "
                             f"saved ({reason}); passing it on to the command.\n")  # fmt: skip
            sys.stderr.flush()

    def ended(self, **end: Any) -> None:
        """The command ended: keep its real end in the running file before the end is sent,
        so a kill during the sending still gives the right end."""
        with self.lock:
            if self.closed or self.records:
                return
            self.state["end"] = end
            self.state["last_seen"] = end.get("ended_at") or _now()
            with contextlib.suppress(OSError):
                self.box.write_guard(self.gid, self.state)

    def update(self, **fields: Any) -> None:
        with self.lock:
            self.state.update(fields)

    def finalize(
        self, *, ended_at: str, status: str, exit_code: int, end_reason: str, outcome: str,
        wall_s: float, metrics: dict[str, Any], tail: str, tracker_url: str | None,
    ) -> None:  # fmt: skip
        """After a signal, once the command ended: replace the records written at the signal
        with the real end (exit code, final metrics and output) in place, so they keep their
        place in the outbox and nothing is sent twice."""
        with self.lock:
            self.state["metrics"] = metrics
            self.state["tail"] = self.clean(tail) if tail.strip() else ""
            if tracker_url:
                self.state["trail"] = {**(self.state.get("trail") or {}),
                                       "tracker_url": tracker_url}  # fmt: skip
            recs = self.ob.end_records(
                self.state, ended_at=ended_at, status=status, exit_code=exit_code,
                end_reason=end_reason, outcome=outcome, wall_s=wall_s,
            )  # fmt: skip
            earlier = {(m, p): n for m, p, n in self.records}
            for method, path, body in recs:
                name = earlier.get((method, path))
                if name and not (self.box.dir / f"{name}.json").exists():
                    name = None  # already sent (cairn sync --watch): send the end again
                self.box.add(method, path, body, body.get("client_key"),
                             server=str(self.state["server"]), session=self.state["session"],
                             who=self.state["who"], file_name=name)  # fmt: skip
            self.closed = True

    def close(self) -> None:
        """The end is recorded (sent, or in the outbox): remove the running file."""
        self.done.set()
        with self.lock:
            self.closed = True
            self.box.drop_guard(self.gid)

    def stop(self) -> None:
        self.done.set()


def _flush_outbox(api: Api, slug: str, budget_s: float) -> int:
    """Send this token's waiting records now (a short try). Returns how many were sent."""
    from cairn.outbox import Outbox

    box = Outbox(slug)
    if api.offline or not box.count():
        return 0
    try:
        with box.lock(wait=False) as got:
            if not got:
                return 0
            res = box.replay(api.send_record, server=api.url, budget_s=budget_s, who=api.who)
    except Exception:  # noqa: BLE001 - never break the command
        return 0
    return res.sent


def _close_earlier_attempts(api: Api, slug: str) -> int:
    """A requeued Slurm job (SLURM_RESTART_COUNT > 0): the `cairn run` of an earlier attempt
    that Slurm killed before it could write its end left its running file. Finish its step
    ("killed: the Slurm job was requeued"); the run goes on in this attempt."""
    from cairn.outbox import Outbox

    key, restart = slurm_client_key(), _slurm_restart()
    if not key or restart <= 0:
        return 0

    def earlier(g: dict[str, Any]) -> bool:
        r = g.get("restart")
        return g.get("slurm_job") == key and isinstance(r, int) and r < restart

    try:
        closed = Outbox(slug).close_dead_guards(match=earlier, requeued=str(restart))
    except OSError:
        return 0
    if closed:
        typer.secho(f"Requeued job: recorded the end of {len(closed)} step(s) of the earlier "
                    "attempt (killed by Slurm).", fg=typer.colors.BLUE, err=True)  # fmt: skip
        if not api.offline:
            _flush_outbox(api, slug, budget_s=5.0)
    return len(closed)


class _Heartbeat:
    """Tell Cairn every few minutes that a long run is still alive (so it is not "Lost?")."""

    def __init__(self, api: Api, slug: str, run_id: str, every: float | None = None):
        from cairn.experiments import HEARTBEAT_SECONDS

        self.api, self.path = api, proj(slug, f"/runs/{run_id}")
        self.every = every if every is not None else HEARTBEAT_SECONDS
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self) -> None:
        while not self.done.wait(self.every):
            try:
                self.api.request("PATCH", self.path, json={"heartbeat": True})
            except CliError:
                pass

    def stop(self) -> None:
        self.done.set()


def _ask_if_same_run(
    api: Api,
    slug: str,
    git: dict[str, Any],
    command: str,
    inputs: list[dict[str, str]],
    diff: str | None,
    *,
    config: dict[str, Any] | None = None,
    seed: int | None = None,
) -> None:
    """Before a new run: is there a run with the same code, command (or settings and seed) and
    data? Then ask (in a terminal) or warn (in a batch job, which goes on)."""
    if not git.get("commit"):
        return
    params: dict[str, Any] = {
        "commit": git["commit"],
        "command": command,
        "inputs": ",".join(f"{r['type']}:{r['id']}" for r in inputs),
        "dirty": bool(git.get("dirty")),
    }
    if diff:
        params["diff_sha256"] = hashlib.sha256(diff.encode()).hexdigest()
    if config:
        params["config"] = json.dumps(config, sort_keys=True, default=str)
    if seed is not None:
        params["seed"] = seed
    try:
        same = api.get(proj(slug, "/runs/same"), params=params) or []
    except CliError:
        return
    if not same:
        return
    first = same[0]
    typer.secho(first["message"], fg=typer.colors.YELLOW, err=True)
    typer.secho(f"  {link(api, first['url'])}", err=True)
    if _is_tty(sys.stdin):
        if not typer.confirm("Run again?", default=False, err=True):
            typer.echo("Not run. Use --force to skip this question.", err=True)
            raise typer.Exit(1)
        return
    typer.secho(
        "Running anyway (not a terminal). Use --force to skip this check.",
        fg=typer.colors.YELLOW,
        err=True,
    )


@app.command()
def rerun(
    run_id: Annotated[str | None, typer.Argument(help="The run id")] = None,
    patch: Annotated[
        bool,
        typer.Option(
            "--patch", help="Print only the saved uncommitted changes (pipe it to `git apply`)."
        ),
    ] = False,
    affected_by: Annotated[
        str | None,
        typer.Option(
            "--affected-by",
            help="The runs to redo after a fix: issue:<n> or dataset:<slug> (runs made before "
            "the fix)",
        ),
    ] = None,
    group: Annotated[str | None, typer.Option(help="The runs to redo: this group")] = None,
    status: Annotated[
        str | None, typer.Option(help="The runs to redo: this status, e.g. failed")
    ] = None,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write the command lines to this file (commands.txt)"),
    ] = None,
    execute: Annotated[
        bool,
        typer.Option(
            "--exec",
            help="Reproduce the run here: a temporary git worktree at its commit, its saved "
            "changes, its setup line and its command (as cairn run --reproduces ID).",
        ),
    ] = False,
    workdir: Annotated[
        Path | None,
        typer.Option(help="With --exec: make the worktree in this folder (default: a temp folder)"),
    ] = None,
    repo: Annotated[
        Path | None,
        typer.Option(help="With --exec: the local git clone to use (default: this folder)"),
    ] = None,
    no_setup: Annotated[
        bool, typer.Option("--no-setup", help="With --exec: skip the setup line (uv sync ...)")
    ] = False,
    keep: Annotated[bool, typer.Option("--keep", help="With --exec: keep the worktree")] = False,
    project: ProjectOpt = None,
) -> None:
    """Print how to run a run again: checkout, the saved uncommitted changes, the environment,
    the folder and the command, and what the record still misses.

    Without a run id: the runs to redo (--affected-by issue:7, or --group G --status failed),
    one `cairn run --redo-of ID ...` line each; -o writes them to a file for a Slurm array.
    With --exec: reproduce the run on this machine and print the verdict."""
    plan_mode = bool(affected_by or group or status)
    if run_id and plan_mode:
        fail("Give a run id, or --affected-by / --group / --status for a list; not both.")
    if not run_id and not plan_mode:
        fail("Give a run id, or --affected-by issue:<n> / --group G --status failed.")
    api, slug = connection(project)
    if plan_mode:
        _rerun_plan(api, slug, affected_by, group, status, output)
        return
    assert run_id is not None
    if patch:
        text = call(lambda: api.text(proj(slug, f"/runs/{run_id}/patch")))
        sys.stdout.write(text)
        sys.stdout.flush()
        return
    info = call(lambda: api.get(proj(slug, f"/runs/{run_id}/rerun")))
    if execute:
        _rerun_exec(api, slug, run_id, info, workdir, repo, no_setup, keep)
        return
    typer.echo(info["script"])
    missing = [i for i in info.get("checklist", []) if i.get("ok") is False]
    for item in missing:
        typer.secho(f"Missing: {item['label']}. {item.get('fix', '')}".rstrip(),
                    fg=typer.colors.YELLOW, err=True)  # fmt: skip


def _rerun_plan(
    api: Api,
    slug: str,
    affected_by: str | None,
    group: str | None,
    status: str | None,
    output: Path | None,
) -> None:
    params = {k: v for k, v in (("affected_by", affected_by), ("group", group),
                                ("status", status)) if v}  # fmt: skip
    plan = call(lambda: api.get(proj(slug, "/runs/rerun-plan"), params=params)) or {}
    runs = plan.get("runs") or []
    for s in plan.get("skipped") or []:
        typer.secho(f"Skipped {s.get('name') or s.get('id')}: {s.get('why', '')}",
                    fg=typer.colors.BLUE, err=True)  # fmt: skip
    if not runs:
        typer.echo("No runs to redo.")
        return
    lines = [r for r in runs if r.get("runnable", True)]
    typer.secho(f"{len(runs)} run(s) to redo ({len(lines)} with a recorded command):",
                bold=True, err=True)  # fmt: skip
    for r in runs:
        typer.secho(f"# {r.get('name')}  [{r.get('status')}]  {link(api, r.get('url') or '')}",
                    err=True)  # fmt: skip
        typer.echo(r.get("command_line", ""))
    if output is not None:
        text = plan.get("commands_txt") or "\n".join(
            r["command_line"] for r in lines if r.get("command_line")
        )
        output.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
        typer.secho(f"Wrote {len(lines)} line(s) to {output}. In an sbatch array:",
                    fg=typer.colors.GREEN, err=True)  # fmt: skip
        snippet = plan.get("sbatch_snippet") or (
            f"#SBATCH --array=1-{len(lines)}\nsed -n ${{SLURM_ARRAY_TASK_ID}}p {output.name} | bash"
        )
        typer.echo(snippet, err=True)


def _repo_top(path: Path) -> Path | None:
    top = _git(path, "rev-parse", "--show-toplevel")
    return Path(top) if top else None


def _rerun_cwd(worktree: Path, original_cwd: str, repo_name: str) -> Path:
    """The run's folder inside the worktree: the part of the old folder below the repo name."""
    parts = Path(original_cwd).parts if original_cwd else ()
    for i in range(len(parts) - 1, -1, -1):
        if repo_name and parts[i] == repo_name:
            cand = worktree.joinpath(*parts[i + 1 :]) if i + 1 < len(parts) else worktree
            if cand.is_dir():
                return cand
    return worktree


def _rerun_exec(
    api: Api,
    slug: str,
    run_id: str,
    info: dict[str, Any],
    workdir: Path | None,
    repo: Path | None,
    no_setup: bool,
    keep: bool,
) -> None:
    """cairn rerun ID --exec: worktree at the commit, saved changes, setup, command."""
    commit = info.get("commit") or ""
    command = (info.get("command") or "").strip()
    if not command:
        fail("This run has no recorded command, so it cannot be run again here.")
    if not commit:
        fail("This run has no recorded commit, so the code version is unknown.")
    if shutil.which("git") is None:
        fail("--exec needs git.")
    top = _repo_top((repo or Path.cwd()).resolve())
    if top is None:
        fail("Run this inside a clone of the run's repository, or pass --repo PATH.")
    if _git(top, "cat-file", "-e", f"{commit}^{{commit}}") is None:
        fail(f"Commit {commit[:12]} is not in {top}. Run `git fetch` there first.")
    orig = call(lambda: api.get(proj(slug, f"/runs/{run_id}"))) or {}
    base = Path(workdir).expanduser() if workdir else Path(tempfile.mkdtemp(prefix="cairn-rerun-"))
    base.mkdir(parents=True, exist_ok=True)
    tree = base / f"run-{run_id[:12]}"
    if tree.exists():
        fail(f"{tree} exists already; remove it or use another --workdir.")
    r = subprocess.run(["git", "-C", str(top), "worktree", "add", "--detach", str(tree), commit],
                       capture_output=True, text=True)  # fmt: skip
    if r.returncode != 0:
        fail(f"git worktree add failed: {r.stderr.strip()}")
    typer.secho(f"Worktree at {commit[:12]}: {tree}", fg=typer.colors.BLUE, err=True)
    code = 1
    try:
        if info.get("has_patch"):
            text = call(lambda: api.text(proj(slug, f"/runs/{run_id}/patch")))
            ap = subprocess.run(["git", "-C", str(tree), "apply", "--whitespace=nowarn", "-"],
                                input=text, capture_output=True, text=True)  # fmt: skip
            if ap.returncode != 0:
                fail(f"The saved changes do not apply: {ap.stderr.strip()}")
            typer.secho("Applied the saved uncommitted changes.", fg=typer.colors.BLUE, err=True)
        cwd = _rerun_cwd(tree, info.get("cwd") or "", Path(str(top)).name)
        setup = (info.get("setup") or "").strip()
        if setup and not no_setup:
            typer.secho(f"Setup: {setup}", fg=typer.colors.BLUE, err=True)
            st = subprocess.run(["bash", "-c", setup], cwd=tree)
            if st.returncode != 0:
                fail(f"The setup line failed (exit {st.returncode}); use --no-setup to skip it.")
        typer.secho(f"Running in {cwd}: {command}", fg=typer.colors.BLUE, err=True)
        config = orig.get("config") or {}
        seed = orig.get("seed")
        old = Path.cwd()
        os.chdir(cwd)
        try:
            run_cmd = shlex.split(command)
            if "|" in command or "&&" in command or ";" in command:
                run_cmd = ["bash", "-c", command]
            run(
                command=run_cmd,
                why=f"Reproduce run:{run_id}",
                title=f"reproduce {orig.get('name') or run_id}"[:300],
                stage="train",
                group=orig.get("group") or "",
                inputs=[f"{i['type']}:{i['id']}" for i in orig.get("inputs") or []],
                outputs=None,
                run_id=None,
                no_run=False,
                metrics_file=None,
                env_names=None,
                note="",
                no_output=False,
                force=True,
                seed=seed if isinstance(seed, int) else None,
                config_items=[f"{k}={json.dumps(v)}" for k, v in config.items()],
                no_auto_config=True,
                no_tracker_link=False,
                save=None,
                redo_of=None,
                reproduces=run_id,
                offline=False,
                project=slug,
            )
        except typer.Exit as e:
            code = e.exit_code
        finally:
            os.chdir(old)
        new_id = LAST_RUN_ID
        if not new_id or new_id.startswith("local:"):
            typer.secho("The new run was not saved in Cairn, so there is no verdict yet.",
                        fg=typer.colors.YELLOW, err=True)  # fmt: skip
        else:
            _print_verdict(api, slug, run_id, new_id, orig)
    finally:
        if not keep:
            subprocess.run(["git", "-C", str(top), "worktree", "remove", "--force", str(tree)],
                           capture_output=True)  # fmt: skip
    raise typer.Exit(code)


def _local_verdict(orig: dict[str, Any], new: dict[str, Any], tol: float = 0.01) -> str:
    if new.get("status") != "done":
        return "could not run"
    a, b = orig.get("metrics") or {}, new.get("metrics") or {}
    shared = [k for k in a if isinstance(a[k], int | float) and isinstance(b.get(k), int | float)]
    if not shared:
        return "not comparable (no shared metric)"
    for k in shared:
        if abs(b[k] - a[k]) > max(tol * abs(a[k]), 1e-12):
            return f"differs: {k} {a[k]:.4g} vs {b[k]:.4g}"
    return "reproduced"


def _recorded_verdict(api: Api, slug: str, orig_id: str, new_id: str) -> dict[str, Any] | None:
    """The verdict Cairn already recorded for new_id on the original run (newest first), or
    None. The server records it itself when a `--reproduces` run ends."""
    try:
        orig = api.get(proj(slug, f"/runs/{orig_id}")) or {}
    except CliError:
        return None
    for v in orig.get("reproductions") or []:
        if isinstance(v, dict) and str(v.get("new_run_id") or "") == new_id:
            return v
    return None


def _print_verdict(api: Api, slug: str, orig_id: str, new_id: str, orig: dict[str, Any]) -> None:
    text = None
    known = _recorded_verdict(api, slug, orig_id, new_id)
    if known is not None:  # recorded when the run ended: do not record (and ring) it twice
        text = known.get("text") or known.get("verdict")
    else:
        try:
            out = api.post(proj(slug, f"/runs/{orig_id}/reproductions"), json={"new_run": new_id})
            text = (out or {}).get("text") or (out or {}).get("verdict")
        except CliError as e:
            if e.status not in (404, 405):
                typer.secho(f"Could not record the verdict: {e}", fg=typer.colors.YELLOW,
                            err=True)  # fmt: skip
    if not text:
        try:
            new = api.get(proj(slug, f"/runs/{new_id}")) or {}
        except CliError:
            new = {}
        text = _local_verdict(orig, new) + " (not recorded)"
    color = typer.colors.GREEN if str(text).startswith("reproduced") else typer.colors.YELLOW
    typer.secho(f"Verdict: {text}", fg=color, err=True)


def _who(who: dict[str, Any] | None) -> str:
    """'claude-code (for Sara)', 'Sara' or 'someone'."""
    who = who or {}
    user = (who.get("user") or {}).get("name") or "someone"
    agent = (who.get("agent") or {}).get("name")
    return f"{agent} (for {user})" if agent else user


@app.command()
def doing(project: ProjectOpt = None) -> None:
    """What people and agents work on right now: running steps and runs, active agent sessions,
    tasks in Doing. Check it before you start something."""
    api, slug = connection(project)
    _print_outbox_waiting(slug)
    out = call(lambda: api.get(proj(slug, "/doing")))
    items = out.get("items") or []
    if not items:
        typer.echo("Nothing is going on right now.")
        return
    for r in items:
        since = (r.get("since") or "")[:16].replace("T", " ")
        state = f"  [{r['state']}]" if r.get("state") else ""
        typer.echo(f"{_who(r.get('who'))} · {r.get('what', '')} · since {since}{state}")
        typer.echo(f"  {link(api, r.get('url', ''))}")
    more = (out.get("total") or 0) - len(items)
    if more > 0:
        typer.echo(f"and {more} more")


def _print_outbox_waiting(slug: str) -> None:
    from cairn.outbox import Outbox

    n = Outbox(slug).count()
    if n:
        host = socket.gethostname().split(".")[0]
        typer.secho(f"{n} records waiting in the local outbox on {host}. Send them with: cairn sync",
                    fg=typer.colors.YELLOW)  # fmt: skip


def _sync_senders(api: Api, slug: str) -> list[Api]:
    """`api` first, then an Api for every other token this machine has for the project (the
    person's login token, the agent token of `cairn agent setup`), one per token."""
    cfg = load_config()
    tokens: list[str] = [t for t in (os.environ.get("CAIRN_TOKEN"), cfg.get("token")) if t]
    try:
        from cairn import cli_agent

        names = {n for n in (os.environ.get("CAIRN_AGENT"),
                             cli_agent.agent_name_for(cfg, slug)) if n}  # fmt: skip
        for name in sorted(names):
            tok = cli_agent.load_token(api.url, slug, name)
            if tok:
                tokens.append(tok)
    except Exception:  # noqa: BLE001 - no agent set up: only the login token
        pass
    out, seen = [api], {api.who}
    for tok in tokens:
        other = Api(api.url, tok, offline=api.offline)
        if other.who not in seen:
            seen.add(other.who)
            out.append(other)
    return out


def _send_live_heartbeats(box: Any, senders: list[Api]) -> int:
    """A `cairn run` that runs now without network (its running file is fresh): send its last
    sign of life, so a run that was sent while it runs is not "Lost?". Returns how many."""
    ids = box.ids()
    by_who = {a.who: a for a in senders}
    n = 0
    for g in box.guards():
        run_id, sender = g.get("run_id"), by_who.get(str(g.get("who") or ""))
        if not (run_id and g.get("made_run") and g.get("last_seen") and sender is not None):
            continue
        if str(g.get("server") or "") != sender.url:
            continue
        rid = ids.get(run_id, run_id) if str(run_id).startswith("local:") else run_id
        if str(rid).startswith("local:"):
            continue  # its create was not sent yet
        try:
            sender._send("PATCH", f"{g['base']}/runs/{rid}", json={"heartbeat_at": g["last_seen"]})
            n += 1
        except CliError:
            continue
    return n


def _add_result(total: Any, part: Any, *, first: bool) -> None:
    total.sent += part.sent
    total.duplicates += part.duplicates
    total.parked += part.parked
    total.lines += part.lines
    if first:
        total.other_server = part.other_server
    if part.error and not total.error:
        total.error, total.stopped_at = part.error, part.stopped_at


@app.command()
def sync(
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Show what would be sent; send nothing")
    ] = False,
    status: Annotated[
        bool, typer.Option("--status", help="List the waiting records per project")
    ] = False,
    watch: Annotated[
        bool, typer.Option("--watch", help="Keep sending, for a login node (Ctrl-C stops)")
    ] = False,
    every: Annotated[int, typer.Option(help="With --watch: seconds between rounds")] = 60,
    all_projects: Annotated[
        bool, typer.Option("--all", help="Every project in the outbox, not only the default one")
    ] = False,
    skip_failed: Annotated[
        bool,
        typer.Option(
            "--skip-failed",
            help="Move records that Cairn refuses (e.g. 404, 422) to failed/ and go on",
        ),
    ] = False,
    as_me: Annotated[
        bool,
        typer.Option(
            "--as-me",
            help="Also send records written with a token this machine does not have any more "
            "(e.g. an old login) with your token",
        ),
    ] = False,
    project: ProjectOpt = None,
) -> None:
    """Send the records that wait in the local outbox (written when Cairn could not be reached).

    Records go in time order; a create that already arrived is not made twice. A record that
    fails (not a network error) stops the sync and stays, so nothing is lost.
    The outbox is in $CAIRN_OUTBOX (default ~/.cache/cairn/outbox)."""
    from cairn import outbox as ob

    global _QUIET_SYNC_DONE
    _QUIET_SYNC_DONE = True  # this command does the sync itself
    if status:
        waiting = ob.summary()
        if project:
            waiting = {k: v for k, v in waiting.items() if k == project}
        if not waiting:
            typer.echo(f"Nothing waits in the local outbox ({ob.outbox_root()}).")
            return
        typer.echo(f"Waiting in {ob.outbox_root()}:")
        for slug_, n in waiting.items():
            box = ob.Outbox(slug_)
            recs = box.pending()
            first = (recs[0].data.get("created") or "")[:16].replace("T", " ") if recs else ""
            servers = sorted({str(r.data.get("server") or "?") for r in recs})
            typer.echo(f"  {slug_}: {n} record(s) since {first} for {', '.join(servers)}")
        return
    api, slug = connection(project, need_project=not all_projects)
    if api.offline:
        fail("CAIRN_OFFLINE is set: unset it to send the outbox.")
    slugs = sorted({*ob.summary(), *ob.with_running()}) if all_projects else [slug]

    def one_round() -> int:
        """Returns 0 when all was sent, 1 when something stopped."""
        code = 0
        for s_ in slugs:
            box = ob.Outbox(s_)
            if not dry_run:
                closed = box.close_dead_guards()
                for g in closed:
                    what = "run" if g.get("run_id") and g.get("made_run") else "step"
                    typer.echo(f"  {s_}: a {what} that stopped without its end (no sign of life "
                               f"after {str(g.get('last_seen'))[:16]}, host "
                               f"{g.get('host')}): recorded as failed.")  # fmt: skip
            if not box.count():
                if not dry_run:
                    _send_live_heartbeats(box, _sync_senders(api, s_))
                continue
            senders = _sync_senders(api, s_)
            with box.lock(wait=True):
                res = ob.SyncResult()
                # each record goes with the token that wrote it (the person's, or an agent's).
                # A record of one token may wait for a create of another token: a second round
                # sends it once that create went through.
                for rnd in range(2 if len(senders) > 1 else 1):
                    stopped, sent_before = False, res.sent
                    if rnd:
                        res.error = res.stopped_at = None
                    for i, sender in enumerate(senders):
                        part = box.replay(sender.send_record, server=api.url, dry_run=dry_run,
                                          skip_failed=skip_failed, who=sender.who)  # fmt: skip
                        _add_result(res, part, first=rnd == 0 and i == 0)
                        stopped = stopped or bool(part.error)
                    if not stopped or res.sent == sent_before or dry_run:
                        break
                known = {x.who for x in senders}
                res.other_who = sum(
                    1
                    for r in box.pending()
                    if (r.data.get("server") or "") == api.url
                    and r.data.get("who")
                    and r.data["who"] not in known
                )
                if as_me and res.other_who and not res.error:
                    part = box.replay(api.send_record, server=api.url, dry_run=dry_run,
                                      skip_failed=skip_failed, who=None)  # fmt: skip
                    _add_result(res, part, first=False)
                    res.other_who = 0
            if not dry_run:
                _send_live_heartbeats(box, senders)
            for line in res.lines:
                typer.echo(f"  {line}")
            word = "Would send" if dry_run else "Sent"
            msg = f"{s_}: {word} {res.sent} record(s)"
            if res.duplicates:
                msg += f", {res.duplicates} were already there"
            if res.parked:
                msg += f", {res.parked} refused (moved to {box.dir / 'failed'})"
            left = box.count()
            if not dry_run:
                msg += f"; {left} waiting." if left else "; nothing waits."
            typer.echo(msg)
            if res.other_server:
                typer.secho(f"  {res.other_server} record(s) were made for another server; "
                            "log in to it to send them.", fg=typer.colors.YELLOW)  # fmt: skip
            if res.other_who:
                typer.secho(f"  {res.other_who} record(s) were written with a token this "
                            "machine does not have (another agent or an old login). Run cairn "
                            "sync where that token is, or add --as-me to send them as you.",
                            fg=typer.colors.YELLOW)  # fmt: skip
            if res.error:
                code = 1
                typer.secho(f"  Stopped at {res.stopped_at}: {res.error}", fg=typer.colors.RED,
                            err=True)  # fmt: skip
                if res.error and not res.error.startswith("Cannot reach"):
                    typer.secho("  Fix it and run cairn sync again, or use --skip-failed to move "
                                "refused records aside.", err=True)  # fmt: skip
        return code

    if not watch:
        if not any(ob.Outbox(s_).count() or ob.Outbox(s_).guards() for s_ in slugs):
            typer.echo("Nothing waits in the local outbox.")
            return
        raise typer.Exit(one_round())
    typer.echo(f"Sending the outbox every {every}s (Ctrl-C stops).")
    try:
        while True:
            if any(ob.Outbox(s_).count() or ob.Outbox(s_).guards() for s_ in slugs):
                one_round()
            time.sleep(max(5, every))
    except KeyboardInterrupt:
        typer.echo("Stopped.")


@app.command()
def missing(
    ref: Annotated[
        str | None, typer.Argument(help='One item, e.g. "result:<id>" or "dataset:<slug>"')
    ] = None,
    project: ProjectOpt = None,
) -> None:
    """What the record lacks (a run without a commit, a result without a run, ...) and how to
    fix it. Without a ref: the whole project."""
    api, slug = connection(project)
    params = {"ref": ref} if ref else {}
    out = call(lambda: api.get(proj(slug, "/missing"), params=params))
    items = [out] if ref else (out.get("items") or [])
    shown = 0
    for it in items:
        gaps = it.get("gaps") or []
        if not gaps:
            continue
        shown += 1
        typer.echo(f"{it.get('ref')}: Missing: {', '.join(g['label'] for g in gaps)}")
        typer.echo(f"  {it.get('title', '')}")
        for g in gaps:
            if g.get("hint"):
                typer.echo(f"  - {g['label']}: {g['hint']}")
    if not shown:
        typer.echo("Nothing is missing." if ref else "Nothing is missing in the record.")
    elif not ref and (out.get("total") or 0) > shown:
        typer.echo(f"{out['total']} items have gaps; showing {shown}.")


@app.command()
def gaps(project: ProjectOpt = None) -> None:
    """Loose ends in the record that you could take (the Home list)."""
    api, slug = connection(project)
    out = call(lambda: api.get(proj(slug, "/loose-ends")))
    items = out.get("items") or []
    if not items:
        typer.echo("No loose ends.")
        return
    for i in items:
        typer.echo(f"{i.get('ref', '')}  {i.get('title', '')}")
        typer.echo(f"  {i.get('why', '')} (next: {(i.get('action') or {}).get('label', '')})")


result_app = typer.Typer(help="Results: review a result before a check.", no_args_is_help=True)
app.add_typer(result_app, name="result")


@result_app.command("review")
def result_review(
    result_id: Annotated[str, typer.Argument(help="The result id")],
    project: ProjectOpt = None,
) -> None:
    """The check card of a result: its trust chip, the numbers in the claim against the runs,
    and what changed since the last check."""
    api, slug = connection(project)
    card = call(lambda: api.get(proj(slug, f"/findings/{result_id}/check-card")))
    trust = card.get("trust") or {}
    typer.echo(f"Trust: {trust.get('label', 'unknown')}")
    if card.get("blocker"):
        typer.secho(card["blocker"], fg=typer.colors.YELLOW)
    for n in card.get("numbers") or []:
        color = typer.colors.RED if n.get("verdict") == "mismatch" else None
        typer.secho(f"  {n.get('text', '')}", fg=color)
    since = card.get("since_check") or {}
    for c in since.get("changes") or []:
        typer.echo(f"  Changed since the check: {c.get('label', c.get('field'))}")
    for p in card.get("papers") or []:
        if p.get("state") == "not_found":
            typer.secho(f"  {p.get('text', '')}", fg=typer.colors.YELLOW)


@step_app.command("log")
def step_log(
    title: Annotated[str, typer.Option("--title", "-t", help="What was done")],
    why: Annotated[str, typer.Option("--why", "-m", help="Why it was done")] = "",
    how: Annotated[str, typer.Option(help="How it was done (Markdown)")] = "",
    stage: Annotated[str, typer.Option(help="Lifecycle stage")] = "other",
    command: Annotated[str, typer.Option(help="The command that was run")] = "",
    status: Annotated[str, typer.Option(help="planned, running, done, failed, abandoned")] = "done",
    inputs: Annotated[
        list[str] | None, typer.Option("--in", help="Input: type:key or path")
    ] = None,
    outputs: Annotated[
        list[str] | None, typer.Option("--out", help="Output: type:key or path")
    ] = None,
    run_id: Annotated[str | None, typer.Option("--run", help="Run id")] = None,
    no_git: Annotated[bool, typer.Option("--no-git", help="Do not record git info")] = False,
    project: ProjectOpt = None,
) -> None:
    """Log a step that already happened (or is planned)."""
    if stage not in STAGES:
        fail(f"Unknown stage {stage!r}. Use one of: {', '.join(STAGES)}")
    api, slug = connection(project)
    git = {} if no_git else git_info(Path.cwd())
    in_refs, in_paths = resolve_io(api, slug, inputs or [])
    out_refs, out_paths = resolve_io(api, slug, outputs or [])
    extra = []
    if in_paths:
        extra.append("Inputs (not in Cairn):\n" + "\n".join(f"- `{p}`" for p in in_paths))
    if out_paths:
        extra.append("Outputs (not in Cairn):\n" + "\n".join(f"- `{p}`" for p in out_paths))
    body = {
        "stage": stage,
        "title": title,
        "why": why,
        "how": "\n\n".join([how, *extra]).strip(),
        "command": command,
        "cwd": str(Path.cwd()) if command else "",
        "git_repo": git.get("repo", ""),
        "git_commit": git.get("commit", ""),
        "status": status,
        "run_id": run_id,
        "source": "cli",
        "inputs": in_refs,
        "outputs": out_refs,
    }
    step = call(lambda: api.post(proj(slug, "/steps"), json=body)) or {}
    if step.get("offline"):
        # Cairn cannot be reached: the step waits in the local outbox (no title, no id yet)
        typer.secho(f"Cairn not reachable: step {title!r} saved locally. Send it with: cairn sync",
                    fg=typer.colors.YELLOW, err=True)  # fmt: skip
        return
    typer.echo(f"Logged step: {step['title']}  {link(api, f'/p/{slug}/steps/{step["id"]}')}")
    _warn_open_issues(api, step)


@app.command("log")
def show_log(
    stage: Annotated[str | None, typer.Option(help="Only these stages (comma-separated)")] = None,
    kind: Annotated[str | None, typer.Option(help="Event kinds, e.g. issue.,step")] = None,
    limit: Annotated[int, typer.Option(help="How many items")] = 50,
    as_json: Annotated[bool, typer.Option("--json", help="Print raw JSON")] = False,
    project: ProjectOpt = None,
) -> None:
    """Print the project timeline (newest first)."""
    api, slug = connection(project)
    params: dict[str, Any] = {"limit": limit}
    if stage:
        params["stage"] = stage
    if kind:
        params["kind"] = kind
    data = call(lambda: api.get(proj(slug, "/timeline"), params=params))
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    days = (data or {}).get("days", [])
    if not days:
        typer.echo("Nothing in the timeline yet.")
        return
    # the actor column is as wide as the longest name, so "agent (for person)" is never cut
    width = max(
        (len(_actor_name(i.get("actor") or {})) for d in days for i in d["items"]), default=0
    )
    width = min(max(width, 12), 48)
    for day in days:
        typer.secho(day["date"], bold=True)
        for item in day["items"]:
            ts = str(item.get("ts", ""))[11:16]
            stg = (item.get("stage") or "").ljust(7)
            actor = _actor_name(item.get("actor") or {}).ljust(width)
            typer.echo(f"  {ts}  {stg} {actor} {item.get('summary', '')}")


def _actor_name(actor: dict[str, Any]) -> str:
    user = (actor.get("user") or {}).get("name") or "someone"
    agent = (actor.get("agent") or {}).get("name")
    return f"{agent} (for {user})" if agent else user


@app.command("trace")
def trace_cmd(
    ref: Annotated[str, typer.Argument(help='The item, e.g. "result:<id>", "dataset:era5"')],
    down: Annotated[
        bool, typer.Option("--down", help="What depends on it (default: what it rests on)")
    ] = False,
    depth: Annotated[int, typer.Option(help="How many links to follow (1-20)")] = 4,
    as_json: Annotated[bool, typer.Option("--json", help="Print raw JSON")] = False,
    project: ProjectOpt = None,
) -> None:
    """How did we get here? Print what an item rests on (runs, steps, data), one line per path
    with the status of each item. With --down: what depends on it (what to re-check)."""
    from urllib.parse import quote

    etype, sep, key = ref.partition(":")
    if not sep or not etype or not key:
        fail('Give the item as type:key, for example "result:<id>" or "dataset:era5".')
    api, slug = connection(project)
    data = call(
        lambda: api.get(
            proj(slug, f"/trace/{quote(etype, safe='')}/{quote(key, safe='')}"),
            params={"direction": "down" if down else "up", "depth": depth},
        )
    )
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    for line in data.get("lines") or []:
        typer.echo(line)
    if data.get("health"):
        typer.secho(data["health"], fg=typer.colors.YELLOW)


# --------------------------------------------------------------------------- issues


@issue_app.command("report")
def issue_report(
    title: Annotated[str, typer.Argument(help="Short title of the problem")],
    body: Annotated[str, typer.Option("--body", "-m", help="Details (Markdown)")] = "",
    kind: Annotated[str, typer.Option(help="data_bug, code_bug, question, erratum, other")] = (
        "data_bug"
    ),
    severity: Annotated[str, typer.Option(help="low, medium, high, critical")] = "medium",
    stage: Annotated[str, typer.Option(help="Lifecycle stage")] = "data",
    affects: Annotated[
        list[str] | None, typer.Option("--affects", help="Affected entity type:key (repeat)")
    ] = None,
    workaround: Annotated[str, typer.Option(help="How to work around it")] = "",
    project: ProjectOpt = None,
) -> None:
    """Report an issue (a data bug, code bug, question or erratum)."""
    api, slug = connection(project)
    refs = []
    for a in affects or []:
        t, sep, key = a.partition(":")
        if not sep or t not in ENTITY_TYPES or not key:
            fail(f"--affects takes type:key, e.g. dataset:era5 (got {a!r})")
        refs.append({"type": t, "id": key})
    payload = {
        "title": title,
        "body": body,
        "kind": kind,
        "severity": severity,
        "stage": stage,
        "workaround": workaround,
        "affects": refs,
    }
    issue = call(lambda: api.post(proj(slug, "/issues"), json=payload))
    typer.echo(
        f"Reported issue #{issue['number']}: {issue['title']}  "
        f"{link(api, f'/p/{slug}/issues/{issue["number"]}')}"
    )


# --------------------------------------------------------------------------- import


def _read_text_file(path: Path) -> str:
    if not path.is_file():
        fail(f"No such file: {path}")
    if path.stat().st_size > MAX_FILE_BYTES:
        fail(f"{path} is too large (at most {MAX_FILE_BYTES // (1024 * 1024)} MB)")
    data = path.read_bytes()
    if b"\x00" in data[:65536]:
        fail(f"{path} is not a text file")
    try:
        return data.decode("utf-8").lstrip("﻿")
    except UnicodeDecodeError:
        fail(f"{path} is not UTF-8 text")


@app.command("import")
def import_(
    kind: Annotated[
        str, typer.Argument(help="minutes, papers, manifest, git, hydra, runs (CSV/TSV) or wandb")
    ],
    path: Annotated[
        Path,
        typer.Argument(
            help="File (minutes/papers/manifest), folder, or <entity>/<project> (wandb)"
        ),
    ],
    since: Annotated[str | None, typer.Option(help="git: only commits since, e.g. 2026-01-01")] = (
        None
    ),
    group: Annotated[
        str | None,
        typer.Option(help="git: one step per 'commit' (default) or per 'day'; wandb: run group"),
    ] = None,
    stage: Annotated[
        str | None, typer.Option(help="git: use this stage for all steps (e.g. data)")
    ] = None,
    no_merges: Annotated[bool, typer.Option("--no-merges", help="git: skip merge commits")] = False,
    location: Annotated[
        str | None, typer.Option(help="hydra: store run folders relative to this location")
    ] = None,
    fetch: Annotated[
        bool,
        typer.Option(
            "--fetch/--no-fetch", help="papers: fetch titles/authors from arXiv, Crossref, OpenAlex"
        ),
    ] = True,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Show what would happen; change nothing")
    ] = False,
    quiet: Annotated[bool, typer.Option("--quiet", "-q", help="Only print the summary")] = False,
    project: ProjectOpt = None,
) -> None:
    """Import meetings, a reading list, a manifest, git history, Hydra runs, a table of runs
    (CSV/TSV) or W&B runs."""
    from cairn.importers import ImportFormatError, git_log, hydra

    if kind == "wandb":  # v2, module O (cairn/cli_extras.py)
        from cairn.cli_extras import import_wandb

        import_wandb(str(path), group=group, project=project, dry_run=dry_run, quiet=quiet)
        return
    if kind not in IMPORT_KINDS:
        fail(f"Unknown kind {kind!r}. Use one of: {', '.join(IMPORT_KINDS)}")
    api, slug = connection(project)
    options: dict[str, Any] = {}
    try:
        if kind == "git":
            group = group or "commit"
            if group not in ("commit", "day"):
                fail("--group must be 'commit' or 'day'")
            text = git_log.collect(path, since=since, no_merges=no_merges)
            options["group"] = group
            if stage:
                options["stage"] = stage
            if no_merges:
                options["no_merges"] = True
        elif kind == "hydra":
            text = hydra.collect(path)
            if location:
                options["location"] = location
        elif kind == "runs" and path.suffix.lower() in (".xlsx", ".xlsm"):
            fail("Save the sheet as CSV first (File > Save as > CSV), then import the .csv.")
        else:
            text = _read_text_file(path)
            if kind == "papers" and fetch:
                options["fetch"] = True
            if kind == "runs":
                options["filename"] = path.name  # the importer keys rows by file name + run
    except ImportFormatError as e:
        fail(str(e))
    res = call(
        lambda: api.post(
            proj(slug, f"/import/{kind}"),
            json={"text": text, "options": options},
            params={"dry_run": "true"} if dry_run else None,
        )
    )
    if not quiet:
        shown = [item for item in res["items"] if item["action"] != "skipped"]
        cap = 5 if res["dry_run"] else len(shown)  # a dry run shows the first rows only
        for item in shown[:cap]:
            typer.echo(f"  {item['action']:<8} {item['type']:<9} {item['title']}")
        if len(shown) > cap:
            typer.echo(f"  ... and {len(shown) - cap} more")
    for w in res["warnings"]:
        typer.secho(f"  warning: {w}", fg=typer.colors.YELLOW)
    prefix = "Dry run (nothing saved): would import" if res["dry_run"] else "Imported"
    typer.echo(
        f"{prefix} {res['created']} new, {res['updated']} updated, {res['skipped']} unchanged."
    )


# --------------------------------------------------------------------------- pointers & check


def fetch_all_pointers(api: Api, slug: str, location: str | None = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    offset = 0
    while True:
        params: dict[str, Any] = {"limit": 500, "offset": offset}
        if location:
            params["location_id"] = location
        page = call(lambda p=params: api.get(proj(slug, "/pointers"), params=p))
        items = page.get("items", [])
        out.extend(items)
        offset += len(items)
        if not items or offset >= page.get("total", 0):
            return out


def _export_item(p: dict[str, Any]) -> dict[str, Any]:
    loc = p.get("location") or None
    meta = p.get("meta") or {}
    return {
        "id": p["id"],
        "path": p["path"],
        "kind": p.get("kind", "file"),
        "size_bytes": p.get("size_bytes"),
        "checksum": p.get("checksum", ""),
        "status": p.get("status", "unknown"),
        "meta": {"mtime": meta["mtime"]} if meta.get("mtime") else {},
        "owner_type": p.get("owner_type"),
        "location": (
            {"name": loc["name"], "root": loc.get("root", ""), "env_var": loc.get("env_var", "")}
            if loc
            else None
        ),
    }


@pointers_app.command("export")
def pointers_export(
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="File to write (default: print)")
    ] = None,
    location: Annotated[str | None, typer.Option(help="Only this location (name)")] = None,
    project: ProjectOpt = None,
) -> None:
    """Export pointers as JSON for an offline check (python checker.py --pointers FILE)."""
    api, slug = connection(project)
    pointers = fetch_all_pointers(api, slug, location)
    doc = {
        "format": checker_mod.POINTERS_FORMAT,
        "version": 1,
        "project": slug,
        "server": api.url,
        "exported_at": _now(),
        "pointers": [_export_item(p) for p in pointers],
    }
    text = json.dumps(doc, indent=2)
    if output is None:
        typer.echo(text)
        return
    output.write_text(text + "\n", encoding="utf-8")
    typer.echo(f"Wrote {len(pointers)} pointers to {output}.", err=True)


def _roots(values: list[str] | None) -> dict[str, str]:
    try:
        return checker_mod._roots(values or [])
    except checker_mod.CheckerError as e:
        fail(str(e))


def _post_report(api: Api, slug: str, report: dict[str, Any]) -> dict[str, int]:
    totals = {"updated": 0, "changed": 0, "unknown": 0, "stale": 0}
    for body in checker_mod.post_results_payload(report):
        res = call(lambda b=body: api.post(proj(slug, "/pointers/check"), json=b)) or {}
        totals["updated"] += int(res.get("updated", 0))
        totals["changed"] += int(res.get("changed", 0))
        totals["unknown"] += len(res.get("unknown_ids") or [])
        totals["stale"] += len(res.get("stale_ids") or [])
    return totals


def _sent_message(totals: dict[str, int]) -> str:
    msg = f"Sent to Cairn: {totals['updated']} updated, {totals['changed']} changed status."
    if totals.get("stale"):
        msg += (
            f" {totals['stale']} results were skipped because Cairn already has a newer check"
            " for those pointers."
        )
    if totals.get("unknown"):
        msg += f" {totals['unknown']} pointers are not in this project any more."
    return msg


def _print_check_line(p: dict[str, Any], res: dict[str, Any] | None, reason: str) -> None:
    if res is None:
        typer.echo(f"  {'skip':<10} {p.get('path')}  ({reason})")
        return
    color = {
        "ok": typer.colors.GREEN,
        "changed": typer.colors.YELLOW,
        "missing": typer.colors.RED,
        "no_access": typer.colors.RED,
    }.get(res["status"])
    note = f"  ({res['note']})" if res.get("note") else ""
    typer.secho(f"  {res['status']:<10} {p.get('path')}{note}", fg=color)


@check_app.callback()
def check(
    ctx: typer.Context,
    location: Annotated[str | None, typer.Option(help="Only this location (name)")] = None,
    pointers_file: Annotated[
        Path | None,
        typer.Option("--pointers", help="Check pointers from this export instead of the server"),
    ] = None,
    report: Annotated[Path | None, typer.Option(help="Also write the report to this file")] = None,
    root: Annotated[
        list[str] | None, typer.Option(help="Local root of a location: NAME=PATH (repeat)")
    ] = None,
    allow_absolute: Annotated[
        bool, typer.Option("--allow-absolute", help="Check absolute paths too")
    ] = False,
    follow_symlinks: Annotated[
        bool,
        typer.Option("--follow-symlinks", help="Allow symlinks that leave the location root"),
    ] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Do not send results")] = False,
    quiet: Annotated[bool, typer.Option("--quiet", "-q", help="Only print the summary")] = False,
    project: ProjectOpt = None,
) -> None:
    """Check data pointers on this machine (exists, size, time, light metadata) and send the
    results to Cairn. Data never leaves this machine."""
    if ctx.invoked_subcommand is not None:
        return
    roots = _roots(root)
    if pointers_file is not None:
        try:
            pointers = checker_mod.load_pointers(str(pointers_file))
        except checker_mod.CheckerError as e:
            fail(str(e))
        api, slug = None, ""
    else:
        api, slug = connection(project)
        pointers = fetch_all_pointers(api, slug, location)
    rep = checker_mod.check_all(
        pointers,
        location=location,
        roots=roots,
        allow_absolute=allow_absolute,
        follow_symlinks=follow_symlinks,
        progress=None if quiet else _print_check_line,
    )
    rep["project"] = slug or None
    if report is not None:
        report.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
    typer.echo(checker_mod.summary_line(rep))
    if api is None:
        if report is not None:
            typer.echo(
                f"Report written to {report}. Send it with: cairn check apply-report {report}"
            )
        return
    if dry_run:
        typer.echo("Dry run: nothing was sent.")
        return
    totals = _post_report(api, slug, rep)
    typer.echo(_sent_message(totals))
    _print_data_changed(api, slug)


def _print_data_changed(api: Api, slug: str) -> None:
    """After a check: the runs built on data that changed since they used it."""
    try:
        out = api.get(proj(slug, "/runs/data-changed")) or {}
    except CliError:
        return
    items = out.get("items") or []
    if not items:
        return
    typer.secho(f"Data changed since {len(items)} run(s) used it:", fg=typer.colors.YELLOW)
    for item in items[:20]:
        what = "; ".join(f"{c['title']}: {c.get('note') or 'changed'}" for c in item["changes"])
        typer.echo(f"  {item['title']}  ({what})  {link(api, item['url'])}")
    if len(items) > 20:
        typer.echo(f"  ... and {len(items) - 20} more")


@check_app.command("apply-report")
def check_apply_report(
    report: Annotated[Path, typer.Argument(help="report.json from the checker")],
    project: ProjectOpt = None,
) -> None:
    """Send a report made by an offline check (python checker.py --pointers ...) to Cairn."""
    try:
        rep = checker_mod.load_report(str(report))
    except checker_mod.CheckerError as e:
        fail(str(e))
    slug_hint = rep.get("project")
    api, slug = connection(project or slug_hint)
    totals = _post_report(api, slug, rep)
    typer.echo(checker_mod.summary_line(rep))
    typer.echo(_sent_message(totals))
    _print_data_changed(api, slug)


@check_app.command("script")
def check_script(
    output: Annotated[Path, typer.Option("--output", "-o", help="Where to write the checker")] = (
        Path("cairn_checker.py")
    ),
) -> None:
    """Write the standalone checker (one file, standard library only) to copy to a cluster."""
    src = Path(checker_mod.__file__).read_text(encoding="utf-8")
    output.write_text(src, encoding="utf-8")
    output.chmod(0o755)
    typer.echo(
        f"Wrote {output} (needs Python 3.6+). Copy it to the data machine and run: "
        f"python3 {output.name} --help"
    )


# --------------------------------------------------------------------------- optional command modules


def _register_optional(target: typer.Typer, module: str, name: str | None) -> None:
    """Import `module` if it exists and let it add its commands: `module.register(app)`.

    Lanes ship `cairn.cli_daily`, `cairn.cli_runs` (`cairn runs`), `cairn.cli_agent`
    (`cairn agent`, `cairn brief`, `cairn wrap-up`, `cairn hook`) and `cairn.cli_paper`
    (`cairn numbers`) as their own files. A missing module is skipped; a module that fails to import
    is skipped too, so one broken module never breaks the whole CLI. `name` is only a label.
    """
    import importlib

    try:
        mod = importlib.import_module(module)
    except ModuleNotFoundError as e:
        if e.name != module:  # the module exists but one of its imports is missing
            print(f"cairn: skipped {module}: {e}", file=sys.stderr)
        return
    except Exception as e:  # noqa: BLE001 - never break the whole CLI
        print(f"cairn: skipped {module}: {e}", file=sys.stderr)
        return
    reg = getattr(mod, "register", None)
    if callable(reg):
        reg(target)


for _mod, _name in (
    ("cairn.cli_daily", None),
    ("cairn.cli_runs", "runs"),
    ("cairn.cli_agent", "agent"),
    ("cairn.cli_paper", None),
    ("cairn.cli_export", None),  # 0.2.0: `cairn export`, `cairn handover`
):
    _register_optional(app, _mod, _name)


if __name__ == "__main__":
    app()
