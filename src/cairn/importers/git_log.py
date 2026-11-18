"""Import the history of a local git repository as steps (`cairn import git <repo> [--since]`).

Two parts, so that the server never needs to see your disk:
1. `collect(repo_path, since=None)` runs `git log` on the machine with the repo and returns a JSON
   bundle (format "cairn-git-log", version 1). The CLI does this and sends the bundle to the API.
2. `import_git_log(db, project, actor, bundle_text, options)` turns the bundle into steps.

Options:
- group: "commit" (default, one step per commit) or "day" (one step per repo and day)
- stage: use this stage for every step instead of guessing it (e.g. "data" for a data repo)
- no_merges: skip merge commits ("Merge branch ...", "Merge pull request ...")

Each step gets git_repo (the remote URL without any user name or password, or the folder name),
git_commit (the last commit of the step), started/ended times from the commit dates, source
"import", and a stage guessed from the changed paths:
  data/ ... -> data,  models/ or train ... -> train,  eval ... -> eval,  otherwise -> code.
Re-importing is safe: steps are matched on (repo, commit) or (repo, day). Commits that are
already in a step made with the other grouping are skipped (with a warning), so switching
between --group commit and --group day does not double the timeline.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections import Counter, defaultdict
from datetime import UTC
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn.auth import Actor
from cairn.enums import STAGES
from cairn.importers.common import (
    ImportFormatError,
    ImportResult,
    apply_fields,
    index,
    parse_datetime,
    record,
    short,
)
from cairn.models.core import Project
from cairn.models.log import Step

NAME = "git"
FORMAT = "cairn-git-log"
MAX_COMMITS = 5000
MAX_FILES_PER_COMMIT = 200
_REC, _UNIT = "\x1e", "\x1f"


# --------------------------------------------------------------------------- collect (local)


def clean_remote(url: str) -> str:
    """Remove user names, passwords and tokens from a remote URL."""
    url = url.strip()
    if "://" in url:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        return urlunsplit((parts.scheme, host, parts.path, "", ""))
    # scp-like: git@github.com:org/repo.git -> keep the host and path only
    m = re.match(r"^(?:[^@/]+@)?([^:/]+):(.+)$", url)
    if m:
        return f"{m.group(1)}:{m.group(2)}"
    return url


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"},
    )
    if out.returncode != 0:
        raise ImportFormatError(f"git {args[0]} failed: {short(out.stderr.strip(), 200)}")
    return out.stdout


def repo_name(repo: Path) -> str:
    """The remote URL of origin (cleaned), else the repo folder name."""
    try:
        remote = _git(repo, "config", "--get", "remote.origin.url").strip()
    except ImportFormatError:
        remote = ""
    return clean_remote(remote) if remote else repo.resolve().name


MERGE_RE = re.compile(r"^Merge (branch|remote-tracking branch|pull request|tag|commit) ", re.I)


def collect(
    repo_path: str | Path,
    since: str | None = None,
    max_commits: int = MAX_COMMITS,
    no_merges: bool = False,
) -> str:
    """Run `git log` in a local repository and return the JSON bundle for the importer."""
    repo = Path(repo_path).expanduser()
    if not repo.exists():
        raise ImportFormatError(f"No such folder: {repo}")
    try:
        _git(repo, "rev-parse", "--git-dir")
    except FileNotFoundError as e:
        raise ImportFormatError("git is not installed") from e
    args = [
        "log",
        f"--max-count={max_commits}",
        "--no-color",
        "--date=iso-strict",
        "--name-only",
        f"--format={_REC}%H{_UNIT}%an{_UNIT}%aI{_UNIT}%s{_UNIT}%b{_UNIT}",
    ]
    if no_merges:
        args.append("--no-merges")
    if since:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", since.strip()):
            since = since.strip() + " 00:00:00"  # git would use the current time of day
        args.append(f"--since={since}")
    text = _git(repo, *args)
    commits: list[dict[str, Any]] = []
    for chunk in text.split(_REC):
        if not chunk.strip():
            continue
        parts = chunk.split(_UNIT)
        if len(parts) < 6:
            continue
        sha, author, when, subject, body, rest = parts[:6]
        files = [f.strip() for f in rest.splitlines() if f.strip()]
        commits.append(
            {
                "sha": sha.strip(),
                "author": author.strip(),
                "date": when.strip(),
                "subject": subject.strip(),
                "body": body.strip(),
                "files": files[:MAX_FILES_PER_COMMIT],
                "files_total": len(files),
            }
        )
    bundle = {
        "format": FORMAT,
        "version": 1,
        "repo": repo_name(repo),
        "since": since,
        "commits": commits,
    }
    return json.dumps(bundle)


# --------------------------------------------------------------------------- import


def guess_stage(files: list[str]) -> str:
    """Guess the lifecycle stage of a change from the paths it touched."""
    votes: Counter[str] = Counter()
    for f in files:
        parts = [p.lower() for p in re.split(r"[/\\]", f) if p]
        dirs, name = parts[:-1], (parts[-1] if parts else "")
        words = set(dirs) | {name.rsplit(".", 1)[0]}
        if any(p in ("data", "datasets", "dataset", "preprocessing", "etl") for p in dirs):
            votes["data"] += 1
        elif any(re.match(r"^(eval|evals|evaluation|metrics|benchmark)", w) for w in words):
            votes["eval"] += 1
        elif any(re.match(r"^(models?|train|training|trainer)", w) for w in words):
            votes["train"] += 1
        else:
            votes["code"] += 1
    if not votes:
        return "code"
    order = ["data", "train", "eval", "code"]
    best = max(votes.values())
    return next(s for s in order if votes.get(s) == best)


def _load(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ImportFormatError(
            "Expected the JSON bundle made by `cairn import git <repo>`."
        ) from e
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ImportFormatError(
            "Expected the JSON bundle made by `cairn import git <repo>` (format cairn-git-log)."
        )
    if not isinstance(data.get("commits"), list):
        raise ImportFormatError("The bundle has no commits list.")
    return data


def _files_text(files: list[str], total: int) -> str:
    shown = files[:30]
    lines = [f"- `{f}`" for f in shown]
    if total > len(shown):
        lines.append(f"- … and {total - len(shown)} more")
    return "Changed files:\n" + "\n".join(lines) if lines else ""


def _existing_steps(db: Session, project: Project, repo: str) -> list[Step]:
    return list(
        db.scalars(
            select(Step).where(
                Step.project_id == project.id, Step.git_repo == repo, Step.source == "import"
            )
        )
    )


def import_git_log(
    db: Session,
    project: Project,
    actor: Actor | None,
    text: str | Path,
    options: dict[str, Any] | None = None,
) -> ImportResult:
    """Import a git-log bundle (text) or a local repo (Path). Does not commit."""
    opts = options or {}
    no_merges = _true(opts.get("no_merges"))
    if isinstance(text, Path):
        text = collect(text, since=opts.get("since"), no_merges=no_merges)
    data = _load(text)
    group = str(opts.get("group") or "commit").lower()
    if group not in ("commit", "day"):
        raise ImportFormatError('group must be "commit" or "day"')
    stage = str(opts.get("stage") or "").strip().lower()
    if stage and stage not in STAGES:
        raise ImportFormatError(f"stage must be one of: {', '.join(STAGES)}")
    repo = short(str(data.get("repo") or "repository"), 1000)
    result = ImportResult(kind=NAME)
    commits: list[dict[str, Any]] = []
    for c in data["commits"][:MAX_COMMITS]:
        if not isinstance(c, dict) or not re.fullmatch(r"[0-9a-f]{7,64}", str(c.get("sha", ""))):
            result.warn("A commit without a valid sha was skipped.")
            continue
        when = parse_datetime(c.get("date"))
        if when is None:
            result.warn(f"Commit {str(c['sha'])[:10]} has no readable date; skipped.")
            continue
        if no_merges and MERGE_RE.match(str(c.get("subject") or "")):
            continue
        files = [str(f) for f in (c.get("files") or []) if isinstance(f, str)]
        commits.append({**c, "when": when, "files": files})
    if not commits:
        if data["commits"]:
            raise ImportFormatError("No readable commits in the bundle.")
        result.warn("No commits to import (check --since).")
        return result
    commits.sort(key=lambda c: c["when"])
    existing = _existing_steps(db, project, repo)
    by_commit = {s.git_commit: s for s in existing if s.git_commit and not s.env.get("import_key")}
    by_key = {s.env.get("import_key"): s for s in existing if s.env.get("import_key")}
    # commits already in a step of the other grouping (so switching groups does not double them)
    in_day_steps = {sha for s in by_key.values() for sha in (s.env.get("commits") or [])}
    in_commit_steps = {sha[:12] for sha in by_commit}
    skipped_other = 0

    if group == "commit":
        for c in commits:
            if c["sha"] not in by_commit and c["sha"][:12] in in_day_steps:
                skipped_other += 1
                continue
            values = _commit_values(c, repo)
            if stage:
                values["stage"] = stage
            _upsert(db, project, actor, by_commit.get(c["sha"]), values, result)
    else:
        days: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for c in commits:
            if c["sha"][:12] in in_commit_steps:
                skipped_other += 1
                continue
            days[c["when"].astimezone(UTC).date().isoformat()].append(c)
        for day, items in sorted(days.items()):
            key = f"git:{repo}:day:{day}"
            values = _day_values(day, items, repo, key)
            if stage:
                values["stage"] = stage
            _upsert(db, project, actor, by_key.get(key), values, result)
    if skipped_other:
        other = "day" if group == "commit" else "commit"
        result.warn(
            f"{skipped_other} commit(s) are already imported with --group {other}; skipped."
        )
    return result


def _true(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _commit_values(c: dict[str, Any], repo: str) -> dict[str, Any]:
    files = c["files"]
    total = int(c.get("files_total") or len(files))
    subject = short(str(c.get("subject") or "(no message)"), 500)
    how = "\n\n".join(
        x
        for x in (
            f"Commit `{c['sha'][:10]}` by {short(str(c.get('author') or 'unknown'), 100)}.",
            _files_text(files, total),
        )
        if x
    )
    return {
        "stage": guess_stage(files),
        "title": subject,
        "why": str(c.get("body") or "")[:20_000],
        "how": how,
        "git_repo": repo,
        "git_commit": c["sha"][:64],
        "started_at": c["when"],
        "ended_at": c["when"],
        "status": "done",
        "env": {"git_author": short(str(c.get("author") or ""), 100), "files_changed": total},
    }


def _day_values(day: str, items: list[dict[str, Any]], repo: str, key: str) -> dict[str, Any]:
    files = [f for c in items for f in c["files"]]
    total = sum(int(c.get("files_total") or len(c["files"])) for c in items)
    subjects = [short(str(c.get("subject") or ""), 200) for c in items]
    title = (
        subjects[0]
        if len(items) == 1
        else f"{len(items)} commits on {day}: {short('; '.join(subjects), 300)}"
    )
    commits_md = "\n".join(
        f"- `{c['sha'][:10]}` {short(str(c.get('subject') or ''), 150)}"
        f" ({short(str(c.get('author') or ''), 60)})"
        for c in items
    )
    unique_files = list(dict.fromkeys(files))
    return {
        "stage": guess_stage(files),
        "title": short(title, 500),
        "why": "",
        "how": "Commits:\n" + commits_md + "\n\n" + _files_text(unique_files, len(unique_files)),
        "git_repo": repo,
        "git_commit": items[-1]["sha"][:64],
        "started_at": items[0]["when"],
        "ended_at": items[-1]["when"],
        "status": "done",
        "env": {
            "import_key": key,
            "commits": [c["sha"][:12] for c in items][:200],
            "authors": sorted({short(str(c.get("author") or ""), 100) for c in items}),
            "files_changed": total,
        },
    }


def _upsert(
    db: Session,
    project: Project,
    actor: Actor | None,
    step: Step | None,
    values: dict[str, Any],
    result: ImportResult,
) -> None:
    if step is None:
        step = Step(
            project_id=project.id,
            command="",
            cwd="",
            source="import",
            **values,
            **(actor.creator_fields() if actor else {}),
        )
        db.add(step)
        db.flush()
        record(
            db,
            project,
            actor,
            NAME,
            "step.logged",
            "step",
            step.id,
            f'Imported step "{short(step.title, 100)}" from git',
            {
                "stage": step.stage,
                "status": step.status,
                "title": step.title,
                "git_repo": step.git_repo,
                "git_commit": step.git_commit,
            },
        )
        action = "created"
    else:
        changed = apply_fields(step, values)
        if changed:
            db.flush()
            record(
                db,
                project,
                actor,
                NAME,
                "step.updated",
                "step",
                step.id,
                f'Updated step "{short(step.title, 100)}" from git',
                {"stage": step.stage, "fields": changed, "git_commit": step.git_commit},
            )
        action = "updated" if changed else "skipped"
    index(db, "step", step, step.title, step.why, step.how, step.command, step.git_repo)
    result.add(db, project, "step", step, action)
