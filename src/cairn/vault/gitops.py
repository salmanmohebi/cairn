"""Git for project folders (SPEC-V2 S.1, S.2). Git is called with subprocess (no GitPython).

- `init(dir)`: `git init` when CAIRN_VAULT_GIT is on and git is installed.
- `schedule(dir, messages, author, remote, paths)`: one debounced commit per folder and
  author for a burst of writes (CAIRN_VAULT_GIT_COMMIT_SECONDS), made by a background thread;
  a steady stream of writes is still committed at least every MAX_DELAY seconds (SPEC-V2
  S.5.13). `flush()` makes the pending commits now. Message: first summary, then "+N more" and
  the full list. Author: the actor's name and `<handle>@users.cairn.local` (no real e-mails in
  git); committer "Cairn". Writes of different people never share a commit.
- Only the paths Cairn wrote or read are staged (never `git add -A`), plus `.cairn/`. A file
  that looks like it holds a secret (a token or a private key) is not committed (secret scan).
- `log`, `show`, `status`, `push` for the API. git runs without the server user's global git
  config (no credential helpers); the GitHub token goes only to the GitHub host.
A per-folder lock keeps git calls of one folder in order.
"""

from __future__ import annotations

import logging
import os
import re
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
COMMITTER = ("Cairn", "cairn@cairn.local")
# a steady stream of writes is committed at least this often (seconds)
MAX_DELAY = 60.0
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
            "GIT_COMMITTER_NAME": COMMITTER[0],
            "GIT_COMMITTER_EMAIL": COMMITTER[1],
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ASKPASS": "",
            "SSH_ASKPASS": "",
            # no system or global git config of the server user: no credential helpers, no
            # url rewrites, no hooks from there
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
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


def first_added(pdir: Path) -> dict[str, int]:
    """{path: unix time of the commit that first added it} for every file in the history (one
    git call). Empty when git is off or the folder is not a repository. Used to decide which of
    two files with the same id or number is the older one (SPEC-V2 S.5.14)."""
    if not available() or not is_repo(pdir):
        return {}
    try:
        proc = run(
            pdir,
            "log",
            "--reverse",
            "--diff-filter=A",
            "--name-only",
            "--no-renames",
            "--format=%x00%at",
            check=False,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    out: dict[str, int] = {}
    stamp = 0
    for line in (proc.stdout or "").splitlines():
        if line.startswith("\x00"):
            try:
                stamp = int(line[1:].strip() or 0)
            except ValueError:
                stamp = 0
            continue
        line = line.strip()
        if line and line not in out:
            out[line] = stamp
    return out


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
    first: float = 0.0  # when the first write of this burst came
    seq: int = 0  # order of the bursts (commits are made in this order)
    paths: set[str] | None = field(default_factory=set)  # None = stage everything


# (folder, author) -> the pending commit of that person in that folder
_pending: dict[tuple[str, tuple[str, str]], _Pending] = {}
_running: dict[str, int] = {}  # folder -> commits being made now
_cond = threading.Condition()
_thread: threading.Thread | None = None
_seq = 0


def schedule(
    pdir: Path,
    messages: list[str],
    author: tuple[str, str],
    remote: str | None,
    paths: set[str] | list[str] | None = None,
) -> None:
    """Add writes to the pending commit of `author` in `pdir`. `paths`: the files written or
    read (relative to the folder); None stages every change (whole-folder operations)."""
    global _seq
    if not enabled():
        return
    delay = max(0.0, float(get_settings().vault_git_commit_seconds))
    now = time.monotonic()
    with _cond:
        key = (str(pdir), tuple(author))
        p = _pending.get(key)
        if p is None:
            _seq += 1
            p = _pending[key] = _Pending(author=tuple(author), first=now, seq=_seq)
        p.messages.extend(messages)
        p.remote = remote
        if paths is None:
            p.paths = None
        elif p.paths is not None:
            p.paths.update(paths)
        p.due = min(now + delay, p.first + max(delay, MAX_DELAY))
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
            # the earlier bursts of the same folder go first (commits in time order)
            folders = {k[0] for k in due}
            keys = [k for k in _pending if k[0] in folders]
            jobs = sorted(((k, _pending.pop(k)) for k in keys), key=lambda kj: kj[1].seq)
            for k, _job in jobs:
                _running[k[0]] = _running.get(k[0], 0) + 1
        for key, job in jobs:
            try:
                _commit_now(Path(key[0]), job)
            finally:
                with _cond:
                    _running[key[0]] -= 1
                    if not _running[key[0]]:
                        del _running[key[0]]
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
        keys = [k for k in _pending if pdir is None or k[0] == str(pdir)]
        jobs = sorted(((k, _pending.pop(k)) for k in keys), key=lambda kj: kj[1].seq)
    for key, job in jobs:
        _commit_now(Path(key[0]), job)


def forget(pdir: Path) -> None:
    """Drop pending commits of a folder that moves away."""
    with _cond:
        for k in [k for k in _pending if k[0] == str(pdir)]:
            _pending.pop(k, None)


def message_for(messages: list[str]) -> str:
    msgs = [m.strip().splitlines()[0] if m.strip() else "Update" for m in messages] or ["Update"]
    first = msgs[0][:200]
    if len(msgs) == 1:
        return first
    head = f"{first} (+{len(msgs) - 1} more)"
    return head + "\n\n" + "\n".join(f"- {m}" for m in msgs)


def _commit_now(pdir: Path, job: _Pending) -> None:
    try:
        commit(pdir, message_for(job.messages), job.author, paths=job.paths)
        # Auto-push is off (SPEC-V2 S.5.13: only after the remote is checked to be private).
        # `job.remote` is set only when the operator allows it (see engine._commit_plan).
        if job.remote:
            try:
                push(pdir, job.remote)
            except GitError as exc:
                log.warning("vault: auto-push of %s failed: %s", pdir.name, exc)
    except Exception:  # noqa: BLE001 - a git problem never breaks Cairn
        log.exception("vault: git commit failed in %s", pdir)


# --------------------------------------------------------------------------- secret scan

# Things that must never go into git (and maybe to a remote). A file with one of them is left
# out of the commit; the log says which file.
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
_SCAN_LIMIT = 5 * 1024 * 1024


def has_secret(data: bytes) -> bool:
    if len(data) > _SCAN_LIMIT:
        data = data[:_SCAN_LIMIT]
    text = data.decode("utf-8", errors="ignore")
    return any(p.search(text) for p in SECRET_PATTERNS)


def _secret_files(pdir: Path, paths: list[str]) -> set[str]:
    out = set()
    for rel in paths:
        full = pdir / rel
        try:
            if full.is_file() and not full.is_symlink() and has_secret(full.read_bytes()):
                out.add(rel)
        except OSError:
            continue
    return out


def _porcelain_paths(out: str) -> list[str]:
    """Paths of `git status --porcelain -z` (a rename or copy is followed by its old path)."""
    paths: list[str] = []
    entries = out.split("\0")
    i = 0
    while i < len(entries):
        e = entries[i]
        i += 1
        if len(e) < 4:
            continue
        paths.append(e[3:])
        if e[0] in "RC" or e[1] in "RC":
            if i < len(entries) and entries[i]:
                paths.append(entries[i])
            i += 1
    return paths


def _safe_rel(rel: str) -> bool:
    parts = rel.split("/")
    return bool(rel) and not rel.startswith("/") and ".." not in parts and ".git" not in parts


def commit(
    pdir: Path,
    message: str,
    author: tuple[str, str] = SYSTEM_AUTHOR,
    paths: set[str] | list[str] | None = None,
) -> str | None:
    """Stage `paths` (and `.cairn/`) and commit. `paths=None` stages every change (only for
    whole-folder operations: import, the first commit). Files that look like they hold a secret
    are never staged. Returns the new commit sha, or None when nothing changed."""
    if not enabled() or not pdir.is_dir():
        return None
    with lock(pdir):
        if not is_repo(pdir):
            run(pdir, "init", "-q")
        if paths is None:
            st = run(pdir, "status", "--porcelain", "-z", "--untracked-files=all")
            wanted = _porcelain_paths(st.stdout)
        else:
            wanted = sorted(p for p in set(paths) if _safe_rel(p))
            # Cairn's own folder files: .cairn/, and .gitignore / .gitattributes (written when
            # the folder was made; they were never staged before)
            own = [x for x in (".cairn", ".gitignore", ".gitattributes") if (pdir / x).exists()]
            if own:
                st = run(pdir, "status", "--porcelain", "-z", "--untracked-files=all", "--", *own)
                wanted += _porcelain_paths(st.stdout)
        wanted = [p for p in dict.fromkeys(wanted) if _safe_rel(p)]
        secret = _secret_files(pdir, wanted)
        for rel in sorted(secret):
            log.warning("vault: %s/%s looks like it holds a secret; it is not committed", pdir, rel)
        present = [p for p in wanted if p not in secret and (pdir / p).exists()]
        missing = [p for p in wanted if p not in secret and not (pdir / p).exists()]
        for i in range(0, len(present), 200):
            run(
                pdir,
                "add",
                "-A",
                "--",
                *[f":(literal){p}" for p in present[i : i + 200]],
                check=False,
            )
        for i in range(0, len(missing), 200):
            run(
                pdir,
                "rm",
                "-q",
                "--cached",
                "--ignore-unmatch",
                "--",
                *[f":(literal){p}" for p in missing[i : i + 200]],
            )
        staged = run(pdir, "diff", "--cached", "--name-only", check=False)
        if not staged.stdout.strip():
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


def github_hosts() -> set[str]:
    """Hosts that may get a GitHub token: github.com, and the web host of GitHub Enterprise
    when CAIRN_GITHUB_API_URL points to one."""
    from urllib.parse import urlparse

    hosts = {"github.com"}
    api = (get_settings().github_api_url or "").strip()
    host = (urlparse(api).hostname or "").lower()
    if host and host != "api.github.com":
        hosts.add(host)
    return hosts


def token_host_ok(remote: str) -> bool:
    """True when `remote` is an https URL on a GitHub host (no user name or port tricks)."""
    from urllib.parse import urlparse

    try:
        u = urlparse(remote)
    except ValueError:
        return False
    if u.scheme != "https" or u.username or u.password or u.port not in (None, 443):
        return False
    return (u.hostname or "").lower() in github_hosts()


def push(pdir: Path, remote: str, token: str | None = None) -> str:
    """Push the current branch to `remote` (a URL). A GitHub token (https remotes) is passed
    in the environment (an http.extraheader), never written to the git config."""
    if not available():
        raise GitError("git is not available on this server.")
    if not is_repo(pdir):
        raise GitError("This folder is not a git repository yet.")
    extra: dict[str, str] = {}
    if token and not token_host_ok(remote):
        token = None  # the GitHub token goes only to GitHub (never to another host)
    if token:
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
