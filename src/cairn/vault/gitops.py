"""Git for project folders (SPEC-V2 S.1, S.2). Git is called with subprocess (no GitPython).

- `init(dir)`: `git init` when CAIRN_VAULT_GIT is on and git is installed.
- `schedule(dir, messages, author, remote)`: one debounced commit per folder for a burst of
  writes (CAIRN_VAULT_GIT_COMMIT_SECONDS), made by a background thread; `flush()` makes the
  pending commits now. Message: first summary, then "+N more" and the full list.
  Author: the actor's name and `<user-id@users.cairn.local>` (no real e-mails in git).
- `log`, `show`, `status`, `push` for the API.
A per-folder lock keeps git calls of one folder in order.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cairn.config import get_settings

log = logging.getLogger(__name__)

SYSTEM_AUTHOR = ("Cairn", "files@cairn.local")
_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


class GitError(RuntimeError):
    pass


def available() -> bool:
    return shutil.which("git") is not None


def enabled() -> bool:
    return bool(get_settings().vault_git) and available()


def lock(pdir: Path) -> threading.RLock:
    key = str(pdir)
    with _locks_guard:
        if key not in _locks:
            _locks[key] = threading.RLock()
        return _locks[key]


def _env(
    author: tuple[str, str] | None = None, extra: dict[str, str] | None = None
) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k not in ("EMAIL",)}
    name, email = author or SYSTEM_AUTHOR
    env.update(
        {
            "GIT_AUTHOR_NAME": name,
            "GIT_AUTHOR_EMAIL": email,
            "GIT_COMMITTER_NAME": name,
            "GIT_COMMITTER_EMAIL": email,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "HOME": env.get("HOME", "/tmp"),
            "LC_ALL": "C",
        }
    )
    if extra:
        env.update(extra)
    return env


_BASE = [
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "commit.gpgsign=false",
    "-c",
    "core.quotepath=false",
    "-c",
    "init.defaultBranch=main",
    "-c",
    "core.autocrlf=false",
]


def run(
    pdir: Path,
    *args: str,
    author: tuple[str, str] | None = None,
    check: bool = True,
    env: dict[str, str] | None = None,
    timeout: float = 60,
    binary: bool = False,
) -> Any:
    cmd = ["git", *_BASE, "-C", str(pdir), *args]
    proc = subprocess.run(  # noqa: S603 - fixed binary, no shell
        cmd,
        capture_output=True,
        env=_env(author, env),
        timeout=timeout,
        check=False,
    )
    if check and proc.returncode != 0:
        msg = proc.stderr.decode("utf-8", errors="replace").strip() or "git failed"
        raise GitError(msg)
    if binary:
        return proc
    proc.stdout = proc.stdout.decode("utf-8", errors="replace")
    proc.stderr = proc.stderr.decode("utf-8", errors="replace")
    return proc


def is_repo(pdir: Path) -> bool:
    return (pdir / ".git").exists()


def init(pdir: Path) -> bool:
    if not enabled() or is_repo(pdir):
        return False
    with lock(pdir):
        run(pdir, "init", "-q")
    return True


# --------------------------------------------------------------------------- debounced commits


@dataclass
class _Pending:
    messages: list[str] = field(default_factory=list)
    author: tuple[str, str] = SYSTEM_AUTHOR
    remote: str | None = None
    due: float = 0.0


_pending: dict[str, _Pending] = {}
_running: dict[str, int] = {}  # folder -> commits being made now
_cond = threading.Condition()
_thread: threading.Thread | None = None


def schedule(pdir: Path, messages: list[str], author: tuple[str, str], remote: str | None) -> None:
    if not enabled():
        return
    delay = max(0.0, float(get_settings().vault_git_commit_seconds))
    with _cond:
        p = _pending.get(str(pdir))
        if p is None:
            p = _pending[str(pdir)] = _Pending(author=author)
        p.messages.extend(messages)
        p.remote = remote
        if p.author == SYSTEM_AUTHOR:
            p.author = author
        p.due = time.monotonic() + delay
        _ensure_thread()
        _cond.notify_all()


def _ensure_thread() -> None:
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    _thread = threading.Thread(target=_loop, name="cairn-vault-git", daemon=True)
    _thread.start()


def _loop() -> None:
    while True:
        with _cond:
            while not _pending:
                _cond.wait(timeout=30)
            now = time.monotonic()
            due = [k for k, p in _pending.items() if p.due <= now]
            if not due:
                wait = min(p.due for p in _pending.values()) - now
                _cond.wait(timeout=max(0.05, wait))
                continue
            jobs = [(k, _pending.pop(k)) for k in due]
            for k, _job in jobs:
                _running[k] = _running.get(k, 0) + 1
        for key, job in jobs:
            try:
                _commit_now(Path(key), job)
            finally:
                with _cond:
                    _running[key] -= 1
                    if not _running[key]:
                        del _running[key]
                    _cond.notify_all()


def flush(pdir: Path | None = None) -> None:
    """Make the pending commits now (of one folder, or of all)."""
    with _cond:
        # wait for commits the background thread is making now
        deadline = time.monotonic() + 60
        while (
            _running.get(str(pdir)) if pdir is not None else _running
        ) and time.monotonic() < deadline:
            _cond.wait(timeout=0.5)
        keys = [str(pdir)] if pdir is not None else list(_pending)
        jobs = [(k, _pending.pop(k)) for k in keys if k in _pending]
    for key, job in jobs:
        _commit_now(Path(key), job)


def forget(pdir: Path) -> None:
    """Drop pending commits of a folder that moves away."""
    with _cond:
        _pending.pop(str(pdir), None)


def message_for(messages: list[str]) -> str:
    msgs = [m.strip().splitlines()[0] if m.strip() else "Update" for m in messages] or ["Update"]
    first = msgs[0][:200]
    if len(msgs) == 1:
        return first
    head = f"{first} (+{len(msgs) - 1} more)"
    return head + "\n\n" + "\n".join(f"- {m}" for m in msgs)


def _commit_now(pdir: Path, job: _Pending) -> None:
    try:
        commit(pdir, message_for(job.messages), job.author)
        if job.remote:
            try:
                push(pdir, job.remote)
            except GitError as exc:
                log.warning("vault: auto-push of %s failed: %s", pdir.name, exc)
    except Exception:  # noqa: BLE001 - a git problem never breaks Cairn
        log.exception("vault: git commit failed in %s", pdir)


def commit(pdir: Path, message: str, author: tuple[str, str] = SYSTEM_AUTHOR) -> str | None:
    """`git add -A` + commit. Returns the new commit sha, or None when nothing changed."""
    if not enabled() or not pdir.is_dir():
        return None
    with lock(pdir):
        if not is_repo(pdir):
            run(pdir, "init", "-q")
        run(pdir, "add", "-A")
        st = run(pdir, "status", "--porcelain")
        if not st.stdout.strip():
            return None
        run(pdir, "commit", "-q", "-m", message, author=author)
        return run(pdir, "rev-parse", "HEAD").stdout.strip()


# --------------------------------------------------------------------------- reading history


SEP = "\x1f"


def log_file(pdir: Path, path: str, limit: int = 100) -> list[dict[str, Any]]:
    if not available() or not is_repo(pdir):
        return []
    with lock(pdir):
        proc = run(
            pdir,
            "log",
            f"-n{limit}",
            "--follow",
            f"--format=%H{SEP}%an{SEP}%ae{SEP}%aI{SEP}%s",
            "--",
            path,
            check=False,
        )
    out = []
    for line in proc.stdout.splitlines():
        parts = line.split(SEP)
        if len(parts) != 5:
            continue
        out.append(
            {
                "sha": parts[0],
                "author": parts[1],
                "email": parts[2],
                "date": parts[3],
                "message": parts[4],
            }
        )
    return out


def last_commit(pdir: Path) -> dict[str, Any] | None:
    if not available() or not is_repo(pdir):
        return None
    with lock(pdir):
        proc = run(pdir, "log", "-n1", f"--format=%H{SEP}%an{SEP}%aI{SEP}%s", check=False)
    parts = proc.stdout.strip().split(SEP)
    if len(parts) != 4:
        return None
    return {"sha": parts[0], "author": parts[1], "date": parts[2], "message": parts[3]}


def show(pdir: Path, sha: str, path: str) -> bytes | None:
    if not available() or not is_repo(pdir):
        return None
    with lock(pdir):
        proc = run(pdir, "show", f"{sha}:{path}", check=False, binary=True)
    return proc.stdout if proc.returncode == 0 else None


def resolve(pdir: Path, ref: str) -> str | None:
    with lock(pdir):
        proc = run(pdir, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
    out = proc.stdout.strip()
    return out or None


def status(pdir: Path) -> dict[str, Any]:
    """{available, enabled, repo, branch, dirty: [paths], commits}."""
    out: dict[str, Any] = {
        "available": available(),
        "enabled": bool(get_settings().vault_git),
        "repo": is_repo(pdir),
        "branch": None,
        "dirty": [],
        "commits": 0,
    }
    if not out["available"] or not out["repo"]:
        return out
    with lock(pdir):
        br = run(pdir, "rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip()
        out["branch"] = br or None
        st = run(pdir, "status", "--porcelain", check=False).stdout
        out["dirty"] = [line[3:] for line in st.splitlines() if line.strip()][:50]
        n = run(pdir, "rev-list", "--count", "HEAD", check=False).stdout.strip()
        out["commits"] = int(n) if n.isdigit() else 0
    return out


def push(pdir: Path, remote: str, token: str | None = None) -> str:
    """Push the current branch to `remote` (a URL). A GitHub token (https remotes) is passed
    in the environment (an http.extraheader), never written to the git config."""
    if not available():
        raise GitError("git is not available on this server.")
    if not is_repo(pdir):
        raise GitError("This folder is not a git repository yet.")
    extra: dict[str, str] = {}
    if token and remote.startswith("https://"):
        import base64

        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        extra = {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.extraheader",
            "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}",
        }
    with lock(pdir):
        branch = (
            run(pdir, "rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip() or "main"
        )
        proc = run(pdir, "push", remote, f"HEAD:{branch}", check=False, env=extra, timeout=120)
    if proc.returncode != 0:
        msg = proc.stderr.strip().splitlines()
        text = msg[-1] if msg else "push failed"
        if token:
            text = text.replace(token, "***")
        raise GitError(text)
    return branch
