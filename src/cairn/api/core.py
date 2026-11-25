"""Generic project endpoints: links, impact, events, search, entity resolver, graph. Prefix: /api.

Routes:
  GET    /api/projects/{slug}/links?type=&id=&rel=     links of one entity (outgoing + incoming)
  POST   /api/projects/{slug}/links                     add a link
  DELETE /api/projects/{slug}/links/{link_id}
  GET    /api/projects/{slug}/impact/{type}/{key}
  GET    /api/projects/{slug}/events?kind=&entity_type=&entity_id=&actor=&stage=&since=&until=
  GET    /api/projects/{slug}/events/verify             check the hash chain
  GET    /api/projects/{slug}/search?q=&types=
  GET    /api/projects/{slug}/entities/{type}/{key}     resolve one ref -> title + url
  GET    /api/projects/{slug}/entities?refs=type:id,type:id
  GET    /api/projects/{slug}/graph?types=&rels=&focus=type:id&depth=&direction=up|down|both
  GET    /api/search?q=                                  search all projects you can see
  GET    /api/projects/{slug}/similar?title=&kind=&exclude=type:id&limit=3
                                     D3 "Has this been tried?": past items close to a title
  GET    /api/projects/{slug}/live/{type}/{key}          D5 live numbers: one run or result
  GET    /api/projects/{slug}/live-runs?group=&metric=&runs=&status=&limit=
                                     D5 live numbers: a table of runs with deltas
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from cairn import entities, search
from cairn.auth import Actor, current_actor
from cairn.db import PageParams, get_db, page_params
from cairn.enums import RELS, ROLE_RANK
from cairn.events import verify_chain
from cairn.links import LinkError, Ref, add_link, impact, links_of, remove_link
from cairn.models.core import Event, Link, Membership, Project
from cairn.permissions import (
    Visibility,
    project_role,
    require_project_role,
    section_for_entity,
    visibility_for,
)
from cairn.schemas.core import (
    EntityInfoOut,
    EntityLookupOut,
    EventOut,
    GraphEdge,
    GraphNode,
    GraphOut,
    ImpactItemOut,
    LinkIn,
    LinkOut,
    LinksOfOut,
    Page,
    SearchHitOut,
)

router = APIRouter(tags=["core"])


def _split(value: str | None) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


def _info_or_ref(
    infos: dict[tuple[str, str], entities.EntityInfo], slug: str, t: str, i: str
) -> EntityInfoOut:
    info = infos.get((t, i))
    if info is not None:
        return EntityInfoOut(**info.as_dict())
    return EntityInfoOut(type=t, id=i, title=f"{t}:{i} (missing)", url=f"/p/{slug}")


def links_out(db: Session, project: Project, rows: list[Link]) -> list[LinkOut]:
    """Turn Link rows into LinkOut with both ends resolved (title + url)."""
    refs = [(r.src_type, r.src_id) for r in rows] + [(r.dst_type, r.dst_id) for r in rows]
    infos = entities.resolve_many(db, project, refs)
    return [
        LinkOut(
            id=r.id,
            rel=r.rel,
            note=r.note,
            src=_info_or_ref(infos, project.slug, r.src_type, r.src_id),
            dst=_info_or_ref(infos, project.slug, r.dst_type, r.dst_id),
            created_at=r.created_at,
            created_by=r.created_by,
            stance=getattr(r, "stance", None),
        )
        for r in rows
    ]


# --------------------------------------------------------------------------- links


@router.get("/projects/{slug}/links", response_model=LinksOfOut)
def get_links(
    slug: str,
    type: str = Query(..., description="entity type"),
    id: str = Query(..., description="entity id or key"),
    rel: str | None = None,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> LinksOfOut:
    project = require_project_role(db, slug, actor, "viewer", section=section_for_entity(type))
    row = entities.get_entity(db, project.id, type, id)
    if row is None:
        raise HTTPException(404, "Entity not found")
    lo = links_of(db, Ref(type, row.id), rel)
    vis = visibility_for(db, project, actor)
    return LinksOfOut(
        outgoing=links_out(db, project, _visible_links(vis, lo["outgoing"])),
        incoming=links_out(db, project, _visible_links(vis, lo["incoming"])),
    )


def _visible_links(vis: Visibility, rows: list[Link]) -> list[Link]:
    """Guests see a link only when they may see both ends (module L)."""
    if vis.full:
        return rows
    return [
        r for r in rows if vis.allows(r.src_type, r.src_id) and vis.allows(r.dst_type, r.dst_id)
    ]


@router.post("/projects/{slug}/links", response_model=LinkOut, status_code=201)
def create_link(
    slug: str, body: LinkIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> LinkOut:
    project = require_project_role(
        db, slug, actor, "editor", section=section_for_entity(body.src_type)
    )
    src = entities.get_entity(db, project.id, body.src_type, body.src_id)
    dst = entities.get_entity(db, project.id, body.dst_type, body.dst_id)
    if src is None or dst is None:
        raise HTTPException(404, "Source or target entity not found in this project")
    dst_id = dst.id
    if body.dst_type == "github_issue":
        # module K: links to GitHub issues use the key "owner/name#12", so they survive a
        # rebuild of the GitHub cache (the cached row's id changes then)
        from cairn.github import link_id_for

        dst_id = link_id_for(dst.repo, dst.number, dst)
    try:
        link = add_link(
            db,
            project.id,
            actor,
            (body.src_type, src.id),
            body.rel,
            (body.dst_type, dst_id),
            body.note,
        )
    except LinkError as e:
        raise HTTPException(400, str(e)) from e
    db.commit()
    return links_out(db, project, [link])[0]


@router.delete("/projects/{slug}/links/{link_id}", status_code=204)
def delete_link(
    slug: str, link_id: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> None:
    project = require_project_role(db, slug, actor, "editor", section="project")
    link = db.scalar(select(Link).where(Link.id == link_id, Link.project_id == project.id))
    if link is None:
        raise HTTPException(404, "Link not found")
    remove_link(db, project.id, actor, link)
    db.commit()


# --------------------------------------------------------------------------- impact


@router.get("/projects/{slug}/impact/{entity_type}/{key}", response_model=Page[ImpactItemOut])
def get_impact(
    slug: str,
    entity_type: str,
    key: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> Page[ImpactItemOut]:
    """Everything this entity affects (SPEC section 3). For an issue: its `affects` targets and all
    that derive from them, plus findings with them as evidence and docs/decisions mentioning them."""
    project = require_project_role(
        db, slug, actor, "viewer", section=section_for_entity(entity_type)
    )
    row = entities.get_entity(db, project.id, entity_type, key)
    if row is None:
        raise HTTPException(404, "Entity not found")
    vis = visibility_for(db, project, actor)
    items = [
        ImpactItemOut(**i.as_dict())
        for i in impact(db, Ref(entity_type, row.id), project)
        if vis.allows(i.ref.type, i.ref.id)
    ]
    return Page(items=items, total=len(items))


# --------------------------------------------------------------------------- events


def _parse_dt(value: str | None, name: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as e:
        raise HTTPException(422, f"Bad {name}: use an ISO date or datetime") from e


@router.get("/projects/{slug}/events", response_model=Page[EventOut])
def list_events(
    slug: str,
    kind: str | None = Query(
        None, description="exact kinds or prefixes, comma-separated: 'issue.', 'task.moved'"
    ),
    entity_type: str | None = Query(None, description="comma-separated"),
    entity_id: str | None = None,
    actor_id: str | None = Query(None, alias="actor", description="user id or agent id"),
    actor_kind: str | None = Query(
        None, pattern="^(user|agent)$", description="only people or only agents"
    ),
    stage: str | None = Query(None, description="comma-separated"),
    since: str | None = None,
    until: str | None = None,
    order: str = Query("desc", pattern="^(asc|desc)$"),
    page: PageParams = Depends(page_params),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> Page[EventOut]:
    project = require_project_role(db, slug, actor, "viewer", section="project")
    stmt = select(Event).where(Event.project_id == project.id)
    kinds = _split(kind)
    if kinds:
        stmt = stmt.where(
            or_(
                *[
                    Event.kind.startswith(k)
                    if k.endswith(".") or k.endswith("*")
                    else Event.kind == k
                    for k in (k.rstrip("*") for k in kinds)
                ]
            )
        )
    if types := _split(entity_type):
        stmt = stmt.where(Event.entity_type.in_(types))
    if entity_id:
        stmt = stmt.where(Event.entity_id == entity_id)
    if actor_id:
        stmt = stmt.where(or_(Event.actor_user_id == actor_id, Event.actor_agent_id == actor_id))
    if actor_kind == "agent":
        stmt = stmt.where(Event.actor_agent_id.is_not(None))
    elif actor_kind == "user":
        stmt = stmt.where(Event.actor_agent_id.is_(None))
    if stages := _split(stage):
        stmt = stmt.where(Event.stage.in_(stages))
    if (dt := _parse_dt(since, "since")) is not None:
        stmt = stmt.where(Event.ts >= dt)
    if (dt := _parse_dt(until, "until")) is not None:
        stmt = stmt.where(Event.ts < dt)
    if page.q:
        stmt = stmt.where(Event.summary.ilike(f"%{page.q}%"))
    stmt = stmt.order_by(Event.seq.desc() if order == "desc" else Event.seq.asc())
    vis = visibility_for(db, project, actor)
    if not vis.full:  # guests: only events about what they may see (module L)
        seen = [e for e in db.scalars(stmt.limit(GUEST_SCAN_LIMIT)) if vis.event(e)]
        rows = seen[page.offset : page.offset + page.limit]
        return Page(items=[EventOut.model_validate(r) for r in rows], total=len(seen))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(db.scalars(stmt.limit(page.limit).offset(page.offset)))
    return Page(items=[EventOut.model_validate(r) for r in rows], total=total)


# Guests: how many rows filtered views look at (they are filtered in Python).
GUEST_SCAN_LIMIT = 5000


# project id -> (last seq, number of events, result). The check reads every event, so it is
# done again only when new events were added (or one was removed).
_VERIFY_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}


@router.get("/projects/{slug}/events/verify")
def verify_events(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> dict[str, Any]:
    """Check that no event was changed or removed (hash chain). Editors and owners only: it
    reads the whole log. The result is kept until the log changes."""
    project = require_project_role(db, slug, actor, "viewer", section="project")
    role = project_role(db, project, actor)
    if role is None or ROLE_RANK.get(role, 0) < ROLE_RANK["editor"]:
        raise HTTPException(403, "You need the editor role in this project")
    last, count = db.execute(
        select(func.coalesce(func.max(Event.seq), 0), func.count()).where(
            Event.project_id == project.id
        )
    ).one()
    cached = _VERIFY_CACHE.get(project.id)
    if cached is not None and cached[0] == last and cached[1] == count:
        return dict(cached[2])
    result = verify_chain(db, project.id)
    if len(_VERIFY_CACHE) > 1000:
        _VERIFY_CACHE.clear()
    _VERIFY_CACHE[project.id] = (int(last), int(count), dict(result))
    return result


# --------------------------------------------------------------------------- search


def _hits_out(
    db: Session, projects: dict[str, Project], hits: list[search.SearchHit]
) -> list[SearchHitOut]:
    out: list[SearchHitOut] = []
    by_project: dict[str, list[search.SearchHit]] = {}
    for h in hits:
        by_project.setdefault(h.project_id, []).append(h)
    resolved: dict[tuple[str, str], entities.EntityInfo] = {}
    for pid, phits in by_project.items():
        resolved.update(
            entities.resolve_many(db, projects[pid], [(h.entity_type, h.entity_id) for h in phits])
        )
    for h in hits:
        info = resolved.get((h.entity_type, h.entity_id))
        if info is None:
            continue  # stale index row
        out.append(
            SearchHitOut(
                type=h.entity_type,
                id=h.entity_id,
                title=info.title,
                snippet=h.snippet,
                url=info.url,
                project_slug=projects[h.project_id].slug,
                score=h.score,
            )
        )
    return out


@router.get("/projects/{slug}/search", response_model=Page[SearchHitOut])
def search_project(
    slug: str,
    q: str = Query(
        "", description="search words and filters: type: by: agent: is: since: until: on:"
    ),
    types: str | None = Query(None, description="comma-separated entity types"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> Page[SearchHitOut]:
    project = require_project_role(db, slug, actor, "viewer", section="project")
    vis = visibility_for(db, project, actor)
    if not vis.full:
        hits, _ = _search(db, project.id, q, types, 500, 0, actor)
        hits = [h for h in hits if vis.allows(h.entity_type, h.entity_id)]
        page_hits = hits[offset : offset + limit]
        return Page(items=_hits_out(db, {project.id: project}, page_hits), total=len(hits))
    hits, total = _search(db, project.id, q, types, limit, offset, actor)
    return Page(items=_hits_out(db, {project.id: project}, hits), total=total)


def _search(
    db: Session,
    project_ids: str | list[str],
    q: str,
    types: str | None,
    limit: int,
    offset: int,
    actor: Actor,
) -> tuple[list[search.SearchHit], int]:
    """search.search with the person (by:me, is:mine); a filter that cannot be read is a 400
    with the reason and an example (0.2.0 search filters)."""
    try:
        return search.search(
            db,
            project_ids,
            q,
            entity_types=_split(types) or None,
            limit=limit,
            offset=offset,
            user_id=actor.user_id,
        )
    except search.SearchQueryError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/search", response_model=Page[SearchHitOut])
def search_all(
    q: str = Query(""),
    types: str | None = None,
    include_public: bool = Query(
        False, description="also search public projects you are not a member of"
    ),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> Page[SearchHitOut]:
    conds = []
    if actor.user_id:
        conds.append(
            Project.id.in_(select(Membership.project_id).where(Membership.user_id == actor.user_id))
        )
    if include_public or actor.is_anonymous:
        conds.append(Project.visibility == "public")
    projects = {p.id: p for p in db.scalars(select(Project).where(or_(*conds)))} if conds else {}
    if actor.project_ids is not None:  # a token limited to some projects
        projects = {pid: p for pid, p in projects.items() if actor.allows_project(pid)}
    views = {pid: visibility_for(db, p, actor) for pid, p in projects.items()}
    if all(v.full for v in views.values()):
        hits, total = _search(db, list(projects), q, types, limit, offset, actor)
        return Page(items=_hits_out(db, projects, hits), total=total)
    # some projects are guest projects: filter (module L)
    hits, _ = _search(db, list(projects), q, types, 500, 0, actor)
    hits = [h for h in hits if views[h.project_id].allows(h.entity_type, h.entity_id)]
    return Page(items=_hits_out(db, projects, hits[offset : offset + limit]), total=len(hits))


# --------------------------------------------------------------------------- similar (D3)


class SimilarItemOut(BaseModel):
    type: str
    id: str
    title: str
    url: str
    status: str
    why: str
    score: float
    warn: bool


@router.get("/projects/{slug}/similar", response_model=list[SimilarItemOut])
def similar(
    slug: str,
    title: str = Query("", max_length=500, description="the title being typed"),
    kind: str = Query("idea", description="what is being made: idea, task, issue, result"),
    exclude: str | None = Query(None, description="type:id of the item itself (when editing)"),
    limit: int = Query(3, ge=1, le=10),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> list[SimilarItemOut]:
    """D3: up to `limit` past items close to `title`: rejected ideas, results that did not work,
    decisions, open data issues, and items of the same kind. Empty when nothing is close."""
    from cairn.api.similar_items import similar_items

    project = require_project_role(db, slug, actor, "viewer", section="project")
    vis = visibility_for(db, project, actor)
    ex = tuple(exclude.split(":", 1)) if exclude and ":" in exclude else None
    hits = similar_items(
        db,
        project,
        title,
        kind=kind,
        exclude=ex,  # type: ignore[arg-type]
        limit=limit,
        allows=None if vis.full else vis.allows,
    )
    return [SimilarItemOut(**h.as_dict()) for h in hits]


# --------------------------------------------------------------------------- live numbers (D5)


@router.get("/projects/{slug}/live/{entity_type}/{key:path}")
def live_entity(
    slug: str,
    entity_type: str,
    key: str,
    file: str = Query(
        "", max_length=500, description="a file of the run (![[run:x#file:fig.png]])"
    ),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """D5: what a live card (`![[run:x]]`, `![[result:3]]`) or value (`[[run:x#rmse]]`) shows:
    title, status, the trust chip, metrics and the open issues that affect it. With `file`
    (a run only), also that file of the run: `file: {id, name, url, content_type, size, sha256,
    image}`, the run's commit and data (night build item 8: `![[run:ID#file:fig.png]]`)."""
    from cairn.api.live_numbers import LIVE_TYPES, data_text, find_row, live_item

    project = require_project_role(db, slug, actor, "viewer", section="project")
    etype = LIVE_TYPES.get(entity_type.lower())
    if etype is None:
        raise HTTPException(404, "Live numbers work for runs and results only")
    row = find_row(db, project, etype, key)
    if row is None or not visibility_for(db, project, actor).allows(etype, row.id):
        raise HTTPException(404, "Run or result not found")
    out = live_item(db, project, etype, row)
    if file.strip():
        from cairn.api.runs import resolve_run_file
        from cairn.attachments import INLINE_TYPES

        if etype != "run":
            raise HTTPException(404, "Files are embedded from runs only: ![[run:ID#file:NAME]]")
        att = resolve_run_file(db, project, row.id, file)
        if att is None:
            raise HTTPException(404, f"The run has no file {file.strip()!r}")
        code = row.code if isinstance(row.code, dict) else {}
        out["file"] = {
            "id": att.id,
            "name": (att.caption or "").strip() or att.filename,
            "url": f"/api/projects/{project.slug}/attachments/{att.id}/download",
            "content_type": att.content_type,
            "size": att.size_bytes,
            "sha256": att.sha256,
            "image": att.content_type in INLINE_TYPES and att.content_type.startswith("image/"),
        }
        out["commit"] = str(code.get("commit") or "")[:12]
        out["data"] = data_text(row)
    return out


@router.get("/projects/{slug}/live-runs")
def live_runs_table(
    slug: str,
    group: str = Query("", max_length=200),
    runs: str = Query("", max_length=4000, description="comma-separated run refs"),
    metric: str = Query("", max_length=200),
    columns: str = Query("", max_length=1000),
    baseline: str = Query("", max_length=300),
    status: str = Query("done", max_length=20),
    limit: int = Query(10, ge=1, le=50),
    sort: str = Query("best", pattern="^(best|newest)$"),
    goal: str = Query("", max_length=10),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """D5: the table of a ```cairn-runs``` block: runs of a group (or a list), the metric,
    deltas to the baseline, the trust chip and open issues of each run."""
    from cairn.api.live_numbers import RunsQuery, live_runs

    project = require_project_role(db, slug, actor, "viewer", section="project")
    vis = visibility_for(db, project, actor)
    q = RunsQuery(
        group=group.strip(),
        runs=_split(runs),
        metric=metric.strip(),
        columns=_split(columns),
        baseline=baseline.strip(),
        status=status.strip().lower() or "done",
        limit=limit,
        sort=sort,
        goal=goal.strip().lower(),
    )
    return live_runs(db, project, q, allows=None if vis.full else vis.allows)


# --------------------------------------------------------------------------- entity resolver


@router.get("/projects/{slug}/entities/{entity_type}/{key:path}", response_model=EntityLookupOut)
def resolve_entity(
    slug: str,
    entity_type: str,
    key: str,
    soft: bool = Query(
        False, description="answer 200 with found=false (not 404) when the ref does not resolve"
    ),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> EntityLookupOut:
    """Resolve a ref to {type, id, title, url, status, number, stage, found}.

    The key may be anything a wikilink accepts (cairn.wikilinks): id, number, "#12", "D3", slug,
    name or title. Type aliases like result -> finding and discussion -> thread work too.
    A ref that does not resolve gives 404, or with ?soft=true 200 and found=false: the Markdown
    renderer uses soft lookups, so a broken [[wikilink]] is drawn as missing without a console
    error. A project you cannot see is still 404.
    """
    from cairn.wikilinks import WikiRef, file_fallback, normalize_type, resolve_wikilink

    project = require_project_role(db, slug, actor, "viewer", section="project")
    etype = normalize_type(entity_type)
    info = None
    if etype is not None:
        info = entities.resolve(db, project, etype, key)
        if info is None:
            found = resolve_wikilink(db, project.id, WikiRef(raw=key, type=etype, key=key))
            if found is None and etype == "doc":
                # an untyped [[file-name]] (sent as doc): Obsidian file names and paths (S.0.1)
                found = file_fallback(db, project.id, key)
            if found is not None:
                info = entities.info_for(db, project.slug, found[0], found[1])
    if info is not None and (
        not visibility_for(db, project, actor).allows(info.type, info.id)
        or _gh_hidden(db, project, actor, info.type, info.id)
    ):
        # guests: an item they may not see is a "private item" (no title, module L)
        if soft:
            return EntityLookupOut(type=info.type, id="", title="private item", url="", found=False)
        raise HTTPException(404, "Entity not found")
    if info is None:
        if soft:
            return EntityLookupOut(
                type=etype or entity_type, id=key, title=key, url="", found=False
            )
        if etype is None:
            raise HTTPException(404, f"Unknown entity type {entity_type!r}")
        raise HTTPException(404, "Entity not found")
    return EntityLookupOut(**info.as_dict())


@router.get("/projects/{slug}/entities", response_model=list[EntityInfoOut])
def resolve_entities(
    slug: str,
    refs: str = Query(..., description="comma-separated type:id"),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> list[EntityInfoOut]:
    project = require_project_role(db, slug, actor, "viewer", section="project")
    pairs = [tuple(r.split(":", 1)) for r in _split(refs) if ":" in r][:500]
    infos = entities.resolve_many(db, project, pairs)  # type: ignore[arg-type]
    vis = visibility_for(db, project, actor)
    return [
        EntityInfoOut(**infos[p].as_dict())
        for p in pairs
        if p in infos
        and vis.allows(infos[p].type, infos[p].id)
        and not _gh_hidden(db, project, actor, infos[p].type, infos[p].id)
    ]


def _gh_hidden(db: Session, project: Project, actor: Actor, etype: str, eid: str) -> bool:
    """Cached issues of a repo that is private on GitHub are for project members only (module K),
    also when the Cairn project is public."""
    if etype != "github_issue":
        return False
    from cairn.api.github import details_hidden
    from cairn.models.github import GhItem

    item = db.get(GhItem, eid)
    return item is not None and details_hidden(db, project, actor, item.repo)


# --------------------------------------------------------------------------- graph


@router.get("/projects/{slug}/graph", response_model=GraphOut)
def get_graph(
    slug: str,
    types: str | None = Query(
        None, description="only nodes of these entity types (comma-separated)"
    ),
    rels: str | None = Query(None, description="only these rels (comma-separated)"),
    focus: str | None = Query(None, description="type:id; only the neighbourhood of this entity"),
    depth: int = Query(2, ge=1, le=6),
    direction: str = Query(
        "both",
        pattern="^(up|down|both)$",
        description="with focus: up = follow links from the item (src -> dst), down = links to "
        "it, both = either way",
    ),
    limit: int = Query(2000, ge=1, le=10000),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> GraphOut:
    """Nodes and edges built from links (lineage, evidence, mentions, ...).

    With `focus` the graph is walked from that item, level by level with indexed queries, and
    `limit` caps the links of the result (the nearest are kept). Without it, the first `limit`
    links of the project."""
    project = require_project_role(db, slug, actor, "viewer", section="project")
    rel_list = [r for r in _split(rels) if r in RELS]
    type_list = _split(types)

    if focus and ":" in focus:
        ftype, fkey = focus.split(":", 1)
        frow = entities.get_entity(db, project.id, ftype, fkey)
        if frow is None:
            raise HTTPException(404, "Focus entity not found")
        rows, node_refs = _walk_graph(
            db, project.id, (ftype, frow.id), depth, direction, rel_list, type_list, limit
        )
    else:
        stmt = select(Link).where(Link.project_id == project.id)
        if rel_list:
            stmt = stmt.where(Link.rel.in_(rel_list))
        if type_list:
            stmt = stmt.where(and_(Link.src_type.in_(type_list), Link.dst_type.in_(type_list)))
        rows = list(db.scalars(stmt.order_by(Link.created_at).limit(limit)))
        node_refs = {(r.src_type, r.src_id) for r in rows} | {(r.dst_type, r.dst_id) for r in rows}

    vis = visibility_for(db, project, actor)
    infos = entities.resolve_many(db, project, list(node_refs))
    if not vis.full:  # guests: only nodes they may see (edges follow, module L)
        infos = {k: v for k, v in infos.items() if vis.allows(v.type, v.id)}
    nodes = [
        GraphNode(
            id=f"{t}:{i}",
            type=t,
            entity_id=i,
            title=info.title,
            url=info.url,
            status=info.status,
            stage=info.stage,
        )
        for (t, i), info in infos.items()
    ]
    present = {n.id for n in nodes}
    edges = [
        GraphEdge(
            id=r.id, source=f"{r.src_type}:{r.src_id}", target=f"{r.dst_type}:{r.dst_id}", rel=r.rel
        )
        for r in rows
        if f"{r.src_type}:{r.src_id}" in present and f"{r.dst_type}:{r.dst_id}" in present
    ]
    return GraphOut(nodes=nodes, edges=edges)


def _walk_graph(
    db: Session,
    project_id: str,
    start: tuple[str, str],
    depth: int,
    direction: str,
    rel_list: list[str],
    type_list: list[str],
    limit: int,
) -> tuple[list[Link], set[tuple[str, str]]]:
    """BFS from `start` over links (filtered by rels and types), one indexed query per end,
    type and level (links_at). Stops at `limit` links: the nearest levels are kept."""
    from cairn.links import _links_at

    rels_t = tuple(rel_list) if rel_list else tuple(RELS)
    seen: set[tuple[str, str]] = {start}
    keep: dict[str, Link] = {}
    frontier = [Ref(*start)]
    level = 0
    while frontier and level < depth and len(keep) < limit:
        level += 1
        found: list[Link] = []
        if direction in ("up", "both"):
            found += _links_at(db, project_id, frontier, "src", rels_t)
        if direction in ("down", "both"):
            found += _links_at(db, project_id, frontier, "dst", rels_t)
        here = {(r.type, r.id) for r in frontier}
        nxt: list[Ref] = []
        for r in found:
            if type_list and not (r.src_type in type_list and r.dst_type in type_list):
                continue
            if r.id in keep:
                continue
            if len(keep) >= limit:
                break
            keep[r.id] = r
            for other in ((r.src_type, r.src_id), (r.dst_type, r.dst_id)):
                if other not in seen and other not in here:
                    seen.add(other)
                    nxt.append(Ref(*other))
        frontier = nxt
    return list(keep.values()), seen
