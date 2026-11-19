"""MCP tools of module P (SPEC-V2 P): the status of the project and presentations.

Tools: get_status, make_presentation, add_slide, refresh_presentation.
"""

from __future__ import annotations

from typing import Any

from cairn.api import status as status_service
from cairn.mcp_tools import Actor, Session, ToolFailed, absolute_url, project_for, tool


@tool(write=False, title="Get the project status")
def get_status(
    db: Session, actor: Actor, project: str, drafts: bool = False, metric: str | None = None
) -> dict[str, Any]:
    """The current situation of the project, without the history: the data in use now, the
    models (best run per group by a metric, with the baseline), the checked results, the
    decisions in force, open questions, next steps and the papers out. Items pinned in
    status.md come first. `drafts=true` adds draft results; `metric` ranks runs by that metric."""
    from cairn.permissions import PROJECT_WIDE

    p = project_for(db, actor, project, "viewer", section=PROJECT_WIDE)
    out = status_service.build_status(db, p, actor, drafts=drafts, metric=metric)
    data = out.model_dump(mode="json")
    data["url"] = absolute_url(f"/p/{p.slug}/status")
    return data


@tool(write=True, title="Make a presentation")
def make_presentation(
    db: Session,
    actor: Actor,
    project: str,
    title: str,
    source: str = "status",
    refs: list[str] | None = None,
) -> dict[str, Any]:
    """Write a draft slide deck (Marp Markdown, presentations/<slug>.md). source="status" makes
    the slides from the status (goal, data, models table, one slide per result, decisions, open
    questions, next steps); source="refs" makes one slide per item in `refs` (e.g. "run:<id>",
    "finding:<id>"). People can then edit the file like any Markdown file."""
    p = project_for(db, actor, project, "editor", section="files")
    if source not in ("status", "refs"):
        raise ToolFailed('source must be "status" or "refs".')
    out = status_service.make_deck(db, p, actor, title, source, refs or [])
    return {**out.model_dump(), "url": absolute_url(out.url)}


@tool(write=True, title="Add a slide")
def add_slide(
    db: Session,
    actor: Actor,
    project: str,
    deck: str,
    ref: str | None = None,
    markdown: str | None = None,
) -> dict[str, Any]:
    """Add a slide at the end of a deck (its path or name, e.g. "group-meeting"). Give `ref`
    (an item such as "finding:<id>" or "run:<id>": its title, text, figure or numbers) or the
    slide's own `markdown`."""
    p = project_for(db, actor, project, "editor", section="files")
    out = status_service.add_slide(db, p, actor, deck, ref, markdown)
    return {**out.model_dump(), "url": absolute_url(out.url)}


@tool(write=lambda **kw: not kw.get("dry_run", True), title="Refresh a presentation")
def refresh_presentation(
    db: Session,
    actor: Actor,
    project: str,
    deck: str,
    dry_run: bool = True,
    take: list[str] | None = None,
) -> dict[str, Any]:
    """Refresh the generated tables and lists (data blocks) of a deck from the current data.
    dry_run=true (the default) only shows what would change and a diff. A block that a person
    edited is kept, unless its key is in `take`. Text outside blocks is never changed."""
    p = project_for(db, actor, project, "editor", section="files")
    out = status_service.refresh_deck(db, p, actor, deck, dry_run=dry_run, take=take or [])
    return out.model_dump()


def register(mcp: Any) -> None:
    """No extra resources."""
