"""MCP tools of module S: the project folder (SPEC-V2 S): list, read, history, write.

Every item of a project is a Markdown file. Agents can read any file, see its git history,
and edit Markdown files (editors), with the same checks as the Files page.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from cairn.mcp_tools import Actor, Session, ToolFailed, absolute_url, project_for, tool


def _http(exc: HTTPException) -> ToolFailed:
    return ToolFailed(str(exc.detail))


@tool(write=False, title="List project files")
def list_files(db: Session, actor: Actor, project: str, folder: str = "") -> dict[str, Any]:
    """List the files of the project folder (every item is a Markdown file). `folder` limits
    the list to one folder, e.g. "ideas" or "steps/2026-11". Each file shows the item it holds."""
    from cairn.api.files import tree

    p = project_for(db, actor, project, "viewer", section="files")
    out = tree(p.slug, actor, db)
    prefix = folder.strip().strip("/")
    items = []
    for it in out.items:
        if it.kind != "file":
            continue
        if prefix and not it.path.startswith(prefix + "/"):
            continue
        e = it.entity or {}
        items.append(
            {
                "path": it.path,
                "item": f"{e['type']}:{e.get('number') or e['id']}"
                if e.get("type") and e.get("id")
                else None,
                "title": e.get("title"),
                "problem": it.problem,
            }
        )
    return {"project": p.slug, "count": len(items), "files": items[:500], "more": len(items) > 500}


@tool(write=False, title="Read a project file")
def read_file(db: Session, actor: Actor, project: str, path: str) -> dict[str, Any]:
    """Read one text file of the project folder (e.g. "ideas/0003-mask-clouds.md"). Returns the
    raw Markdown with its front matter, the sha256 (pass it as base_sha to write_file) and the
    item it holds."""
    from cairn.api.files import get_raw

    p = project_for(db, actor, project, "viewer", section="files")
    try:
        out = get_raw(p.slug, path, actor, db)
    except HTTPException as exc:
        raise _http(exc) from exc
    return {
        "path": out.path,
        "content": out.content,
        "sha256": out.sha256,
        "item": out.entity,
        "problem": out.problem,
        "url": absolute_url(f"/p/{p.slug}/files/{out.path}"),
    }


@tool(write=False, title="File history")
def file_history(
    db: Session, actor: Actor, project: str, path: str, limit: int = 20
) -> dict[str, Any]:
    """The git history of one file: who changed it, when, and the commit message."""
    from cairn.api.files import history

    p = project_for(db, actor, project, "viewer", section="files")
    try:
        out = history(p.slug, path, max(1, min(limit, 200)), actor, db)
    except HTTPException as exc:
        raise _http(exc) from exc
    return {"path": out.path, "git": out.git, "commits": [c.model_dump() for c in out.items]}


@tool(write=True, title="Write a project file")
def write_file(
    db: Session, actor: Actor, project: str, path: str, content: str, base_sha: str | None = None
) -> dict[str, Any]:
    """Create or replace a Markdown file of the project folder. For an existing file pass the
    `sha256` you got from read_file as base_sha (the write fails if someone changed the file in
    between). Item files (ideas/, tasks/ ...) are checked first: a broken file is refused.
    Keep the `id:` line of item files. Prefer the item tools (update_task ...) for small changes."""
    from cairn.api.files import RawIn, put_raw

    p = project_for(db, actor, project, "editor", section="files")
    try:
        out = put_raw(p.slug, RawIn(path=path, content=content, base_sha=base_sha), actor, db)
    except HTTPException as exc:
        raise _http(exc) from exc
    return {
        "path": out.path,
        "sha256": out.sha256,
        "created": out.created,
        "item": out.entity,
        "warnings": out.warnings,
    }


@tool(write=False, title="Project folder status")
def vault_status(db: Session, actor: Actor, project: str) -> dict[str, Any]:
    """The project folder: git state, last commit and files that Cairn could not read."""
    from cairn.api.vault import vault_status as status

    p = project_for(db, actor, project, "viewer", section="files")
    out = status(p.slug, actor, db)
    return {
        "exists": out.exists,
        "files": out.files,
        "git": {k: out.git.get(k) for k in ("available", "enabled", "repo", "branch", "commits")},
        "last_commit": out.last_commit,
        "problems": out.problems,
        "events": out.events,
    }


def register(mcp: Any) -> None:
    """Extra MCP resources or prompts of this module (tools need nothing here)."""
    return None
