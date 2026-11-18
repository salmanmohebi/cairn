"""Entity registry and resolver: (entity_type, key) -> row, title and frontend URL.

Every entity type in SPEC section 3 is registered here (core owns this file). A module that needs a
different title or URL calls `register_entity(...)` from its own code to override the default.

Keys: the entity id; for types with a per-project `number` (issue, task, decision, idea, thread)
also the number ("12"); for types with a `slug` (dataset, doc) also the slug; for doc also the exact
title (case-insensitive, used by `[[Title]]` wikilinks).

Frontend URLs follow web/src/routes.tsx (all under /p/{project_slug}).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cairn.enums import ENTITY_TYPES
from cairn.models import (
    Annotation,
    Attachment,
    Board,
    BoardNote,
    Comment,
    Dataset,
    Decision,
    Doc,
    Finding,
    Idea,
    Issue,
    Location,
    Meeting,
    Paper,
    Pointer,
    Post,
    Project,
    Run,
    Step,
    Suggestion,
    Task,
    Thread,
)

TitleFn = Callable[[Any], str]
UrlFn = Callable[[Session | None, str, Any], str]  # (db, project_slug, row) -> path


@dataclass
class EntityKind:
    type: str
    model: Any
    title: TitleFn
    url: UrlFn


REGISTRY: dict[str, EntityKind] = {}


def register_entity(entity_type: str, model: Any, title: TitleFn, url: UrlFn) -> None:
    """Register (or override) how an entity type is found, titled and linked."""
    REGISTRY[entity_type] = EntityKind(entity_type, model, title, url)


def _short(text: str | None, n: int = 80) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _base(slug: str) -> str:
    return f"/p/{slug}"


def _target_url(
    db: Session | None, slug: str, ttype: str | None, tid: str | None, tab: str = ""
) -> str:
    """URL of the entity a comment/annotation/attachment/pointer belongs to (+ ?tab=...)."""
    kind = REGISTRY.get(ttype or "")
    if (
        db is None
        or kind is None
        or not tid
        or ttype in ("pointer", "annotation", "comment", "attachment")
    ):
        return _base(slug)
    target = db.get(kind.model, tid)
    if target is None:
        return _base(slug)
    url = kind.url(db, slug, target)
    return f"{url}?tab={tab}" if tab and "?" not in url and "#" not in url else url


def _simple(path: str, key: str = "id") -> UrlFn:
    return lambda _db, slug, row: f"{_base(slug)}/{path}/{getattr(row, key)}"


def _thread_of_post(db: Session | None, slug: str, row: Post) -> str:
    thread = db.get(Thread, row.thread_id) if db is not None else None
    if thread is None:
        return f"{_base(slug)}/discussions"
    return f"{_base(slug)}/discussions/{thread.number}#post-{row.id}"


def _meeting_title(row: Meeting) -> str:
    return row.title or f"Meeting {row.date.isoformat() if row.date else ''}".strip()


register_entity("project", Project, lambda r: r.name, lambda _db, slug, _r: _base(slug))
register_entity(
    "location", Location, lambda r: r.name, lambda _db, slug, _r: f"{_base(slug)}/locations"
)
register_entity("dataset", Dataset, lambda r: r.name, _simple("datasets"))
register_entity(
    "pointer",
    Pointer,
    lambda r: r.path,
    lambda db, slug, r: _target_url(db, slug, r.owner_type, r.owner_id, "pointers"),
)
register_entity("issue", Issue, lambda r: f"#{r.number} {r.title}", _simple("issues", "number"))
register_entity(
    "annotation",
    Annotation,
    lambda r: r.label or _short(r.body, 60) or "Annotation",
    lambda db, slug, r: _target_url(db, slug, r.target_type, r.target_id, "annotations"),
)
register_entity("step", Step, lambda r: r.title, _simple("steps"))
register_entity("run", Run, lambda r: r.name, _simple("runs"))
register_entity("finding", Finding, lambda r: r.title, _simple("results"))  # shown as "Result"
register_entity(
    "decision", Decision, lambda r: f"D{r.number} {r.title}", _simple("decisions", "number")
)
register_entity("task", Task, lambda r: f"#{r.number} {r.title}", _simple("tasks", "number"))
register_entity("meeting", Meeting, _meeting_title, _simple("meetings"))
register_entity("doc", Doc, lambda r: r.title, _simple("docs"))
register_entity(
    "comment",
    Comment,
    lambda r: _short(r.body, 60) or "Comment",
    lambda db, slug, r: _target_url(db, slug, r.target_type, r.target_id, "comments"),
)
register_entity("paper", Paper, lambda r: r.title, _simple("literature"))
register_entity(
    "suggestion",
    Suggestion,
    lambda r: r.title,
    lambda _db, slug, _r: f"{_base(slug)}/literature/suggestions",
)
register_entity("idea", Idea, lambda r: f"#{r.number} {r.title}", _simple("ideas", "number"))
register_entity("board", Board, lambda r: r.title, _simple("boards"))
register_entity(
    "note",
    BoardNote,
    lambda r: _short(r.text, 60) or "Note",
    lambda _db, slug, r: f"{_base(slug)}/boards/{r.board_id}?note={r.id}",
)
register_entity(
    "thread", Thread, lambda r: f"#{r.number} {r.title}", _simple("discussions", "number")
)
register_entity("post", Post, lambda r: _short(r.body, 60) or "Post", _thread_of_post)
register_entity(
    "attachment",
    Attachment,
    lambda r: r.caption or r.filename,
    lambda db, slug, r: _target_url(db, slug, r.target_type, r.target_id),
)

assert set(REGISTRY) == set(ENTITY_TYPES), set(ENTITY_TYPES) ^ set(REGISTRY)

# Backwards-compatible view: entity_type -> model class.
MODELS: dict[str, Any] = {t: k.model for t, k in REGISTRY.items()}


@dataclass
class EntityInfo:
    type: str
    id: str
    title: str
    url: str
    status: str | None = None
    number: int | None = None
    stage: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def entity_title(entity_type: str, row: Any) -> str:
    kind = REGISTRY.get(entity_type)
    if kind is None:
        return getattr(row, "title", None) or getattr(row, "name", None) or row.id
    return kind.title(row) or row.id


def entity_url(db: Session | None, slug: str, entity_type: str, row: Any) -> str:
    """Frontend path for an entity (see web/src/routes.tsx)."""
    kind = REGISTRY.get(entity_type)
    return kind.url(db, slug, row) if kind else _base(slug)


def get_entity(db: Session, project_id: str, entity_type: str, key: str) -> Any | None:
    """Find the row for (type, key) inside a project. None if not found or unknown type."""
    kind = REGISTRY.get(entity_type)
    if kind is None or not key:
        return None
    model = kind.model
    if model is Project:
        row = db.get(Project, key)
        return row if row is not None and row.id == project_id else None
    base = select(model).where(model.project_id == project_id)
    if key.isdigit() and hasattr(model, "number"):
        return db.scalar(base.where(model.number == int(key)))
    row = db.scalar(base.where(model.id == key))
    if row is None and hasattr(model, "slug"):
        row = db.scalar(base.where(model.slug == key))
    if row is None and model is Doc:
        row = db.scalar(base.where(func.lower(Doc.title) == key.lower()))
    if row is None and model is Run:
        # runs have no slug; their name is the natural key ("run:baseline-01", as the CLI docs say)
        row = db.scalar(base.where(Run.name == key).order_by(Run.created_at).limit(1))
    return row


def info_for(db: Session | None, slug: str, entity_type: str, row: Any) -> EntityInfo:
    status = getattr(row, "status", None)
    return EntityInfo(
        type=entity_type,
        id=row.id,
        title=entity_title(entity_type, row),
        url=entity_url(db, slug, entity_type, row),
        status=status if isinstance(status, str) else None,
        number=getattr(row, "number", None),
        stage=getattr(row, "stage", None),
    )


def resolve(db: Session, project: Project, entity_type: str, key: str) -> EntityInfo | None:
    """Resolve any ref to {type, id, title, url, status, number, stage}."""
    row = get_entity(db, project.id, entity_type, key)
    return info_for(db, project.slug, entity_type, row) if row is not None else None


def resolve_many(
    db: Session, project: Project, refs: list[tuple[str, str]]
) -> dict[tuple[str, str], EntityInfo]:
    """Resolve many (type, id) refs with one query per type. Missing refs are left out."""
    by_type: dict[str, set[str]] = defaultdict(set)
    for t, i in refs:
        if t in REGISTRY:
            by_type[t].add(i)
    out: dict[tuple[str, str], EntityInfo] = {}
    for t, ids in by_type.items():
        model = REGISTRY[t].model
        stmt = select(model).where(model.id.in_(ids))
        if model is Project:
            # never resolve another project's name (that would leak private project titles)
            stmt = stmt.where(Project.id == project.id)
        else:
            stmt = stmt.where(model.project_id == project.id)
        for row in db.scalars(stmt):
            out[(t, row.id)] = info_for(db, project.slug, t, row)
    return out


def exists(db: Session, project_id: str, entity_type: str, entity_id: str) -> bool:
    return get_entity(db, project_id, entity_type, entity_id) is not None
