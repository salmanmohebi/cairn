"""Module P.1 (SPEC-V2 P): the Status page API. Prefix: /api/projects/{slug}

Routes:
  GET   /status                 data now, models (best run per group vs baseline), results,
                                decisions in force, open questions, next steps, paper status
  GET   /status/markdown        the same as plain Markdown (download, or for agents)
  POST  /status/pins            {ref, pinned}: pin an item to its section (or unpin it)
  POST  /status/hide            {ref, hidden}: never pick an item automatically (or undo)
  PUT   /status/text            {section, text}: the text of one section (`## Summary` ...)
  PATCH /status/config          {metric, goal, group + baseline/best, section + auto_fill}
  POST  /status/snapshot        a dated, frozen copy as a doc: docs/status-YYYY-MM-DD.md

The service code lives in cairn/status.py (status.md format, automatic picks). Presentations
(decks) live in cairn/presentations.py with routes in cairn/api/presentations.py; the deck
functions are re-exported here so older imports keep working.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from cairn.auth import Actor, current_actor
from cairn.db import get_db
from cairn.permissions import PROJECT_WIDE, can, require_project_role
from cairn.presentations import (  # noqa: F401 - re-exported (MCP tools, older imports)
    DATA_BLOCK,
    DECKS_DIR,
    NEXT_STEPS_ON_A_SLIDE,
    BlockChange,
    DeckIn,
    DeckOut,
    RefreshIn,
    RefreshOut,
    SlideIn,
    add_slide,
    count_slides,
    data_block,
    list_decks,
    make_deck,
    refresh_deck,
    slide_for,
)
from cairn.status import (  # noqa: F401 - re-exported
    PIN_SECTIONS,
    STATUS_PATH,
    ConfigIn,
    HideIn,
    ModelGroup,
    ModelsSection,
    PinIn,
    SnapshotOut,
    StatusItem,
    StatusOut,
    StatusSection,
    TextIn,
    build_status,
    goal_for,
    save_snapshot,
    set_config,
    set_hidden,
    set_pin,
    set_text,
    status_markdown,
)

router = APIRouter(tags=["status"])


def _editor(db: Session, slug: str, actor: Actor):  # noqa: ANN202
    return require_project_role(db, slug, actor, "editor", section="files")


def _with_edit(out: StatusOut) -> StatusOut:
    out.can_edit = True  # editors only reach the write routes
    return out


@router.get("/status", response_model=StatusOut)
def get_status(
    slug: str,
    old: bool = Query(False, description="also legacy and deprecated datasets"),
    drafts: bool = Query(False, description="also draft results"),
    failed: bool = Query(False, description="also failed and discarded runs"),
    metric: str | None = Query(None, max_length=200, description="rank runs by this metric"),
    full: bool = Query(False, description="no limits: all automatic picks"),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> StatusOut:
    project = require_project_role(db, slug, actor, "viewer", section=PROJECT_WIDE)
    out = build_status(
        db, project, actor, old=old, drafts=drafts, failed=failed, metric=metric, full=full
    )
    out.can_edit = can(actor, project, "write", "files", db=db)
    return out


@router.get("/status/markdown", response_class=PlainTextResponse)
def get_status_markdown(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> PlainTextResponse:
    project = require_project_role(db, slug, actor, "viewer", section=PROJECT_WIDE)
    text = status_markdown(build_status(db, project, actor), project)
    return PlainTextResponse(text, media_type="text/markdown; charset=utf-8")


@router.post("/status/pins", response_model=StatusOut)
def pin(
    slug: str, body: PinIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> StatusOut:
    project = _editor(db, slug, actor)
    return _with_edit(set_pin(db, project, actor, body.ref, body.pinned))


@router.post("/status/hide", response_model=StatusOut)
def hide(
    slug: str, body: HideIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> StatusOut:
    project = _editor(db, slug, actor)
    return _with_edit(set_hidden(db, project, actor, body.ref, body.hidden))


@router.put("/status/text", response_model=StatusOut)
def put_text(
    slug: str, body: TextIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> StatusOut:
    project = _editor(db, slug, actor)
    return _with_edit(set_text(db, project, actor, body.section, body.text))


@router.patch("/status/config", response_model=StatusOut)
def patch_config(
    slug: str, body: ConfigIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> StatusOut:
    project = _editor(db, slug, actor)
    return _with_edit(set_config(db, project, actor, body))


@router.post("/status/snapshot", response_model=SnapshotOut, status_code=201)
def snapshot(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> SnapshotOut:
    project = require_project_role(db, slug, actor, "editor", section="docs")
    return save_snapshot(db, project, actor)
