"""Typed links between entities, and the impact graph service (SPEC section 3)."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from sqlalchemy import Integer, String, and_, cast, literal, or_, select, union_all
from sqlalchemy.orm import Session, aliased

from cairn.auth import Actor
from cairn.enums import ENTITY_TYPES, RELS
from cairn.events import record_event
from cairn.models.core import Link, Project


class Ref(NamedTuple):
    type: str
    id: str

    def __str__(self) -> str:
        return f"{self.type}:{self.id}"


class LinkError(ValueError):
    pass


def add_link(
    db: Session,
    project_id: str,
    actor: Actor | None,
    src: Ref | tuple[str, str],
    rel: str,
    dst: Ref | tuple[str, str],
    note: str = "",
    *,
    record: bool = True,
    stance: str | None = None,
) -> Link:
    """Create a link src -rel-> dst (idempotent: returns the existing link if present).

    Records a `link.added` event unless record=False (use that when the caller already
    records an event that describes the link, e.g. "step.logged" with inputs/outputs).
    Does not check that the entities exist; the API endpoint does that.
    `stance` (supports | opposes | informs) is only for `evidence` links and only set on a new
    link (use set_stance to change it). When a person adds a link that an agent made already,
    the link counts as confirmed by that person (a `link.confirmed` event).
    """
    src, dst = Ref(*src), Ref(*dst)
    if rel not in RELS:
        raise LinkError(f"Unknown rel {rel!r}")
    if src.type not in ENTITY_TYPES or dst.type not in ENTITY_TYPES:
        raise LinkError("Unknown entity type")
    if src == dst:
        raise LinkError("An entity cannot link to itself")
    if stance is not None and stance not in STANCES:
        raise LinkError(f"Unknown stance {stance!r}: use supports, opposes or informs")
    if stance is not None and rel != "evidence":
        raise LinkError("Only evidence links have a stance")
    existing = db.scalar(
        select(Link).where(
            Link.src_type == src.type,
            Link.src_id == src.id,
            Link.rel == rel,
            Link.dst_type == dst.type,
            Link.dst_id == dst.id,
        )
    )
    if existing is not None:
        if record and is_person(actor) and existing.created_by_agent_id:
            confirm_link(db, project_id, actor, existing)
        return existing
    link = Link(
        project_id=project_id,
        src_type=src.type,
        src_id=src.id,
        rel=rel,
        dst_type=dst.type,
        dst_id=dst.id,
        note=note or "",
        stance=stance,
        **(actor.creator_fields() if actor else {}),
    )
    db.add(link)
    db.flush()
    if record:
        record_event(
            db,
            project_id,
            actor,
            "link.added",
            "link",
            link.id,
            f"Linked: {_label(db, project_id, src)} {_REL_WORDS.get(rel, rel)} "
            f"{_label(db, project_id, dst)}",
            {"src": str(src), "rel": rel, "dst": str(dst)},
        )
    return link


_REL_WORDS = {
    "derived_from": "is derived from",
    "produced_by": "was produced by",
    "affects": "affects",
    "fixes": "fixes",
    "mentions": "mentions",
    "evidence": "has evidence",
    "relates": "relates to",
    "part_of": "is part of",
    "tracks": "tracks",
    "reruns": "reruns",
}


def _label(db: Session, project_id: str, ref: Ref) -> str:
    """'run "baseline-v2"' for event summaries, with the type in words ("review point",
    "GitHub issue"); falls back to 'GitHub issue owner/repo#1' when not found."""
    from cairn.entities import entity_title, get_entity, type_word

    try:
        row = get_entity(db, project_id, ref.type, ref.id)
    except Exception:  # noqa: BLE001 - a summary must never break a write
        row = None
    if row is None:
        return f"{type_word(ref.type)} {ref.id}"
    title = entity_title(ref.type, row)
    if len(title) > 60:
        title = title[:57] + "..."
    return f'{type_word(ref.type)} "{title}"'


def is_person(actor: Actor | None) -> bool:
    """A signed-in person acting without an agent."""
    return actor is not None and actor.user_id is not None and actor.agent_id is None


STANCE_WORDS = {"supports": "supports", "opposes": "contradicts", "informs": "informs"}


def confirm_link(db: Session, project_id: str, actor: Actor | None, link: Link) -> bool:
    """A person confirms a link an agent made (it is no longer drawn dashed). Records
    `link.confirmed` once per person; returns False when there was nothing to confirm."""
    if not is_person(actor) or not link.created_by_agent_id:
        return False
    if confirmed_ids(db, [link]):
        return False
    record_event(
        db,
        project_id,
        actor,
        "link.confirmed",
        "link",
        link.id,
        f"Confirmed link: {_label(db, project_id, Ref(link.src_type, link.src_id))} "
        f"{_REL_WORDS.get(link.rel, link.rel)} {_label(db, project_id, Ref(link.dst_type, link.dst_id))}",
        {
            "src": f"{link.src_type}:{link.src_id}",
            "rel": link.rel,
            "dst": f"{link.dst_type}:{link.dst_id}",
        },
    )
    return True


# events by which a person "touches" a link an agent made (then it counts as confirmed)
TOUCH_EVENTS = ("link.updated", "link.confirmed")


def confirmed_ids(db: Session, links: Iterable[Link]) -> set[str]:
    """Ids of the links that a person made or later touched (set a stance, confirmed it).
    Links an agent made and no person touched are left out. One query."""
    from cairn.models.core import Event

    rows = list(links)
    out = {lk.id for lk in rows if not lk.created_by_agent_id}
    agent_made = [lk.id for lk in rows if lk.created_by_agent_id]
    for i in range(0, len(agent_made), _IN_CHUNK):
        out.update(
            db.scalars(
                select(Event.entity_id).where(
                    Event.entity_type == "link",
                    Event.entity_id.in_(agent_made[i : i + _IN_CHUNK]),
                    Event.kind.in_(TOUCH_EVENTS),
                    Event.actor_user_id.is_not(None),
                    Event.actor_agent_id.is_(None),
                )
            )
        )
    return out


def set_stance(
    db: Session, project_id: str, actor: Actor | None, link: Link, stance: str | None
) -> bool:
    """Set (or clear, with None) the stance of an evidence link. Records `link.updated`;
    returns False when nothing changed. A person who sets it also confirms an agent's link."""
    if link.rel != "evidence":
        raise LinkError("Only evidence links have a stance")
    if stance is not None and stance not in STANCES:
        raise LinkError(f"Unknown stance {stance!r}: use supports, opposes or informs")
    if link.stance == stance:
        if is_person(actor) and link.created_by_agent_id:
            return confirm_link(db, project_id, actor, link)
        return False
    before = link.stance
    link.stance = stance
    db.flush()
    src_label = _label(db, project_id, Ref(link.src_type, link.src_id))
    dst_label = _label(db, project_id, Ref(link.dst_type, link.dst_id))
    what = STANCE_WORDS[stance] if stance else "has evidence (stance from the outcome)"
    record_event(
        db,
        project_id,
        actor,
        "link.updated",
        "link",
        link.id,
        f"Set stance: {src_label} {what} {dst_label}",
        {
            "src": f"{link.src_type}:{link.src_id}",
            "rel": link.rel,
            "dst": f"{link.dst_type}:{link.dst_id}",
            "stance": stance,
            "before": before,
        },
    )
    return True


def remove_link(
    db: Session, project_id: str, actor: Actor | None, link: Link, *, record: bool = True
) -> None:
    if record:
        record_event(
            db,
            project_id,
            actor,
            "link.removed",
            "link",
            link.id,
            f"Removed link: {_label(db, project_id, Ref(link.src_type, link.src_id))} "
            f"{_REL_WORDS.get(link.rel, link.rel)} {_label(db, project_id, Ref(link.dst_type, link.dst_id))}",
            {
                "src": f"{link.src_type}:{link.src_id}",
                "rel": link.rel,
                "dst": f"{link.dst_type}:{link.dst_id}",
            },
        )
    db.delete(link)
    db.flush()


def remove_links_of(db: Session, ref: Ref | tuple[str, str]) -> int:
    """Delete every link from or to an entity (call when deleting the entity). No events."""
    ref = Ref(*ref)
    rows = list(
        db.scalars(
            select(Link).where(
                or_(
                    and_(Link.src_type == ref.type, Link.src_id == ref.id),
                    and_(Link.dst_type == ref.type, Link.dst_id == ref.id),
                )
            )
        )
    )
    for row in rows:
        db.delete(row)
    return len(rows)


def links_of(
    db: Session, ref: Ref | tuple[str, str], rel: str | None = None
) -> dict[str, list[Link]]:
    """{"outgoing": [links where ref is src], "incoming": [links where ref is dst]}."""
    ref = Ref(*ref)
    out = select(Link).where(Link.src_type == ref.type, Link.src_id == ref.id)
    inc = select(Link).where(Link.dst_type == ref.type, Link.dst_id == ref.id)
    if rel:
        out, inc = out.where(Link.rel == rel), inc.where(Link.rel == rel)
    return {
        "outgoing": list(db.scalars(out.order_by(Link.created_at))),
        "incoming": list(db.scalars(inc.order_by(Link.created_at))),
    }


@dataclass
class ImpactItem:
    ref: Ref
    title: str
    depth: int
    path: list[Ref] = field(default_factory=list)  # from the start entity to this one
    via: str = (
        ""  # rel that brought it in: affects | derived_from | produced_by | evidence | mentions
    )
    url: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "type": self.ref.type,
            "id": self.ref.id,
            "title": self.title,
            "depth": self.depth,
            "via": self.via,
            "url": self.url,
            "path": [{"type": r.type, "id": r.id} for r in self.path],
        }


MENTIONING_TYPES = ("doc", "decision", "meeting")


def impact(
    db: Session, ref: Ref | tuple[str, str], project: Project | None = None
) -> list[ImpactItem]:
    """What does this entity affect? (SPEC section 3)

    1. Seeds: if ref is an issue, its `affects` targets (depth 1); otherwise ref itself (depth 0).
    2. Everything that transitively derives from a seed: reverse `derived_from` and `produced_by`
       (a step derived_from its input; an output produced_by the step).
    3. Findings whose `evidence` is in that set.
    4. Docs, decisions and meetings that `mentions` anything in the set.
    The start entity itself is not in the result. Sorted by depth, then title.
    """
    from cairn.entities import resolve_many

    start = Ref(*ref)
    found: dict[Ref, ImpactItem] = {}
    queue: deque[tuple[Ref, int, list[Ref]]] = deque()

    if start.type == "issue":
        for link in db.scalars(
            select(Link).where(
                Link.src_type == "issue", Link.src_id == start.id, Link.rel == "affects"
            )
        ):
            r = Ref(link.dst_type, link.dst_id)
            if r not in found:
                found[r] = ImpactItem(r, "", 1, [start, r], "affects")
                queue.append((r, 1, [start, r]))
    else:
        queue.append((start, 0, [start]))

    seen = {start} | set(found)
    while queue:
        node, depth, path = queue.popleft()
        for link in db.scalars(
            select(Link).where(
                Link.dst_type == node.type,
                Link.dst_id == node.id,
                Link.rel.in_(("derived_from", "produced_by")),
            )
        ):
            r = Ref(link.src_type, link.src_id)
            if r in seen:
                continue
            seen.add(r)
            found[r] = ImpactItem(r, "", depth + 1, path + [r], link.rel)
            queue.append((r, depth + 1, path + [r]))

    affected = [start] + list(found) if start.type != "issue" else list(found)
    extra: dict[Ref, ImpactItem] = {}
    for node in affected:
        base = found.get(node)
        depth = base.depth if base else 0
        path = base.path if base else [start]
        for link in db.scalars(
            select(Link).where(
                Link.dst_type == node.type,
                Link.dst_id == node.id,
                or_(
                    and_(Link.rel == "evidence", Link.src_type == "finding"),
                    and_(Link.rel == "mentions", Link.src_type.in_(MENTIONING_TYPES)),
                ),
            )
        ):
            r = Ref(link.src_type, link.src_id)
            if r in seen or r in extra:
                continue
            extra[r] = ImpactItem(r, "", depth + 1, path + [r], link.rel)
    found.update(extra)

    if project is not None:
        infos = resolve_many(db, project, [tuple(r) for r in found])
        for r, item in list(found.items()):
            info = infos.get((r.type, r.id))
            if info is None:
                del found[r]  # dangling link (entity deleted or other project)
                continue
            item.title, item.url = info.title, info.url
    return sorted(found.values(), key=lambda i: (i.depth, i.title))


# --------------------------------------------------------------------------- trace (Connections)
#
# Two directed walks over links, used by the Connections panel, the MCP `trace` tool and the
# CLI `cairn trace`:
# - up ("How did we get here?"): what an item rests on. Follows outgoing `derived_from`,
#   `produced_by` and `evidence` links (a result rests on a run, a step, a dataset, a paper).
#   A decision, doc, submission or chapter also rests on the results, runs and data it
#   `relates` to or `mentions`.
# - down ("What depends on this?"): the reverse, a generalised impact(). For an issue the walk
#   starts at the items it `affects`.
# `finding -evidence-> idea|thread` (and `idea -evidence-> x`) means "tests", not "rests on":
# such links are never part of a trace. They show in "For and against" of the idea.

STANCES = ("supports", "opposes", "informs")
# entity types whose evidence links mean "tests" (owner decision 2, design 2.2)
TESTED_TYPES = ("idea", "thread")
# types that rest on what they relate to or mention (a decision on a result, a draft on a run)
CLAIMING_TYPES = ("decision", "doc", "submission", "chapter")
# ... but only on these (not on another decision, a task or a person's idea)
REST_TARGETS = ("finding", "run", "step", "dataset", "pointer", "paper", "repo", "github_issue")
# in the down walk, meetings that mention an item depend on it too (as in impact())
MENTION_DEPENDENTS = (*CLAIMING_TYPES, "meeting")
UP_RELS = ("derived_from", "produced_by", "evidence", "relates", "mentions")
DOWN_RELS = UP_RELS
MAX_TRACE_DEPTH = 20
# the walk stops adding items after this many (the panel shows 40; agents get a summary)
MAX_WALK_NODES = 600
_IN_CHUNK = 400


def is_tests_link(src_type: str, rel: str, dst_type: str) -> bool:
    """`finding -evidence-> idea` (and any evidence link from or to an idea or question): the
    result tests the idea. Not lineage: never upstream of the result in a trace."""
    return rel == "evidence" and (src_type in TESTED_TYPES or dst_type in TESTED_TYPES)


def is_rest_link(src_type: str, rel: str, dst_type: str) -> bool:
    """src rests on dst ("is made from", "has as evidence", a decision that relates to a
    result). This is the edge rule of both trace directions."""
    if rel in LINEAGE_RELS:
        return True
    if rel == "evidence":
        return not is_tests_link(src_type, rel, dst_type)
    if rel == "relates":
        return src_type in CLAIMING_TYPES and dst_type in REST_TARGETS
    if rel == "mentions":
        return src_type in MENTION_DEPENDENTS and dst_type in REST_TARGETS
    return False


@dataclass
class Walk:
    """The result of walk(): every item reached, how far, the first link that reached it (the
    BFS tree) and every link between reached items that the rule allows."""

    start: Ref
    direction: str
    depth: dict[Ref, int] = field(default_factory=dict)  # the start has depth 0
    parent: dict[Ref, tuple[Ref, Any]] = field(default_factory=dict)
    links: list[Any] = field(default_factory=list)  # rows with the _WALK_COLS columns
    # items found but left out because the walk reached max_nodes: ref -> (via, rel). The walk
    # reads the newest links first, so the oldest items are the ones left out.
    skipped: dict[Ref, tuple[Ref, str]] = field(default_factory=dict)

    @property
    def truncated(self) -> int:
        """How many items were left out (at least: the walk does not go on from them)."""
        return len(self.skipped)

    def path(self, ref: Ref) -> list[Ref]:
        """start ... ref along the BFS tree."""
        out = [ref]
        while out[-1] in self.parent:
            out.append(self.parent[out[-1]][0])
        return list(reversed(out))


# The columns a walk reads. Plain rows (not Link objects) keep walks of thousands of links
# fast; they have the same attribute names (link.id, link.src_type, link.stance ...).
_WALK_COLS = (
    Link.id,
    Link.project_id,
    Link.src_type,
    Link.src_id,
    Link.rel,
    Link.dst_type,
    Link.dst_id,
    Link.note,
    Link.stance,
    Link.created_by_user_id,
    Link.created_by_agent_id,
    Link.created_at,
)


def _links_at(
    db: Session,
    project_id: str | None,
    frontier: list[Ref],
    end: str,
    rels: tuple[str, ...],
) -> list[Any]:
    """Links whose `end` ("src" or "dst") is one of `frontier`: one indexed query per type
    (and per 400 ids), on (src_type, src_id, rel) or (dst_type, dst_id, rel). Read-only rows
    with the columns of _WALK_COLS (not Link objects: change links through their id).
    Newest first: when a caller stops at a cap, the newest links (the ones people care about)
    are kept."""
    by_type: dict[str, list[str]] = {}
    for r in frontier:
        by_type.setdefault(r.type, []).append(r.id)
    out: list[Any] = []
    t_col = Link.src_type if end == "src" else Link.dst_type
    i_col = Link.src_id if end == "src" else Link.dst_id
    for t, ids in by_type.items():
        for i in range(0, len(ids), _IN_CHUNK):
            stmt = select(*_WALK_COLS).where(t_col == t, i_col.in_(ids[i : i + _IN_CHUNK]))
            stmt = stmt.where(Link.rel.in_(rels))
            if project_id is not None:
                stmt = stmt.where(Link.project_id == project_id)
            out.extend(db.execute(stmt.order_by(Link.created_at.desc(), Link.id.desc())))
    return out


def walk(
    db: Session,
    start: Ref | tuple[str, str],
    direction: str = "up",
    depth: int = 4,
    project_id: str | None = None,
    max_nodes: int = MAX_WALK_NODES,
) -> Walk:
    """Walk up (what `start` rests on) or down (what rests on `start`) for `depth` hops,
    level by level with indexed queries (a few queries per level, never the whole project).
    For an issue, the down walk starts at the items it `affects` (depth 1)."""
    if direction not in ("up", "down"):
        raise ValueError("direction must be up or down")
    start = Ref(*start)
    w = Walk(start, direction)
    w.depth[start] = 0
    depth = max(0, min(int(depth), MAX_TRACE_DEPTH))
    frontier = [start]
    if direction == "down" and start.type == "issue" and depth >= 1:
        frontier = []
        for link in _links_at(db, project_id, [start], "src", ("affects",)):
            r = Ref(link.dst_type, link.dst_id)
            w.links.append(link)
            if r not in w.depth:
                w.depth[r] = 1
                w.parent[r] = (start, link)
                frontier.append(r)
        level = 1
    else:
        level = 0
    seen_links = {link.id for link in w.links}
    while frontier and level < depth:
        level += 1
        nxt: list[Ref] = []
        if direction == "up":
            found = _links_at(db, project_id, frontier, "src", UP_RELS)
        else:
            found = _links_at(db, project_id, frontier, "dst", DOWN_RELS)
        for link in found:
            if not is_rest_link(link.src_type, link.rel, link.dst_type):
                continue
            here, there = (
                (Ref(link.src_type, link.src_id), Ref(link.dst_type, link.dst_id))
                if direction == "up"
                else (Ref(link.dst_type, link.dst_id), Ref(link.src_type, link.src_id))
            )
            if there not in w.depth:
                if len(w.depth) >= max_nodes:
                    w.skipped.setdefault(there, (here, link.rel))
                    continue
                w.depth[there] = level
                w.parent[there] = (here, link)
                nxt.append(there)
            if link.id not in seen_links:
                seen_links.add(link.id)
                w.links.append(link)
        frontier = nxt
    return w


def trace(
    db: Session,
    ref: Ref | tuple[str, str],
    direction: str = "up",
    depth: int = 4,
    project: Project | None = None,
) -> list[ImpactItem]:
    """What `ref` rests on (direction="up") or what rests on it ("down"), as ImpactItems
    (depth, path from `ref`, the rel that brought each item in). With `project`, titles and
    URLs are filled and links to deleted items are left out. Sorted by depth, then title.
    trace(ref, "down", MAX_TRACE_DEPTH) covers everything impact(ref) returns."""
    from cairn.entities import resolve_many

    w = walk(db, ref, direction, depth, project.id if project is not None else None)
    items: dict[Ref, ImpactItem] = {}
    for r, d in w.depth.items():
        if r == w.start:
            continue
        items[r] = ImpactItem(r, "", d, w.path(r), w.parent[r][1].rel)
    if project is not None:
        infos = resolve_many(db, project, [tuple(r) for r in items])
        for r, item in list(items.items()):
            info = infos.get((r.type, r.id))
            if info is None:
                del items[r]
                continue
            item.title, item.url = info.title, info.url
    return sorted(items.values(), key=lambda i: (i.depth, i.title))


OPEN_ISSUE_STATUSES = ("open", "confirmed")

# How far up the lineage the issue walk goes (PLAN A8). Real chains are 3-6 links long.
MAX_IMPACT_DEPTH = 20
# Refs per walk query. SQLite allows at most 500 terms in a compound SELECT (the seed rows).
_WALK_CHUNK = 200
# Links that mean "made from": followed from the newer item to the older one.
LINEAGE_RELS = ("derived_from", "produced_by")

IssueImpactMap = dict[Ref, list[tuple[str, int, Ref]]]


def open_issue_impact(
    db: Session, project_id: str, refs: Iterable[Ref | tuple[str, str]] | None = None
) -> IssueImpactMap:
    """What the unresolved issues of a project may break, for warnings on pages and in writes.
    Pass `refs` to look only at those items (fast). See issue_impact."""
    return issue_impact(db, project_id, refs=refs)


def issue_impact(
    db: Session,
    project_id: str,
    statuses: tuple[str, ...] = OPEN_ISSUE_STATUSES,
    issue_ids: list[str] | None = None,
    refs: Iterable[Ref | tuple[str, str]] | None = None,
) -> IssueImpactMap:
    """What the issues with these statuses (default: unresolved) may break. `issue_ids` limits
    it to some issues.

    Returns {entity: [(issue_id, depth, via)]}: depth 0 means the issue affects the entity
    itself; `via` is the entity the issue affects directly. Lineage (derived_from, produced_by)
    and result evidence count, plain wikilink mentions do not. An issue on a pointer also counts
    for the dataset or run that owns the pointer.

    With `refs` (PLAN A8, the normal case) only those entities are looked at: one recursive
    query walks up from them (to their inputs, the data their inputs were made from, a result's
    evidence ...) and joins the `affects` links of matching issues. Each issue appears once per
    entity, with the nearest `via`. Without `refs` the whole project is walked down from every
    issue (slow on big projects; kept for callers that need the full map).
    """
    if refs is None:
        return _project_issue_impact(db, project_id, statuses, issue_ids)
    if issue_ids is not None and not issue_ids:
        return {}
    wanted = list(dict.fromkeys(Ref(*r) for r in refs))
    best: dict[tuple[Ref, str], tuple[int, Ref]] = {}
    for i in range(0, len(wanted), _WALK_CHUNK):
        rows = db.execute(_walk_query(project_id, wanted[i : i + _WALK_CHUNK], statuses, issue_ids))
        for start_type, start_id, issue_id, depth, via_type, via_id in rows:
            key = (Ref(start_type, start_id), issue_id)
            hit = (int(depth), Ref(via_type, via_id))
            if key not in best or hit < best[key]:
                best[key] = hit
    out: IssueImpactMap = {}
    for (start, issue_id), (depth, via) in sorted(best.items(), key=lambda kv: kv[1]):
        out.setdefault(start, []).append((issue_id, depth, via))
    return out


def _walk_query(
    project_id: str,
    starts: list[Ref],
    statuses: tuple[str, ...],
    issue_ids: list[str] | None,
) -> Any:
    """One SQL statement (SQLite and Postgres): walk up from `starts` and return
    (start_type, start_id, issue_id, depth, via_type, via_id) for every matching issue that
    affects a node on the way. Text columns are cast to plain VARCHAR so the recursive and the
    first part of the CTE have the same types on Postgres."""
    from cairn.models.data import Issue, Pointer

    def txt(value: Any) -> Any:
        return cast(value, String)

    seed = union_all(
        *[
            select(
                txt(literal(r.type)).label("start_type"),
                txt(literal(r.id)).label("start_id"),
                txt(literal(r.type)).label("node_type"),
                txt(literal(r.id)).label("node_id"),
            )
            for r in starts
        ]
    ).cte("impact_seed")
    # an issue on a pointer also counts for the dataset or run that owns it
    owned = select(
        seed.c.start_type,
        seed.c.start_id,
        txt(literal("pointer")),
        txt(Pointer.id),
    ).join(
        Pointer,
        and_(Pointer.owner_type == seed.c.node_type, Pointer.owner_id == seed.c.node_id),
    )
    anchor = union_all(
        select(seed.c.start_type, seed.c.start_id, seed.c.node_type, seed.c.node_id), owned
    ).subquery("impact_anchor")
    up = select(
        anchor.c.start_type,
        anchor.c.start_id,
        anchor.c.node_type,
        anchor.c.node_id,
        literal(0, Integer).label("depth"),
    ).cte("impact_up", recursive=True)
    step = aliased(Link, name="lineage")
    up = up.union(
        select(
            up.c.start_type,
            up.c.start_id,
            txt(step.dst_type),
            txt(step.dst_id),
            up.c.depth + 1,
        )
        .join(step, and_(step.src_type == up.c.node_type, step.src_id == up.c.node_id))
        .where(
            up.c.depth < MAX_IMPACT_DEPTH,
            or_(
                step.rel.in_(LINEAGE_RELS),
                and_(step.rel == "evidence", step.src_type == "finding"),
            ),
        )
    )
    hit = aliased(Link, name="affects")
    stmt = (
        select(
            up.c.start_type,
            up.c.start_id,
            hit.src_id,
            up.c.depth,
            up.c.node_type,
            up.c.node_id,
        )
        .join(
            hit,
            and_(
                hit.dst_type == up.c.node_type,
                hit.dst_id == up.c.node_id,
                hit.rel == "affects",
                hit.src_type == "issue",
            ),
        )
        .join(Issue, Issue.id == hit.src_id)
        .where(Issue.project_id == project_id, Issue.status.in_(statuses))
    )
    if issue_ids is not None:
        stmt = stmt.where(Issue.id.in_(issue_ids))
    return stmt


def _project_issue_impact(
    db: Session,
    project_id: str,
    statuses: tuple[str, ...],
    issue_ids: list[str] | None,
) -> IssueImpactMap:
    """The full map for a project: walk down from every matching issue (see issue_impact)."""
    from cairn.models.data import Issue, Pointer

    out: IssueImpactMap = {}
    stmt = select(Issue.id).where(Issue.project_id == project_id, Issue.status.in_(statuses))
    if issue_ids is not None:
        if not issue_ids:
            return out
        stmt = stmt.where(Issue.id.in_(issue_ids))
    for issue_id in list(db.scalars(stmt.order_by(Issue.number))):
        for item in impact(db, Ref("issue", issue_id)):
            if item.via == "mentions" or len(item.path) < 2:
                continue
            out.setdefault(item.ref, []).append((issue_id, item.depth - 1, item.path[1]))
    pointer_ids = [r.id for r in out if r.type == "pointer"]
    if pointer_ids:
        for pid, owner_type, owner_id in db.execute(
            select(Pointer.id, Pointer.owner_type, Pointer.owner_id).where(
                Pointer.id.in_(pointer_ids)
            )
        ):
            owner = Ref(owner_type, owner_id)
            for issue_id, depth, via in out[Ref("pointer", pid)]:
                out.setdefault(owner, []).append((issue_id, depth, via))
    return out
