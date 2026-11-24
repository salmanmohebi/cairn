"""Module S: project folder files: tree, raw read/edit, history, diff, restore (SPEC-V2 S.4).

Routes (prefix /api/projects/{slug}/files):
  GET  /tree                      folders and files, with the item each file holds
  GET  /raw?path=                 a text file (path must stay inside the project folder)
  PUT  /raw                       edit or create a Markdown file (editors; optimistic base_sha)
  GET  /history?path=             git log of one file
  GET  /at?path=&sha=             the file at a commit
  GET  /diff?path=&from=&to=      unified diff + rows for a side-by-side view
  POST /restore                   restore a version as a new commit (editors)

Paths are POSIX paths inside the project folder. Refused: "..", absolute paths, NUL, `.git`,
symlinks that lead out of the folder. Writes are refused in hidden folders (.cairn, .obsidian).
"""

from __future__ import annotations

import difflib
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn.auth import Actor, current_actor
from cairn.db import get_db
from cairn.events import record_event
from cairn.permissions import (
    can,
    generated_file,
    project_role,
    require_project_role,
    section_for_entity,
    visibility_for,
)
from cairn.vault import engine, gitops, reader
from cairn.vault.fmt import VaultParseError, atomic_write, parse_file, sha256_bytes

router = APIRouter(tags=["vault"])

MAX_TEXT_BYTES = 2 * 1024 * 1024
WRITABLE_SUFFIXES = (".md", ".markdown", ".txt", ".canvas", ".yaml", ".yml")
_SHA = re.compile(r"^[0-9a-fA-F]{4,64}$")


# --------------------------------------------------------------------------- path safety


def safe_path(project: Any, raw: str | None, *, for_write: bool = False) -> tuple[str, Path]:
    """(clean relative path, absolute path) or HTTP 400."""
    if raw is None or not str(raw).strip():
        raise HTTPException(400, "Give a file path.")
    p = str(raw).replace("\\", "/").strip()
    if "\x00" in p:
        raise HTTPException(400, "This path is not allowed.")
    if p.startswith("/") or p.startswith("~") or re.match(r"^[A-Za-z]:", p):
        raise HTTPException(400, "Use a path inside the project folder (no absolute paths).")
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if not parts:
        raise HTTPException(400, "Give a file path.")
    if any(x == ".." for x in parts):
        raise HTTPException(400, "Paths with '..' are not allowed.")
    # case-insensitive: on macOS (APFS) and Windows (NTFS) ".GIT/config" opens the real .git folder;
    # Windows also drops trailing dots and spaces (".git." is ".git")
    if any(x.rstrip(". ").lower() == ".git" for x in parts):
        raise HTTPException(400, "The .git folder is not available here.")
    if len(parts) > 1 and parts[0] in reader.RESERVED_DIRS:
        # an old shares/ folder (share links are not in files any more, SPEC-V2 S.5.10)
        raise HTTPException(404, "File not found")
    if for_write and any(x.startswith(".") for x in parts):
        raise HTTPException(400, "Files in hidden folders cannot be edited here.")
    rel = "/".join(parts)
    pdir = engine.project_dir(project.slug).resolve()
    full = pdir / rel
    try:
        resolved = full.resolve()
    except (OSError, RuntimeError) as exc:
        raise HTTPException(400, "This path is not allowed.") from exc
    if resolved != pdir and pdir not in resolved.parents:
        raise HTTPException(400, "This path leads out of the project folder.")
    if any(x.lower() == ".git" for x in resolved.relative_to(pdir).parts):
        raise HTTPException(400, "The .git folder is not available here.")
    return rel, full


def _project(db: Session, slug: str, actor: Actor, role: str = "viewer"):
    return require_project_role(db, slug, actor, role, section="files")


def _entity_ref(db: Session, project: Any, rel: str) -> tuple[str | None, str | None]:
    from cairn.vault import context as vctx

    ref = vctx.ref_of_path(db, project.id, rel)
    return (ref[0], ref[1]) if ref else (None, None)


def _can_read_ref(db: Session, actor: Actor, project: Any, etype: str | None) -> bool:
    section = section_for_entity(etype) if etype else "files"
    if section == "project":
        section = "home"
    try:
        return can(actor, project, "read", section, db=db)
    except ValueError:
        return True


def guest_file_ok(db: Session, project: Any, vis: Any, rel: str) -> bool:
    """May a limited viewer (a guest, a share link) read the file `rel`? Only what their scopes
    show: never hidden files (.cairn/ events, caches), item files only of visible items (also old
    paths in the git history: the folder decides the type), comment files only of visible items,
    attachments only of visible items, free files with the 'files' section or a file ref."""
    if vis.full:
        return True
    parts = rel.split("/")
    if any(x.startswith(".") for x in parts):
        return False
    kind, ser = reader.kind_of(rel)
    if kind in ("entity", "canvas"):
        etype, eid = _entity_ref(db, project, rel)
        if etype and eid:
            return bool(vis.allows(etype, eid))
        return ser is not None and bool(vis.section(section_for_entity(ser.entity_type)))
    if kind == "comments":
        owner = reader._comments_owner(db, project, rel, {})
        return owner is not None and bool(vis.allows(*owner))
    if kind == "project":
        return bool(vis.section("home"))
    if kind == "radar":
        return bool(vis.section("literature"))
    if kind == "readme":
        return True
    if kind == "attachment":
        from cairn.models import Attachment

        aid = parts[-1].split("-", 1)[0]
        row = db.get(Attachment, aid)
        return (
            row is not None
            and row.project_id == project.id
            and bool(vis.allows(row.target_type, row.target_id))
        )
    if generated_file(rel):  # decks, status.md: only when that exact file is shared
        return bool(vis.allows("file", rel))
    return bool(vis.section("files") or vis.allows("file", rel))


def _check_read(db: Session, actor: Actor, project: Any, rel: str) -> tuple[str | None, str | None]:
    etype, eid = _entity_ref(db, project, rel)
    if not _can_read_ref(db, actor, project, etype):
        raise HTTPException(404, "File not found")
    vis = visibility_for(db, project, actor)
    if not guest_file_ok(db, project, vis, rel):
        raise HTTPException(404, "File not found")
    return etype, eid


def _entity_info(
    db: Session, project: Any, etype: str | None, eid: str | None
) -> dict[str, Any] | None:
    if not etype or not eid:
        return None
    from cairn.entities import resolve

    if etype == "project":
        return {
            "type": "project",
            "id": project.id,
            "title": project.name,
            "url": f"/p/{project.slug}",
        }
    info = resolve(db, project, etype, eid)
    return info.as_dict() if info else {"type": etype, "id": eid, "title": eid, "url": None}


# --------------------------------------------------------------------------- tree


class TreeItem(BaseModel):
    path: str
    name: str
    kind: str  # dir | file
    size: int | None = None
    entity: dict[str, Any] | None = None
    problem: str | None = None
    free: bool = False  # a free Markdown file (not an item)


class TreeOut(BaseModel):
    items: list[TreeItem]
    folder: str | None = None  # the folder on the server (owners only)
    exists: bool = True


@router.get("/tree", response_model=TreeOut)
def tree(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> TreeOut:
    from cairn.entities import resolve_many
    from cairn.models import VaultFile, VaultProblem

    project = _project(db, slug, actor)
    pdir = engine.project_dir(project.slug)
    role = project_role(db, project, actor)
    folder = str(pdir) if role == "owner" else None
    if not pdir.is_dir():
        return TreeOut(items=[], folder=folder, exists=False)
    vf = {
        v.path: (v.entity_type, v.entity_id)
        for v in db.scalars(select(VaultFile).where(VaultFile.project_id == project.id))
    }
    problems = {
        p.path: p.error
        for p in db.scalars(select(VaultProblem).where(VaultProblem.project_id == project.id))
    }
    files = reader.walk(pdir)
    refs = [ref for ref in vf.values() if ref[0] and ref[1] and ref[0] != "project"]
    infos = resolve_many(db, project, refs)  # type: ignore[arg-type]
    allowed: dict[str, bool] = {}
    items: list[TreeItem] = []
    dirs: set[str] = set()
    vis = visibility_for(db, project, actor)
    for rel in files:
        etype, eid = vf.get(rel, (None, None))
        key = etype or "file"
        if key not in allowed:
            allowed[key] = _can_read_ref(db, actor, project, etype)
        if not allowed[key]:
            continue
        if not vis.full and not guest_file_ok(db, project, vis, rel):
            continue
        kind, _ser = reader.kind_of(rel)
        entity = None
        if etype == "project":
            entity = {
                "type": "project",
                "id": project.id,
                "title": project.name,
                "url": f"/p/{project.slug}",
            }
        elif etype and eid:
            info = infos.get((etype, eid))
            entity = info.as_dict() if info else None
        try:
            size = (pdir / rel).stat().st_size
        except OSError:
            size = None
        items.append(
            TreeItem(
                path=rel,
                name=rel.rsplit("/", 1)[-1],
                kind="file",
                size=size,
                entity=entity,
                problem=problems.get(rel),
                free=kind == "free",
            )
        )
        parts = rel.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            dirs.add("/".join(parts[:i]))
    for d in sorted(dirs):
        items.append(TreeItem(path=d, name=d.rsplit("/", 1)[-1], kind="dir"))
    items.sort(key=lambda it: it.path)
    return TreeOut(items=items, folder=folder)


# --------------------------------------------------------------------------- raw


class RawOut(BaseModel):
    path: str
    content: str
    sha256: str
    size: int
    entity: dict[str, Any] | None = None
    editable: bool = False
    problem: str | None = None
    free: bool = False


def _read_text(full: Path) -> tuple[str, bytes]:
    if not full.is_file():
        raise HTTPException(404, "File not found")
    data = full.read_bytes()
    if len(data) > MAX_TEXT_BYTES:
        raise HTTPException(413, "This file is too large to show here.")
    try:
        return data.decode("utf-8"), data
    except UnicodeDecodeError as exc:
        raise HTTPException(415, "This is not a text file.") from exc


@router.get("/raw", response_model=RawOut)
def get_raw(
    slug: str,
    path: str = Query(...),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> RawOut:
    from cairn.models import VaultProblem

    project = _project(db, slug, actor)
    rel, full = safe_path(project, path)
    etype, eid = _check_read(db, actor, project, rel)
    if full.suffix.lower() not in reader.TEXT_SUFFIXES and full.suffix:
        raise HTTPException(415, "This is not a text file.")
    text, data = _read_text(full)
    prob = db.scalar(
        select(VaultProblem.error).where(
            VaultProblem.project_id == project.id, VaultProblem.path == rel
        )
    )
    editable = (
        can(actor, project, "write", "files", db=db)
        and full.suffix.lower() in WRITABLE_SUFFIXES
        and not any(x.startswith(".") for x in rel.split("/"))
    )
    return RawOut(
        path=rel,
        content=text,
        sha256=sha256_bytes(data),
        size=len(data),
        entity=_entity_info(db, project, etype, eid),
        editable=editable,
        problem=prob,
        free=reader.kind_of(rel)[0] == "free",
    )


class RawIn(BaseModel):
    path: str = Field(min_length=1, max_length=1000)
    content: str = Field(max_length=MAX_TEXT_BYTES)
    base_sha: str | None = None  # sha256 of the version the editor started from (None = new file)
    message: str | None = Field(default=None, max_length=200)


class SaveOut(BaseModel):
    path: str
    sha256: str
    created: bool
    entity: dict[str, Any] | None = None
    warnings: list[str] = []


def validate_text(db: Session, project: Any, rel: str, text: str) -> list[str]:
    """Check a file before it is saved. Hard errors -> HTTP 422; soft problems -> warnings."""
    kind, ser = reader.kind_of(rel)
    if rel.endswith(".canvas"):
        import json

        try:
            json.loads(text)
        except ValueError as exc:
            raise HTTPException(422, f"The canvas file is not valid JSON: {exc}") from exc
        return []
    if kind not in ("entity", "project", "comments", "radar"):
        if kind == "free" and text.startswith("---"):
            try:
                parse_file(text)
            except VaultParseError as exc:
                raise HTTPException(422, str(exc)) from exc
        return []
    try:
        if kind == "radar":
            from cairn.vault.serializers_v1 import radar_from_text

            with db.begin_nested() as sp:
                radar_from_text(db, project, text)
                sp.rollback()
            return []
        fm, body = parse_file(text)
        if kind == "entity":
            sp = db.begin_nested()
            try:
                db.info["cairn_vault_current_path"] = rel
                values = ser.from_file(db, project, fm, body) or {}
            finally:
                db.info.pop("cairn_vault_current_path", None)
                sp.rollback()
            probs = values.get("_problems") or []
            return [reader.describe([p], text) for p in probs]
        if kind == "project":
            from cairn.vault.serializers_v1 import project_from_file

            values = project_from_file(fm, body)
            if values["id"] != project.id:
                raise HTTPException(422, "The id in project.md must stay the same.")
    except HTTPException:
        raise
    except (ValueError, VaultParseError) as exc:
        raise HTTPException(422, f"This file has a problem: {exc}") from exc
    return []


@router.put("/raw", response_model=SaveOut)
def put_raw(
    slug: str, body: RawIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> SaveOut:
    project = require_project_role(db, slug, actor, "editor", section="files")
    rel, full = safe_path(project, body.path, for_write=True)
    if full.suffix.lower() not in WRITABLE_SUFFIXES:
        raise HTTPException(400, "Only Markdown, text, YAML and canvas files can be edited here.")
    etype, _eid = _entity_ref(db, project, rel)
    if etype and not can(
        actor,
        project,
        "manage" if etype == "project" else "write",  # project.md: name, description = owner
        section_for_entity(etype) if etype != "project" else "project",
        db=db,
    ):
        raise HTTPException(403, "You cannot edit this file.")
    if rel.startswith("attachments/"):
        raise HTTPException(400, "Attachments cannot be edited here.")
    exists = full.exists()
    if exists:
        if full.is_dir():
            raise HTTPException(400, "This path is a folder.")
        current = sha256_bytes(full.read_bytes())
        if body.base_sha is None:
            raise HTTPException(409, "This file exists already. Reload it and try again.")
        if body.base_sha != current:
            raise HTTPException(
                409, "The file changed since you opened it. Reload it to see the new version."
            )
    elif body.base_sha:
        raise HTTPException(409, "The file was deleted since you opened it.")
    text = body.content.replace("\r\n", "\n")
    warnings = validate_text(db, project, rel, text)
    engine.ensure_folder(project)
    data = text.encode("utf-8")
    grow = len(data) - (full.stat().st_size if exists else 0)
    if grow > 0:  # PLAN A6: the project folder counts toward the storage quota
        from cairn import attachments as atts

        check = getattr(atts, "check_quota", None)
        try:
            if check is not None:
                check(db, project.id, None, grow)
        except atts.AttachmentError as exc:
            raise HTTPException(getattr(exc, "status", 413), str(exc)) from exc
    atomic_write(full, data)
    db.info["cairn_vault_actor"] = actor
    try:
        result = reader.ingest_path(db, project, rel) or {}
    finally:
        db.info.pop("cairn_vault_actor", None)
    if result.get("action") == "problem":
        warnings.append(result.get("error") or "This file has a problem.")
    if reader.kind_of(rel)[0] in ("free", "other", "readme") or rel.endswith(".canvas"):
        record_event(
            db,
            project.id,
            actor,
            "file.created" if not exists else "file.edited",
            "file",
            rel,
            # status.md holds the summary of Home "Where we stand": say that, not the file name
            "Updated the project summary"
            if rel == "status.md"
            else f"{'Created' if not exists else 'Edited'} the file {rel}",
            {"path": rel},
        )
        engine._record(db, project, rel, sha256_bytes(data), _entity_ref(db, project, rel))
    db.commit()
    etype, eid = _entity_ref(db, project, rel)
    return SaveOut(
        path=rel,
        sha256=sha256_bytes(data),
        created=not exists,
        entity=_entity_info(db, project, etype, eid),
        warnings=warnings,
    )


# --------------------------------------------------------------------------- history


class Commit(BaseModel):
    sha: str
    author: str
    date: str
    message: str


class HistoryOut(BaseModel):
    path: str
    git: bool
    items: list[Commit]


@router.get("/history", response_model=HistoryOut)
def history(
    slug: str,
    path: str = Query(...),
    limit: int = Query(100, ge=1, le=500),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> HistoryOut:
    project = _project(db, slug, actor)
    rel, _full = safe_path(project, path)
    _check_read(db, actor, project, rel)
    pdir = engine.project_dir(project.slug)
    git_ok = gitops.available() and gitops.is_repo(pdir)
    items = gitops.log_file(pdir, rel, limit) if git_ok else []
    # One commit bundles all writes of one author in a short time, so its message may name
    # items this viewer cannot see. Limited viewers (guests) get a neutral message.
    limited = not visibility_for(db, project, actor).full
    return HistoryOut(
        path=rel,
        git=git_ok,
        items=[
            Commit(
                sha=i["sha"],
                author=i["author"],
                date=i["date"],
                message=LIMITED_COMMIT_MESSAGE if limited else i["message"],
            )
            for i in items
        ],
    )


# The commit message limited viewers see (the real one may name hidden items).
LIMITED_COMMIT_MESSAGE = "Update"


def _at(project: Any, rel: str, sha: str) -> str:
    if not _SHA.match(sha or ""):
        raise HTTPException(400, "This is not a commit id.")
    pdir = engine.project_dir(project.slug)
    if not gitops.available() or not gitops.is_repo(pdir):
        raise HTTPException(409, "History is not available: git is not set up for this folder.")
    data = gitops.show(pdir, sha, rel)
    if data is None:
        raise HTTPException(404, "This version of the file was not found.")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(415, "This is not a text file.") from exc


class AtOut(BaseModel):
    path: str
    sha: str
    content: str


@router.get("/at", response_model=AtOut)
def file_at(
    slug: str,
    path: str = Query(...),
    sha: str = Query(...),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> AtOut:
    project = _project(db, slug, actor)
    rel, _full = safe_path(project, path)
    _check_read(db, actor, project, rel)
    return AtOut(path=rel, sha=sha, content=_at(project, rel, sha))


class DiffRow(BaseModel):
    kind: str  # same | add | del | change
    left_no: int | None = None
    left: str | None = None
    right_no: int | None = None
    right: str | None = None


class DiffOut(BaseModel):
    path: str
    from_sha: str | None
    to_sha: str | None  # None = the current file
    unified: str
    rows: list[DiffRow]
    added: int
    removed: int


def diff_rows(a: str, b: str) -> tuple[list[DiffRow], int, int]:
    la, lb = a.split("\n"), b.split("\n")
    rows: list[DiffRow] = []
    added = removed = 0
    sm = difflib.SequenceMatcher(None, la, lb, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            for k in range(i2 - i1):
                rows.append(
                    DiffRow(
                        kind="same",
                        left_no=i1 + k + 1,
                        left=la[i1 + k],
                        right_no=j1 + k + 1,
                        right=lb[j1 + k],
                    )
                )
        elif op == "delete":
            removed += i2 - i1
            for k in range(i1, i2):
                rows.append(DiffRow(kind="del", left_no=k + 1, left=la[k]))
        elif op == "insert":
            added += j2 - j1
            for k in range(j1, j2):
                rows.append(DiffRow(kind="add", right_no=k + 1, right=lb[k]))
        else:
            removed += i2 - i1
            added += j2 - j1
            for k in range(max(i2 - i1, j2 - j1)):
                li, rj = i1 + k, j1 + k
                rows.append(
                    DiffRow(
                        kind="change",
                        left_no=li + 1 if li < i2 else None,
                        left=la[li] if li < i2 else None,
                        right_no=rj + 1 if rj < j2 else None,
                        right=lb[rj] if rj < j2 else None,
                    )
                )
    return rows, added, removed


@router.get("/diff", response_model=DiffOut)
def file_diff(
    slug: str,
    path: str = Query(...),
    from_: str = Query(..., alias="from"),
    to: str | None = Query(None),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> DiffOut:
    project = _project(db, slug, actor)
    rel, full = safe_path(project, path)
    _check_read(db, actor, project, rel)
    a = _at(project, rel, from_)
    if to and to not in ("current", "working"):
        b = _at(project, rel, to)
        to_sha: str | None = to
    else:
        b = full.read_text("utf-8") if full.is_file() else ""
        to_sha = None
    unified = "".join(
        difflib.unified_diff(
            a.splitlines(keepends=True),
            b.splitlines(keepends=True),
            fromfile=f"a/{rel}",
            tofile=f"b/{rel}",
        )
    )
    rows, added, removed = diff_rows(a, b)
    return DiffOut(
        path=rel,
        from_sha=from_,
        to_sha=to_sha,
        unified=unified,
        rows=rows,
        added=added,
        removed=removed,
    )


class RestoreIn(BaseModel):
    path: str = Field(min_length=1, max_length=1000)
    sha: str = Field(min_length=4, max_length=64)


@router.post("/restore", response_model=SaveOut)
def restore(
    slug: str, body: RestoreIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> SaveOut:
    project = require_project_role(db, slug, actor, "editor", section="files")
    rel, full = safe_path(project, body.path, for_write=True)
    etype, _eid = _entity_ref(db, project, rel)
    if etype == "project" and not can(actor, project, "manage", "project", db=db):
        raise HTTPException(403, "Only owners can restore project.md.")
    if (
        etype
        and etype != "project"
        and not can(actor, project, "write", section_for_entity(etype), db=db)
    ):
        raise HTTPException(403, "You cannot edit this file.")
    text = _at(project, rel, body.sha)
    warnings = validate_text(db, project, rel, text)
    existed = full.exists()
    atomic_write(full, text.encode("utf-8"))
    db.info["cairn_vault_actor"] = actor
    try:
        reader.ingest_path(db, project, rel)
    finally:
        db.info.pop("cairn_vault_actor", None)
    record_event(
        db,
        project.id,
        actor,
        "file.restored",
        "file",
        rel,
        f"Restored {rel} to the version {body.sha[:7]}",
        {"path": rel, "sha": body.sha},
    )
    data = text.encode("utf-8")
    engine._record(db, project, rel, sha256_bytes(data), _entity_ref(db, project, rel))
    db.commit()
    engine.flush_commits(project.id)
    etype, eid = _entity_ref(db, project, rel)
    return SaveOut(
        path=rel,
        sha256=sha256_bytes(data),
        created=not existed,
        entity=_entity_info(db, project, etype, eid),
        warnings=warnings,
    )


@router.get("/entity")
def file_of_entity(
    slug: str,
    type: str = Query(..., alias="type"),
    id: str = Query(..., alias="id"),
    soft: bool = Query(False, description="answer 200 with path=null when there is no file"),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """The file of an item ("Open file" on entity pages): {path, problem, extra}."""
    from cairn.models import VaultProblem
    from cairn.vault import context as vctx

    section = section_for_entity(type)
    project = require_project_role(
        db, slug, actor, "viewer", section=section if section != "project" else "home"
    )
    path = vctx.path_of(db, project.id, type, id)
    if path is None and type == "project":
        path = "project.md"
    if path is None:
        if soft:
            return {"path": None, "problem": None, "extra": {}}
        raise HTTPException(404, "This item has no file yet.")
    prob = db.scalar(
        select(VaultProblem.error).where(
            VaultProblem.project_id == project.id, VaultProblem.path == path
        )
    )
    extra: dict[str, Any] = {}
    full = engine.project_dir(project.slug) / path
    try:
        fm, _body = parse_file(full.read_text("utf-8"))
        from cairn.vault import registry

        ser = registry.get_serializer(type)
        managed = set(ser.options.get("keys") or ()) if ser else set()
        managed |= engine.STANDARD_KEYS
        from cairn.enums import RELS
        from cairn.vault.serializers_v1 import REL_KEYS

        # link keys: the rel names, and `related:` (the file key of the rel "relates")
        managed |= set(RELS) | {REL_KEYS.get(r, r) for r in RELS}
        if ser is not None:
            managed |= engine._SEEN_KEYS.get(type, set())
            from cairn.vault.serializers_v1 import SPECS

            if type in SPECS:
                managed |= SPECS[type].keys()
        from cairn.vault.fmt import plain

        extra = {k: plain(v) for k, v in fm.items() if k not in managed}
    except (OSError, ValueError):
        pass
    return {"path": path, "problem": prob, "extra": extra}
