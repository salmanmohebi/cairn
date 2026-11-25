"""Module S: vault status, push, remote, rebuild, export.zip, import-folder (SPEC-V2 S.4).

Routes (prefix /api/projects):
  GET  /{slug}/vault/status      folder, git status, last commit, remote, files with problems
  PUT  /{slug}/vault/remote      set or clear the git remote (owners)
  POST /{slug}/vault/push        push the folder to its remote now (owners)
  POST /{slug}/vault/pull        get changes from the remote and merge them (editors; no conflict
                                 markers: front matter per key, body conflicts on Vault health)
  POST /{slug}/vault/rebuild     rebuild the index of this project from its folder (owners)
  POST /{slug}/vault/export      write every file from the database again (owners)
  POST /{slug}/vault/migrate-format  move the folder to the frozen file format (owners; once)
  GET  /{slug}/export.zip        the project folder as a .zip, without .git (members only)
  POST /import-folder            copy a folder on the server into the vault as a project (admins)
"""

from __future__ import annotations

import io
import logging
import re
import zipfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cairn.auth import Actor, current_actor
from cairn.db import get_db
from cairn.events import record_event, verify_chain
from cairn.permissions import project_role, require_project_role
from cairn.vault import engine, gitops, reader

log = logging.getLogger(__name__)

router = APIRouter(tags=["vault"])


class VaultStatus(BaseModel):
    exists: bool
    folder: str | None = None  # path on the server (owners only)
    files: int = 0
    git: dict[str, Any]
    last_commit: dict[str, Any] | None = None
    remote: str | None = None
    problems: list[dict[str, Any]] = []
    events: dict[str, Any] = {}
    can_manage: bool = False
    # owners and editors may press "Pull now" (final review); the server also pulls by itself
    # every `pull_every_minutes` when a remote is set (None = no background pull)
    can_pull: bool = False
    pull_every_minutes: float | None = None


@router.get("/{slug}/vault/status", response_model=VaultStatus)
def vault_status(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> VaultStatus:
    from cairn.models import VaultFile

    project = require_project_role(db, slug, actor, "viewer", section="files")
    role = project_role(db, project, actor)
    pdir = engine.project_dir(project.slug)
    git = (
        gitops.status(pdir)
        if pdir.is_dir()
        else {
            "available": gitops.available(),
            "enabled": bool(engine.get_settings().vault_git),
            "repo": False,
            "branch": None,
            "dirty": [],
            "commits": 0,
        }
    )
    n = (
        db.scalar(
            select(func.count()).select_from(VaultFile).where(VaultFile.project_id == project.id)
        )
        or 0
    )
    chain = verify_chain(db, project.id)
    last = gitops.last_commit(pdir) if pdir.is_dir() else None
    if role == "guest" and project.visibility != "public":
        # the last commit message and the changed paths may name items a guest cannot see
        if last:
            last = {**last, "message": ""}
        git = {**git, "dirty": []}
    return VaultStatus(
        exists=(pdir / "project.md").exists(),
        folder=str(pdir) if role == "owner" else None,
        files=int(n),
        git=git,
        last_commit=last,
        remote=project.vault_remote if role in ("owner", "editor") else None,
        problems=(reader.problems_of(db, project) + _secret_problems(pdir))
        if role not in (None, "guest")
        else [],
        events=chain,
        can_manage=role == "owner",
        can_pull=role in ("owner", "editor") and bool(project.vault_remote),
        pull_every_minutes=float(engine.get_settings().vault_pull_minutes)
        if project.vault_remote and engine.pull_enabled(engine.get_settings())
        else None,
    )


def _secret_problems(pdir: Path) -> list[dict[str, Any]]:
    """Files left out of git because they look like they hold a secret (a token, a key)."""
    return [
        {
            "path": rel,
            "error": "This file looks like it holds a secret (a token or a private key), so "
            "Cairn does not save it in git. Remove the secret from the file.",
            "seen_at": None,
        }
        for rel in _skips(pdir)
    ]


def _skips(pdir: Path) -> list[str]:
    # scan again: the list lives in memory, a restart empties it
    try:
        return gitops.rescan_secrets(pdir)
    except Exception:  # noqa: BLE001 - git trouble: show what is known
        return gitops.secret_skips(pdir)


_REMOTE = re.compile(r"^(https://[^\s]+|ssh://[^\s]+|git@[\w.-]+:[^\s]+|file://[^\s]+|/[^\s]+)$")


def remote_allowed(remote: str) -> bool:
    """https remotes always; ssh, file:// and local paths only when the operator allows them
    (CAIRN_VAULT_LOCAL_REMOTES): git would use the server's ssh keys or write on its disk."""
    from cairn.config import get_settings

    if remote.startswith("https://"):
        return True
    return bool(get_settings().vault_local_remotes)


class RemoteIn(BaseModel):
    remote: str | None = Field(default=None, max_length=500)


@router.put("/{slug}/vault/remote", response_model=VaultStatus)
def set_remote(
    slug: str, body: RemoteIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> VaultStatus:
    project = require_project_role(db, slug, actor, "owner", section="project")
    remote = (body.remote or "").strip() or None
    if remote is not None:
        if "@" in remote.split("://", 1)[-1].split("/", 1)[0] and remote.startswith("https://"):
            raise HTTPException(
                400,
                "Do not put a password or token in the remote URL. Cairn uses your GitHub token.",
            )
        if not _REMOTE.match(remote):
            raise HTTPException(400, "Use a git URL such as https://github.com/me/my-project.git.")
        why = gitops.remote_ok(remote)
        if why is not None:
            raise HTTPException(400, why)
        if not remote_allowed(remote):
            raise HTTPException(
                400,
                "Use an https URL such as https://github.com/me/my-project.git. ssh and local "
                "remotes would use the server's own keys; the server admin can allow them with "
                "CAIRN_VAULT_LOCAL_REMOTES.",
            )
    project.vault_remote = remote
    record_event(
        db,
        project.id,
        actor,
        "project.vault_remote_set",
        "project",
        project.id,
        "Set the git remote of the project folder"
        if remote
        else "Removed the git remote of the project folder",
        {"remote": remote},
    )
    db.commit()
    return vault_status(slug, actor, db)


class PushOut(BaseModel):
    ok: bool
    branch: str | None = None
    message: str


class PushIn(BaseModel):
    # the remote is a public GitHub repo: push anyway (the person said yes in the app)
    confirm_public: bool = False


PUBLIC_OK_KEY = "vault_push_public_ok"  # Project.settings: the remote that was confirmed public
PUSH_CHECKED_KEY = "vault_push_checked"  # Project.settings: the remote a person pushed to (A11)


def _github_visibility(remote: str, token: str | None) -> str | None:
    """ "private", "public" or None (unknown: not GitHub, or GitHub did not answer) of a GitHub
    remote, through the GitHub API (PLAN A11: check before the first push)."""
    import re as _re
    from urllib.parse import urlparse

    from cairn.github import GitHubClient, GitHubError

    path = urlparse(remote).path.strip("/")
    m = _re.match(r"^([\w.-]+)/([\w.-]+?)(?:\.git)?$", path)
    if m is None:
        return None
    try:
        with GitHubClient(token) as gh:
            r = gh.get_repo(m.group(1), m.group(2))
    except (GitHubError, OSError, ValueError):
        return None
    data = r.data if isinstance(r.data, dict) else {}
    if "private" not in data:
        return None
    return "private" if data.get("private") else "public"


@router.post("/{slug}/vault/push", response_model=PushOut)
def push(
    slug: str,
    body: PushIn | None = None,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> PushOut:
    project = require_project_role(db, slug, actor, "owner", section="project")
    if not project.vault_remote:
        raise HTTPException(400, "Set a git remote first.")
    pdir = engine.project_dir(project.slug)
    if not gitops.enabled():
        raise HTTPException(409, "git is not available on this server.")
    remote = project.vault_remote
    if not remote_allowed(remote):
        raise HTTPException(400, "This remote is not allowed on this server. Use an https URL.")
    token = None
    if gitops.token_host_ok(remote):
        try:
            from cairn.github import token_for_user

            token = token_for_user(db, actor.user_id)
        except Exception:  # noqa: BLE001 - no token: try without one
            token = None
    if gitops.token_host_ok(remote):
        # A11: discussions and notes are internal; a public repo would publish them
        settings = dict(project.settings or {})
        if settings.get(PUBLIC_OK_KEY) != remote:
            seen = _github_visibility(remote, token)
            if seen == "public" and not (body and body.confirm_public):
                raise HTTPException(
                    409,
                    "This GitHub repo is public: everybody could read the project folder "
                    "(discussions, notes, comments). Make the repo private, or confirm that you "
                    "want to push to a public repo.",
                )
            if seen == "public":
                settings[PUBLIC_OK_KEY] = remote
                project.settings = settings
                db.commit()
    gitops.flush(pdir)
    try:
        with _released(db):
            branch = gitops.push(pdir, remote, token)
    except gitops.SecretBlocked as exc:
        raise HTTPException(409, f"Push refused: {exc}") from exc
    except gitops.GitError as exc:
        raise HTTPException(502, f"Push failed: {exc}") from exc
    # auto-push (CAIRN_VAULT_AUTO_PUSH) is used only for a remote that a person pushed to once
    project = require_project_role(db, slug, actor, "owner", section="project")
    settings = dict(project.settings or {})
    if settings.get(PUSH_CHECKED_KEY) != remote:
        settings[PUSH_CHECKED_KEY] = remote
        project.settings = settings
        db.commit()
    return PushOut(ok=True, branch=branch, message=f"Pushed to {remote}.")


class PullOut(BaseModel):
    ok: bool
    status: str
    changed: int = 0
    conflicts: list[str] = []
    message: str


@router.post("/{slug}/vault/pull", response_model=PullOut)
def pull(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> PullOut:
    """Get the changes from the git remote now. Editors may do it too: it only brings in what
    the team pushed (hand edits in Obsidian), and it never overwrites text (S.5.14)."""
    project = require_project_role(db, slug, actor, "editor", section="project")
    if not project.vault_remote:
        raise HTTPException(400, "Set a git remote first.")
    if not gitops.enabled():
        raise HTTPException(409, "git is not available on this server.")
    if not remote_allowed(project.vault_remote):
        raise HTTPException(400, "This remote is not allowed on this server. Use an https URL.")
    token = _token_for(db, project, actor.user_id)
    try:
        return pull_project(db, project, actor, token)
    except gitops.GitError as exc:
        raise HTTPException(502, f"Pull failed: {exc}") from exc


def _token_for(db: Session, project: Any, user_id: str | None) -> str | None:
    """A GitHub token for the remote: the person's own, else the token of an owner of the
    project (the background pull runs without a person)."""
    if not gitops.token_host_ok(project.vault_remote or ""):
        return None
    from cairn.github import token_for_user
    from cairn.models import Membership

    ids = [user_id] if user_id else []
    ids += list(
        db.scalars(
            select(Membership.user_id).where(
                Membership.project_id == project.id, Membership.role == "owner"
            )
        )
    )
    for uid in ids:
        try:
            token = token_for_user(db, uid)
        except Exception:  # noqa: BLE001 - no token: try the next person, then none
            token = None
        if token:
            return token
    return None


def pull_project(db: Session, project: Any, actor: Actor | None, token: str | None) -> PullOut:
    """Fetch the remote, merge (git merge-tree, no conflict markers) and read the changed files.
    Used by "Pull now" and by the background pull (CAIRN_VAULT_PULL_MINUTES). Raises
    gitops.GitError when git fails. Commits the database."""
    remote = project.vault_remote
    pdir = engine.project_dir(project.slug)
    gitops.flush(pdir)
    with _released(db):
        res = gitops.pull(pdir, remote, token)
    report = reader.reconcile_project(db, project) if res.changed else {"changed": 0}
    for path in res.conflicts:
        reader.set_problem(
            db,
            project,
            path,
            "This file was changed here and on the remote. Cairn kept the text of this server; "
            f"the other text is in {engine.CONFLICTS_DIR}/ (same name). Copy what you need, "
            "then delete that copy.",
        )
    if res.changed:
        record_event(
            db,
            project.id,
            actor,
            "project.vault_pulled",
            "project",
            project.id,
            f"Got {len(res.changed)} changed files from the git remote",
            {"status": res.status, "conflicts": res.conflicts, "auto": actor is None},
        )
    db.commit()
    text = {
        "up_to_date": "Nothing new on the remote.",
        "ahead": "Nothing new on the remote (this server has newer commits; push them).",
        "fast_forward": f"Got {len(res.changed)} changed files.",
        "merged": f"Merged {len(res.changed)} changed files.",
    }[res.status]
    if res.conflicts:
        text += f" {len(res.conflicts)} files changed on both sides: see Vault health."
    return PullOut(
        ok=True,
        status=res.status,
        changed=int(report.get("changed") or 0) if res.changed else 0,
        conflicts=res.conflicts,
        message=text,
    )


def pull_all() -> list[dict[str, Any]]:
    """The background pull: every project with a git remote gets the team's pushed changes.
    A project that fails is skipped (its error is logged) and tried again next time."""
    from cairn.db import session_scope
    from cairn.models import Project

    out: list[dict[str, Any]] = []
    if not gitops.enabled():
        return out
    with session_scope() as db:
        ids = list(
            db.scalars(
                select(Project.id).where(
                    Project.vault_remote.is_not(None), Project.archived_at.is_(None)
                )
            )
        )
    for pid in ids:
        try:
            with session_scope(write=True) as db:
                project = db.get(Project, pid)
                if project is None or not project.vault_remote:
                    continue
                if not remote_allowed(project.vault_remote):
                    continue
                pdir = engine.project_dir(project.slug)
                if not (pdir / ".git").exists() or gitops.busy(pdir) is not None:
                    continue
                res = pull_project(db, project, None, _token_for(db, project, None))
                out.append({"project": project.slug, "status": res.status, "changed": res.changed})
        except Exception:  # noqa: BLE001 - one project never stops the others
            log.exception("vault: background pull failed for %s", pid)
    return out


def _released(db: Session):
    from cairn.db import released_write_lock

    return released_write_lock(db)


class RebuildOut(BaseModel):
    project: str
    entities: int
    files: int
    problems: list[dict[str, Any]]
    events: dict[str, Any]


@router.post("/{slug}/vault/rebuild", response_model=RebuildOut)
def rebuild(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> RebuildOut:
    project = require_project_role(db, slug, actor, "owner", section="project")
    pdir = engine.project_dir(project.slug)
    if not (pdir / "project.md").exists():
        raise HTTPException(409, "The project folder does not exist yet. Export it first.")
    try:
        report = reader.rebuild_project(db, pdir, project)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    record_event(
        db,
        project.id,
        actor,
        "project.rebuilt",
        "project",
        project.id,
        f"Rebuilt the index from the project folder ({report['entities']} items)",
        {"files": report["files"], "problems": len(report["problems"])},
    )
    db.commit()
    return RebuildOut(**report)


@router.post("/{slug}/vault/export")
def export(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> dict[str, Any]:
    project = require_project_role(db, slug, actor, "owner", section="project")
    out = reader.export_project(db, project)
    db.commit()
    return {"written": out["written"]}


class MigrateOut(BaseModel):
    project: str
    changed: bool
    written: int
    renamed: int
    removed: int
    commit: str | None = None
    was: list[str] = []
    message: str


@router.post("/{slug}/vault/migrate-format", response_model=MigrateOut)
def migrate_format(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> MigrateOut:
    """Move the project folder to the frozen file format (SPEC-V2 S.5). Safe to run again.
    The same as `cairn vault migrate-format --project <slug>`."""
    project = require_project_role(db, slug, actor, "owner", section="project")
    report = reader.migrate_format(db, project)
    record_event(
        db,
        project.id,
        actor,
        "project.vault_migrated",
        "project",
        project.id,
        "Moved the project folder to the new file format",
        {"written": report["written"], "renamed": len(report["renamed"])},
    )
    db.commit()
    with _released(db):
        sha = reader.commit_migration(project.slug)
    changed = bool(report["reasons"]) or sha is not None
    return MigrateOut(
        project=project.slug,
        changed=changed,
        written=report["written"],
        renamed=len(report["renamed"]),
        removed=len(report["removed"]),
        commit=sha,
        was=report["reasons"],
        message="The project folder now uses the new file format."
        if changed
        else "The project folder already uses the new file format.",
    )


@router.get("/{slug}/export.zip")
def export_zip(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> StreamingResponse:
    project = require_project_role(db, slug, actor, "viewer", section="files")
    if project_role(db, project, actor) in (None, "guest"):
        raise HTTPException(403, "Only project members can download the folder.")
    pdir = engine.project_dir(project.slug)
    if not pdir.is_dir():
        raise HTTPException(404, "The project folder does not exist yet.")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in _zip_files(pdir):
            if rel.endswith(".md") and not rel.startswith(".cairn/"):
                try:
                    text = (pdir / rel).read_text("utf-8")
                except (OSError, UnicodeDecodeError):
                    text = None
                if text is not None and "[[" in text:
                    out = obsidian_links(db, project.id, text)
                    if out != text:
                        zf.writestr(f"{project.slug}/{rel}", out)
                        continue
            zf.write(pdir / rel, f"{project.slug}/{rel}")
    buf.seek(0)
    name = f"{project.slug}.zip"
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


_TYPED_LINK = re.compile(r"\[\[([a-z_]+):([^\]|#\n]+)(#[^\]|\n]*)?(?:\|([^\]\n]*))?\]\]")


def obsidian_links(db: Session, project_id: str, text: str) -> str:
    """Cairn-style links typed in a text ([[issue:12]], [[run:<id>]]) as links Obsidian can
    open: [[issues/0012-name|issue:12]]. Only in the export: the files keep what people typed.
    A link that names no item stays as it is."""
    from cairn.vault import context as vctx

    def swap(m: re.Match[str]) -> str:
        hit = vctx.parse_ref(db, project_id, f"[[{m.group(1)}:{m.group(2)}]]")
        path = vctx.path_of(db, project_id, *hit) if hit else None
        if not path or not path.endswith(".md"):
            return m.group(0)
        label = m.group(4) if m.group(4) is not None else f"{m.group(1)}:{m.group(2)}"
        return f"[[{path[:-3]}{m.group(3) or ''}|{label}]]"

    return _TYPED_LINK.sub(swap, text)


def _zip_files(pdir: Path) -> list[str]:
    import os

    out = []
    root = pdir.resolve()
    for base, dirs, files in os.walk(pdir):
        dirs[:] = sorted(
            d
            for d in dirs
            if d != ".git"
            and not (Path(base) == pdir and d in reader.RESERVED_DIRS)
            and not (Path(base) == pdir / ".cairn" and d == "cache")  # local notes of Cairn
        )
        for f in sorted(files):
            full = Path(base) / f
            if full.is_symlink():
                continue
            try:
                if root not in full.resolve().parents:
                    continue
            except OSError:
                continue
            out.append(full.relative_to(pdir).as_posix())
    return out


class ImportIn(BaseModel):
    path: str = Field(min_length=1, max_length=1000)
    slug: str | None = Field(default=None, max_length=100, pattern=r"^[a-z0-9][a-z0-9-]{1,99}$")


@router.post("/import-folder", status_code=201)
def import_folder(
    body: ImportIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> dict[str, Any]:
    if actor.user is None:
        raise HTTPException(401, "Log in first.")
    if not actor.user.is_admin or "write" not in actor.scopes:
        raise HTTPException(403, "Only server admins can open a folder as a project.")
    src = Path(body.path).expanduser()
    if not src.is_dir():
        raise HTTPException(400, "This folder does not exist on the server.")
    try:
        with engine.mode(db, "off"):
            report = reader.import_folder(db, src, body.slug)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    from cairn.models import Membership, Project

    project = db.scalar(select(Project).where(Project.slug == report["project"]))
    if (
        project is not None
        and db.scalar(
            select(Membership).where(
                Membership.project_id == project.id, Membership.user_id == actor.user.id
            )
        )
        is None
    ):
        db.add(Membership(project_id=project.id, user_id=actor.user.id, role="owner"))
    if project is not None:
        record_event(
            db,
            project.id,
            actor,
            "project.imported",
            "project",
            project.id,
            f"Opened the folder {src.name} as a project",
            {"files": report["files"]},
        )
    db.commit()
    return {**report, "slug": report["project"]}
