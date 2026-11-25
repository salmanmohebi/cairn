"""What a run ran with, from this machine: git (repo, commit, branch, uncommitted changes),
Python, host, lock file, container, GPU, Slurm job. The same fields the `cairn run` CLI sends;
never secrets (names that look like secrets are skipped, token-like text is masked)."""

from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

# The patterns of the server's secret scan (cairn/secrets.py SECRET_PATTERNS).
SECRET_PATTERNS = [
    re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{32,}\b"),
    re.compile(r"\bcairn_[A-Za-z0-9_-]{24,}\b"),
    re.compile(r"(?im)^\s*CAIRN_SECRET_KEY\s*=\s*\S+"),
]
SECRET_MARK = "[removed: looks like a secret]"
SECRET_NAME = re.compile(
    r"token|secret|passw|pwd|key|credential|auth|cookie|session", re.IGNORECASE
)
PATCH_MAX_BYTES = 1024 * 1024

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
)
LOCKFILES = ("uv.lock", "pixi.lock", "poetry.lock", "environment.yml", "environment.yaml")
CONTAINER_ENV = ("APPTAINER_CONTAINER", "SINGULARITY_CONTAINER", "CONTAINER_IMAGE", "ENROOT_IMAGE")
UENV_ENV = ("UENV_VIEW", "UENV_MOUNT_LIST", "UENV")
CUDA_ENV = ("CUDA_VERSION", "CUDA_HOME", "CUDA_PATH")


def has_secret(text: str) -> bool:
    return any(p.search(text) for p in SECRET_PATTERNS)


def mask(text: str) -> str:
    for p in SECRET_PATTERNS:
        text = p.sub(SECRET_MARK, text)
    return text


def host() -> str:
    return socket.gethostname().split(".")[0]


def python_version() -> str:
    return platform.python_version()


def _git(cwd: Path, *args: str, timeout: float = 20) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(cwd), *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def clean_remote(url: str) -> str:
    """A git remote URL without user names, passwords or tokens (as the server's git import)."""
    from urllib.parse import urlsplit, urlunsplit

    url = url.strip()
    if "://" in url:
        parts = urlsplit(url)
        netloc = parts.hostname or ""
        if parts.port:
            netloc = f"{netloc}:{parts.port}"
        return urlunsplit((parts.scheme, netloc, parts.path, "", ""))
    m = re.match(r"^(?:[^@/]+@)?([^:/]+):(.+)$", url)
    if m:
        return f"{m.group(1)}:{m.group(2)}"
    return url


def git_info(cwd: Path) -> dict[str, Any]:
    """{repo, commit, branch, dirty} of the git repo at cwd; {} outside git."""
    commit = (_git(cwd, "rev-parse", "HEAD") or "").strip()
    if not commit:
        return {}
    remote = (_git(cwd, "config", "--get", "remote.origin.url") or "").strip()
    top = (_git(cwd, "rev-parse", "--show-toplevel") or "").strip() or str(cwd)
    status = (_git(cwd, "status", "--porcelain", "--untracked-files=no") or "").strip()
    return {
        "repo": clean_remote(remote) if remote else Path(top).name,
        "commit": commit,
        "branch": (_git(cwd, "rev-parse", "--abbrev-ref", "HEAD") or "").strip(),
        "dirty": bool(status),
    }


def git_diff(cwd: Path) -> str | None:
    """`git diff HEAD`: the uncommitted changes of tracked files."""
    return _git(cwd, "diff", "HEAD", timeout=60)


def clean_patch(diff: str | None) -> tuple[str, str]:
    """(patch to send, note): secrets masked; a patch over 1 MB is not sent."""
    if not diff or not diff.strip():
        return "", ""
    raw = diff.rstrip("\n")
    size = len(raw.encode("utf-8", errors="replace"))
    if size > PATCH_MAX_BYTES:
        return "", (
            f"The uncommitted changes were {size / 1048576:.1f} MB, more than 1 MB, "
            "so they were not saved."
        )
    masked = mask(raw)
    note = (
        (
            "Secrets were removed from the uncommitted changes, so `git apply` may fail on "
            "those lines."
        )
        if masked != raw
        else ""
    )
    return masked, note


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
    top = (_git(cwd, "rev-parse", "--show-toplevel") or "").strip()
    for folder in [cwd] + ([Path(top)] if top and Path(top) != cwd else []):
        for name in LOCKFILES:
            p = folder / name
            if p.is_file():
                sha = _sha256_file(p)
                if sha:
                    return {"name": name, "sha256": sha}
    return None


def gpu_name() -> str | None:
    if not shutil.which("nvidia-smi"):
        return None
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    names = [x.strip() for x in out.stdout.splitlines() if x.strip()]
    if out.returncode != 0 or not names:
        return None
    return names[0] if len(set(names)) == 1 and len(names) == 1 else f"{len(names)}x {names[0]}"


def step_env() -> dict[str, Any]:
    """The safe environment subset a step keeps (never anything that looks like a secret)."""
    env: dict[str, Any] = {
        "host": host(),
        "platform": platform.platform(terse=True),
        "python": python_version(),
    }
    for name in SAFE_ENV:
        if name in os.environ and not SECRET_NAME.search(name):
            env[name] = os.environ[name][:500]
    return env


def run_trail(cwd: Path, git: dict[str, Any], diff: str | None) -> dict[str, Any]:
    """code / environment / compute of a run (compute gets wall_s at the end)."""
    out: dict[str, Any] = {}
    if git:
        code = {k: git[k] for k in ("repo", "commit", "branch", "dirty") if git.get(k) is not None}
        if diff is not None and git.get("dirty"):
            code["diff_sha256"] = hashlib.sha256(diff.encode()).hexdigest()
        out["code"] = code
    env: dict[str, Any] = {"host": host(), "python": python_version()}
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
    out["environment"] = env
    compute: dict[str, Any] = {}
    nodes = os.environ.get("SLURM_NNODES") or os.environ.get("SLURM_JOB_NUM_NODES")
    if nodes and nodes.isdigit():
        compute["nodes"] = int(nodes)
    out["compute"] = compute
    return out


def where_am_i() -> tuple[str, str]:
    """(command, notebook path or "") for the step: the script's command line, or the
    notebook file when Jupyter or VS Code tell it."""
    nb = os.environ.get("JPY_SESSION_NAME") or ""
    if not nb:
        try:
            ip = sys.modules.get("IPython")
            shell = ip.get_ipython() if ip is not None else None  # type: ignore[attr-defined]
            nb = str((getattr(shell, "user_ns", None) or {}).get("__vsc_ipynb_file__") or "")
        except Exception:  # noqa: BLE001
            nb = ""
    if nb:
        return f"notebook {nb}", nb
    argv0 = sys.argv[0] if sys.argv else ""
    interactive = (
        hasattr(sys, "ps1")
        or "ipykernel" in sys.modules
        or argv0.endswith("ipykernel_launcher.py")
        or argv0 in ("", "-c")
    )
    if interactive:
        return "", ""
    import shlex

    return "python " + " ".join(shlex.quote(a) for a in sys.argv), ""


def match_files(patterns: list[str], cwd: Path) -> list[Path]:
    import glob

    seen = set()
    out: list[Path] = []
    for pat in patterns:
        full = pat if os.path.isabs(pat) else str(cwd / pat)
        hits = sorted(glob.glob(full, recursive=True)) or ([full] if Path(full).is_file() else [])
        for hit in hits:
            p = Path(hit)
            if p.is_file() and p.resolve() not in seen:
                seen.add(p.resolve())
                out.append(p)
    return out
