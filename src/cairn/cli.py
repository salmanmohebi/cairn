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

The config lives in ~/.config/cairn/config.toml (or the file in $CAIRN_CONFIG). $CAIRN_URL,
$CAIRN_TOKEN and $CAIRN_PROJECT override it. See docs/cli.md.
"""

from __future__ import annotations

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
IMPORT_KINDS = ("minutes", "papers", "manifest", "git", "hydra")
ENTITY_TYPES = (
    "project location dataset pointer issue annotation step run finding decision task meeting doc "
    "comment paper suggestion idea board note thread post attachment"
).split()
SAFE_ENV = (
    "SLURM_JOB_ID",
    "SLURM_JOB_NAME",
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
SESSION_ID = f"cli-{uuid.uuid4().hex[:16]}"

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


class Api:
    """A small JSON client for the Cairn API."""

    def __init__(self, url: str, token: str):
        self.url = url.rstrip("/")
        headers = {
            "Authorization": f"Bearer {token}",
            "User-Agent": f"cairn-cli/{__version__}",
            "Accept": "application/json",
            "X-Cairn-Session": SESSION_ID,
        }
        if CLIENT_FACTORY is not None:
            self.client = CLIENT_FACTORY(self.url, headers)
        else:
            self.client = httpx.Client(base_url=self.url, headers=headers, timeout=120)

    def text(self, path: str, **kw: Any) -> str:
        """GET a plain-text answer (a patch)."""
        r = self._send("GET", path, **kw)
        return r.text

    def _send(self, method: str, path: str, **kw: Any) -> Any:
        try:
            r = self.client.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise CliError(f"Cannot reach {self.url}: {e}") from None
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

    def request(self, method: str, path: str, **kw: Any) -> Any:
        r = self._send(method, path, **kw)
        if r.status_code == 204 or not r.content:
            return None
        return r.json()

    def get(self, path: str, **kw: Any) -> Any:
        return self.request("GET", path, **kw)

    def post(self, path: str, **kw: Any) -> Any:
        return self.request("POST", path, **kw)


def connection(project: str | None = None, need_project: bool = True) -> tuple[Api, str]:
    cfg = load_config()
    url = os.environ.get("CAIRN_URL") or cfg.get("url")
    token = os.environ.get("CAIRN_TOKEN") or cfg.get("token")
    if not url or not token:
        fail("Not logged in. Run: cairn login --url URL --token TOKEN")
    slug = project or os.environ.get("CAIRN_PROJECT") or cfg.get("project") or ""
    if need_project and not slug:
        fail("No project. Pass --project SLUG or run: cairn use SLUG")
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
    """Save the server URL and your API token (make a token in Cairn under Agents)."""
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
        typer.echo(f"project: {slug}")


@app.command()
def use(project: Annotated[str, typer.Argument(help="Project slug")]) -> None:
    """Set the default project for other commands."""
    api, _ = connection(need_project=False)
    p = call(lambda: api.get(proj(project)))
    cfg = load_config()
    cfg["project"] = project
    save_config(cfg)
    typer.echo(f"Using project {p.get('name', project)} ({project}).")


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


@app.command(
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def run(
    command: Annotated[list[str], typer.Argument(help="The command, after --", metavar="-- CMD")],
    why: Annotated[str, typer.Option("--why", "-m", help="Why you run this")] = "",
    title: Annotated[
        str, typer.Option(help="Name of the run and the step (default: the command)")
    ] = "",
    stage: Annotated[
        str,
        typer.Option(help="Lifecycle stage of the step (default: train, or other with --no-run)"),
    ] = "",
    group: Annotated[str, typer.Option(help="Group of the new run, e.g. a sweep name")] = "",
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
            "Compare shows them side by side.",
        ),
    ] = None,
    project: ProjectOpt = None,
) -> None:
    """Run a command and record it as a run in Experiments, with the step that ran it.

    The run gets the status (done or failed, from the exit code), the code (git commit and the
    uncommitted changes), the environment (the command's Python, lock file, container, GPU), the
    wall time, the metrics the command writes and the last lines of its output. A run stopped
    by SIGTERM (time limit, preemption) is marked failed: "killed (time limit or preempted)".
    Before a new run, Cairn looks for a run with the same code and data and asks first.
    Use --run ID to attach to an existing run, or --no-run to log only a step.
    """
    stage = stage or ("other" if no_run else "train")
    if stage not in STAGES:
        fail(f"Unknown stage {stage!r}. Use one of: {', '.join(STAGES)}")
    if not command:
        fail("Give the command after --, for example: cairn run -m 'why' -- python train.py")
    if run_id and no_run:
        fail("Use either --run ID or --no-run, not both.")
    api, slug = connection(project)
    if run_id:
        # fail before the command runs: a wrong id would lose the step
        try:
            api.get(proj(slug, f"/runs/{run_id}"))
        except CliError as e:
            if e.status == 404:
                fail(
                    f"Run {run_id} was not found in project {slug}. Check the id, or leave out --run."
                )
            typer.secho(
                f"Could not check the run ({e}); running anyway.", fg=typer.colors.YELLOW, err=True
            )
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
    # --seed / --config make runs of one command differ: the same-run check knows only the
    # command, so it is skipped then
    if not run_id and not no_run and not force and seed is None and not config_items:
        _ask_if_same_run(api, slug, git, cmd_text, in_refs, diff)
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
    started = _now()
    made_run = False
    run_config = parse_config(config_items or [])
    run_seed = seed if seed is not None else seed_from_command(command)
    if not run_id and not no_run:
        made_run = True
        run_id = _start_run(
            api, slug, name, why, group, in_refs, started, git, diff,
            config=run_config, seed=run_seed,
        )  # fmt: skip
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
    t0 = time.monotonic()
    beat = _Heartbeat(api, slug, run_id) if made_run and run_id else None
    tail, killed = "", False
    try:
        code, tail, killed = _run_child(command, env=child_env, capture=not no_output)
    except FileNotFoundError:
        code = 127
        typer.secho(f"Command not found: {command[0]}", fg=typer.colors.RED, err=True)
    finally:
        if beat is not None:
            beat.stop()
    duration = time.monotonic() - t0
    status = "done" if code == 0 and not killed else "failed"
    outcome = note.strip()
    end_reason = ""
    if killed:
        from cairn.experiments import KILLED_REASON

        end_reason = KILLED_REASON
        outcome = outcome or f"Stopped: {KILLED_REASON}. Metrics written so far are kept."
        typer.secho(f"The command was stopped by SIGTERM: {KILLED_REASON}.",
                    fg=typer.colors.YELLOW, err=True)  # fmt: skip
    finish: dict[str, Any] = {"exit_code": code, "status": status, "ended_at": _now()}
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
                    "ended_at": _now(),
                    **({"outcome": outcome} if outcome else {}),
                },
            )
            step_id = step["id"]
            _warn_open_issues(api, step)
        if not run_id:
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
        metrics = _read_metrics([metrics_tmp, metrics_file])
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
            end_reason=end_reason if made_run else "",
        )
        what = "Run" if made_run else "Step"
        typer.secho(
            f"{what} {status} in {duration:.1f}s (exit code {code}): "
            f"{link(api, f'/p/{slug}/runs/{run_id}')}",
            fg=typer.colors.GREEN if code == 0 else typer.colors.RED,
            err=True,
        )
    if metrics_tmp is not None:
        metrics_tmp.unlink(missing_ok=True)
    raise typer.Exit(code)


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
) -> str | None:
    """Register a new run (status running) with its code and the uncommitted changes (so they
    are kept even when the job is killed). None when Cairn cannot be reached."""
    body: dict[str, Any] = {
        "name": name,
        "intent": why,
        "group": group,
        "status": "running",
        "started_at": started,
        "inputs": inputs,
    }
    if config:
        body["config"] = config
    if seed is not None:
        body["seed"] = seed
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
        return None
    run_path = f"/p/{slug}/runs/{made['id']}"
    typer.secho(
        f"Run started: {link(api, run_path)}",
        fg=typer.colors.BLUE,
        err=True,
    )
    return str(made["id"])


def _read_metrics(paths: list[Path | None]) -> dict[str, Any]:
    """Metrics from JSON files the command wrote (a JSON object; later files win)."""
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
            typer.secho(f"Could not read metrics from {path}: {e}", fg=typer.colors.YELLOW,
                        err=True)  # fmt: skip
            continue
        if isinstance(data, dict):
            out.update(data)
        else:
            typer.secho(f"Metrics in {path} must be a JSON object; skipped.",
                        fg=typer.colors.YELLOW, err=True)  # fmt: skip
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
    end_reason: str = "",
) -> None:
    """PATCH the run: status (when given), code, environment and compute of this machine, the
    end of the output and why it ended early; then the metrics."""
    trail = run_trail(cwd, git, duration, python=python)
    try:
        body = {**trail, **({"status": status} if status else {})}
        if output_tail.strip():
            from cairn.experiments import clean_output

            body["output_tail"] = clean_output(output_tail)
        if end_reason:
            body["end_reason"] = end_reason
        api.request("PATCH", proj(slug, f"/runs/{run_id}"), json=body)
    except CliError as e:
        typer.secho(f"Could not save the status, code and environment on the run: {e}",
                    fg=typer.colors.YELLOW, err=True)  # fmt: skip
    else:
        commit = (trail.get("code") or {}).get("commit", "")
        typer.secho(
            f"Run {run_id}: saved code {commit[:12] or '(no git)'} and environment "
            f"({', '.join(sorted(trail['environment']))}).",
            fg=typer.colors.BLUE,
            err=True,
        )
    if metrics:
        try:
            api.post(proj(slug, f"/runs/{run_id}/metrics"), json={"metrics": metrics})
        except CliError as e:
            typer.secho(f"Could not save the metrics on the run: {e}", fg=typer.colors.YELLOW,
                        err=True)  # fmt: skip
        else:
            typer.secho(f"Run {run_id}: saved {len(metrics)} metric(s).", fg=typer.colors.BLUE,
                        err=True)  # fmt: skip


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

    def add(self, data: bytes) -> None:
        with self.lock:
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


def _pump(src: Any, stream: Any, tail: _Tail) -> None:
    """Copy a pipe of the child to our stream and keep its end."""
    while True:
        try:
            data = src.read1(65536) if hasattr(src, "read1") else src.read(65536)
        except (OSError, ValueError):
            break
        if not data:
            break
        tail.add(data)
        _write_out(stream, data)


def _pty_pump(master: int, tail: _Tail, proc: subprocess.Popen) -> None:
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


def _run_child(
    command: list[str], env: dict[str, str] | None = None, capture: bool = True
) -> tuple[int, str, bool]:
    """Run the command; its output goes to our terminal as usual. Returns (exit code, the end of
    the output, killed). Ctrl-C goes to the child; we wait for it. SIGTERM (a time limit, a
    preemption) is passed on to the child and reported as `killed`, so the run is marked
    failed with the reason, and the metrics written so far are kept."""
    killed = False
    tail = _Tail()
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
        threads.append(threading.Thread(target=_pty_pump, args=(master, tail, proc), daemon=True))
    elif capture:
        proc = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        threads += [
            threading.Thread(target=_pump, args=(proc.stdout, sys.stdout, tail), daemon=True),
            threading.Thread(target=_pump, args=(proc.stderr, sys.stderr, tail), daemon=True),
        ]
    else:
        proc = subprocess.Popen(command, env=env)

    def on_term(signum: int, _frame: Any) -> None:
        nonlocal killed
        killed = True
        try:
            proc.send_signal(signum)
        except OSError:
            pass

    old_term: Any = None
    try:
        old_term = signal.signal(signal.SIGTERM, on_term)
    except ValueError:  # not the main thread
        old_term = None
    for t in threads:
        t.start()
    try:
        while True:
            try:
                code = proc.wait()
                break
            except KeyboardInterrupt:
                try:
                    proc.send_signal(signal.SIGINT)
                except OSError:
                    pass
        for t in threads:
            t.join(timeout=5)
    finally:
        if old_term is not None:
            signal.signal(signal.SIGTERM, old_term)
        if master >= 0:
            try:
                os.close(master)
            except OSError:
                pass
    if code == -signal.SIGTERM:
        killed = True
    return (128 + -code if code < 0 else code), tail.text() if capture else "", killed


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
) -> None:
    """Before a new run: is there a run with the same code, command and data? Then ask (in a
    terminal) or warn (in a batch job, which goes on)."""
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
    run_id: Annotated[str, typer.Argument(help="The run id")],
    patch: Annotated[
        bool,
        typer.Option(
            "--patch", help="Print only the saved uncommitted changes (pipe it to `git apply`)."
        ),
    ] = False,
    project: ProjectOpt = None,
) -> None:
    """Print how to run a run again: checkout, the saved uncommitted changes, the environment,
    the folder and the command, and what the record still misses."""
    api, slug = connection(project)
    if patch:
        text = call(lambda: api.text(proj(slug, f"/runs/{run_id}/patch")))
        sys.stdout.write(text)
        sys.stdout.flush()
        return
    info = call(lambda: api.get(proj(slug, f"/runs/{run_id}/rerun")))
    typer.echo(info["script"])
    missing = [i for i in info.get("checklist", []) if i.get("ok") is False]
    for item in missing:
        typer.secho(f"Missing: {item['label']}. {item.get('fix', '')}".rstrip(),
                    fg=typer.colors.YELLOW, err=True)  # fmt: skip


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
    step = call(lambda: api.post(proj(slug, "/steps"), json=body))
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
    kind: Annotated[str, typer.Argument(help="minutes, papers, manifest, git, hydra or wandb")],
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
    """Import meetings, a reading list, a manifest, git history, Hydra runs or W&B runs."""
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
        else:
            text = _read_text_file(path)
            if kind == "papers" and fetch:
                options["fetch"] = True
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
        for item in res["items"]:
            if item["action"] == "skipped":
                continue
            typer.echo(f"  {item['action']:<8} {item['type']:<9} {item['title']}")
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


if __name__ == "__main__":
    app()
