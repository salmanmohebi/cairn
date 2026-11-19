"""Module A (data): locations, datasets, pointers, issues, annotations.

Registered in cairn/app.py with prefix "/api/projects/{slug}".

Routes:
  GET    /locations?q=&kind=                 list (with pointer counts)
  POST   /locations                          create (editor)
  GET    /locations/{key}                    key = id or name
  PATCH  /locations/{key}
  DELETE /locations/{key}                    pointers keep their path; their location is cleared
  GET    /datasets?q=&role=&status=          list (with pointer / issue / annotation counts)
  POST   /datasets
  GET    /datasets/{key}                     key = id or slug
  PATCH  /datasets/{key}
  DELETE /datasets/{key}                     also removes its pointers and annotations
  GET    /pointers?owner_type=&owner_id=&location_id=&status=&kind=&q=
  POST   /pointers
  POST   /pointers/bulk                      paste lines "path [kind]"
  POST   /pointers/check                     results from the pointer checker (cairn check)
  GET    /pointers/{id}
  PATCH  /pointers/{id}
  DELETE /pointers/{id}
  GET    /issues?status=&severity=&kind=&stage=&assignee=&affects_type=&affects_id=&q=
  POST   /issues                             report an issue (+ "affects" refs)
  GET    /issues/{key}                       key = number or id
  PATCH  /issues/{key}                       status workflow, workaround, assignee, ...
  DELETE /issues/{key}                       owner only (close it instead, normally)
  POST   /issues/{key}/affects               {type, id, note}
  DELETE /issues/{key}/affects/{link_id}
  GET    /annotations?target_type=&target_id=&include_pointers=
  POST   /annotations
  GET    /annotations/{id}
  PATCH  /annotations/{id}
  DELETE /annotations/{id}

Impact of an issue: core `GET /api/projects/{slug}/impact/issue/{number}`.
Pipeline of a dataset: core `GET /api/projects/{slug}/graph?focus=dataset:{id}&rels=...`.

Every write: permission check -> change -> record_event -> index_entity -> commit.
The service functions (create_location, create_dataset, add_pointer, bulk_add_pointers,
report_issue, update_issue, add_affects, annotate, apply_check_results, ...) do not commit, so
the MCP server, the CLI importers and other modules can reuse them.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import UTC
from typing import Any, get_args

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.orm import Session

from cairn import entities, search
from cairn.api.steps import TrailHealthOut, existing_by_client_key, known_issues, trail_health
from cairn.auth import Actor
from cairn.db import (
    PageParams,
    apply_text_filter,
    get_in_project,
    get_or_404,
    next_number,
    page_params,
    utcnow,
)
from cairn.enums import PointerKind
from cairn.events import record_event
from cairn.links import LinkError, Ref, add_link, remove_link, remove_links_of
from cairn.models.core import Link, Membership, Project, User
from cairn.models.data import Annotation, Dataset, Issue, Location, Pointer
from cairn.permissions import (
    ProjectContext,
    project_dep,
    visibility_for,
)
from cairn.redact import needs_redaction, redact_for
from cairn.schemas.core import EntityInfoOut, Page, UserRef
from cairn.schemas.data import (
    AffectsOut,
    AnnotationIn,
    AnnotationOut,
    AnnotationPatch,
    BulkLineError,
    CheckReportIn,
    CheckReportOut,
    CheckResultIn,
    DatasetIn,
    DatasetOut,
    DatasetPatch,
    IssueIn,
    IssueOut,
    IssuePatch,
    LocationIn,
    LocationOut,
    LocationPatch,
    LocationRef,
    PointerBulkIn,
    PointerBulkOut,
    PointerIn,
    PointerOut,
    PointerPatch,
    RefIn,
    SimilarIssueOut,
)
from cairn.wikilinks import sync_mentions_safe

router = APIRouter(tags=["data"])

POINTER_KINDS: tuple[str, ...] = get_args(PointerKind)
OPEN_ISSUE = ("open", "confirmed")
RESOLVED_ISSUE = ("fixed", "wontfix", "closed")
MAX_BULK_LINES = 5000


def _split(value: str | None) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


def _short(text: str, n: int = 80) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


# =========================================================================== locations


def _location_by_key(db: Session, project_id: str, key: str) -> Location | None:
    base = select(Location).where(Location.project_id == project_id)
    return db.scalar(base.where(Location.id == key)) or db.scalar(base.where(Location.name == key))


def get_location_or_404(db: Session, project_id: str, key: str) -> Location:
    row = _location_by_key(db, project_id, key)
    if row is None:
        raise HTTPException(404, "Location not found")
    return row


def _index_location(db: Session, loc: Location) -> None:
    # the root and the access note are internal (PLAN A7): search snippets can reach people
    # outside the team, so only the kind and the variable name are indexed
    body = "\n".join(x for x in (loc.kind, loc.env_var) if x)
    search.index_entity(db, loc.project_id, "location", loc.id, loc.name, body)


def _check_location_name(
    db: Session, project_id: str, name: str, exclude: str | None = None
) -> None:
    stmt = select(Location.id).where(Location.project_id == project_id, Location.name == name)
    if exclude:
        stmt = stmt.where(Location.id != exclude)
    if db.scalar(stmt) is not None:
        raise HTTPException(409, f'A location named "{name}" already exists')


def create_location(db: Session, project: Project, actor: Actor, data: LocationIn) -> Location:
    _check_location_name(db, project.id, data.name)
    loc = Location(project_id=project.id, **data.model_dump(), **actor.creator_fields())
    db.add(loc)
    db.flush()
    record_event(
        db,
        project.id,
        actor,
        "location.created",
        "location",
        loc.id,
        f'Added location "{loc.name}"',
        {"name": loc.name, "kind": loc.kind},
        stage="data",
    )
    _index_location(db, loc)
    return loc


def location_out(db: Session, loc: Location, count: int | None = None) -> LocationOut:
    if count is None:
        count = (
            db.scalar(
                select(func.count()).select_from(Pointer).where(Pointer.location_id == loc.id)
            )
            or 0
        )
    out = LocationOut.model_validate(loc)
    out.pointer_count = count
    return out


@router.get("/locations", response_model=Page[LocationOut])
def list_locations(
    kind: str | None = Query(None, description="comma-separated location kinds"),
    page: PageParams = Depends(page_params),
    ctx: ProjectContext = Depends(project_dep("viewer", "data")),
) -> Page[LocationOut]:
    db = ctx.db
    stmt = select(Location).where(Location.project_id == ctx.project.id)
    if kinds := _split(kind):
        stmt = stmt.where(Location.kind.in_(kinds))
    if needs_redaction(ctx.actor, role=ctx.role):  # outsiders cannot probe hidden paths
        stmt = apply_text_filter(stmt, page.q, Location.name)
    else:
        stmt = apply_text_filter(stmt, page.q, Location.name, Location.root, Location.access_note)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(db.scalars(stmt.order_by(Location.name).limit(page.limit).offset(page.offset)))
    counts = dict(
        db.execute(
            select(Pointer.location_id, func.count())
            .where(Pointer.location_id.in_([r.id for r in rows]))
            .group_by(Pointer.location_id)
        ).all()
    )
    items = [location_out(db, r, counts.get(r.id, 0)) for r in rows]
    return Page(items=redact_for(ctx.actor, items, "location", role=ctx.role), total=total)


@router.post("/locations", response_model=LocationOut, status_code=201)
def post_location(
    body: LocationIn, ctx: ProjectContext = Depends(project_dep("editor", "data"))
) -> LocationOut:
    loc = create_location(ctx.db, ctx.project, ctx.actor, body)
    ctx.db.commit()
    return location_out(ctx.db, loc, 0)


@router.get("/locations/{key}", response_model=LocationOut)
def get_location(
    key: str, ctx: ProjectContext = Depends(project_dep("viewer", "data"))
) -> LocationOut:
    out = location_out(ctx.db, get_location_or_404(ctx.db, ctx.project.id, key))
    return redact_for(ctx.actor, out, "location", role=ctx.role)


@router.patch("/locations/{key}", response_model=LocationOut)
def patch_location(
    key: str, body: LocationPatch, ctx: ProjectContext = Depends(project_dep("editor", "data"))
) -> LocationOut:
    db = ctx.db
    loc = get_location_or_404(db, ctx.project.id, key)
    changes = body.model_dump(exclude_unset=True)
    for k in ("name", "kind", "root", "env_var", "access_note"):
        if k in changes and changes[k] is None:
            changes.pop(k)
    if "name" in changes:
        changes["name"] = changes["name"].strip()
        if not changes["name"]:
            raise HTTPException(422, "Name cannot be empty")
        _check_location_name(db, ctx.project.id, changes["name"], exclude=loc.id)
    changed = [k for k, v in changes.items() if getattr(loc, k) != v]
    for k in changed:
        setattr(loc, k, changes[k])
    if changed:
        db.flush()
        record_event(
            db,
            ctx.project.id,
            ctx.actor,
            "location.updated",
            "location",
            loc.id,
            f'Updated location "{loc.name}" ({", ".join(changed)})',
            {"changes": changed},
            stage="data",
        )
        _index_location(db, loc)
        db.commit()
    return location_out(db, loc)


@router.delete("/locations/{key}", status_code=204)
def delete_location(key: str, ctx: ProjectContext = Depends(project_dep("editor", "data"))) -> None:
    db = ctx.db
    loc = get_location_or_404(db, ctx.project.id, key)
    n = db.execute(
        update(Pointer).where(Pointer.location_id == loc.id).values(location_id=None)
    ).rowcount
    record_event(
        db,
        ctx.project.id,
        ctx.actor,
        "location.deleted",
        "location",
        loc.id,
        f'Removed location "{loc.name}"',
        {"name": loc.name, "pointers_detached": n},
        stage="data",
    )
    remove_links_of(db, Ref("location", loc.id))
    search.remove_entity(db, "location", loc.id)
    db.delete(loc)
    db.commit()


# =========================================================================== datasets


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9._-]+", "-", text.lower()).strip("-._")[:80].strip("-._")
    return slug or "dataset"


def unique_dataset_slug(db: Session, project_id: str, base: str, exclude: str | None = None) -> str:
    slug, n = base, 2
    while True:
        stmt = select(Dataset.id).where(Dataset.project_id == project_id, Dataset.slug == slug)
        if exclude:
            stmt = stmt.where(Dataset.id != exclude)
        if db.scalar(stmt) is None:
            return slug
        slug = f"{base}-{n}"
        n += 1


def _card_text(card: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in ("summary", "known_limitations", "citation", "format"):
        if isinstance(card.get(key), str):
            parts.append(card[key])
    for v in card.get("variables") or []:
        if isinstance(v, dict):
            parts.append(" ".join(str(v.get(k, "")) for k in ("name", "description", "units")))
    kws = card.get("keywords")
    if isinstance(kws, list):
        parts.append(" ".join(str(k) for k in kws))
    return "\n".join(p for p in parts if p)


def _index_dataset(db: Session, ds: Dataset) -> None:
    body = "\n".join(x for x in (ds.slug, ds.description, _card_text(ds.card or {})) if x)
    search.index_entity(db, ds.project_id, "dataset", ds.id, ds.name, body)


def get_dataset_or_404(db: Session, project_id: str, key: str) -> Dataset:
    return get_or_404(db, Dataset, project_id, key, "Dataset")


def create_dataset(db: Session, project: Project, actor: Actor, data: DatasetIn) -> Dataset:
    fields = data.model_dump(exclude={"slug", "card"})
    if data.slug:
        if (
            db.scalar(
                select(Dataset.id).where(
                    Dataset.project_id == project.id, Dataset.slug == data.slug
                )
            )
            is not None
        ):
            raise HTTPException(409, f'A dataset with slug "{data.slug}" already exists')
        slug = data.slug
    else:
        slug = unique_dataset_slug(db, project.id, slugify(data.name))
    ds = Dataset(
        project_id=project.id,
        slug=slug,
        card=data.card.model_dump(exclude_defaults=True),
        **fields,
        **actor.creator_fields(),
    )
    db.add(ds)
    db.flush()
    record_event(
        db,
        project.id,
        actor,
        "dataset.created",
        "dataset",
        ds.id,
        f'Added dataset "{ds.name}"',
        {
            "name": ds.name,
            "slug": ds.slug,
            "role": ds.role,
            "description": ds.description,
            **sync_mentions_safe(db, project.id, actor, ("dataset", ds.id), ds.description),
        },
        stage="data",
    )
    _index_dataset(db, ds)
    return ds


def _dataset_counts(db: Session, project_id: str, ids: list[str]) -> dict[str, dict[str, Any]]:
    """Per dataset: pointer count, pointer status counts, open issues, annotations."""
    out: dict[str, dict[str, Any]] = {
        i: {"pointers": 0, "status": {}, "issues": 0, "annotations": 0, "open_issues": []}
        for i in ids
    }
    if not ids:
        return out
    for owner_id, status, n in db.execute(
        select(Pointer.owner_id, Pointer.status, func.count())
        .where(Pointer.owner_type == "dataset", Pointer.owner_id.in_(ids))
        .group_by(Pointer.owner_id, Pointer.status)
    ):
        out[owner_id]["pointers"] += n
        out[owner_id]["status"][status] = n
    for target_id, n in db.execute(
        select(Annotation.target_id, func.count())
        .where(Annotation.target_type == "dataset", Annotation.target_id.in_(ids))
        .group_by(Annotation.target_id)
    ):
        out[target_id]["annotations"] = n
    # open issues that affect the dataset or one of its pointers
    pointer_owner = dict(
        db.execute(
            select(Pointer.id, Pointer.owner_id).where(
                Pointer.owner_type == "dataset", Pointer.owner_id.in_(ids)
            )
        ).all()
    )
    rows = db.execute(
        select(Link.src_id, Link.dst_type, Link.dst_id)
        .join(Issue, Issue.id == Link.src_id)
        .where(
            Link.project_id == project_id,
            Link.src_type == "issue",
            Link.rel == "affects",
            Issue.status.in_(OPEN_ISSUE),
            or_(
                and_(Link.dst_type == "dataset", Link.dst_id.in_(ids)),
                and_(Link.dst_type == "pointer", Link.dst_id.in_(list(pointer_owner))),
            ),
        )
    ).all()
    seen: dict[str, set[str]] = defaultdict(set)
    for issue_id, dst_type, dst_id in rows:
        ds_id = dst_id if dst_type == "dataset" else pointer_owner.get(dst_id)
        if ds_id:
            seen[ds_id].add(issue_id)
    # also issues upstream: a derived dataset made from buggy data shows the bug too
    project = db.get(Project, project_id)
    if project is not None:
        hits = known_issues(db, project, [Ref("dataset", i) for i in ids])
        for ref, found in hits.items():
            out[ref.id]["open_issues"] = found
            seen[ref.id] |= {h.issue.id for h in found}
    for ds_id, issues in seen.items():
        out[ds_id]["issues"] = len(issues)
    return out


def dataset_out(db: Session, ds: Dataset, counts: dict[str, Any] | None = None) -> DatasetOut:
    if counts is None:
        counts = _dataset_counts(db, ds.project_id, [ds.id])[ds.id]
    out = DatasetOut.model_validate(ds)
    out.card = ds.card or {}
    out.pointer_count = counts["pointers"]
    out.pointer_status = counts["status"]
    out.open_issue_count = counts["issues"]
    out.open_issues = counts.get("open_issues", [])
    out.annotation_count = counts["annotations"]
    return out


@router.get("/datasets", response_model=Page[DatasetOut])
def list_datasets(
    role: str | None = Query(None, description="comma-separated roles"),
    status: str | None = Query(None, description="comma-separated statuses"),
    sort: str = Query("name", pattern="^(name|new|updated)$"),
    page: PageParams = Depends(page_params),
    ctx: ProjectContext = Depends(project_dep("viewer", "data")),
) -> Page[DatasetOut]:
    db = ctx.db
    stmt = select(Dataset).where(Dataset.project_id == ctx.project.id)
    if roles := _split(role):
        stmt = stmt.where(Dataset.role.in_(roles))
    if statuses := _split(status):
        stmt = stmt.where(Dataset.status.in_(statuses))
    stmt = apply_text_filter(stmt, page.q, Dataset.name, Dataset.slug, Dataset.description)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    order = {
        "name": func.lower(Dataset.name),
        "new": Dataset.created_at.desc(),
        "updated": Dataset.updated_at.desc(),
    }[sort]
    rows = list(db.scalars(stmt.order_by(order).limit(page.limit).offset(page.offset)))
    counts = _dataset_counts(db, ctx.project.id, [r.id for r in rows])
    return Page(items=[dataset_out(db, r, counts[r.id]) for r in rows], total=total)


@router.post("/datasets", response_model=DatasetOut, status_code=201)
def post_dataset(
    body: DatasetIn, ctx: ProjectContext = Depends(project_dep("editor", "data"))
) -> DatasetOut:
    ds = create_dataset(ctx.db, ctx.project, ctx.actor, body)
    ctx.db.commit()
    return dataset_out(ctx.db, ds)


@router.get("/datasets/{key}", response_model=DatasetOut)
def get_dataset(
    key: str, ctx: ProjectContext = Depends(project_dep("viewer", "data"))
) -> DatasetOut:
    return dataset_out(ctx.db, get_dataset_or_404(ctx.db, ctx.project.id, key))


def update_dataset(
    db: Session, project: Project, actor: Actor, ds: Dataset, patch: DatasetPatch
) -> list[str]:
    changes = patch.model_dump(exclude_unset=True)
    changes = {k: v for k, v in changes.items() if v is not None}
    if "card" in changes:
        changes["card"] = patch.card.model_dump(exclude_defaults=True)  # type: ignore[union-attr]
    if "slug" in changes and changes["slug"] != ds.slug:
        if unique_dataset_slug(db, project.id, changes["slug"], exclude=ds.id) != changes["slug"]:
            raise HTTPException(409, f'A dataset with slug "{changes["slug"]}" already exists')
    changed = [k for k, v in changes.items() if getattr(ds, k) != v]
    old_status = ds.status
    for k in changed:
        setattr(ds, k, changes[k])
    if not changed:
        return []
    db.flush()
    kind = "dataset.updated"
    summary = f'Updated dataset "{ds.name}" ({", ".join(changed)})'
    if "status" in changed and ds.status == "deprecated":
        kind, summary = "dataset.deprecated", f'Marked dataset "{ds.name}" as deprecated'
    elif changed == ["card"]:
        kind, summary = "dataset.card_edited", f'Edited the card of dataset "{ds.name}"'
    payload: dict[str, Any] = {"changes": changed}
    if "status" in changed:
        payload["status"] = {"from": old_status, "to": ds.status}
    if "description" in changed:
        payload["description"] = ds.description
        payload.update(
            sync_mentions_safe(db, project.id, actor, ("dataset", ds.id), ds.description)
        )
    record_event(db, project.id, actor, kind, "dataset", ds.id, summary, payload, stage="data")
    _index_dataset(db, ds)
    return changed


@router.patch("/datasets/{key}", response_model=DatasetOut)
def patch_dataset(
    key: str, body: DatasetPatch, ctx: ProjectContext = Depends(project_dep("editor", "data"))
) -> DatasetOut:
    ds = get_dataset_or_404(ctx.db, ctx.project.id, key)
    if update_dataset(ctx.db, ctx.project, ctx.actor, ds, body):
        ctx.db.commit()
    return dataset_out(ctx.db, ds)


def _delete_annotations_on(db: Session, target_type: str, ids: list[str]) -> int:
    if not ids:
        return 0
    rows = list(
        db.scalars(
            select(Annotation).where(
                Annotation.target_type == target_type, Annotation.target_id.in_(ids)
            )
        )
    )
    for a in rows:
        remove_links_of(db, Ref("annotation", a.id))
        search.remove_entity(db, "annotation", a.id)
        db.delete(a)
    return len(rows)


@router.delete("/datasets/{key}", status_code=204)
def delete_dataset(key: str, ctx: ProjectContext = Depends(project_dep("editor", "data"))) -> None:
    db = ctx.db
    ds = get_dataset_or_404(db, ctx.project.id, key)
    pointers = list(
        db.scalars(
            select(Pointer).where(Pointer.owner_type == "dataset", Pointer.owner_id == ds.id)
        )
    )
    pids = [p.id for p in pointers]
    n_ann = _delete_annotations_on(db, "pointer", pids) + _delete_annotations_on(
        db, "dataset", [ds.id]
    )
    for p in pointers:
        remove_links_of(db, Ref("pointer", p.id))
        search.remove_entity(db, "pointer", p.id)
        db.delete(p)
    record_event(
        db,
        ctx.project.id,
        ctx.actor,
        "dataset.deleted",
        "dataset",
        ds.id,
        f'Removed dataset "{ds.name}"',
        {"name": ds.name, "slug": ds.slug, "pointers": len(pids), "annotations": n_ann},
        stage="data",
    )
    remove_links_of(db, Ref("dataset", ds.id))
    search.remove_entity(db, "dataset", ds.id)
    db.delete(ds)
    db.commit()


# =========================================================================== pointers


def full_path(loc: Location | None, path: str) -> str:
    """Location root + relative path. Absolute paths and URLs are returned as they are."""
    if loc is None or not loc.root or path.startswith("/") or "://" in path:
        return path
    if path.startswith("${"):
        return path
    rel = path[2:] if path.startswith("./") else path
    return f"{loc.root.rstrip('/')}/{rel}"


def pointers_out(db: Session, rows: list[Pointer]) -> list[PointerOut]:
    loc_ids = {p.location_id for p in rows if p.location_id}
    locs = (
        {loc.id: loc for loc in db.scalars(select(Location).where(Location.id.in_(loc_ids)))}
        if loc_ids
        else {}
    )
    out: list[PointerOut] = []
    for p in rows:
        loc = locs.get(p.location_id) if p.location_id else None
        item = PointerOut.model_validate(p)
        item.meta = p.meta or {}
        item.full_path = full_path(loc, p.path)
        if loc is not None:
            item.location = LocationRef(
                id=loc.id, name=loc.name, kind=loc.kind, root=loc.root, env_var=loc.env_var
            )
        out.append(item)
    return out


def _index_pointer(db: Session, p: Pointer) -> None:
    body = "\n".join(x for x in (p.kind, p.note, p.checksum) if x)
    search.index_entity(db, p.project_id, "pointer", p.id, p.path, body)


def _owner_or_404(db: Session, project_id: str, owner_type: str, owner_id: str) -> Any:
    row = entities.get_entity(db, project_id, owner_type, owner_id)
    if row is None:
        raise HTTPException(404, f"{owner_type.title()} not found")
    return row


def _location_id_or_404(db: Session, project_id: str, key: str | None) -> Location | None:
    if not key:
        return None
    loc = _location_by_key(db, project_id, key)
    if loc is None:
        raise HTTPException(404, "Location not found")
    return loc


def get_pointer_or_404(db: Session, project_id: str, pointer_id: str) -> Pointer:
    row = db.scalar(
        select(Pointer).where(Pointer.project_id == project_id, Pointer.id == pointer_id)
    )
    if row is None:
        raise HTTPException(404, "Pointer not found")
    return row


def add_pointer(db: Session, project: Project, actor: Actor, data: PointerIn) -> Pointer:
    owner = _owner_or_404(db, project.id, data.owner_type, data.owner_id)
    loc = _location_id_or_404(db, project.id, data.location_id)
    p = Pointer(
        project_id=project.id,
        **data.model_dump(exclude={"owner_id", "location_id"}),
        owner_id=owner.id,
        location_id=loc.id if loc else None,
        **actor.creator_fields(),
    )
    db.add(p)
    db.flush()
    title = entities.entity_title(data.owner_type, owner)
    record_event(
        db,
        project.id,
        actor,
        "pointer.added",
        "pointer",
        p.id,
        f"Added pointer {_short(p.path, 60)} to {data.owner_type} {title}",
        {
            "owner": f"{data.owner_type}:{owner.id}",
            "path": p.path,
            "kind": p.kind,
            "location": loc.name if loc else None,
        },
        stage="data",
    )
    _index_pointer(db, p)
    return p


def parse_pointer_lines(text: str, default_kind: str = "file") -> tuple[list, list]:
    """Parse pasted lines "path [kind]" -> ([(line_no, path, kind)], [BulkLineError])."""
    ok: list[tuple[int, str, str]] = []
    errors: list[BulkLineError] = []
    for n, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        path, kind = line, default_kind
        parts = line.rsplit(None, 1)
        if len(parts) == 2:
            last = parts[1]
            bracketed = last.startswith("[") and last.endswith("]")
            word = last.strip("[]").lower()
            if word in POINTER_KINDS:
                path, kind = parts[0].strip(), word
            elif bracketed:
                errors.append(
                    BulkLineError(
                        line=n,
                        text=_short(raw, 200),
                        error=f"Unknown kind {word!r}. Use one of: {', '.join(POINTER_KINDS)}",
                    )
                )
                continue
        if len(path) > 4000:
            errors.append(BulkLineError(line=n, text=_short(raw, 200), error="Path is too long"))
            continue
        ok.append((n, path, kind))
    return ok, errors


def bulk_add_pointers(
    db: Session, project: Project, actor: Actor, data: PointerBulkIn
) -> PointerBulkOut:
    owner = _owner_or_404(db, project.id, data.owner_type, data.owner_id)
    loc = _location_id_or_404(db, project.id, data.location_id)
    parsed, errors = parse_pointer_lines(data.lines, data.default_kind)
    if len(parsed) > MAX_BULK_LINES:
        raise HTTPException(422, f"Too many lines (at most {MAX_BULK_LINES} at once)")
    existing = set(
        db.scalars(
            select(Pointer.path).where(
                Pointer.owner_type == data.owner_type,
                Pointer.owner_id == owner.id,
                Pointer.location_id.is_(None) if loc is None else Pointer.location_id == loc.id,
            )
        )
    )
    created: list[Pointer] = []
    skipped: list[str] = []
    for _n, path, kind in parsed:
        if path in existing:
            skipped.append(path)
            continue
        existing.add(path)
        p = Pointer(
            project_id=project.id,
            owner_type=data.owner_type,
            owner_id=owner.id,
            location_id=loc.id if loc else None,
            path=path,
            kind=kind,
            **actor.creator_fields(),
        )
        db.add(p)
        created.append(p)
    db.flush()
    if created:
        title = entities.entity_title(data.owner_type, owner)
        record_event(
            db,
            project.id,
            actor,
            "pointer.bulk_added",
            data.owner_type,
            owner.id,
            f"Added {len(created)} pointer{'s' if len(created) != 1 else ''} to "
            f"{data.owner_type} {title}",
            {
                "count": len(created),
                "skipped": len(skipped),
                "location": loc.name if loc else None,
                "pointer_ids": [p.id for p in created[:200]],
                "kinds": dict(Counter(p.kind for p in created)),
            },
            stage="data",
        )
        for p in created:
            _index_pointer(db, p)
    return PointerBulkOut(created=pointers_out(db, created), skipped=skipped, errors=errors)


# Pointer meta keys written by cairn.checker. They are replaced, not merged, on each check.
CHECKER_META_KEYS = frozenset(
    {
        "mtime",
        "entries",
        "matches",
        "format",
        "zarr_format",
        "consolidated",
        "variables",
        "attrs",
        "columns",
        "num_rows",
        "checked_on",
        "dims",
        "shape",
        "dtype",
        "chunks",
        "crs",
        "bands",
        "bounds",
        "width",
        "height",
        "files",
        "error",
        "array",
    }
)


def _status_against_stored(p: Pointer, r: CheckResultIn) -> tuple[str, str | None]:
    """The status to store for a check result, and its note.

    The checker compares with the size and change time it was given (a fresh list online, but
    maybe an old pointers.json offline). Cairn holds the newest known values, so it compares
    again here: a result that says "ok" but whose size or change time differs from what Cairn
    stored becomes "changed"; a "changed" result that matches what Cairn stored (it already
    knows this change) becomes "ok". Without stored values the checker's status is kept.
    """
    if r.status not in ("ok", "changed"):
        return r.status, r.note
    notes: list[str] = []
    known = False
    new_size = r.size_bytes
    if p.size_bytes is not None and new_size is not None:
        known = True
        if int(p.size_bytes) != int(new_size):
            notes.append(f"size was {p.size_bytes}, now {new_size}")
    old_mtime = (p.meta or {}).get("mtime") if p.last_checked_at is not None else None
    new_mtime = (r.meta or {}).get("mtime")
    if old_mtime and new_mtime:
        known = True
        if str(old_mtime) != str(new_mtime):
            notes.append(f"modified {new_mtime} (was {old_mtime})")
    if not known:
        return r.status, r.note
    if notes:
        return "changed", "; ".join(notes)
    if r.status == "changed":
        return "ok", ""
    return r.status, r.note


def apply_check_results(
    db: Session, project: Project, actor: Actor, report: CheckReportIn
) -> CheckReportOut:
    """Store results from the pointer checker. One event per status change + one summary event."""
    ids = [r.id for r in report.results]
    rows = {
        p.id: p
        for p in db.scalars(
            select(Pointer).where(Pointer.project_id == project.id, Pointer.id.in_(ids))
        )
    }
    now = utcnow()
    updated, changed = 0, 0
    unknown: list[str] = []
    stale: list[str] = []
    statuses: Counter[str] = Counter()
    for r in report.results:
        p = rows.get(r.id)
        if p is None:
            unknown.append(r.id)
            continue
        checked_at = r.checked_at or now
        if checked_at.tzinfo is None:
            checked_at = checked_at.replace(tzinfo=UTC)
        if p.last_checked_at is not None and checked_at < p.last_checked_at:
            stale.append(r.id)  # a newer check is already stored
            continue
        old = p.status
        status, note = _status_against_stored(p, r)
        p.status = status
        p.last_checked_at = checked_at
        if r.size_bytes is not None:
            p.size_bytes = r.size_bytes
        if r.checksum is not None:
            p.checksum = r.checksum
        if r.meta is not None:
            # Keys the checker owns are replaced as a set (a stale "variables" must not survive
            # when a zarr store became a plain file); keys people wrote by hand are kept.
            kept = {k: v for k, v in (p.meta or {}).items() if k not in CHECKER_META_KEYS}
            p.meta = {**kept, **r.meta}
        if note is not None:
            p.note = note
        updated += 1
        statuses[status] += 1
        if old != status:
            changed += 1
            db.flush()
            record_event(
                db,
                project.id,
                actor,
                "pointer.status_changed",
                "pointer",
                p.id,
                f"Pointer {_short(p.path, 60)} is now {status.replace('_', ' ')} (was {old})",
                {"from": old, "to": status, "path": p.path, **({"note": note} if note else {})},
                stage="data",
            )
        _index_pointer(db, p)
    if updated:
        db.flush()
        record_event(
            db,
            project.id,
            actor,
            "pointer.checked",
            "project",
            project.id,
            f"Checked {updated} pointer{'s' if updated != 1 else ''}"
            + (f" ({changed} changed status)" if changed else ""),
            {"count": updated, "changed": changed, "statuses": dict(statuses)},
            stage="data",
        )
    return CheckReportOut(updated=updated, changed=changed, unknown_ids=unknown, stale_ids=stale)


@router.get("/pointers", response_model=Page[PointerOut])
def list_pointers(
    owner_type: str | None = None,
    owner_id: str | None = Query(None, description="id (or dataset slug)"),
    location_id: str | None = Query(None, description="location id or name"),
    status: str | None = Query(None, description="comma-separated statuses"),
    kind: str | None = Query(None, description="comma-separated kinds"),
    page: PageParams = Depends(page_params),
    ctx: ProjectContext = Depends(project_dep("viewer", "data")),
) -> Page[PointerOut]:
    db = ctx.db
    stmt = select(Pointer).where(Pointer.project_id == ctx.project.id)
    if owner_type:
        stmt = stmt.where(Pointer.owner_type == owner_type)
        if owner_id:
            owner = _owner_or_404(db, ctx.project.id, owner_type, owner_id)
            stmt = stmt.where(Pointer.owner_id == owner.id)
    elif owner_id:
        stmt = stmt.where(Pointer.owner_id == owner_id)
    if location_id:
        loc = _location_id_or_404(db, ctx.project.id, location_id)
        stmt = stmt.where(Pointer.location_id == loc.id)  # type: ignore[union-attr]
    if statuses := _split(status):
        stmt = stmt.where(Pointer.status.in_(statuses))
    if kinds := _split(kind):
        stmt = stmt.where(Pointer.kind.in_(kinds))
    stmt = apply_text_filter(stmt, page.q, Pointer.path, Pointer.note)
    vis = visibility_for(db, ctx.project, ctx.actor)
    if not vis.full:
        # a guest: only pointers of items shared with them
        rows = [r for r in db.scalars(stmt.order_by(Pointer.path)) if vis.allows("pointer", r.id)]
        items = pointers_out(db, rows[page.offset : page.offset + page.limit])
        return Page(items=redact_for(ctx.actor, items, "pointer", role=ctx.role), total=len(rows))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(db.scalars(stmt.order_by(Pointer.path).limit(page.limit).offset(page.offset)))
    items = pointers_out(db, rows)
    return Page(items=redact_for(ctx.actor, items, "pointer", role=ctx.role), total=total)


@router.post("/pointers", response_model=PointerOut, status_code=201)
def post_pointer(
    body: PointerIn, ctx: ProjectContext = Depends(project_dep("editor", "data"))
) -> PointerOut:
    p = add_pointer(ctx.db, ctx.project, ctx.actor, body)
    ctx.db.commit()
    return pointers_out(ctx.db, [p])[0]


@router.post("/pointers/bulk", response_model=PointerBulkOut, status_code=201)
def post_pointers_bulk(
    body: PointerBulkIn, ctx: ProjectContext = Depends(project_dep("editor", "data"))
) -> PointerBulkOut:
    out = bulk_add_pointers(ctx.db, ctx.project, ctx.actor, body)
    ctx.db.commit()
    return out


@router.post("/pointers/check", response_model=CheckReportOut)
def post_check_results(
    body: CheckReportIn, ctx: ProjectContext = Depends(project_dep("editor", "data"))
) -> CheckReportOut:
    out = apply_check_results(ctx.db, ctx.project, ctx.actor, body)
    ctx.db.commit()
    return out


@router.get("/pointers/{pointer_id}", response_model=PointerOut)
def get_pointer(
    pointer_id: str, ctx: ProjectContext = Depends(project_dep("viewer", "data"))
) -> PointerOut:
    out = pointers_out(ctx.db, [get_pointer_or_404(ctx.db, ctx.project.id, pointer_id)])[0]
    return redact_for(ctx.actor, out, "pointer", role=ctx.role)


@router.patch("/pointers/{pointer_id}", response_model=PointerOut)
def patch_pointer(
    pointer_id: str,
    body: PointerPatch,
    ctx: ProjectContext = Depends(project_dep("editor", "data")),
) -> PointerOut:
    db = ctx.db
    p = get_pointer_or_404(db, ctx.project.id, pointer_id)
    changes = body.model_dump(exclude_unset=True)
    for k in ("path", "kind", "checksum", "meta", "status", "note"):
        if k in changes and changes[k] is None:
            changes.pop(k)
    if "location_id" in changes:
        loc = _location_id_or_404(db, ctx.project.id, changes["location_id"])
        changes["location_id"] = loc.id if loc else None
    if "status" in changes and "last_checked_at" not in changes and changes["status"] != p.status:
        changes["last_checked_at"] = utcnow()
    old_status = p.status
    changed = [k for k, v in changes.items() if getattr(p, k) != v]
    for k in changed:
        setattr(p, k, changes[k])
    if changed:
        db.flush()
        payload: dict[str, Any] = {"changes": changed, "path": p.path}
        kind = "pointer.updated"
        summary = f"Updated pointer {_short(p.path, 60)} ({', '.join(changed)})"
        if "status" in changed:
            payload["from"], payload["to"] = old_status, p.status
            if set(changed) <= {"status", "last_checked_at"}:
                kind = "pointer.status_changed"
                summary = f"Pointer {_short(p.path, 60)} is now {p.status.replace('_', ' ')}"
        record_event(
            db, ctx.project.id, ctx.actor, kind, "pointer", p.id, summary, payload, stage="data"
        )
        _index_pointer(db, p)
        db.commit()
    return pointers_out(db, [p])[0]


@router.delete("/pointers/{pointer_id}", status_code=204)
def delete_pointer(
    pointer_id: str, ctx: ProjectContext = Depends(project_dep("editor", "data"))
) -> None:
    db = ctx.db
    p = get_pointer_or_404(db, ctx.project.id, pointer_id)
    n_ann = _delete_annotations_on(db, "pointer", [p.id])
    record_event(
        db,
        ctx.project.id,
        ctx.actor,
        "pointer.removed",
        "pointer",
        p.id,
        f"Removed pointer {_short(p.path, 60)}",
        {"owner": f"{p.owner_type}:{p.owner_id}", "path": p.path, "annotations": n_ann},
        stage="data",
    )
    remove_links_of(db, Ref("pointer", p.id))
    search.remove_entity(db, "pointer", p.id)
    db.delete(p)
    db.commit()


# =========================================================================== issues


def get_issue_or_404(db: Session, project_id: str, key: str) -> Issue:
    return get_or_404(db, Issue, project_id, key.lstrip("#"), "Issue")


def _index_issue(db: Session, issue: Issue) -> None:
    body = "\n".join(
        x for x in (issue.body, issue.workaround, issue.kind, issue.severity, issue.status) if x
    )
    search.index_entity(
        db, issue.project_id, "issue", issue.id, f"#{issue.number} {issue.title}", body
    )


def _check_assignee(db: Session, project_id: str, user_id: str | None) -> None:
    if user_id is None:
        return
    if (
        db.scalar(
            select(Membership.id).where(
                Membership.project_id == project_id, Membership.user_id == user_id
            )
        )
        is None
    ):
        raise HTTPException(422, "The assignee must be a member of this project")


def _resolve_ref(db: Session, project: Project, ref: RefIn) -> Any:
    row = entities.get_entity(db, project.id, ref.type, ref.id)
    if row is None:
        raise HTTPException(404, f"{ref.type}:{ref.id} not found in this project")
    return row


def add_affects(
    db: Session,
    project: Project,
    actor: Actor,
    issue: Issue,
    ref: RefIn,
    *,
    record: bool = True,
) -> Link:
    row = _resolve_ref(db, project, ref)
    try:
        return add_link(
            db,
            project.id,
            actor,
            ("issue", issue.id),
            "affects",
            (ref.type, row.id),
            ref.note,
            record=record,
        )
    except LinkError as e:
        raise HTTPException(400, str(e)) from e


def report_issue(db: Session, project: Project, actor: Actor, data: IssueIn) -> Issue:
    _check_assignee(db, project.id, data.assignee_user_id)
    rows = [(ref, _resolve_ref(db, project, ref)) for ref in data.affects]
    issue = Issue(
        project_id=project.id,
        number=next_number(db, Issue, project.id),
        **data.model_dump(exclude={"affects"}),
        **actor.creator_fields(),
    )
    db.add(issue)
    db.flush()
    affects: list[str] = []
    for ref, row in rows:
        add_link(
            db,
            project.id,
            actor,
            ("issue", issue.id),
            "affects",
            (ref.type, row.id),
            ref.note,
            record=False,
        )
        affects.append(f"{ref.type}:{row.id}")
    payload: dict[str, Any] = {
        "number": issue.number,
        "kind": issue.kind,
        "severity": issue.severity,
        "status": issue.status,
        "affects": affects,
        "body": issue.body,
        "workaround": issue.workaround,
        **sync_mentions_safe(
            db, project.id, actor, ("issue", issue.id), issue.body, issue.workaround
        ),
    }
    if issue.assignee_user_id:
        payload["assignee_user_id"] = issue.assignee_user_id
    record_event(
        db,
        project.id,
        actor,
        "issue.opened",
        "issue",
        issue.id,
        f"Reported issue #{issue.number}: {_short(issue.title)}",
        payload,
        stage=issue.stage,
    )
    _index_issue(db, issue)
    return issue


# --------------------------------------------------------------------------- similar issues
#
# A data bug should be reported once, so its impact and warnings are in one place. Before a new
# issue is saved, the form (GET /issues/similar) and the MCP tool report_issue look for open
# issues with a close title or on the same data.

_STOP_WORDS = frozenset(
    "a an the is are was were be been being as in on of for to and or with at by from it its "
    "this that these those into when while than then there here some all".split()
)
SIMILAR_MIN_SCORE = 0.4  # show an issue as "similar" from this title score
DUPLICATE_SCORE = 0.75  # a title this close is probably the same issue
DUPLICATE_SCORE_SAME_TARGET = 0.5  # ... or this close when it is on the same data


def _title_words(text: str) -> set[str]:
    words = set()
    for w in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if w in _STOP_WORDS:
            continue
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]  # pixels -> pixel
        words.add(w)
    return words


def title_similarity(a: str, b: str) -> float:
    """How close two issue titles are, 0..1 (shared words; short titles count less)."""
    wa, wb = _title_words(a), _title_words(b)
    if not wa or not wb:
        return 0.0
    shared = len(wa & wb)
    jaccard = shared / len(wa | wb)
    overlap = shared / max(min(len(wa), len(wb)), 3)
    return round(0.5 * jaccard + 0.5 * overlap, 3)


def _related_targets(db: Session, project: Project, refs: list[tuple[str, str]]) -> set:
    """The given refs plus what shares their data: a dataset/run with its pointers, and a
    pointer with its owner and the owner's other pointers."""
    out: set[tuple[str, str]] = set(refs)
    owners = {(t, i) for t, i in refs if t in ("dataset", "run")}
    pointer_ids = [i for t, i in refs if t == "pointer"]
    if pointer_ids:
        for ptr in db.scalars(
            select(Pointer).where(Pointer.project_id == project.id, Pointer.id.in_(pointer_ids))
        ):
            owners.add((ptr.owner_type, ptr.owner_id))
    out |= owners
    for owner_type, owner_id in owners:
        out |= {
            ("pointer", pid)
            for pid in db.scalars(
                select(Pointer.id).where(
                    Pointer.project_id == project.id,
                    Pointer.owner_type == owner_type,
                    Pointer.owner_id == owner_id,
                )
            )
        }
    return out


def similar_issues(
    db: Session,
    project: Project,
    title: str,
    targets: list[tuple[str, str]] | None = None,
    *,
    exclude_id: str | None = None,
    limit: int = 5,
) -> list[tuple[Issue, float, bool, list[str]]]:
    """Open issues that may be the same problem: a close title, or the same data.

    `targets` are resolved refs (type, row id) that the new issue affects. Returns
    (issue, title score, same_target, reasons), best first.
    """
    related = _related_targets(db, project, list(targets or []))
    open_rows = list(
        db.scalars(
            select(Issue).where(Issue.project_id == project.id, Issue.status.in_(OPEN_ISSUE))
        )
    )
    on_target: dict[str, str] = {}
    if related and open_rows:
        conds = [and_(Link.dst_type == t, Link.dst_id == i) for t, i in related]
        for link in db.scalars(
            select(Link).where(
                Link.project_id == project.id,
                Link.src_type == "issue",
                Link.rel == "affects",
                Link.src_id.in_([r.id for r in open_rows]),
                or_(*conds),
            )
        ):
            on_target.setdefault(link.src_id, link.dst_type)
    found: list[tuple[Issue, float, bool, list[str]]] = []
    for row in open_rows:
        if row.id == exclude_id:
            continue
        score = title_similarity(title, row.title)
        same = row.id in on_target
        if score < SIMILAR_MIN_SCORE and not same:
            continue
        reasons = []
        if score >= SIMILAR_MIN_SCORE:
            reasons.append("Similar title")
        if same:
            reasons.append(f"Affects the same {on_target[row.id]}")
        found.append((row, score, same, reasons))
    found.sort(key=lambda f: (f[1] + (0.3 if f[2] else 0.0), f[0].number), reverse=True)
    return found[:limit]


def is_likely_duplicate(score: float, same_target: bool) -> bool:
    return score >= DUPLICATE_SCORE or (same_target and score >= DUPLICATE_SCORE_SAME_TARGET)


def update_issue(
    db: Session, project: Project, actor: Actor, issue: Issue, patch: IssuePatch
) -> list[str]:
    changes = patch.model_dump(exclude_unset=True)
    changes.pop("fixed_by", None)
    for k in ("title", "body", "kind", "severity", "status", "workaround"):
        if k in changes and changes[k] is None:
            changes.pop(k)
    if "assignee_user_id" in changes:
        _check_assignee(db, project.id, changes["assignee_user_id"])
    fixers = _fixers(db, project, patch.fixed_by or [])
    old_status = issue.status
    changed = [k for k, v in changes.items() if getattr(issue, k) != v]
    for k in changed:
        setattr(issue, k, changes[k])
    new_fixes = _add_fixes(db, project, actor, issue, fixers)
    if not changed and not new_fixes:
        return []
    db.flush()
    payload: dict[str, Any] = {"number": issue.number, "changes": changed}
    if new_fixes:
        payload["fixed_by"] = [f"{t}:{i}" for t, i in new_fixes]
    if "body" in changed or "workaround" in changed:
        payload.update({k: getattr(issue, k) for k in ("body", "workaround") if k in changed})
        payload.update(
            sync_mentions_safe(
                db, project.id, actor, ("issue", issue.id), issue.body, issue.workaround
            )
        )
    title = _short(issue.title)
    kind, summary = "issue.updated", f"Updated issue #{issue.number}: {title}"
    if "status" in changed:
        payload["status"] = {"from": old_status, "to": issue.status}
        if issue.status in RESOLVED_ISSUE and old_status not in RESOLVED_ISSUE:
            kind = "issue.resolved"
            label = {"fixed": "fixed", "wontfix": "won't fix", "closed": "closed"}[issue.status]
            summary = f"Marked issue #{issue.number} as {label}: {title}"
        elif issue.status in OPEN_ISSUE and old_status in RESOLVED_ISSUE:
            kind, summary = "issue.reopened", f"Reopened issue #{issue.number}: {title}"
        elif issue.status == "confirmed":
            kind, summary = "issue.confirmed", f"Confirmed issue #{issue.number}: {title}"
        else:
            kind = "issue.status_changed"
            summary = f"Issue #{issue.number} is now {issue.status}: {title}"
    elif "assignee_user_id" in changed:
        payload["assignee_user_id"] = issue.assignee_user_id
        if issue.assignee_user_id:
            user = db.get(User, issue.assignee_user_id)
            kind = "issue.assigned"
            summary = f"Assigned issue #{issue.number} to {user.name if user else 'someone'}"
        else:
            kind, summary = "issue.unassigned", f"Unassigned issue #{issue.number}"
    elif changed == ["workaround"]:
        kind, summary = "issue.workaround_added", f"Wrote a workaround for issue #{issue.number}"
    elif not changed:
        kind, summary = "issue.fix_linked", f"Linked a fix to issue #{issue.number}: {title}"
    if "assignee_user_id" in changed:
        payload["assignee_user_id"] = issue.assignee_user_id
    record_event(
        db, project.id, actor, kind, "issue", issue.id, summary, payload, stage=issue.stage
    )
    _index_issue(db, issue)
    return changed or ["fixed_by"]


def _fixers(db: Session, project: Project, refs: list[RefIn]) -> list[tuple[RefIn, Any]]:
    """Check the `fixed_by` refs: only steps and runs of this project can fix an issue."""
    out = []
    for ref in refs:
        if ref.type not in ("step", "run"):
            raise HTTPException(422, "fixed_by: only a step or a run can fix an issue")
        out.append((ref, _resolve_ref(db, project, ref)))
    return out


def _add_fixes(
    db: Session, project: Project, actor: Actor, issue: Issue, fixers: list[tuple[RefIn, Any]]
) -> list[tuple[str, str]]:
    """Add a `fixes` link from each step/run to the issue (no own event: the issue event says
    it). Returns the refs that were not linked before."""
    added: list[tuple[str, str]] = []
    for ref, row in fixers:
        exists = db.scalar(
            select(Link.id).where(
                Link.src_type == ref.type,
                Link.src_id == row.id,
                Link.rel == "fixes",
                Link.dst_type == "issue",
                Link.dst_id == issue.id,
            )
        )
        if exists:
            continue
        try:
            add_link(
                db,
                project.id,
                actor,
                (ref.type, row.id),
                "fixes",
                ("issue", issue.id),
                ref.note,
                record=False,
            )
        except LinkError as e:
            raise HTTPException(400, str(e)) from e
        added.append((ref.type, row.id))
    return added


def issues_out(db: Session, project: Project, rows: list[Issue]) -> list[IssueOut]:
    ids = [i.id for i in rows]
    affects: dict[str, list[Link]] = defaultdict(list)
    fixes: dict[str, list[Link]] = defaultdict(list)
    if ids:
        for link in db.scalars(
            select(Link)
            .where(
                or_(
                    and_(Link.src_type == "issue", Link.src_id.in_(ids), Link.rel == "affects"),
                    and_(Link.dst_type == "issue", Link.dst_id.in_(ids), Link.rel == "fixes"),
                )
            )
            .order_by(Link.created_at)
        ):
            if link.rel == "affects":
                affects[link.src_id].append(link)
            else:
                fixes[link.dst_id].append(link)
    refs = [(lk.dst_type, lk.dst_id) for ls in affects.values() for lk in ls] + [
        (lk.src_type, lk.src_id) for ls in fixes.values() for lk in ls
    ]
    infos = entities.resolve_many(db, project, refs)
    user_ids = {i.assignee_user_id for i in rows if i.assignee_user_id}
    users = (
        {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids)))} if user_ids else {}
    )
    out: list[IssueOut] = []
    for i in rows:
        item = IssueOut.model_validate(i)
        u = users.get(i.assignee_user_id or "")
        item.assignee = UserRef(id=u.id, name=u.name) if u else None
        item.affects = [
            AffectsOut(
                link_id=lk.id,
                note=lk.note,
                target=EntityInfoOut(**infos[(lk.dst_type, lk.dst_id)].as_dict()),
            )
            for lk in affects.get(i.id, [])
            if (lk.dst_type, lk.dst_id) in infos
        ]
        item.fixed_by = [
            EntityInfoOut(**infos[(lk.src_type, lk.src_id)].as_dict())
            for lk in fixes.get(i.id, [])
            if (lk.src_type, lk.src_id) in infos
        ]
        out.append(item)
    return out


SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}


@router.get("/issues", response_model=Page[IssueOut])
def list_issues(
    status: str | None = Query(None, description="comma-separated; 'active' = open,confirmed"),
    severity: str | None = Query(None, description="comma-separated"),
    kind: str | None = Query(None, description="comma-separated"),
    stage: str | None = Query(None, description="comma-separated"),
    assignee: str | None = Query(None, description="user id, or 'none'"),
    affects_type: str | None = None,
    affects_id: str | None = Query(None, description="id, number or slug"),
    sort: str = Query("new", pattern="^(new|old|severity|updated)$"),
    page: PageParams = Depends(page_params),
    ctx: ProjectContext = Depends(project_dep("viewer", "issues")),
) -> Page[IssueOut]:
    db = ctx.db
    stmt = select(Issue).where(Issue.project_id == ctx.project.id)
    statuses = _split(status)
    if "active" in statuses:
        statuses = [s for s in statuses if s != "active"] + list(OPEN_ISSUE)
    if statuses:
        stmt = stmt.where(Issue.status.in_(statuses))
    if sev := _split(severity):
        stmt = stmt.where(Issue.severity.in_(sev))
    if kinds := _split(kind):
        stmt = stmt.where(Issue.kind.in_(kinds))
    if stages := _split(stage):
        stmt = stmt.where(Issue.stage.in_(stages))
    if assignee == "none":
        stmt = stmt.where(Issue.assignee_user_id.is_(None))
    elif assignee:
        stmt = stmt.where(Issue.assignee_user_id == assignee)
    if affects_type and affects_id:
        target = entities.get_entity(db, ctx.project.id, affects_type, affects_id)
        if target is None:
            raise HTTPException(404, "Entity not found")
        conds = [and_(Link.dst_type == affects_type, Link.dst_id == target.id)]
        if affects_type in ("dataset", "run"):  # also issues on its pointers
            conds.append(
                and_(
                    Link.dst_type == "pointer",
                    Link.dst_id.in_(
                        select(Pointer.id).where(
                            Pointer.owner_type == affects_type, Pointer.owner_id == target.id
                        )
                    ),
                )
            )
        stmt = stmt.where(
            Issue.id.in_(
                select(Link.src_id).where(
                    Link.src_type == "issue", Link.rel == "affects", or_(*conds)
                )
            )
        )
    if page.q:
        q = page.q.strip().lstrip("#")
        conds = [
            Issue.title.ilike(f"%{q}%"),
            Issue.body.ilike(f"%{q}%"),
            Issue.workaround.ilike(f"%{q}%"),
        ]
        if q.isdigit():
            conds.append(Issue.number == int(q))
        stmt = stmt.where(or_(*conds))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    if sort == "severity":
        sev_rank = case(SEVERITY_ORDER, value=Issue.severity, else_=9)
        stmt = stmt.order_by(sev_rank, Issue.number.desc())
    elif sort == "old":
        stmt = stmt.order_by(Issue.number)
    elif sort == "updated":
        stmt = stmt.order_by(Issue.updated_at.desc())
    else:
        stmt = stmt.order_by(Issue.number.desc())
    rows = list(db.scalars(stmt.limit(page.limit).offset(page.offset)))
    return Page(items=issues_out(db, ctx.project, rows), total=total)


@router.post("/issues", response_model=IssueOut, status_code=201)
def post_issue(
    body: IssueIn, ctx: ProjectContext = Depends(project_dep("editor", "issues"))
) -> IssueOut:
    old = existing_by_client_key(ctx.db, Issue, ctx.project, ctx.actor, body.client_key)
    if old is not None:  # a retry with the same client_key
        return issues_out(ctx.db, ctx.project, [old])[0]
    issue = report_issue(ctx.db, ctx.project, ctx.actor, body)
    ctx.db.commit()
    return issues_out(ctx.db, ctx.project, [issue])[0]


@router.get("/issues/similar", response_model=list[SimilarIssueOut])
def get_similar_issues(
    title: str = Query("", max_length=500, description="the title of the new issue"),
    affects: str | None = Query(
        None, description="comma-separated refs it affects, e.g. dataset:snow-maps,pointer:<id>"
    ),
    exclude: str | None = Query(None, description="an issue to leave out (id or number)"),
    limit: int = Query(5, ge=1, le=20),
    ctx: ProjectContext = Depends(project_dep("viewer", "issues")),
) -> list[SimilarIssueOut]:
    """Open issues that may be the same problem as a new one: a close title, or the same data.
    The issue form shows them before saving, so a bug is reported once. Unknown refs are ignored.
    """
    db, project = ctx.db, ctx.project
    targets: list[tuple[str, str]] = []
    for ref in _split(affects):
        if ":" not in ref:
            continue
        etype, key = ref.split(":", 1)
        row = entities.get_entity(db, project.id, etype.strip(), key.strip())
        if row is not None:
            targets.append((etype.strip(), row.id))
    exclude_id = None
    if exclude:
        ex = get_in_project(db, Issue, project.id, exclude.lstrip("#"))
        exclude_id = ex.id if ex is not None else None
    found = similar_issues(db, project, title, targets, exclude_id=exclude_id, limit=limit)
    outs = issues_out(db, project, [f[0] for f in found])
    return [
        SimilarIssueOut(
            issue=out,
            score=score,
            same_target=same,
            likely_duplicate=is_likely_duplicate(score, same),
            reasons=reasons,
        )
        for out, (_row, score, same, reasons) in zip(outs, found, strict=True)
    ]


@router.get("/issues/{key}", response_model=IssueOut)
def get_issue(key: str, ctx: ProjectContext = Depends(project_dep("viewer", "issues"))) -> IssueOut:
    issue = get_issue_or_404(ctx.db, ctx.project.id, key)
    return issues_out(ctx.db, ctx.project, [issue])[0]


@router.patch("/issues/{key}", response_model=IssueOut)
def patch_issue(
    key: str, body: IssuePatch, ctx: ProjectContext = Depends(project_dep("editor", "issues"))
) -> IssueOut:
    issue = get_issue_or_404(ctx.db, ctx.project.id, key)
    if update_issue(ctx.db, ctx.project, ctx.actor, issue, body):
        ctx.db.commit()
    return issues_out(ctx.db, ctx.project, [issue])[0]


@router.delete("/issues/{key}", status_code=204)
def delete_issue(key: str, ctx: ProjectContext = Depends(project_dep("owner", "issues"))) -> None:
    db = ctx.db
    issue = get_issue_or_404(db, ctx.project.id, key)
    record_event(
        db,
        ctx.project.id,
        ctx.actor,
        "issue.deleted",
        "issue",
        issue.id,
        f"Deleted issue #{issue.number}: {_short(issue.title)}",
        {"number": issue.number, "title": issue.title},
        stage=issue.stage,
    )
    remove_links_of(db, Ref("issue", issue.id))
    search.remove_entity(db, "issue", issue.id)
    db.delete(issue)
    db.commit()


@router.post("/issues/{key}/affects", response_model=IssueOut, status_code=201)
def post_affects(
    key: str, body: RefIn, ctx: ProjectContext = Depends(project_dep("editor", "issues"))
) -> IssueOut:
    issue = get_issue_or_404(ctx.db, ctx.project.id, key)
    add_affects(ctx.db, ctx.project, ctx.actor, issue, body)
    _index_issue(ctx.db, issue)
    ctx.db.commit()
    return issues_out(ctx.db, ctx.project, [issue])[0]


@router.delete("/issues/{key}/affects/{link_id}", response_model=IssueOut)
def delete_affects(
    key: str, link_id: str, ctx: ProjectContext = Depends(project_dep("editor", "issues"))
) -> IssueOut:
    db = ctx.db
    issue = get_issue_or_404(db, ctx.project.id, key)
    link = db.scalar(
        select(Link).where(
            Link.id == link_id,
            Link.project_id == ctx.project.id,
            Link.src_type == "issue",
            Link.src_id == issue.id,
            Link.rel == "affects",
        )
    )
    if link is None:
        raise HTTPException(404, "Link not found")
    remove_link(db, ctx.project.id, ctx.actor, link)
    _index_issue(db, issue)
    db.commit()
    return issues_out(db, ctx.project, [issue])[0]


# =========================================================================== annotations


def _index_annotation(db: Session, a: Annotation) -> None:
    sel = a.selector or {}
    sel_text = " ".join(
        str(x)
        for x in (
            sel.get("column", ""),
            " ".join(map(str, sel.get("columns", []) or [])),
            " ".join(map(str, (sel.get("samples", []) or [])[:200])),
        )
        if x
    )
    search.index_entity(
        db,
        a.project_id,
        "annotation",
        a.id,
        a.label or _short(a.body, 60) or "Annotation",
        "\n".join(x for x in (a.body, sel_text) if x),
    )


def get_annotation_or_404(db: Session, project_id: str, annotation_id: str) -> Annotation:
    row = db.scalar(
        select(Annotation).where(
            Annotation.project_id == project_id, Annotation.id == annotation_id
        )
    )
    if row is None:
        raise HTTPException(404, "Annotation not found")
    return row


def annotations_out(db: Session, project: Project, rows: list[Annotation]) -> list[AnnotationOut]:
    infos = entities.resolve_many(db, project, [(a.target_type, a.target_id) for a in rows])
    out = []
    for a in rows:
        item = AnnotationOut.model_validate(a)
        item.selector = a.selector or {}
        info = infos.get((a.target_type, a.target_id))
        item.target = EntityInfoOut(**info.as_dict()) if info else None
        out.append(item)
    return out


def _describe_selector(sel: dict[str, Any]) -> str:
    bits = []
    if "samples" in sel:
        bits.append(f"{len(sel['samples'])} samples")
    if "region" in sel:
        bits.append("a region")
    if "time" in sel:
        bits.append("a time range")
    if "column" in sel:
        bits.append(f"column {sel['column']}")
    if "columns" in sel:
        bits.append(f"{len(sel['columns'])} columns")
    return ", ".join(bits)


def annotate(db: Session, project: Project, actor: Actor, data: AnnotationIn) -> Annotation:
    target = _owner_or_404(db, project.id, data.target_type, data.target_id)
    a = Annotation(
        project_id=project.id,
        target_type=data.target_type,
        target_id=target.id,
        selector=data.selector,
        label=data.label,
        body=data.body,
        **actor.creator_fields(),
    )
    db.add(a)
    db.flush()
    what = _describe_selector(data.selector)
    title = entities.entity_title(data.target_type, target)
    record_event(
        db,
        project.id,
        actor,
        "annotation.added",
        "annotation",
        a.id,
        f"Annotated {data.target_type} {_short(title, 60)}"
        + (f" ({what})" if what else "")
        + (f": {_short(a.label, 60)}" if a.label else ""),
        {"target": f"{data.target_type}:{target.id}", "selector": data.selector, "label": a.label},
        stage="data",
    )
    _index_annotation(db, a)
    return a


@router.get("/annotations", response_model=Page[AnnotationOut])
def list_annotations(
    target_type: str | None = None,
    target_id: str | None = Query(None, description="id (or dataset slug)"),
    include_pointers: bool = Query(
        False, description="for a dataset or run: also annotations on its pointers"
    ),
    page: PageParams = Depends(page_params),
    ctx: ProjectContext = Depends(project_dep("viewer", "data")),
) -> Page[AnnotationOut]:
    db = ctx.db
    stmt = select(Annotation).where(Annotation.project_id == ctx.project.id)
    if target_type and target_id:
        target = _owner_or_404(db, ctx.project.id, target_type, target_id)
        conds = [and_(Annotation.target_type == target_type, Annotation.target_id == target.id)]
        if include_pointers and target_type in ("dataset", "run"):
            conds.append(
                and_(
                    Annotation.target_type == "pointer",
                    Annotation.target_id.in_(
                        select(Pointer.id).where(
                            Pointer.owner_type == target_type, Pointer.owner_id == target.id
                        )
                    ),
                )
            )
        stmt = stmt.where(or_(*conds))
    elif target_type:
        stmt = stmt.where(Annotation.target_type == target_type)
    stmt = apply_text_filter(stmt, page.q, Annotation.label, Annotation.body)
    vis = visibility_for(db, ctx.project, ctx.actor)
    if not vis.full:
        # a guest: only notes on items shared with them
        rows = [
            r
            for r in db.scalars(stmt.order_by(Annotation.created_at.desc()))
            if vis.allows("annotation", r.id)
        ]
        return Page(
            items=annotations_out(db, ctx.project, rows[page.offset : page.offset + page.limit]),
            total=len(rows),
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(
        db.scalars(
            stmt.order_by(Annotation.created_at.desc()).limit(page.limit).offset(page.offset)
        )
    )
    return Page(items=annotations_out(db, ctx.project, rows), total=total)


@router.post("/annotations", response_model=AnnotationOut, status_code=201)
def post_annotation(
    body: AnnotationIn, ctx: ProjectContext = Depends(project_dep("editor", "data"))
) -> AnnotationOut:
    a = annotate(ctx.db, ctx.project, ctx.actor, body)
    ctx.db.commit()
    return annotations_out(ctx.db, ctx.project, [a])[0]


@router.get("/annotations/{annotation_id}", response_model=AnnotationOut)
def get_annotation(
    annotation_id: str, ctx: ProjectContext = Depends(project_dep("viewer", "data"))
) -> AnnotationOut:
    a = get_annotation_or_404(ctx.db, ctx.project.id, annotation_id)
    return annotations_out(ctx.db, ctx.project, [a])[0]


@router.patch("/annotations/{annotation_id}", response_model=AnnotationOut)
def patch_annotation(
    annotation_id: str,
    body: AnnotationPatch,
    ctx: ProjectContext = Depends(project_dep("editor", "data")),
) -> AnnotationOut:
    db = ctx.db
    a = get_annotation_or_404(db, ctx.project.id, annotation_id)
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    changed = [k for k, v in changes.items() if getattr(a, k) != v]
    for k in changed:
        setattr(a, k, changes[k])
    if changed:
        db.flush()
        record_event(
            db,
            ctx.project.id,
            ctx.actor,
            "annotation.updated",
            "annotation",
            a.id,
            f"Updated annotation {_short(a.label or a.body, 60) or a.id}",
            {"changes": changed, "target": f"{a.target_type}:{a.target_id}"},
            stage="data",
        )
        _index_annotation(db, a)
        db.commit()
    return annotations_out(db, ctx.project, [a])[0]


@router.delete("/annotations/{annotation_id}", status_code=204)
def delete_annotation(
    annotation_id: str, ctx: ProjectContext = Depends(project_dep("editor", "data"))
) -> None:
    db = ctx.db
    a = get_annotation_or_404(db, ctx.project.id, annotation_id)
    record_event(
        db,
        ctx.project.id,
        ctx.actor,
        "annotation.removed",
        "annotation",
        a.id,
        f"Removed annotation {_short(a.label or a.body, 60) or a.id}",
        {"target": f"{a.target_type}:{a.target_id}", "label": a.label},
        stage="data",
    )
    remove_links_of(db, Ref("annotation", a.id))
    search.remove_entity(db, "annotation", a.id)
    db.delete(a)
    db.commit()


# =========================================================================== trail health


@router.get("/trail-health", response_model=TrailHealthOut)
def get_trail_health(
    ctx: ProjectContext = Depends(project_dep("viewer", "steps")),
) -> TrailHealthOut:
    """How complete the reproducible trail is (PLAN C4): steps without a commit, why or
    outcome, runs without code or environment, steps left running for more than 24 h. Counts
    plus the newest items to fix."""
    return trail_health(ctx.db, ctx.project)
