"""Typed links between entities, and the impact graph service (SPEC section 3)."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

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
) -> Link:
    """Create a link src -rel-> dst (idempotent: returns the existing link if present).

    Records a `link.added` event unless record=False (use that when the caller already
    records an event that describes the link, e.g. "step.logged" with inputs/outputs).
    Does not check that the entities exist; the API endpoint does that.
    """
    src, dst = Ref(*src), Ref(*dst)
    if rel not in RELS:
        raise LinkError(f"Unknown rel {rel!r}")
    if src.type not in ENTITY_TYPES or dst.type not in ENTITY_TYPES:
        raise LinkError("Unknown entity type")
    if src == dst:
        raise LinkError("An entity cannot link to itself")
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
        return existing
    link = Link(
        project_id=project_id,
        src_type=src.type,
        src_id=src.id,
        rel=rel,
        dst_type=dst.type,
        dst_id=dst.id,
        note=note or "",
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
}


def _label(db: Session, project_id: str, ref: Ref) -> str:
    """'run "baseline-v2"' for event summaries; falls back to 'type:id' when not found."""
    from cairn.entities import entity_title, get_entity

    try:
        row = get_entity(db, project_id, ref.type, ref.id)
    except Exception:  # noqa: BLE001 - a summary must never break a write
        row = None
    if row is None:
        return str(ref)
    title = entity_title(ref.type, row)
    if len(title) > 60:
        title = title[:57] + "..."
    return f'{ref.type} "{title}"'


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
            f"Removed link {link.src_type}:{link.src_id} {link.rel} {link.dst_type}:{link.dst_id}",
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


OPEN_ISSUE_STATUSES = ("open", "confirmed")


def open_issue_impact(db: Session, project_id: str) -> dict[Ref, list[tuple[str, int, Ref]]]:
    """What the unresolved issues of a project may break, for warnings on pages and in writes.
    See issue_impact."""
    return issue_impact(db, project_id)


def issue_impact(
    db: Session,
    project_id: str,
    statuses: tuple[str, ...] = OPEN_ISSUE_STATUSES,
    issue_ids: list[str] | None = None,
) -> dict[Ref, list[tuple[str, int, Ref]]]:
    """What the issues with these statuses (default: unresolved) may break. `issue_ids` limits
    it to some issues.

    Returns {entity: [(issue_id, depth, via)]}: depth 0 means the issue affects the entity
    itself; `via` is the entity the issue affects directly. Lineage (derived_from, produced_by)
    and result evidence count, plain wikilink mentions do not. An issue on a pointer also counts
    for the dataset or run that owns the pointer.
    """
    from cairn.models.data import Issue, Pointer

    out: dict[Ref, list[tuple[str, int, Ref]]] = {}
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
