"""MCP tools of module M: get_story, create_chapter, update_chapter, assign_to_chapter,
suggest_chapters (SPEC-V2 M).

The tools reuse the services of cairn.api.story, so the rules are the same as in the web app:
reading needs access to the story section, writing needs the editor role.
"""

from __future__ import annotations

from typing import Any

from cairn.api import story as svc
from cairn.mcp_tools import (
    Actor,
    Session,
    ToolFailed,
    absolute_url,
    info,
    iso,
    project_for,
    tool,
)


def _abs_urls(value: Any) -> Any:
    """Make every "url" in a story result absolute (agents share these links)."""
    if isinstance(value, dict):
        return {
            k: (absolute_url(v) if k == "url" and isinstance(v, str) else _abs_urls(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_abs_urls(v) for v in value]
    return value


def _dump(model: Any) -> Any:
    return _abs_urls(model.model_dump(mode="json"))


def _chapter(db: Session, project: Any, c: Any) -> dict[str, Any]:
    out = info(db, project, "chapter", c)
    out.update(
        {
            "ref": f"chapter:{c.number}",
            "number": c.number,
            "stage": c.stage,
            "status": c.status,
            "summary": c.summary,
            "start_date": iso(c.start_date),
            "end_date": iso(c.end_date),
            "position": c.position,
        }
    )
    return out


@tool(write=False, title="Get the project story")
def get_story(
    db: Session,
    actor: Actor,
    project: str,
    level: int = 1,
    stage: str | None = None,
    chapter: str | None = None,
) -> dict[str, Any]:
    """Read the story of a project: an abstract overview of the work, with zoom levels.

    - level 1: the path of stages (data, design, code, train, eval, write, submit, review,
      release) with status, a one-line abstract, dates, counts and "here" (the current stage).
    - level 2 (give `stage`): the chapters of that stage with their summaries and key items,
      plus automatic groups of items that are not in a chapter yet (one per month).
    - level 3 (give `chapter`: a chapter number, or a group key like "unsorted:eval:2026-10"):
      every item of that chapter or group in time order.
    Use it before you write a chapter summary (update_chapter) or sort items into chapters.
    """
    p = project_for(db, actor, project, "viewer", section="story")
    visible = svc.make_visible(db, p, actor)
    if level not in (1, 2, 3):
        raise ToolFailed("level must be 1 (the path), 2 (a stage) or 3 (a chapter).")
    if level == 2 or (stage and not chapter and level != 3):
        if not stage:
            raise ToolFailed("Give a stage for level 2, for example stage='eval'.")
        out = _dump(svc.stage_view(db, p, stage, visible))
        out["level"] = 2
        return out
    if level == 3 or chapter:
        if not chapter:
            raise ToolFailed("Give a chapter (number) or a group key for level 3.")
        out = _dump(svc.group_view(db, p, chapter, visible))
        out["level"] = 3
        return out
    out = _dump(svc.build_story(db, p, visible))
    out["level"] = 1
    out["url"] = absolute_url(f"/p/{p.slug}/story")
    return out


@tool(write=True, title="Create a story chapter")
def create_chapter(
    db: Session,
    actor: Actor,
    project: str,
    title: str,
    stage: str | None = None,
    summary: str = "",
    status: str = "planned",
    start_date: str | None = None,
    end_date: str | None = None,
    items: list[str] | None = None,
) -> dict[str, Any]:
    """Create a chapter of the project story (a phase of work with a short summary).

    stage: data, design, code, train, eval, write, submit, review, release or other.
    status: planned, active or done. Dates as YYYY-MM-DD. summary: Markdown; the first
    sentence is shown on the story path, so make it a clear one-line abstract.
    items: refs to put in the chapter, e.g. ["step:01ABC", "issue:12", "finding:01XYZ"].
    """
    p = project_for(db, actor, project, "editor", section="story")
    body = svc.ChapterIn(
        title=title,
        stage=stage or None,  # type: ignore[arg-type]
        summary=summary or "",
        status=status or "planned",  # type: ignore[arg-type]
        start_date=start_date or None,  # type: ignore[arg-type]
        end_date=end_date or None,  # type: ignore[arg-type]
        items=list(items or []),
    )
    c = svc.create_chapter(db, p, actor, body)
    out = _chapter(db, p, c)
    out["items"] = len(items or [])
    return out


@tool(write=True, title="Update a story chapter")
def update_chapter(
    db: Session,
    actor: Actor,
    project: str,
    chapter: str,
    title: str | None = None,
    stage: str | None = None,
    summary: str | None = None,
    status: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """Change a chapter: title, stage, summary (Markdown), status (planned/active/done) or
    dates (YYYY-MM-DD). Only the fields you give change. chapter = its number or id.
    Agents: read the chapter first (get_story level 3) and write a short, factual summary."""
    p = project_for(db, actor, project, "editor", section="story")
    c = svc.find_chapter(db, p, chapter)
    if c is None:
        raise ToolFailed(f"Chapter {chapter!r} not found in this project.")
    given = {
        "title": title,
        "stage": stage,
        "summary": summary,
        "status": status,
        "start_date": start_date,
        "end_date": end_date,
    }
    raw = {k: v for k, v in given.items() if v is not None}
    if not raw:
        raise ToolFailed("Nothing to change. Give at least one field.")
    patch = svc.ChapterPatch.model_validate(raw)
    svc.update_chapter(db, p, actor, c, patch.model_dump(exclude_unset=True))
    return _chapter(db, p, c)


@tool(write=True, title="Put items in a chapter")
def assign_to_chapter(
    db: Session, actor: Actor, project: str, refs: list[str], chapter: str | None = None
) -> dict[str, Any]:
    """Put items in a story chapter: refs like ["step:01ABC", "run:01DEF", "issue:12"].
    An item is in one chapter at a time, so this moves it from its old chapter.
    chapter = the chapter number or id; leave it empty to take the items out of every chapter."""
    p = project_for(db, actor, project, "editor", section="story")
    out = svc.assign_items(db, p, actor, list(refs or []), chapter)
    return _dump(out)


@tool(write=False, title="Suggest story chapters")
def suggest_chapters(db: Session, actor: Actor, project: str) -> dict[str, Any]:
    """Suggest chapters for items that are not in a chapter yet: grouped by stage, with a new
    group after a pause of more than 10 days. Create the ones you like with create_chapter
    (title, stage, summary, items = the suggestion's refs)."""
    p = project_for(db, actor, project, "viewer", section="story")
    items = svc.suggest_chapters(db, p, svc.make_visible(db, p, actor))
    return {"suggestions": [_dump(s) for s in items], "total": len(items)}


def register(mcp: Any) -> None:
    """Extra MCP resources or prompts of this module (tools need nothing here)."""
    return None
