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
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cairn.config import get_settings
from cairn.secrets import SECRET_PATTERNS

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
    input: bytes | None = None,  # noqa: A002 - the name subprocess uses
) -> Any:
    cmd = ["git", *_BASE, "-C", str(pdir), *args]
    proc = subprocess.run(  # noqa: S603 - fixed binary, no shell
        cmd,
        capture_output=True,
        env=_env(author, env),
        timeout=timeout,
        check=False,
        input=input,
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
    # the bytes of each path as this author's writes left it (None = deleted): the commit holds
    # exactly this author's version, also when another person changed the file afterwards
    snap: dict[str, bytes | None] = field(default_factory=dict)
    events_end: int | None = None  # .cairn/events.jsonl up to this byte: this burst's events
    seqs: list[int] = field(default_factory=list)  # event numbers (trailer Cairn-Events)
    sealed: bool = False  # another author wrote after this burst: it takes no more writes


# (folder, author, burst number) -> a pending commit. Bursts of different people never mix:
# when another person writes in the same folder, the open burst is sealed, so every commit
# holds one person's consecutive writes (and the event lines in between are theirs only).
_pending: dict[tuple[str, tuple[str, str], int], _Pending] = {}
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
    *,
    snap: dict[str, bytes | None] | None = None,
    events_end: int | None = None,
    seqs: list[int] | None = None,
) -> None:
    """Add writes to the pending commit of `author` in `pdir`. `paths`: the files written or
    read (relative to the folder); None stages every change (whole-folder operations).
    `snap`: the bytes of those paths right after the write (the commit holds these, not what
    the file holds later); `events_end`: the size of .cairn/events.jsonl after the write;
    `seqs`: the event numbers of the write."""
    global _seq
    if not enabled():
        return
    delay = max(0.0, float(get_settings().vault_git_commit_seconds))
    now = time.monotonic()
    author = tuple(author)  # type: ignore[assignment]
    with _cond:
        folder = str(pdir)
        mine = [k for k in _pending if k[0] == folder]
        last = max(mine, key=lambda k: _pending[k].seq) if mine else None
        p = _pending.get(last) if last is not None else None
        if p is None or p.author != author or p.sealed:
            for k in mine:  # another person writes now: earlier bursts take no more writes
                _pending[k].sealed = True
            _seq += 1
            p = _Pending(author=author, first=now, seq=_seq)  # type: ignore[arg-type]
            _pending[(folder, author, _seq)] = p  # type: ignore[index]
        p.messages.extend(messages)
        p.remote = remote
        if paths is None:
            p.paths = None
        elif p.paths is not None:
            p.paths.update(paths)
        if snap is not None and p.paths is not None:
            p.snap.update(snap)
        elif paths is not None:
            for rel in paths:  # no bytes given: stage the file as it is at commit time
                p.snap.pop(rel, None)
        if events_end is not None:
            p.events_end = max(p.events_end or 0, events_end)
        p.seqs.extend(seqs or [])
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


def message_for(messages: list[str], seqs: list[int] | None = None) -> str:
    msgs = [m.strip().splitlines()[0] if m.strip() else "Update" for m in messages] or ["Update"]
    msgs = list(dict.fromkeys(msgs))  # the same generic line twice says nothing more
    first = msgs[0][:200]
    out = first
    if len(msgs) > 1:
        out = f"{first} (+{len(msgs) - 1} more)" + "\n\n" + "\n".join(f"- {m}" for m in msgs)
    if seqs:  # SPEC-V2 S.5.13: which events this commit holds
        lo, hi = min(seqs), max(seqs)
        out += f"\n\nCairn-Events: {lo}..{hi}" if hi != lo else f"\n\nCairn-Events: {lo}"
    return out


def update_message(paths: set[str] | list[str] | None) -> str:
    """A commit message when no event says what happened (README, export, id stamps)."""
    names = sorted(p for p in (paths or []) if not p.startswith(".cairn/"))
    if len(names) == 1:
        return f"Update {names[0]}"
    if names:
        return f"Update {len(names)} files"
    return "Update the project folder"


def _commit_now(pdir: Path, job: _Pending) -> None:
    try:
        commit(
            pdir,
            message_for(job.messages, job.seqs),
            job.author,
            paths=job.paths,
            snap=job.snap if job.paths is not None else None,
            events_end=job.events_end if job.paths is not None else None,
        )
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
# token-like strings (shared with the event log scrub): cairn.secrets.SECRET_PATTERNS
_SCAN_LIMIT = 5 * 1024 * 1024


# folder -> {path: first time seen} of files left out of git because they look like they hold
# a secret; the vault status shows them, so a person can remove the secret
_secret_skips: dict[str, dict[str, float]] = {}


def note_secret(pdir: Path, rel: str) -> None:
    _secret_skips.setdefault(str(pdir), {}).setdefault(rel, time.time())


def clear_secret(pdir: Path, rel: str) -> None:
    _secret_skips.get(str(pdir), {}).pop(rel, None)


def secret_skips(pdir: Path) -> list[str]:
    """Paths of this folder that git does not get because they look like they hold a secret."""
    return sorted(_secret_skips.get(str(pdir), {}))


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


EVENTS_PATH = ".cairn/events.jsonl"


def _stage_bytes(pdir: Path, rel: str, data: bytes) -> None:
    """Put exactly `data` in the index for `rel` (not what the file holds now)."""
    sha = run(pdir, "hash-object", "-w", "--stdin", input=data).stdout.strip()
    run(pdir, "update-index", "--add", "--cacheinfo", f"100644,{sha},{rel}")


def _stage_events(pdir: Path, end: int) -> bool:
    """Stage .cairn/events.jsonl up to byte `end` (the events of this burst and before).
    Returns False when that is not possible (then the file is staged as it is)."""
    full = pdir / EVENTS_PATH
    try:
        data = full.read_bytes()[:end]
    except OSError:
        return False
    if not data.endswith(b"\n") and data:
        return False
    if has_secret(data):
        note_secret(pdir, EVENTS_PATH)
        return True  # never committed; the vault status says so
    _stage_bytes(pdir, EVENTS_PATH, data)
    return True


def commit(
    pdir: Path,
    message: str,
    author: tuple[str, str] = SYSTEM_AUTHOR,
    paths: set[str] | list[str] | None = None,
    *,
    snap: dict[str, bytes | None] | None = None,
    events_end: int | None = None,
) -> str | None:
    """Stage `paths` (and `.cairn/`) and commit. `paths=None` stages every change (only for
    whole-folder operations: import, the first commit). `snap`: the bytes to commit for some
    paths (the version this author's write left; None = deleted). `events_end`: commit
    .cairn/events.jsonl only up to this byte (the events of this burst). Files that look like
    they hold a secret are never staged. Returns the new commit sha, or None when nothing
    changed."""
    if not enabled() or not pdir.is_dir():
        return None
    snap = dict(snap or {})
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
        if events_end is not None and EVENTS_PATH in wanted and paths is not None:
            if _stage_events(pdir, events_end):
                wanted.remove(EVENTS_PATH)
        exact = {p: d for p, d in snap.items() if p in wanted and d is not None}
        secret = _secret_files(pdir, [p for p in wanted if p not in exact])
        secret |= {p for p, d in exact.items() if has_secret(d)}
        for rel in sorted(secret):
            log.warning("vault: %s/%s looks like it holds a secret; it is not committed", pdir, rel)
            note_secret(pdir, rel)
        for rel, data in exact.items():
            if rel not in secret:
                _stage_bytes(pdir, rel, data)
                clear_secret(pdir, rel)
        wanted = [p for p in wanted if p not in exact]
        present = [p for p in wanted if p not in secret and (pdir / p).exists()]
        for rel in present:
            clear_secret(pdir, rel)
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
