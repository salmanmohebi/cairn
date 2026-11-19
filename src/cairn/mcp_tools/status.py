"""MCP tools of module P (SPEC-V2 P): the status of the project and presentations.

Tools: get_status, pin_to_status, list_presentations, make_presentation, add_slide,
refresh_presentation.

The services live in the web API modules. Presentations may move from cairn/api/status.py to
cairn/api/presentations.py (final round, lane L9); `_service(name)` uses the function from
presentations.py when it is there, else the one in status.py, so these tools keep working while
the code moves. Same names in both modules: build_status, set_pin, list_decks, make_deck,
add_slide, refresh_deck.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from typing import Any

from cairn.mcp_tools import Actor, Session, ToolFailed, absolute_url, project_for, tool

_SERVICE_MODULES = ("cairn.api.presentations", "cairn.api.status")


def _service(name: str) -> Callable[..., Any]:
    """The service function `name` from the first module that has it (imported lazily)."""
    for module_name in _SERVICE_MODULES:
        try:
            module = importlib.import_module(module_name)
        except ImportError:  # pragma: no cover - status.py always exists
            continue
        fn = getattr(module, name, None)
        if callable(fn):
            return fn
    raise ToolFailed(f"Presentations are not available on this server ({name} is missing).")


def _dump(out: Any) -> dict[str, Any]:
    return out.model_dump(mode="json") if hasattr(out, "model_dump") else dict(out)


@tool(write=False, title="Get the project status")
def get_status(
    db: Session, actor: Actor, project: str, drafts: bool = False, metric: str | None = None
) -> dict[str, Any]:
    """The current situation of the project, without the history: the data in use now, the
    models (best run per group by a metric, with the baseline), the checked results, the
    decisions in force, open questions, next steps and the papers out. Items pinned in
    status.md come first.

    Args:
        project: the project slug.
        drafts: also show draft results (not checked yet).
        metric: rank the runs by this metric, e.g. "val_rmse".
    """
    from cairn.permissions import PROJECT_WIDE, can

    p = project_for(db, actor, project, "viewer", section=PROJECT_WIDE)
    out = _service("build_status")(db, p, actor, drafts=drafts, metric=metric)
    # Same rule as the web page: may this token pin items (pin_to_status)?
    out.can_edit = actor.can_write and can(actor, p, "write", "files", db=db)
    data = _dump(out)
    data["url"] = absolute_url(f"/p/{p.slug}/status")
    return data


@tool(write=True, title="Pin an item to the status")
def pin_to_status(
    db: Session, actor: Actor, project: str, ref: str, pinned: bool = True
) -> dict[str, Any]:
    """Pin a dataset, run, result or decision to the status page (it then shows first in its
    section), or unpin it. Pins are saved in status.md in the project folder.

    Args:
        project: the project slug.
        ref: the item, e.g. "dataset:<slug>", "run:<id>", "finding:<id>", "decision:<number>".
        pinned: true to pin, false to unpin.
    """
    p = project_for(db, actor, project, "editor", section="files")
    _service("set_pin")(db, p, actor, ref, pinned)
    return {"pinned": pinned, "ref": ref, "url": absolute_url(f"/p/{p.slug}/status")}


@tool(write=False, title="List presentations")
def list_presentations(db: Session, actor: Actor, project: str) -> dict[str, Any]:
    """List the slide decks of the project (Marp Markdown files in presentations/), with their
    title, number of slides and link.

    Args:
        project: the project slug.
    """
    from cairn.permissions import visibility_for

    p = project_for(db, actor, project, "viewer", section="files")
    vis = visibility_for(db, p, actor)
    items = []
    for deck in _service("list_decks")(p):
        d = _dump(deck)
        if not vis.allows("file", d.get("path", "")):
            continue
        d["url"] = absolute_url(d.get("url", ""))
        items.append(d)
    return {"items": items, "total": len(items)}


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
    questions, next steps); source="refs" makes one slide per item in `refs`. People can then
    edit the file like any Markdown file.

    Args:
        project: the project slug.
        title: the title of the talk (also the file name).
        source: "status" (from the status page) or "refs" (one slide per item in refs).
        refs: items for source="refs", e.g. ["run:<id>", "finding:<id>"].
    """
    p = project_for(db, actor, project, "editor", section="files")
    if source not in ("status", "refs"):
        raise ToolFailed('source must be "status" or "refs".')
    if source == "refs" and not refs:
        raise ToolFailed('Give the items for the slides in refs, or use source="status".')
    out = _service("make_deck")(db, p, actor, title, source, refs or [])
    data = _dump(out)
    return {**data, "url": absolute_url(data.get("url", ""))}


@tool(write=True, title="Add a slide")
def add_slide(
    db: Session,
    actor: Actor,
    project: str,
    deck: str,
    ref: str | None = None,
    markdown: str | None = None,
) -> dict[str, Any]:
    """Add a slide at the end of a deck. Give `ref` (an item: its title, text, figure or
    numbers make the slide) or the slide's own `markdown`.

    Args:
        project: the project slug.
        deck: the deck's path or name, e.g. "group-meeting" (see list_presentations).
        ref: an item for the slide, e.g. "finding:<id>" or "run:<id>".
        markdown: the slide's own Markdown (instead of ref). No "---" lines inside.
    """
    p = project_for(db, actor, project, "editor", section="files")
    if not ref and not (markdown or "").strip():
        raise ToolFailed("Give ref (an item) or markdown (the slide text).")
    out = _service("add_slide")(db, p, actor, deck, ref, markdown)
    data = _dump(out)
    return {**data, "url": absolute_url(data.get("url", ""))}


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
    edited is kept, unless its key is in `take`. Text outside blocks is never changed.

    Args:
        project: the project slug.
        deck: the deck's path or name.
        dry_run: true (default) = only show the changes; false = write them.
        take: keys of edited blocks to replace anyway (from a dry run).
    """
    # A dry run only reads: viewers and log or read tokens may preview what is out of date.
    p = project_for(db, actor, project, "viewer" if dry_run else "editor", section="files")
    out = _service("refresh_deck")(db, p, actor, deck, dry_run=dry_run, take=take or [])
    return _dump(out)


def register(mcp: Any) -> None:
    """No extra resources."""
