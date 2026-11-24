"""Loose ends, suspect items and For and against (graph design, Phase 2).

Prefix: /api/projects/{slug}. This router is included by `cairn.api.home` (which app.ROUTERS
registers), so it needs no line of its own in app.ROUTERS.

GET  /loose-ends                 {items: [{rule, ref, key, type, title, url, why, action, age_days}],
                                 total, ignored}: the fixed gap rules of cairn.loose_ends.
POST /loose-ends/ignore          {rule, ref, undo?}: hide one row for the team (editors), or show it
                                 again (undo). Event `project.loose_end_ignored` / `..._unignored`.
GET  /suspect?refs=type:id,...   {items: {"type:id": reason}}: what may be wrong because something
                                 it rests on is (cairn.suspect). Without refs: every suspect item.
GET  /for-against?refs=...       {"type:id": {supports, supports_checked, opposes, ..., line}} for
                                 ideas, questions and results (cairn.for_against).

The MCP twin of the loose ends is `gaps(project)` (mcp_tools/loose_ends.py).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from cairn.auth import Actor, current_actor
from cairn.db import get_db
from cairn.for_against import ForAgainst, summaries
from cairn.loose_ends import IgnoreIn, IgnoreOut, LooseEndsOut, loose_ends, set_ignored
from cairn.permissions import require_project_role, visibility_for

router = APIRouter(tags=["loose-ends"])

MAX_REFS = 200


class SuspectOut(BaseModel):
    items: dict[str, str]  # "type:id" -> one plain line


def _refs(raw: str | None) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for part in (raw or "").split(","):
        t, _, i = part.strip().partition(":")
        if t and i:
            out.append((t.strip(), i.strip()))
    if len(out) > MAX_REFS:
        raise HTTPException(422, f"Ask for at most {MAX_REFS} items at once.")
    return out


@router.get("/loose-ends", response_model=LooseEndsOut)
def get_loose_ends(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> LooseEndsOut:
    """Loose ends: results without evidence, untested ideas, runs linked to nothing, ..."""
    project = require_project_role(db, slug, actor, "viewer", section="home")
    vis = visibility_for(db, project, actor)
    return loose_ends(db, project, None if vis.full else vis.allows)


@router.post("/loose-ends/ignore", response_model=IgnoreOut)
def post_ignore(
    slug: str, body: IgnoreIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> IgnoreOut:
    """Hide one loose end for the whole team (or show it again with undo=true)."""
    project = require_project_role(db, slug, actor, "editor", section="home")
    try:
        n = set_ignored(db, project, actor, body.rule, body.ref, undo=body.undo)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    db.commit()
    return IgnoreOut(ok=True, ignored=n)


@router.get("/suspect", response_model=SuspectOut)
def get_suspect(
    slug: str,
    refs: str | None = None,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> SuspectOut:
    """Why items may be wrong: an open data issue, a retracted result, a superseded decision, a
    deprecated or changed dataset upstream. `refs` = "type:id,..." (ids as links use them)."""
    from cairn.suspect import suspect_refs

    # no section: list pages of any part ask for it; hidden items are left out below
    project = require_project_role(db, slug, actor, "viewer")
    vis = visibility_for(db, project, actor)
    found = suspect_refs(db, project, None if vis.full else vis.allows)
    wanted = _refs(refs)
    if wanted:
        keys = {f"{t}:{i}" for t, i in wanted}
        found = {k: v for k, v in found.items() if k in keys}
    return SuspectOut(items=found)


@router.get("/for-against", response_model=dict[str, ForAgainst])
def get_for_against(
    slug: str,
    refs: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> dict[str, ForAgainst]:
    """The For and against counts of ideas, questions and results ("idea:<id>,finding:<id>")."""
    # no section: the ideas and results lists ask for it; hidden results are not counted
    project = require_project_role(db, slug, actor, "viewer")
    vis = visibility_for(db, project, actor)
    return summaries(db, project, _refs(refs), None if vis.full else vis.allows)
