"""Module S: vault status, push, remote, rebuild, export.zip, import-folder (SPEC-V2 S.4).

Routes (prefix /api/projects):
  GET  /{slug}/vault/status      folder, git status, last commit, remote, files with problems
  PUT  /{slug}/vault/remote      set or clear the git remote (owners)
  POST /{slug}/vault/push        push the folder to its remote now (owners)
  POST /{slug}/vault/rebuild     rebuild the index of this project from its folder (owners)
  POST /{slug}/vault/export      write every file from the database again (owners)
  GET  /{slug}/export.zip        the project folder as a .zip, without .git (members only)
  POST /import-folder            copy a folder on the server into the vault as a project (admins)
"""

from __future__ import annotations

import io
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

router = APIRouter(tags=["vault"])


class VaultStatus(BaseModel):
    exists: bool
    folder: str | None = None  # path on the server (owners and editors)
    files: int = 0
    git: dict[str, Any]
    last_commit: dict[str, Any] | None = None
    remote: str | None = None
    problems: list[dict[str, Any]] = []
    events: dict[str, Any] = {}
    can_manage: bool = False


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
        folder=str(pdir) if role in ("owner", "editor") else None,
        files=int(n),
        git=git,
        last_commit=last,
        remote=project.vault_remote if role in ("owner", "editor") else None,
        problems=(reader.problems_of(db, project) + _secret_problems(pdir))
        if role not in (None, "guest")
        else [],
        events=chain,
        can_manage=role == "owner",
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
        for rel in gitops.secret_skips(pdir)
    ]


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


@router.post("/{slug}/vault/push", response_model=PushOut)
def push(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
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
    gitops.flush(pdir)
    try:
        with _released(db):
            branch = gitops.push(pdir, remote, token)
    except gitops.GitError as exc:
        raise HTTPException(502, f"Push failed: {exc}") from exc
    return PushOut(ok=True, branch=branch, message=f"Pushed to {remote}.")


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
            zf.write(pdir / rel, f"{project.slug}/{rel}")
    buf.seek(0)
    name = f"{project.slug}.zip"
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


def _zip_files(pdir: Path) -> list[str]:
    import os

    out = []
    root = pdir.resolve()
    for base, dirs, files in os.walk(pdir):
        dirs[:] = sorted(
            d
            for d in dirs
            if d != ".git" and not (Path(base) == pdir and d in reader.RESERVED_DIRS)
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
