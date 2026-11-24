"""Connections: the typed graph around one item, stance on evidence links, and the trace.
Prefix: /api/projects/{slug}.

Routes:
  GET   /connections/{type}/{key}?mode=up|down|for_against|nearby&depth=N
        -> {focus, mode, default_mode, modes, nodes, edges, truncated, health}
        (see cairn.connections; default mode and depth come from the item type)
  PATCH /links/{link_id}   {stance: supports|opposes|informs|null, confirmed: true}
        set or clear the stance of an evidence link (editor+); a person who changes a link an
        agent made confirms it. Event `link.updated` (`link.confirmed` for confirm only).
  GET   /trace/{type}/{key}?direction=up|down&depth=4
        -> {source, direction, depth, lines, items, total, truncated, health}: the trace as
        text lines for agents and `cairn trace` (MCP twin: trace).
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn import entities
from cairn.auth import Actor, current_actor
from cairn.connections import connections as build_connections
from cairn.connections import edge_out, link_agents, outcomes_of, trace_report
from cairn.db import get_db
from cairn.links import LinkError, confirm_link, confirmed_ids, is_person, set_stance
from cairn.models.core import Link, Project
from cairn.permissions import require_project_role, section_for_entity, visibility_for
from cairn.schemas.connections import ConnectionsOut, LinkPatch, LinkStanceOut, TraceOut
from cairn.wikilinks import normalize_type

router = APIRouter(tags=["connections"])


def _focus(
    db: Session, slug: str, actor: Actor, entity_type: str, key: str
) -> tuple[Project, str, Any]:
    etype = normalize_type(entity_type) or entity_type
    project = require_project_role(db, slug, actor, "viewer", section=section_for_entity(etype))
    row = entities.get_entity(db, project.id, etype, key)
    if row is None:
        raise HTTPException(404, "Entity not found")
    vis = visibility_for(db, project, actor)
    if not vis.allows(etype, row.id) or _gh_hidden(db, project, actor, etype, row.id):
        raise HTTPException(404, "Entity not found")
    return project, etype, row


def _gh_hidden(db: Session, project: Project, actor: Actor, etype: str, eid: str) -> bool:
    from cairn.api.core import _gh_hidden as hidden

    return hidden(db, project, actor, etype, eid)


@router.get("/connections/{entity_type}/{key:path}", response_model=ConnectionsOut)
def get_connections(
    slug: str,
    entity_type: str,
    key: str,
    mode: Literal["up", "down", "for_against", "nearby"] | None = Query(
        None, description="default: by the item type"
    ),
    depth: int | None = Query(None, ge=1, le=20),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """The Connections panel of one item: a small typed graph that answers one question
    ("How did we get here?", "What depends on this?", "For and against", "Nearby")."""
    project, etype, row = _focus(db, slug, actor, entity_type, key)
    out = build_connections(db, project, etype, row, mode, depth)
    gh = [n for n in out["nodes"] if n["type"] == "github_issue"]
    if gh:  # cached issues of private GitHub repos are for members only (module K)
        drop = {n["ref"] for n in gh if _gh_hidden(db, project, actor, "github_issue", n["key"])}
        if drop:
            out["nodes"] = [n for n in out["nodes"] if n["ref"] not in drop]
            out["edges"] = [
                e for e in out["edges"] if e["src"] not in drop and e["dst"] not in drop
            ]
    return out


@router.patch("/links/{link_id}", response_model=LinkStanceOut)
def patch_link(
    slug: str,
    link_id: str,
    body: LinkPatch,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> LinkStanceOut:
    """Set the stance of an evidence link (supports / opposes / informs; null = from the
    result's outcome again), or confirm a link an agent made (`confirmed: true`)."""
    link = db.scalar(select(Link).where(Link.id == link_id))
    project = require_project_role(
        db,
        slug,
        actor,
        "editor",
        section=section_for_entity(link.src_type if link is not None else None),
    )
    if link is None or link.project_id != project.id:
        raise HTTPException(404, "Link not found")
    fields = body.model_fields_set
    if not fields & {"stance", "confirmed"}:
        raise HTTPException(422, "Send stance and/or confirmed.")
    if body.confirmed is False:
        raise HTTPException(422, "A link cannot be un-confirmed; remove it instead.")
    try:
        if "stance" in fields:
            set_stance(db, project.id, actor, link, body.stance)
        if body.confirmed:
            if not is_person(actor):
                raise HTTPException(403, "Only a person can confirm a link an agent made.")
            confirm_link(db, project.id, actor, link)
    except LinkError as e:
        raise HTTPException(422, str(e)) from e
    db.flush()
    out = link_stance_out(db, link)  # before the commit: no new transaction after it
    db.commit()
    return out


def link_stance_out(db: Session, link: Link) -> LinkStanceOut:
    outcomes = outcomes_of(
        db,
        [
            i
            for t, i in ((link.src_type, link.src_id), (link.dst_type, link.dst_id))
            if t == "finding"
        ],
    )
    e = edge_out(link, outcomes, confirmed_ids(db, [link]), link_agents(db, [link]))
    return LinkStanceOut(
        id=link.id,
        src=e["src"],
        rel=link.rel,
        dst=e["dst"],
        stance=e["stance"],
        stance_explicit=e["stance_explicit"],
        confirmed=e["confirmed"],
        label=e["label"],
    )


@router.get("/trace/{entity_type}/{key:path}", response_model=TraceOut)
def get_trace(
    slug: str,
    entity_type: str,
    key: str,
    direction: Literal["up", "down"] = "up",
    depth: int = Query(4, ge=1, le=20),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """What this item rests on (up) or what rests on it (down), one text line per path."""
    project, etype, row = _focus(db, slug, actor, entity_type, key)
    return trace_report(db, project, etype, row, direction, depth)
