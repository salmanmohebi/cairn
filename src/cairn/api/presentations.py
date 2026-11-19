"""Module P.2 (SPEC-V2 P): presentations. Prefix: /api/projects/{slug}

Routes:
  GET   /presentations                    the decks (presentations/<slug>.md), newest first
  POST  /presentations                    {title, source: status|refs|empty, refs, event,
                                          duration}: write a draft deck
  POST  /presentations/slides             {deck, ref | markdown, figure, after}: add a slide
  POST  /presentations/refresh            {deck, dry_run, take, keep}: refresh the data blocks
  GET   /presentations/{name}             title, status, talk history, data blocks, and
                                          problems to fix before presenting
  PATCH /presentations/{name}             {status, freeze, duration, event, date, title}
  POST  /presentations/{name}/presented   add {date, by, commit} to `presented:` (talk history)
  POST  /presentations/{name}/duplicate   a copy as a new draft

Decks are Marp-compatible Markdown files in the project folder (the files are the truth; the
`presentations` table is only an index). The deck text itself is read and saved with the Files
API (GET/PUT /files/raw), like any Markdown file. The service code is in cairn/presentations.py;
every write goes through files.put_raw (editors only, one event, one git commit).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from cairn.auth import Actor, current_actor
from cairn.db import get_db
from cairn.models import Project
from cairn.permissions import require_project_role, visibility_for
from cairn.presentations import (  # noqa: F401 - re-exported (MCP tools use these names)
    DeckIn,
    DeckInfo,
    DeckOut,
    DuplicateIn,
    MetaIn,
    PresentedIn,
    RefreshIn,
    RefreshOut,
    SlideIn,
    add_slide,
    deck_info,
    deck_path,
    duplicate_deck,
    lint_deck,
    list_decks,
    make_deck,
    mark_presented,
    refresh_deck,
    set_meta,
    slide_for,
    sync_index,
)

router = APIRouter(tags=["presentations"])


def _editor(db: Session, slug: str, actor: Actor) -> Project:
    return require_project_role(db, slug, actor, "editor", section="files")


@router.get("/presentations", response_model=list[DeckOut])
def presentations(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> list[DeckOut]:
    project = require_project_role(db, slug, actor, "viewer", section="files")
    vis = visibility_for(db, project, actor)
    # a guest sees only decks shared with them by name (decks quote items of every section)
    return [d for d in list_decks(project) if vis.allows("file", d.path)]


@router.post("/presentations", response_model=DeckOut, status_code=201)
def new_presentation(
    slug: str, body: DeckIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> DeckOut:
    project = _editor(db, slug, actor)
    return make_deck(
        db,
        project,
        actor,
        body.title,
        body.source,
        body.refs,
        event=body.event,
        duration=body.duration,
    )


@router.post("/presentations/refresh", response_model=RefreshOut)
def refresh_presentation(
    slug: str, body: RefreshIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> RefreshOut:
    """Refresh the data blocks of a deck from the current data. dry_run=true (the default)
    shows the changes and a diff; edited blocks are kept unless listed in `take`, and the ones
    in `keep` are marked so they are not asked about again."""
    project = _editor(db, slug, actor)
    return refresh_deck(
        db, project, actor, body.deck, dry_run=body.dry_run, take=body.take, keep=body.keep
    )


@router.post("/presentations/slides", response_model=DeckOut)
def new_slide(
    slug: str, body: SlideIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> DeckOut:
    project = _editor(db, slug, actor)
    return add_slide(
        db, project, actor, body.deck, body.ref, body.markdown, figure=body.figure, after=body.after
    )


@router.get("/presentations/{name}", response_model=DeckInfo)
def get_presentation(
    slug: str, name: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> DeckInfo:
    project = require_project_role(db, slug, actor, "viewer", section="files")
    path = deck_path(name)
    if not visibility_for(db, project, actor).allows("file", path):
        raise HTTPException(404, "This presentation does not exist.")
    return deck_info(db, project, path, actor)


@router.patch("/presentations/{name}", response_model=DeckInfo)
def patch_presentation(
    slug: str,
    name: str,
    body: MetaIn,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> DeckInfo:
    project = _editor(db, slug, actor)
    return set_meta(db, project, actor, name, body)


@router.post("/presentations/{name}/presented", response_model=DeckInfo)
def presented(
    slug: str,
    name: str,
    body: PresentedIn | None = None,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> DeckInfo:
    project = _editor(db, slug, actor)
    return mark_presented(db, project, actor, name, (body.event if body else "") or "")


@router.post("/presentations/{name}/duplicate", response_model=DeckOut, status_code=201)
def duplicate(
    slug: str,
    name: str,
    body: DuplicateIn | None = None,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> DeckOut:
    project = _editor(db, slug, actor)
    return duplicate_deck(db, project, actor, name, body.title if body else None)
