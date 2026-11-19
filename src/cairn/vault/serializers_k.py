"""Vault serializers of module K: repos (repos/<owner>__<name>.md).

Register with cairn.vault.registry.register_serializer(...) at import time. This module is
imported by registry.load_serializers(); do not import it elsewhere.

A repo file (SPEC-V2 S.0: human keys first, people by handle, machine keys last):

    ---
    title: example-lab/snow-model
    default_branch: main
    connected_by: lena
    auto_import_label: cairn        # only when auto-import is on
    url: https://github.com/example-lab/snow-model
    created: 2026-11-18T09:30:00Z
    created_by: lena
    id: 01J...
    cairn_type: repo
    ---
    Why this repo matters (Markdown).

Only the connection is in the file. The GitHub cache (issues, PRs, commits, README) is rebuilt
from GitHub and is never written to the vault. `url` is written for people and ignored on read.
A hand-made file needs only `title: owner/name` (or a first line "# owner/name").
People use the shared helpers of module S (cairn.vault.context.person / parse_person).
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time
from typing import Any

from sqlalchemy.orm import Session

from cairn.github import parse_repo_spec, repo_html_url
from cairn.models import Repo
from cairn.vault.context import parse_person, person
from cairn.vault.fmt import trunc_seconds
from cairn.vault.registry import register_serializer

FOLDER = "repos"
_HEADING = re.compile(r"^\s*#\s+(\S+)\s*$")


def path_for(repo: Repo) -> str:
    return f"{FOLDER}/{repo.owner}__{repo.name}.md"


def _kept_url(db: Session, repo: Repo) -> str | None:
    """The `url:` already in the file, when it points to this repo. The url is only for people
    (ignored on read); keeping it means a change of CAIRN_GITHUB_API_URL does not rewrite every
    repo file (no churn, SPEC-V2 S.5.11)."""
    from cairn.models import Project
    from cairn.vault import engine
    from cairn.vault.fmt import parse_file

    project = db.get(Project, repo.project_id) if repo.project_id else None
    if project is None:
        return None
    try:
        text = (engine.project_dir(project.slug) / path_for(repo)).read_text("utf-8")
        fm, _body = parse_file(text)
    except Exception:  # noqa: BLE001 - no file yet, or one Cairn cannot read: write a new url
        return None
    url = fm.get("url") if isinstance(fm, dict) else None
    if isinstance(url, str) and url.rstrip("/").lower().endswith(f"/{repo.owner}/{repo.name}".lower()):
        return url
    return None


def to_file(db: Session, repo: Repo) -> tuple[dict[str, Any], str]:
    fm: dict[str, Any] = {"title": f"{repo.owner}/{repo.name}"}
    fm["default_branch"] = repo.default_branch or "main"
    connected = person(db, repo.project_id, repo.connected_by_user_id)
    if connected:
        fm["connected_by"] = connected
    settings = dict(repo.settings or {})
    label = settings.pop("auto_import_label", None)
    if label:
        fm["auto_import_label"] = label
    if settings:
        fm["settings"] = {k: settings[k] for k in sorted(settings)}
    fm["url"] = _kept_url(db, repo) or repo_html_url(repo.owner, repo.name)
    if repo.created_at is not None:
        fm["created"] = trunc_seconds(repo.created_at)  # exact (round-trip, SPEC-V2 S.3)
    creator = person(db, repo.project_id, repo.created_by_user_id, repo.created_by_agent_id)
    if creator:
        fm["created_by"] = creator
    if repo.id:
        fm["id"] = repo.id
    fm["cairn_type"] = "repo"
    body = (repo.why or "").strip("\n")
    return fm, (body + "\n") if body else ""


def _created_at(db: Session, repo_id: str | None, value: Any) -> datetime | None:
    if isinstance(value, datetime):
        existing = db.get(Repo, repo_id) if repo_id else None
        if existing is not None and trunc_seconds(existing.created_at) == trunc_seconds(value):
            return existing.created_at  # keep the exact time from the database
        return trunc_seconds(value)
    elif isinstance(value, date):
        day = value
    elif isinstance(value, str) and value.strip():
        try:
            day = date.fromisoformat(value.strip()[:10])
        except ValueError:
            return None
    else:
        return None
    existing = db.get(Repo, repo_id) if repo_id else None
    if (
        existing is not None
        and existing.created_at is not None
        and existing.created_at.date() == day
    ):
        return existing.created_at  # keep the exact time from the database
    return datetime.combine(day, time(0, 0), tzinfo=UTC)


def _connected_by(
    db: Session, project: Any, fm: dict[str, Any], values: dict[str, Any], owner: str, name: str
) -> str | None:
    """Whose GitHub token reads this repo. Never taken from an edited file (SPEC-V2 S.5.10:
    permissions never come from files): an editor could else make Cairn read any repo with
    another member's token. The connection stays as it is in the app; when the file names another
    repo, nobody's token is used (public repos still work). Only a rebuild of the whole folder
    into an empty database (a restore, an import) takes `connected_by` from the file."""
    from cairn.vault import context as vctx

    row = None
    path = db.info.get("cairn_vault_current_path")
    ref = vctx.ref_of_path(db, project.id, path) if path else None
    if ref and ref[0] == "repo" and ref[1]:
        row = db.get(Repo, ref[1])
    if row is None and values.get("id"):
        row = db.get(Repo, values["id"])
    if row is not None and row.project_id == project.id:
        same = (row.owner.lower(), row.name.lower()) == (owner.lower(), name.lower())
        return row.connected_by_user_id if same else None
    if db.info.get("cairn_vault_pending_ids") is not None:  # a rebuild of the whole folder
        return parse_person(db, project.id, fm.get("connected_by"))[0]
    return None


def from_file(db: Session, project: Any, fm: dict[str, Any], body: str) -> dict[str, Any]:
    """Front matter + body -> Repo column values. Raises ValueError for a file without a repo."""
    fm = fm or {}
    spec = fm.get("title") or fm.get("repo")
    why = body or ""
    if not spec:
        first, _, rest = why.lstrip("\n").partition("\n")
        m = _HEADING.match(first)
        if m is not None:
            spec, why = m.group(1), rest.lstrip("\n")
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError('A repo file needs "title: owner/name".')
    owner, name = parse_repo_spec(spec)
    settings: dict[str, Any] = {}
    extra = fm.get("settings")
    if isinstance(extra, dict):
        settings.update({str(k): v for k, v in extra.items()})
    label = fm.get("auto_import_label")
    if isinstance(label, str) and label.strip():
        settings["auto_import_label"] = " ".join(label.split())[:50]
    branch = fm.get("default_branch")
    values: dict[str, Any] = {
        "owner": owner,
        "name": name,
        "why": why.rstrip("\n"),
        "default_branch": str(branch).strip() if branch else "main",
        "settings": settings,
    }
    if fm.get("id"):
        values["id"] = str(fm["id"]).strip()
    values["connected_by_user_id"] = _connected_by(db, project, fm, values, owner, name)
    created = _created_at(db, values.get("id"), fm.get("created"))
    if created is not None:
        values["created_at"] = created
    if "created_by" in fm:
        user_id, agent_id = parse_person(db, project.id, fm.get("created_by"))
        values["created_by_user_id"] = user_id
        values["created_by_agent_id"] = agent_id
    return values


register_serializer(
    "repo",
    FOLDER,
    path_for=path_for,
    to_file=to_file,
    from_file=from_file,
    model=Repo,
    options={
        "keys": {
            "title",
            "default_branch",
            "connected_by",
            "auto_import_label",
            "settings",
            "url",
            "created",
            "created_by",
            "id",
            "cairn_type",
        }
    },
)
