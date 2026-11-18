"""Import a declarative project manifest (`cairn.yaml`): locations, datasets with pointers and
cards, runs with intent/config/pointers/lineage, and issues with "affects" links.

The format is documented in docs/manifest.md. Natural keys (re-import updates, never duplicates):
- location: name
- dataset: slug (given, or made from the name)
- pointer: owner + location + path
- run: name
- issue: title (case does not matter)

Fields given in the manifest overwrite the stored values; fields left out are not touched.
Pointers and links are only added, never removed.
"""

from __future__ import annotations

import math
from typing import Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cairn.auth import Actor
from cairn.db import next_number
from cairn.entities import get_entity
from cairn.enums import (
    ENTITY_TYPES,
    DatasetRole,
    DatasetStatus,
    IssueKind,
    IssueStatus,
    LocationKind,
    PointerKind,
    RunStatus,
    Severity,
    Stage,
)
from cairn.importers.common import (
    ImportFormatError,
    ImportResult,
    apply_fields,
    enum_value,
    index,
    parse_datetime,
    record,
    safe_load_yaml,
    short,
    slugify,
)
from cairn.models.core import Link, Project
from cairn.models.data import Dataset, Issue, Location, Pointer
from cairn.models.log import Run

NAME = "manifest"
TOP_KEYS = {"version", "project", "default_location", "locations", "datasets", "runs", "issues"}


def _as_list(value: Any, where: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ImportFormatError(f"{where} must be a list")
    return value


def _str(value: Any, max_len: int = 100_000) -> str:
    if value is None:
        return ""
    return str(value).strip()[:max_len]


class _Ctx:
    def __init__(self, db: Session, project: Project, actor: Actor | None, result: ImportResult):
        self.db, self.project, self.actor, self.result = db, project, actor, result
        self.locations: dict[str, Location] = {}

    def location(self, name: str, where: str) -> Location | None | bool:
        """The location row, None for no location, or False when the name is unknown."""
        if not name:
            return None
        if name in self.locations:
            return self.locations[name]
        row = self.db.scalar(
            select(Location).where(Location.project_id == self.project.id, Location.name == name)
        )
        if row is None:
            self.result.warn(f"{where}: unknown location {name!r}; skipped.")
            return False
        self.locations[name] = row
        return row

    def find_run(self, key: str) -> Run | None:
        base = select(Run).where(Run.project_id == self.project.id)
        return self.db.scalar(base.where(Run.name == key).order_by(Run.created_at).limit(1)) or (
            self.db.scalar(base.where(Run.id == key))
        )

    def find_dataset(self, key: str) -> Dataset | None:
        base = select(Dataset).where(Dataset.project_id == self.project.id)
        return (
            self.db.scalar(base.where(Dataset.slug == key))
            or self.db.scalar(base.where(Dataset.id == key))
            or self.db.scalar(base.where(Dataset.slug == slugify(key)))
        )

    def resolve(self, ref: Any, where: str) -> tuple[str, str] | None:
        """'dataset:era5', 'run:baseline-01', 'issue:3' or a bare dataset slug / run name."""
        text = _str(ref, 500)
        if not text:
            return None
        etype, sep, key = text.partition(":")
        if sep and etype in ENTITY_TYPES:
            key = key.strip()
            if etype == "dataset":
                row = self.find_dataset(key)
            elif etype == "run":
                row = self.find_run(key)
            else:
                row = get_entity(self.db, self.project.id, etype, key)
            if row is None:
                self.result.warn(f"{where}: {text!r} was not found; link skipped.")
                return None
            return etype, row.id
        ds = self.find_dataset(text)
        if ds is not None:
            return "dataset", ds.id
        run = self.find_run(text)
        if run is not None:
            return "run", run.id
        self.result.warn(f"{where}: {text!r} is not a known dataset or run; link skipped.")
        return None

    def add_links(self, src: tuple[str, str], rel: str, refs: list[Any], where: str) -> list[str]:
        """Add missing links src -rel-> ref. Returns 'type:id' strings of the new links."""
        added: list[str] = []
        for i, ref in enumerate(refs):
            dst = self.resolve(ref, f"{where}[{i}]")
            if dst is None or dst == src:
                continue
            exists = self.db.scalar(
                select(Link.id).where(
                    Link.src_type == src[0],
                    Link.src_id == src[1],
                    Link.rel == rel,
                    Link.dst_type == dst[0],
                    Link.dst_id == dst[1],
                )
            )
            if exists:
                continue
            self.db.add(
                Link(
                    project_id=self.project.id,
                    src_type=src[0],
                    src_id=src[1],
                    rel=rel,
                    dst_type=dst[0],
                    dst_id=dst[1],
                    note="from manifest",
                    **(self.actor.creator_fields() if self.actor else {}),
                )
            )
            self.db.flush()
            added.append(f"{dst[0]}:{dst[1]}")
        return added


# --------------------------------------------------------------------------- sections


def _import_location(c: _Ctx, raw: Any, where: str) -> None:
    if not isinstance(raw, dict) or not _str(raw.get("name")):
        c.result.warn(f"{where}: a location needs a name; skipped.")
        return
    name = _str(raw["name"], 200)
    values: dict[str, Any] = {}
    if "kind" in raw:
        values["kind"] = enum_value(raw["kind"], LocationKind, "other", "location kind", c.result)
    for key in ("root", "env_var", "access_note"):
        if key in raw:
            values[key] = _str(raw[key], 100 if key == "env_var" else 100_000)
    row = c.db.scalar(
        select(Location).where(Location.project_id == c.project.id, Location.name == name)
    )
    if row is None:
        row = Location(
            project_id=c.project.id,
            name=name,
            **{"kind": "other", "root": "", "env_var": "", "access_note": "", **values},
            **(c.actor.creator_fields() if c.actor else {}),
        )
        c.db.add(row)
        c.db.flush()
        record(
            c.db,
            c.project,
            c.actor,
            NAME,
            "location.created",
            "location",
            row.id,
            f'Added location "{row.name}"',
            {"name": row.name, "kind": row.kind, "root": row.root},
            stage="data",
        )
        action = "created"
    else:
        changed = apply_fields(row, values)
        if changed:
            c.db.flush()
            record(
                c.db,
                c.project,
                c.actor,
                NAME,
                "location.updated",
                "location",
                row.id,
                f'Updated location "{row.name}"',
                {"fields": changed},
                stage="data",
            )
        action = "updated" if changed else "skipped"
    c.locations[name] = row
    index(c.db, "location", row, row.name, row.kind, row.root, row.env_var, row.access_note)
    c.result.add(c.db, c.project, "location", row, action)


def _import_pointers(
    c: _Ctx, owner_type: str, owner: Any, raws: list[Any], default_loc: str, where: str
) -> list[str]:
    """Add missing pointers. Returns the ids of new pointers."""
    new_ids: list[str] = []
    for i, raw in enumerate(raws):
        w = f"{where}.pointers[{i}]"
        if isinstance(raw, str):
            raw = {"path": raw}
        if not isinstance(raw, dict) or not _str(raw.get("path")):
            c.result.warn(f"{w}: a pointer needs a path; skipped.")
            continue
        path = _str(raw["path"], 4000)
        loc = c.location(_str(raw.get("location")) or default_loc, w)
        if loc is False:
            continue
        loc_id = loc.id if isinstance(loc, Location) else None
        existing = c.db.scalar(
            select(Pointer).where(
                Pointer.project_id == c.project.id,
                Pointer.owner_type == owner_type,
                Pointer.owner_id == owner.id,
                Pointer.path == path,
                Pointer.location_id.is_(None) if loc_id is None else Pointer.location_id == loc_id,
            )
        )
        values: dict[str, Any] = {}
        if "kind" in raw:
            values["kind"] = enum_value(raw["kind"], PointerKind, "file", "pointer kind", c.result)
        if "size_bytes" in raw:
            try:
                values["size_bytes"] = (
                    int(raw["size_bytes"]) if raw["size_bytes"] is not None else None
                )
            except (TypeError, ValueError):
                c.result.warn(f"{w}: size_bytes must be a number; ignored.")
        if "checksum" in raw:
            values["checksum"] = _str(raw["checksum"], 200)
        if "note" in raw:
            values["note"] = _str(raw["note"])
        if isinstance(raw.get("meta"), dict):
            values["meta"] = raw["meta"]
        if existing is None:
            p = Pointer(
                project_id=c.project.id,
                owner_type=owner_type,
                owner_id=owner.id,
                location_id=loc_id,
                path=path,
                **{"kind": "file", "checksum": "", "note": "", "meta": {}, **values},
                status="unknown",
                **(c.actor.creator_fields() if c.actor else {}),
            )
            c.db.add(p)
            c.db.flush()
            record(
                c.db,
                c.project,
                c.actor,
                NAME,
                "pointer.added",
                "pointer",
                p.id,
                f"Added pointer {short(p.path, 60)} to {owner_type} {getattr(owner, 'name', '')}",
                {
                    "owner": f"{owner_type}:{owner.id}",
                    "path": p.path,
                    "kind": p.kind,
                    "location": loc.name if isinstance(loc, Location) else None,
                },
                stage="data",
            )
            new_ids.append(p.id)
            action = "created"
        else:
            p = existing
            changed = apply_fields(p, values)
            if changed:
                c.db.flush()
                record(
                    c.db,
                    c.project,
                    c.actor,
                    NAME,
                    "pointer.updated",
                    "pointer",
                    p.id,
                    f"Updated pointer {short(p.path, 60)}",
                    {"fields": changed},
                    stage="data",
                )
            action = "updated" if changed else "skipped"
        index(c.db, "pointer", p, p.path, p.kind, p.note, p.checksum)
        c.result.add(c.db, c.project, "pointer", p, action)
    return new_ids


def _import_dataset(c: _Ctx, raw: Any, where: str, default_loc: str) -> tuple[Dataset, Any] | None:
    if not isinstance(raw, dict) or not (_str(raw.get("name")) or _str(raw.get("slug"))):
        c.result.warn(f"{where}: a dataset needs a name; skipped.")
        return None
    name = _str(raw.get("name") or raw.get("slug"), 300)
    slug = slugify(_str(raw.get("slug")) or name)
    values: dict[str, Any] = {"name": name}
    if "role" in raw:
        values["role"] = enum_value(raw["role"], DatasetRole, "input", "dataset role", c.result)
    if "status" in raw:
        values["status"] = enum_value(
            raw["status"], DatasetStatus, "active", "dataset status", c.result
        )
    for key, n in (
        ("description", 100_000),
        ("source_url", 4000),
        ("license", 200),
        ("version", 100),
    ):
        if key in raw:
            values[key] = _str(raw[key], n)
    if "card" in raw:
        if isinstance(raw["card"], dict):
            values["card"] = _jsonable(raw["card"])
        else:
            c.result.warn(f"{where}.card must be a mapping; ignored.")
    row = c.db.scalar(
        select(Dataset).where(Dataset.project_id == c.project.id, Dataset.slug == slug)
    )
    if row is None:
        row = Dataset(
            project_id=c.project.id,
            slug=slug,
            **{
                "role": "input",
                "status": "active",
                "description": "",
                "source_url": "",
                "license": "",
                "version": "",
                "card": {},
                **values,
            },
            **(c.actor.creator_fields() if c.actor else {}),
        )
        c.db.add(row)
        c.db.flush()
        record(
            c.db,
            c.project,
            c.actor,
            NAME,
            "dataset.created",
            "dataset",
            row.id,
            f'Added dataset "{row.name}"',
            {"slug": row.slug, "role": row.role},
            stage="data",
        )
        action = "created"
    else:
        changed = apply_fields(row, values)
        if changed:
            c.db.flush()
            record(
                c.db,
                c.project,
                c.actor,
                NAME,
                "dataset.updated",
                "dataset",
                row.id,
                f'Updated dataset "{row.name}"',
                {"fields": changed},
                stage="data",
            )
        action = "updated" if changed else "skipped"
    card_text = " ".join(f"{k}: {v}" for k, v in (row.card or {}).items())
    index(c.db, "dataset", row, row.name, row.slug, row.description, card_text)
    c.result.add(c.db, c.project, "dataset", row, action)
    loc = _str(raw.get("location")) or default_loc
    _import_pointers(
        c, "dataset", row, _as_list(raw.get("pointers"), f"{where}.pointers"), loc, where
    )
    return row, raw


def _jsonable(value: Any) -> Any:
    """YAML may give dates or .nan; make the value JSON-safe (NaN/inf become null, as stored)."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    return str(value)


def _import_run(c: _Ctx, raw: Any, where: str, default_loc: str) -> None:
    if not isinstance(raw, dict) or not _str(raw.get("name")):
        c.result.warn(f"{where}: a run needs a name; skipped.")
        return
    name = _str(raw["name"], 300)
    values: dict[str, Any] = {}
    for key, n in (
        ("group", 200),
        ("intent", 100_000),
        ("model_summary", 100_000),
        ("tracker_url", 4000),
    ):
        if key in raw:
            values[key] = _str(raw[key], n)
    if "status" in raw:
        values["status"] = enum_value(raw["status"], RunStatus, "planned", "run status", c.result)
    for key in ("config", "metrics"):
        if key in raw:
            if isinstance(raw[key], dict):
                values[key] = _jsonable(raw[key])
            else:
                c.result.warn(f"{where}.{key} must be a mapping; ignored.")
    for key in ("started_at", "ended_at"):
        if key in raw:
            dt = parse_datetime(raw[key])
            if dt is None and raw[key] not in (None, ""):
                c.result.warn(f"{where}.{key}: could not read {raw[key]!r}; ignored.")
            else:
                values[key] = dt
    row = c.find_run(name)
    if row is not None and row.name != name:
        row = None  # found by id, not by name: treat as a new run name
    if row is None:
        row = Run(
            project_id=c.project.id,
            name=name,
            **{
                "group": "",
                "intent": "",
                "model_summary": "",
                "tracker_url": "",
                "status": "planned",
                "config": {},
                "metrics": {},
                "compare_to": [],
                **values,
            },
            **(c.actor.creator_fields() if c.actor else {}),
        )
        c.db.add(row)
        c.db.flush()
        action, kind, verb, changed = "created", "run.registered", "Registered", []
    else:
        changed = apply_fields(row, values)
        action = "updated" if changed else "skipped"
        kind, verb = "run.updated", "Updated"
    links = c.add_links(
        ("run", row.id),
        "derived_from",
        _as_list(raw.get("derived_from"), f"{where}.derived_from"),
        f"{where}.derived_from",
    )
    if links and action == "skipped":
        action = "updated"
    if action != "skipped":
        c.db.flush()
        record(
            c.db,
            c.project,
            c.actor,
            NAME,
            kind,
            "run",
            row.id,
            f'{verb} run "{row.name}"',
            {
                "name": row.name,
                "group": row.group,
                "status": row.status,
                "fields": changed,
                "derived_from": links,
            },
            stage="train",
        )
    index(c.db, "run", row, row.name, row.group, row.intent, row.model_summary)
    c.result.add(c.db, c.project, "run", row, action)
    _import_pointers(
        c,
        "run",
        row,
        _as_list(raw.get("pointers"), f"{where}.pointers"),
        _str(raw.get("location")) or default_loc,
        where,
    )


def _import_issue(c: _Ctx, raw: Any, where: str) -> None:
    if not isinstance(raw, dict) or not _str(raw.get("title")):
        c.result.warn(f"{where}: an issue needs a title; skipped.")
        return
    title = _str(raw["title"], 500)
    values: dict[str, Any] = {"title": title}
    for key in ("body", "workaround"):
        if key in raw:
            values[key] = _str(raw[key])
    if "kind" in raw:
        values["kind"] = enum_value(raw["kind"], IssueKind, "data_bug", "issue kind", c.result)
    if "severity" in raw:
        values["severity"] = enum_value(raw["severity"], Severity, "medium", "severity", c.result)
    if "status" in raw:
        values["status"] = enum_value(raw["status"], IssueStatus, "open", "issue status", c.result)
    if "stage" in raw:
        values["stage"] = enum_value(raw["stage"], Stage, "data", "stage", c.result)
    row = c.db.scalar(
        select(Issue)
        .where(Issue.project_id == c.project.id, func.lower(Issue.title) == title.lower())
        .order_by(Issue.number)
        .limit(1)
    )
    if row is None:
        row = Issue(
            project_id=c.project.id,
            number=next_number(c.db, Issue, c.project.id),
            **{
                "body": "",
                "workaround": "",
                "kind": "data_bug",
                "severity": "medium",
                "status": "open",
                "stage": "data",
                **values,
            },
            **(c.actor.creator_fields() if c.actor else {}),
        )
        c.db.add(row)
        c.db.flush()
        action, kind, verb, changed = "created", "issue.opened", "Opened", []
    else:
        changed = apply_fields(row, values)
        action = "updated" if changed else "skipped"
        kind, verb = "issue.updated", "Updated"
    links = c.add_links(
        ("issue", row.id),
        "affects",
        _as_list(raw.get("affects"), f"{where}.affects"),
        f"{where}.affects",
    )
    if links and action == "skipped":
        action = "updated"
    if action != "skipped":
        c.db.flush()
        record(
            c.db,
            c.project,
            c.actor,
            NAME,
            kind,
            "issue",
            row.id,
            f'{verb} issue #{row.number} "{row.title}"',
            {
                "number": row.number,
                "kind": row.kind,
                "severity": row.severity,
                "status": row.status,
                "fields": changed,
                "affects": links,
            },
            stage=row.stage,
        )
    index(
        c.db,
        "issue",
        row,
        f"#{row.number} {row.title}",
        row.body,
        row.workaround,
        row.kind,
        row.severity,
        row.status,
    )
    c.result.add(c.db, c.project, "issue", row, action)


# --------------------------------------------------------------------------- entry


def load_manifest(text: str) -> dict[str, Any]:
    try:
        data = safe_load_yaml(text)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" (line {mark.line + 1})" if mark is not None else ""
        raise ImportFormatError(f"The manifest is not valid YAML{where}.") from e
    if data is None:
        raise ImportFormatError("The manifest is empty.")
    if not isinstance(data, dict):
        raise ImportFormatError("The manifest must be a YAML mapping (key: value).")
    version = data.get("version", 1)
    if str(version) != "1":
        raise ImportFormatError(
            f"Unknown manifest version {version!r}; this Cairn reads version 1."
        )
    return data


def import_manifest(
    db: Session,
    project: Project,
    actor: Actor | None,
    text: str,
    options: dict[str, Any] | None = None,
) -> ImportResult:
    """Import a cairn.yaml manifest. Does not commit."""
    data = load_manifest(text)
    result = ImportResult(kind=NAME)
    for key in data:
        if key not in TOP_KEYS:
            result.warn(f"Unknown top-level key {key!r}; ignored.")
    c = _Ctx(db, project, actor, result)
    default_loc = _str(data.get("default_location"))
    for i, raw in enumerate(_as_list(data.get("locations"), "locations")):
        _import_location(c, raw, f"locations[{i}]")
    datasets: list[tuple[Dataset, Any, str]] = []
    for i, raw in enumerate(_as_list(data.get("datasets"), "datasets")):
        got = _import_dataset(c, raw, f"datasets[{i}]", default_loc)
        if got is not None:
            datasets.append((got[0], got[1], f"datasets[{i}]"))
    # dataset lineage after all datasets exist (a manifest may list them in any order)
    for ds, raw, where in datasets:
        links = c.add_links(
            ("dataset", ds.id),
            "derived_from",
            _as_list(raw.get("derived_from"), f"{where}.derived_from"),
            f"{where}.derived_from",
        )
        if links:
            record(
                db,
                project,
                actor,
                NAME,
                "dataset.updated",
                "dataset",
                ds.id,
                f'Linked dataset "{ds.name}" to its sources',
                {"derived_from": links},
                stage="data",
            )
            for item in result.items:
                if item.type == "dataset" and item.id == ds.id and item.action == "skipped":
                    item.action = "updated"
                    result.skipped -= 1
                    result.updated += 1
    for i, raw in enumerate(_as_list(data.get("runs"), "runs")):
        _import_run(c, raw, f"runs[{i}]", default_loc)
    for i, raw in enumerate(_as_list(data.get("issues"), "issues")):
        _import_issue(c, raw, f"issues[{i}]")
    if not result.items and not result.warnings:
        raise ImportFormatError(
            "Nothing to import. A manifest lists locations, datasets, runs or issues."
        )
    return result
