"""Serializers for all v1 entity types (module S). Imported by registry.load_serializers().

Each type is described by a `Spec`: its folder, file name, front matter fields (in human order:
title, status, stage, people, tags, dates, then the rest), the main Markdown field (the file
body) and extra Markdown fields written as "## <Field>" sections. The engine adds the keys every
entity file has (created, by/via, relations, reactions_<kind>, attachments, id). The file format
is the frozen one of SPEC-V2 S.5 (docs/VAULT.md has an example of every file).

Child rows that live inside another file:
- pointers  -> `pointers:` list in the dataset / run file (no churn fields: status and
               last_checked stay in the database, S.5.11)
- idea votes -> `upvotes: [lena]` and `downvotes: [tom]` in the idea file (S.5.4)
- board notes -> `boards/<slug>.canvas` (JSON Canvas: text, position, color, groups = clusters)
                 + `notes:` (who, when, cluster) and `votes:` maps in `boards/<slug>.md`
- posts     -> the discussion body (first post, then "### lena · date" sections with a hidden
               `<!-- post:ID -->` line) + `posts:` list (who, when, parent, answer) in front matter
Special files (not entity serializers; the engine calls them): `project.md`,
`literature/radar.md`, `comments/<owner path>` (all comments on one file's things).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn.enums import STAGES
from cairn.models.core import Attachment, Link, Membership, Project, Reaction, User
from cairn.models.data import Annotation, Dataset, Issue, Location, Pointer
from cairn.models.docs import Comment, Doc, Meeting
from cairn.models.ideas import Board, BoardNote, Idea, IdeaVote
from cairn.models.lit import Paper, RadarQuery
from cairn.models.log import Finding, Run, Step
from cairn.models.talk import Post, Thread
from cairn.models.tasks import Decision, Task
from cairn.vault import context as vctx
from cairn.vault import run_extras
from cairn.vault.fmt import (
    find_markers,
    join_sections,
    marker,
    parse_date,
    parse_datetime,
    plain,
    slugify,
    split_sections,
    trunc_seconds,
)
from cairn.vault.registry import register_child, register_serializer

MISSING: Any = object()
WIKILINK_NOTE = "wikilink"  # note of the mentions links made from [[wikilinks]] in a text

# entity type -> the text fields whose [[wikilinks]] become `mentions` links (as in the v1 API)
MENTION_FIELDS: dict[str, tuple[str, ...]] = {
    "finding": ("body",),
    "task": ("body",),
    "paper": ("why", "notes"),
    "step": ("why", "how"),
    "decision": ("context", "decision", "alternatives"),
    "meeting": ("notes",),
    "doc": ("body",),
    "post": ("body",),
}
# Field kinds whose bad value keeps the item's last good state (and the person's text in the
# file, see engine.keep_bad_values) instead of the default.
KEEP_ON_BAD_KINDS = frozenset({"choice", "int", "float", "bool", "date", "dt", "str", "list"})

PROBLEMS = "_problems"  # values key: [(front matter key or None, message)]
CHILDREN = "_children"  # values key handled by Spec.apply


class FileProblem(ValueError):
    """A problem that stops a file from being read (the DB keeps the last good state)."""


# --------------------------------------------------------------------------- field codecs


@dataclass
class F:
    key: str
    col: str
    kind: str = "str"  # str int float bool date dt json list choice person actor ref refs
    choices: tuple[str, ...] | None = None
    to: tuple[str, ...] | None = None  # entity types for ref / refs
    agent_col: str | None = None  # actor: the agent column
    always: bool = False  # write even when the value is the default
    default: Any = MISSING
    # a file without this key keeps the item's value (the board `position`): Cairn does not add
    # the key to a hand-made file that does not have it
    keep: bool = False


def _col_default(model: Any, col: str) -> Any:
    column = model.__table__.columns.get(col)
    if column is None or column.default is None:
        return None
    d = column.default
    if getattr(d, "is_scalar", False):
        return d.arg
    if getattr(d, "is_callable", False):
        try:
            return d.arg(None)
        except TypeError:
            return d.arg()
    return None


def _dynamic_default(model: Any, col: str) -> bool:
    """The column default is computed at insert time (e.g. utcnow): no value is "the default"."""
    column = model.__table__.columns.get(col)
    return bool(column is not None and getattr(column.default, "is_callable", False))


def missing_value(model: Any, f: F) -> Any:
    if f.default is not MISSING:
        return f.default
    if f.kind == "actor":
        return None
    return _col_default(model, f.col)


def _num(v: float) -> float | int:
    return v


def encode(db: Session, obj: Any, f: F) -> Any:
    pid = obj.project_id
    if f.kind == "person":
        return vctx.person(db, pid, getattr(obj, f.col))
    if f.kind == "actor":
        return vctx.person(db, pid, getattr(obj, f.col), getattr(obj, f.agent_col or ""))
    v = getattr(obj, f.col)
    if f.kind == "ref":
        return vctx.ref_link(db, pid, f.to[0] if f.to else None, v) if v else None
    if f.kind == "refs":
        return [vctx.ref_link(db, pid, f.to[0] if f.to else None, x) for x in (v or [])]
    if f.kind == "dt":
        return trunc_seconds(v)
    if f.kind == "json":
        if f.key == "env" and isinstance(obj, Step):
            from cairn.vault.secretscan import safe_env

            return safe_env(v)  # A11: never a secret-looking variable in a file
        return v if v is not None else None
    if f.kind == "float" and v is not None:
        return float(v)
    return v


def _is_empty_like(v: Any, miss: Any) -> bool:
    if f_plain(v) == f_plain(miss):
        return True
    return v in (None, "", [], {}) and miss in (None, "", [], {})


def f_plain(v: Any) -> Any:
    return plain(v)


def decode(
    db: Session, project_id: str, model: Any, f: F, raw: Any, problems: list
) -> tuple[bool, Any]:
    """(ok, value). On a bad value: a problem and (False, None)."""
    try:
        if raw is None or raw == "":
            if f.kind in ("str", "choice"):
                return True, "" if missing_value(model, f) is not None else None
            if f.kind in ("json",):
                return True, missing_value(model, f)
            if f.kind == "refs" or f.kind == "list":
                return True, []
            return True, None
        k = f.kind
        if k == "str":
            if isinstance(raw, (dict, list)):
                raise ValueError(f"{f.key} must be text")
            return True, plain(raw) if not isinstance(raw, str) else raw
        if k == "choice":
            s = str(raw).strip().lower().replace(" ", "_").replace("-", "_")
            if f.choices and s not in f.choices:
                raise ValueError(f"{f.key} '{raw}' is unknown — use one of: {', '.join(f.choices)}")
            return True, s
        if k == "int":
            if isinstance(raw, bool) or (isinstance(raw, float) and not raw.is_integer()):
                raise ValueError(f"{f.key} '{raw}' is not a whole number")
            return True, int(raw)
        if k == "float":
            if isinstance(raw, bool):
                raise ValueError(f"{f.key} '{raw}' is not a number")
            return True, float(raw)
        if k == "bool":
            if isinstance(raw, bool):
                return True, raw
            s = str(raw).strip().lower()
            if s in ("true", "yes", "on", "1"):
                return True, True
            if s in ("false", "no", "off", "0"):
                return True, False
            raise ValueError(f"{f.key} '{raw}' must be true or false")
        if k == "date":
            return True, parse_date(raw)
        if k == "dt":
            return True, parse_datetime(raw)
        if k == "json":
            return True, plain(raw)
        if k == "list":
            if isinstance(raw, str):
                raw = [x.strip() for x in raw.split(",") if x.strip()]
            if not isinstance(raw, list):
                raise ValueError(f"{f.key} must be a list")
            return True, [str(plain(x)) for x in raw]
        if k == "person":
            uid, _ = vctx.parse_person(db, project_id, raw)
            if uid is None:
                raise ValueError(f"{f.key} '{raw}' is not a member of this project")
            return True, uid
        if k == "ref":
            hit = vctx.parse_ref(db, project_id, raw, f.to)
            if hit is None:
                raise ValueError(f"{f.key} {raw} points to nothing (broken link)")
            return True, hit[1]
        if k == "refs":
            items = raw if isinstance(raw, list) else [raw]
            out = []
            for item in items:
                hit = vctx.parse_ref(db, project_id, item, f.to)
                if hit is None:
                    problems.append((f.key, f"{f.key} {item} points to nothing (broken link)"))
                    continue
                out.append(hit[1])
            return True, out
    except (ValueError, TypeError) as exc:
        problems.append((f.key, str(exc)))
        return False, None
    return True, raw


# --------------------------------------------------------------------------- specs


@dataclass
class Spec:
    entity_type: str
    model: Any
    folder: str
    path_for: Callable[[Any], str]
    fields: list[F]
    body: str | None = None  # main Markdown column (the file body)
    sections: list[tuple[str, str]] = field(default_factory=list)  # (heading, column)
    title_col: str | None = "title"
    numbered: bool = False
    # extra front matter / body (children): (db, obj, fm, body) -> body
    write_extra: Callable[[Session, Any, dict[str, Any], str], str] | None = None
    # read children: (db, project, fm, body, values) -> body left for the main field
    read_extra: Callable[[Session, Any, dict[str, Any], str, dict[str, Any]], str] | None = None
    apply: Callable[[Session, Any, Any, Any], None] | None = None
    child_refs: Callable[[Session, Any], list[tuple[str, str]]] | None = None
    extra_keys: tuple[str, ...] = ()
    search: Callable[[Any], tuple[str, str]] | None = None

    def keys(self) -> set[str]:
        out = {f.key for f in self.fields} | set(self.extra_keys)
        out |= {col for _h, col in self.sections}
        return out


SPECS: dict[str, Spec] = {}


def _to_file(spec: Spec) -> Callable[[Session, Any], tuple[dict[str, Any], str]]:
    def to_file(db: Session, obj: Any) -> tuple[dict[str, Any], str]:
        fm: dict[str, Any] = {}
        for f in spec.fields:
            v = encode(db, obj, f)
            if f.kind == "dt" and v is not None and _dynamic_default(spec.model, f.col):
                pass  # a time that equals "now" is a real value (thread last_activity)
            elif not f.always and _is_empty_like(v, missing_value(spec.model, f)):
                continue
            if v is None and f.always:
                continue
            fm[f.key] = v
        main = (getattr(obj, spec.body) or "") if spec.body else ""
        secs = [(h, getattr(obj, col) or "") for h, col in spec.sections]
        body = join_sections(main, secs)
        if spec.sections:
            m2, s2 = split_sections(body, [h for h, _ in spec.sections])
            if m2 != main or any(s2.get(h, "") != t for h, t in secs):
                # the text itself has a "## <Field>" line: keep these fields in front matter
                body = main
                for _h, col in spec.sections:
                    fm[col] = getattr(obj, col) or ""
        if spec.write_extra is not None:
            body = spec.write_extra(db, obj, fm, body)
        return fm, body

    return to_file


def _title_from(body: str, path: str | None) -> tuple[str, str]:
    m = re.match(r"^# +(.+?)[ \t]*(\n|$)", body)
    if m:
        rest = body[m.end() :]
        return m.group(1).strip(), rest.lstrip("\n")
    if path:
        stem = vctx.stem(path)
        stem = re.sub(r"^\d{4}-(\d\d-\d\d-)?", "", stem) or stem
        return stem.replace("-", " ").replace("_", " ").strip().capitalize() or "Untitled", body
    return "Untitled", body


def current_path(db: Session) -> str | None:
    return db.info.get("cairn_vault_current_path")


def _from_file(spec: Spec) -> Callable[[Session, Any, dict[str, Any], str], dict[str, Any]]:
    def from_file(db: Session, project: Any, fm: dict[str, Any], body: str) -> dict[str, Any]:
        problems: list[tuple[str | None, str]] = []
        values: dict[str, Any] = {}
        for f in spec.fields:
            if f.key in fm:
                ok, v = decode(db, project.id, spec.model, f, fm[f.key], problems)
                if not ok:
                    if f.kind in KEEP_ON_BAD_KINDS:
                        # an unknown value (a typo): keep the item's last good state, never
                        # reset it to the default (the problem is shown on Vault health)
                        continue
                    v = missing_value(spec.model, f)
            elif f.kind == "dt" and _dynamic_default(spec.model, f.col):
                continue  # no "now" from a missing key (a rebuild would set the rebuild time)
            elif f.keep:
                continue  # a hand-made file without the key keeps the item's value
            else:
                v = missing_value(spec.model, f)
            if f.kind == "actor":
                uid, aid = vctx.parse_person(db, project.id, fm.get(f.key))
                if fm.get(f.key) and uid is None:
                    problems.append(
                        (f.key, f"{f.key} '{fm[f.key]}' is not a member of this project")
                    )
                values[f.col] = uid
                values[f.agent_col or ""] = aid
                continue
            values[f.col] = v
        if spec.read_extra is not None:
            body = spec.read_extra(db, project, fm, body, values)
        headings = [h for h, _ in spec.sections]
        main, secs = split_sections(body, headings) if headings else (body, {})
        for h, col in spec.sections:
            values[col] = fm[col] if col in fm and isinstance(fm[col], str) else secs.get(h, "")
        if spec.title_col:
            title = values.get(spec.title_col)
            if not title:
                title, main = _title_from(main, current_path(db))
                values[spec.title_col] = title
        if spec.body:
            values[spec.body] = main
        if problems:
            values[PROBLEMS] = problems
        if "id" in fm and fm["id"]:
            values["id"] = str(fm["id"]).strip()
        return values

    return from_file


def _implicit(spec: Spec) -> Callable[[str, Any, str | None], bool]:
    """(key, value, path) -> True when a file without `key` reads back to this value: the
    engine then does not add the key to a hand-made file that does not have it."""
    fields = {f.key: f for f in spec.fields}
    sections = {col for _h, col in spec.sections}

    def implicit(key: str, value: Any, path: str | None) -> bool:
        f = fields.get(key)
        if f is None:
            # a "## Field" kept in front matter, or a child list (votes, pointers, posts):
            # a missing key reads as empty
            return key not in sections and value in (None, "", [], {})
        if f.keep:
            return True
        if f.kind == "dt" and _dynamic_default(spec.model, f.col):
            return value is None
        return _is_empty_like(value, missing_value(spec.model, f))

    return implicit


def _apply(spec: Spec) -> Callable[[Session, Any, Any, Any], None]:
    def apply(db: Session, project: Any, obj: Any, payload: Any) -> None:
        if spec.apply is not None:
            spec.apply(db, project, obj, payload or {})

    return apply


def _search(spec: Spec) -> Callable[[Any], tuple[str, str]]:
    def search(obj: Any) -> tuple[str, str]:
        if spec.search is not None:
            return spec.search(obj)
        title = getattr(obj, spec.title_col or "title", "") or ""
        parts = [getattr(obj, spec.body) or ""] if spec.body else []
        parts += [getattr(obj, col) or "" for _h, col in spec.sections]
        return str(title), "\n\n".join(p for p in parts if p)

    return search


def register(spec: Spec) -> None:
    SPECS[spec.entity_type] = spec
    register_serializer(
        spec.entity_type,
        spec.folder,
        spec.path_for,
        _to_file(spec),
        _from_file(spec),
        model=spec.model,
        options={
            "numbered": spec.numbered,
            "children": CHILDREN,
            "apply": _apply(spec),
            "keys": spec.keys(),
            "child_refs": spec.child_refs,
            "search": _search(spec),
            "title_col": spec.title_col,
            "implicit": _implicit(spec),
        },
    )


# --------------------------------------------------------------------------- path helpers


def _num_path(folder: str, obj: Any, title: str) -> str:
    n = int(obj.number or 0)
    return f"{folder}/{n:04d}-{slugify(title, 50)}.md"


def _id8(obj: Any) -> str:
    return (obj.id or "")[-8:].lower()


def step_path(s: Step) -> str:
    """steps/2026-11/2026-11-18-regrid-era5.md (SPEC-V2 S.5.6: no id in the name; the engine
    adds -2, -3 ... when the name is taken). The date is the project's local date."""
    from cairn.vault.fmt import local

    when = s.started_at or s.created_at
    if when is None:
        from cairn.db import utcnow

        when = utcnow()
    when = local(when)
    return f"steps/{when:%Y-%m}/{when:%Y-%m-%d}-{slugify(s.title, 50)}.md"


def meeting_path(m: Meeting) -> str:
    d = m.date.isoformat() if m.date else "undated"
    return f"meetings/{d}-{slugify(m.title or 'meeting', 50)}.md"


# --------------------------------------------------------------------------- shared child helpers


def child_social(db: Session, project_id: str, etype: str, eid: str) -> dict[str, Any]:
    """`links` and `reactions` of a child row (pointer, post, note, comment) for its entry."""
    out: dict[str, Any] = {}
    links = links_fm(db, project_id, etype, eid)
    if links:
        out["links"] = links
    reactions = reactions_fm(db, project_id, etype, eid)
    if reactions:
        out["reactions"] = reactions
    return out


# The key of a link rel in files (SPEC-V2 S.5.3 names the rel "relates" `related:`), and back.
REL_KEYS = {"relates": "related"}
# Connections: an evidence link with a stance set by a person or agent is written under the
# stance (`supports:` / `opposes:` / `informs:`, the keys of the Obsidian Discourse Graphs
# plugin) instead of `evidence:`, and read back as an evidence link with that stance.
STANCE_KEYS = ("supports", "opposes", "informs")
FILE_RELS = {**{v: k for k, v in REL_KEYS.items()}, **{k: "evidence" for k in STANCE_KEYS}}
REL_ORDER = (
    "derived_from",
    "produced_by",
    "affects",
    "fixes",
    "evidence",
    *STANCE_KEYS,
    "related",
    "part_of",
    "tracks",
    "mentions",
)


def links_fm(db: Session, project_id: str, etype: str, eid: str) -> dict[str, list[str]]:
    """{file key: ["[[target]]" or "[[target]] note"]} of the links from one ref (the key is
    the rel, except `related` for "relates" and the stance for an evidence link that has one)."""
    by_rel: dict[str, list[str]] = {}
    pre = vctx.prefetched(db, project_id, "links")
    rows = (
        pre.get((etype, eid), [])
        if pre is not None
        else db.scalars(select(Link).where(Link.src_type == etype, Link.src_id == eid))
    )
    for link in rows:
        if link.rel == "reruns":
            continue  # kept from the run's `rerun_of:` / `rerun_kind:` keys (night build)
        text = vctx.ref_link(db, project_id, link.dst_type, link.dst_id)
        if link.rel == "mentions" and link.note == WIKILINK_NOTE:
            pass  # the usual case: a [[wikilink]] in the text (no note written)
        elif link.note or link.rel == "mentions":
            text = f"{text} {link.note}"
        stance = getattr(link, "stance", None)
        if link.rel == "evidence" and stance in STANCE_KEYS:
            key = stance
        else:
            key = REL_KEYS.get(link.rel, link.rel)
        by_rel.setdefault(key, []).append(text)
    out: dict[str, list[str]] = {}
    for rel in sorted(by_rel, key=lambda r: (REL_ORDER.index(r) if r in REL_ORDER else 99, r)):
        out[rel] = sorted(by_rel[rel])
    return out


def reactions_fm(db: Session, project_id: str, etype: str, eid: str) -> dict[str, list[str]]:
    by_kind: dict[str, list[str]] = {}
    pre = vctx.prefetched(db, project_id, "reactions")
    rows = (
        pre.get((etype, eid), [])
        if pre is not None
        else db.scalars(
            select(Reaction).where(Reaction.target_type == etype, Reaction.target_id == eid)
        )
    )
    for r in rows:
        who = vctx.person(db, project_id, r.user_id, r.agent_id)
        if who:
            by_kind.setdefault(r.kind, []).append(who)
    return {k: sorted(v) for k, v in sorted(by_kind.items())}


def _created(obj: Any) -> datetime | None:
    return trunc_seconds(getattr(obj, "created_at", None))


def _by(db: Session, obj: Any) -> Any:
    return vctx.person(db, obj.project_id, obj.created_by_user_id, obj.created_by_agent_id)


def _put_by(d: dict[str, Any], db: Session, obj: Any) -> None:
    """`by: lena` (+ `via: claude-code` for an agent) in a child entry (SPEC-V2 S.5.2)."""
    by, via = vctx.by_via(
        db, obj.project_id, obj.created_by_user_id, getattr(obj, "created_by_agent_id", None)
    )
    if by:
        d["by"] = by
        if via:
            d["via"] = via


def _put(d: dict[str, Any], key: str, value: Any) -> None:
    if value not in (None, "", [], {}):
        d[key] = value


def _entry_common(db: Session, project: Any, raw: dict[str, Any], values: dict[str, Any]) -> None:
    """created / by / id of a child entry -> column values."""
    if raw.get("id"):
        values["id"] = str(raw["id"]).strip()
    try:
        created = parse_datetime(raw.get("created"))
    except ValueError:
        created = None
    if created is not None:
        values["created_at"] = created
    if "by" in raw:
        uid, aid = vctx.parse_by_via(db, project.id, raw.get("by"), raw.get("via"))
        values["created_by_user_id"] = uid
        values["created_by_agent_id"] = aid
    if isinstance(raw.get("links"), dict):
        values["_links"] = raw["links"]
    if isinstance(raw.get("reactions"), dict):
        values["_reactions"] = raw["reactions"]


def sync_children(
    db: Session,
    project: Any,
    model: Any,
    existing: list[Any],
    rows: list[dict[str, Any]],
    fixed: dict[str, Any],
    etype: str,
) -> list[Any]:
    """Make the child rows match `rows` (dicts of column values; "id" optional). Rows without a
    match are deleted. `_links` / `_reactions` are applied by the engine (it reads them from
    db.info). Returns the rows in file order."""
    from cairn.vault import engine

    by_id = {r.id: r for r in existing}
    keep: list[Any] = []
    for data in rows:
        data = dict(data)
        links = data.pop("_links", None)
        reactions = data.pop("_reactions", None)
        rid = data.get("id")
        row = by_id.get(rid) if rid else None
        if row is None:
            row = model(project_id=project.id, **fixed)
            if rid:
                row.id = rid
            db.add(row)
        for k, v in data.items():
            if k == "id":
                continue
            if getattr(row, k, MISSING) != v:
                setattr(row, k, v)
        db.flush()
        keep.append(row)
        engine.note_child_social(db, project, etype, row.id, links, reactions)
    kept = {r.id for r in keep}
    for r in existing:
        if r.id not in kept:
            db.delete(r)
    db.flush()
    return keep


# --------------------------------------------------------------------------- pointers


POINTER_FIELDS = [
    F("path", "path"),
    F("location", "location_id", "ref", to=("location",)),
    F(
        "kind",
        "kind",
        "choice",
        choices=("file", "dir", "zarr", "parquet", "netcdf", "geotiff", "table", "url", "other"),
        always=True,
    ),
    F("size_bytes", "size_bytes", "int"),
    F("checksum", "checksum"),
    F("status", "status", "choice", choices=("unknown", "ok", "missing", "changed", "no_access")),
    F("last_checked", "last_checked_at", "dt"),
    F("meta", "meta", "json"),
    F("note", "note"),
]
# Fields that change on every check (`cairn check`): kept in the database only, never written
# (SPEC-V2 S.5.11, no churn in files). An older file that has them is still read.
POINTER_CHURN = frozenset({"status", "last_checked"})
# Keys of a pointer's `meta` that change on every check (the host that checked, the newest
# file time): kept in the database only (S.5.11). The checker compares the old mtime.
POINTER_META_CHURN = ("checked_on", "mtime")


def _pointers_of(db: Session, owner_type: str, owner_id: str) -> list[Pointer]:
    return list(
        db.scalars(
            select(Pointer)
            .where(Pointer.owner_type == owner_type, Pointer.owner_id == owner_id)
            .order_by(Pointer.created_at, Pointer.id)
        )
    )


def _pointer_entries(db: Session, owner_type: str, obj: Any) -> list[dict[str, Any]]:
    out = []
    for p in _pointers_of(db, owner_type, obj.id):
        e: dict[str, Any] = {}
        for f in POINTER_FIELDS:
            if f.key in POINTER_CHURN:
                continue
            v = encode(db, p, f)
            if f.key == "meta" and isinstance(v, dict):
                v = {k: x for k, x in v.items() if k not in POINTER_META_CHURN}
            if f.always or not _is_empty_like(v, missing_value(Pointer, f)):
                e[f.key] = v
        e["created"] = _created(p)
        _put_by(e, db, p)
        e.update(child_social(db, p.project_id, "pointer", p.id))
        e["id"] = p.id
        out.append(e)
    return out


def _read_pointers(db: Session, project: Any, raw: Any, problems: list) -> list[dict[str, Any]]:
    rows = []
    if raw is None:
        return rows
    if not isinstance(raw, list):
        problems.append(("pointers", "pointers must be a list"))
        return rows
    for item in raw:
        if not isinstance(item, dict):
            item = {"path": str(item)}
        values: dict[str, Any] = {}
        for f in POINTER_FIELDS:
            if f.key in POINTER_CHURN and f.key not in item:
                continue  # not in the file: the database keeps its value
            ok, v = decode(db, project.id, Pointer, f, item.get(f.key), problems)
            values[f.col] = v if ok and (f.key in item) else missing_value(Pointer, f)
            if f.key == "path" and not values[f.col]:
                values[f.col] = ""
        _entry_common(db, project, item, values)
        rows.append(values)
    return rows


def _with_pointers(owner_type: str) -> tuple[Callable, Callable, Callable]:
    def write_extra(db: Session, obj: Any, fm: dict[str, Any], body: str) -> str:
        entries = _pointer_entries(db, owner_type, obj)
        if entries:
            fm["pointers"] = entries
        return body

    def read_extra(db: Session, project: Any, fm: dict[str, Any], body: str, values: dict) -> str:
        problems = values.setdefault(PROBLEMS, [])
        values[CHILDREN] = {"pointers": _read_pointers(db, project, fm.get("pointers"), problems)}
        if not problems:
            values.pop(PROBLEMS)
        return body

    def apply(db: Session, project: Any, obj: Any, payload: dict[str, Any]) -> None:
        existing = _pointers_of(db, owner_type, obj.id)
        old_meta = {p.id: p.meta or {} for p in existing}
        for row in payload.get("pointers", []):
            meta = row.get("meta")
            prev = old_meta.get(str(row.get("id") or ""))
            if isinstance(meta, dict) and prev:
                # check details that are not in the file: the database keeps them
                kept = {k: prev[k] for k in POINTER_META_CHURN if k in prev and k not in meta}
                if kept:
                    row["meta"] = {**meta, **kept}
        sync_children(
            db,
            project,
            Pointer,
            existing,
            payload.get("pointers", []),
            {"owner_type": owner_type, "owner_id": obj.id},
            "pointer",
        )

    return write_extra, read_extra, apply


def _pointer_refs(owner_type: str) -> Callable[[Session, Any], list[tuple[str, str]]]:
    def refs(db: Session, obj: Any) -> list[tuple[str, str]]:
        return [
            ("pointer", pid)
            for pid in db.scalars(
                select(Pointer.id).where(
                    Pointer.owner_type == owner_type, Pointer.owner_id == obj.id
                )
            )
        ]

    return refs


# --------------------------------------------------------------------------- the v1 types

register(
    Spec(
        "location",
        Location,
        "locations",
        lambda o: f"locations/{slugify(o.name, 60)}.md",
        [
            F("name", "name"),
            F(
                "kind",
                "kind",
                "choice",
                choices=("hpc", "s3", "hf", "http", "share", "git", "local", "other"),
                always=True,
            ),
            F("root", "root"),
            F("env_var", "env_var"),
        ],
        body="access_note",
        title_col="name",
    )
)

_ds_write, _ds_read, _ds_apply = _with_pointers("dataset")
register(
    Spec(
        "dataset",
        Dataset,
        "datasets",
        lambda o: f"datasets/{slugify(o.slug or o.name, 60)}.md",
        [
            F("title", "name"),
            F(
                "status",
                "status",
                "choice",
                choices=("active", "legacy", "deprecated"),
                always=True,
            ),
            F(
                "role",
                "role",
                "choice",
                choices=("input", "target", "auxiliary", "derived", "output", "other"),
                always=True,
            ),
            F("slug", "slug"),
            F("version", "version"),
            F("license", "license"),
            F("source_url", "source_url"),
            F("card", "card", "json"),
        ],
        body="description",
        title_col="name",
        write_extra=_ds_write,
        read_extra=_ds_read,
        apply=_ds_apply,
        child_refs=_pointer_refs("dataset"),
        extra_keys=("pointers",),
    )
)

_ISSUE_KINDS = ("data_bug", "code_bug", "question", "erratum", "other")
register(
    Spec(
        "issue",
        Issue,
        "issues",
        lambda o: _num_path("issues", o, o.title),
        [
            F("title", "title"),
            F(
                "status",
                "status",
                "choice",
                choices=("open", "confirmed", "fixed", "wontfix", "closed"),
                always=True,
            ),
            F(
                "severity",
                "severity",
                "choice",
                choices=("low", "medium", "high", "critical"),
                always=True,
            ),
            F("kind", "kind", "choice", choices=_ISSUE_KINDS, always=True),
            F("stage", "stage", "choice", choices=STAGES),
            F("assignee", "assignee_user_id", "person"),
            F("number", "number", "int", always=True),
        ],
        body="body",
        sections=[("Workaround", "workaround")],
        numbered=True,
    )
)


def _ann_write(db: Session, obj: Annotation, fm: dict[str, Any], body: str) -> str:
    target = vctx.ref_link(db, obj.project_id, obj.target_type, obj.target_id)
    new: dict[str, Any] = {}
    for k, v in fm.items():
        new[k] = v
        if k == "label":
            new["target"] = target
    if "target" not in new:
        new = {"target": target, **new}
    fm.clear()
    fm.update(new)
    return body


def _ann_read(db: Session, project: Any, fm: dict[str, Any], body: str, values: dict) -> str:
    hit = vctx.parse_ref(db, project.id, fm.get("target"))
    if hit is None:
        raise FileProblem(f"target {fm.get('target')} points to nothing (broken link)")
    values["target_type"], values["target_id"] = hit
    return body


register(
    Spec(
        "annotation",
        Annotation,
        "annotations",
        lambda o: f"annotations/{o.id}.md",
        [F("label", "label"), F("selector", "selector", "json")],
        body="body",
        title_col=None,
        write_extra=_ann_write,
        read_extra=_ann_read,
        extra_keys=("target",),
        search=lambda o: (o.label or "Annotation", o.body or ""),
    )
)

register(
    Spec(
        "step",
        Step,
        "steps",
        step_path,
        [
            F("title", "title"),
            F(
                "status",
                "status",
                "choice",
                choices=("planned", "running", "done", "failed", "abandoned"),
                always=True,
            ),
            F("stage", "stage", "choice", choices=STAGES, always=True),
            F("started", "started_at", "dt"),
            F("ended", "ended_at", "dt"),
            F("exit_code", "exit_code", "int"),
            F("command", "command"),
            F("cwd", "cwd"),
            F("git_repo", "git_repo"),
            F("git_commit", "git_commit"),
            F("env", "env", "json"),
            F("run", "run_id", "ref", to=("run",)),
            F("source", "source", "choice", choices=("web", "cli", "mcp", "import")),
            F("done_on", "done_on", "date"),
        ],
        body="why",
        sections=[("How", "how"), ("Outcome", "outcome")],
        search=lambda o: (o.title, "\n\n".join(x for x in (o.why, o.how, o.command) if x)),
        # lane 1 (pro M4): `data_used:` the data versions the step used (vault/run_extras.py)
        write_extra=run_extras.write_data_used,
        read_extra=run_extras.read_data_used,
        extra_keys=(run_extras.DATA_USED_KEY,),
    )
)

_run_write, _run_read, _run_apply = _with_pointers("run")


def _run_write_all(db: Session, obj: Any, fm: dict[str, Any], body: str) -> str:
    # pointers, then lane 1 (pro M3/M4): `data_used:`, "## Output (end)", "## Uncommitted changes"
    return run_extras.write_run(db, obj, fm, _run_write(db, obj, fm, body))


def _run_read_all(db: Session, project: Any, fm: dict[str, Any], body: str, values: dict) -> str:
    body = _run_read(db, project, fm, body, values)
    return run_extras.read_run(db, project, fm, body, values)


register(
    Spec(
        "run",
        Run,
        "runs",
        lambda o: f"runs/{slugify(o.name, 60)}.md",
        [
            F("title", "name"),
            F(
                "status",
                "status",
                "choice",
                choices=("planned", "running", "done", "failed", "discarded"),
                always=True,
            ),
            F("group", "group"),
            F("started", "started_at", "dt"),
            F("ended", "ended_at", "dt"),
            F("tracker_url", "tracker_url"),
            F("model_summary", "model_summary"),
            F("compare_to", "compare_to", "refs", to=("run",)),
            F("config", "config", "json"),
            F("metrics", "metrics", "json"),
            F("code", "code", "json"),
            F("environment", "environment", "json"),
            F("seed", "seed", "json"),
            F("compute", "compute", "json"),
            F("end_reason", "end_reason"),  # lane 1 (pro M3): "killed (time limit or preempted)"
            # night build (lane B): where the record came from; the run this run reruns
            F("source", "source", "choice", choices=("web", "cli", "mcp", "import", "sync")),
            F("rerun_of", "rerun_of_id", "ref", to=("run",)),
            F("rerun_kind", "rerun_kind", "choice", choices=("redo", "reproduce")),
        ],
        body="intent",
        title_col="name",
        write_extra=_run_write_all,
        read_extra=_run_read_all,
        apply=_run_apply,
        child_refs=_pointer_refs("run"),
        extra_keys=("pointers", run_extras.DATA_USED_KEY),
    )
)

register(
    Spec(
        "finding",
        Finding,
        "results",
        lambda o: f"results/{slugify(o.title, 60)}.md",
        [
            F("title", "title"),
            F(
                "status",
                "status",
                "choice",
                choices=("draft", "checked", "published", "retracted"),
                always=True,
            ),
            F("stage", "stage", "choice", choices=STAGES),
            # Lane 2 trust: negative and inconclusive results (positive is not written)
            F(
                "outcome",
                "outcome",
                "choice",
                choices=("positive", "negative", "inconclusive"),
                default="positive",
            ),
            F("checked_by", "checked_by_user_id", "person"),
            F("checked_at", "checked_at", "dt"),
            F("check_note", "check_note"),
            # the version the check approved (cairn.trust) and the boxes the checker ticked
            F("check_items", "check_items", "list"),
            F("checked_sha", "checked_sha"),
            F("checked_evidence_sha", "checked_evidence_sha"),
            F("checked_commit", "checked_commit"),
        ],
        body="body",
    )
)

register(
    Spec(
        "task",
        Task,
        "tasks",
        lambda o: _num_path("tasks", o, o.title),
        [
            F("title", "title"),
            F(
                "status",
                "status",
                "choice",
                choices=("backlog", "todo", "doing", "review", "done"),
                always=True,
            ),
            F("priority", "priority", "choice", choices=("low", "normal", "high"), always=True),
            F("stage", "stage", "choice", choices=STAGES),
            F("assignee", "assignee_user_id", "actor", agent_col="assignee_agent_id"),
            F("labels", "labels", "list"),
            F("due", "due_date", "date"),
            F("meeting", "source_meeting_id", "ref", to=("meeting",)),
            F("number", "number", "int", always=True),
            F("position", "position", "float", always=True, keep=True),
        ],
        body="body",
        numbered=True,
    )
)

register(
    Spec(
        "decision",
        Decision,
        "decisions",
        lambda o: _num_path("decisions", o, o.title),
        [
            F("title", "title"),
            F(
                "status",
                "status",
                "choice",
                choices=("proposed", "accepted", "superseded", "rejected"),
                always=True,
            ),
            F("decided_on", "decided_on", "date"),
            F("superseded_by", "superseded_by_id", "ref", to=("decision",)),
            F("meeting", "source_meeting_id", "ref", to=("meeting",)),
            F("number", "number", "int", always=True),
        ],
        body="decision",
        sections=[("Context", "context"), ("Alternatives", "alternatives")],
        numbered=True,
    )
)


def _meeting_write(db: Session, obj: Meeting, fm: dict[str, Any], body: str) -> str:
    """Attendees who are members are written by handle (S.5.2). The pasted minutes are not
    written again when the notes hold them (one copy of the action items in the file; the app
    keeps the pasted text)."""
    if isinstance(fm.get("attendees"), list):
        c = vctx.ctx(db, obj.project_id)
        vctx._load_people(db, c)
        out = []
        for a in fm["attendees"]:
            uid = c.names.get(str(a).strip().lower())
            h = vctx.handle_of(db, obj.project_id, uid) if uid else None
            out.append(h or a)
        fm["attendees"] = out
    if (obj.notes or "").strip() and (obj.raw or "").strip():
        fm.pop("raw", None)
        return obj.notes or ""
    return body


def _meeting_read(db: Session, project: Any, fm: dict[str, Any], body: str, values: dict) -> str:
    """Handles of members in `attendees` become their names again (as the app shows them)."""
    if isinstance(values.get("attendees"), list):
        c = vctx.ctx(db, project.id)
        vctx._load_people(db, c)
        names = []
        for a in values["attendees"]:
            uid = c.users.get(str(a).strip().lstrip("@").lower())
            user = db.get(User, uid) if uid else None
            names.append(user.name if user is not None and user.name else a)
        values["attendees"] = names
    return body


register(
    Spec(
        "meeting",
        Meeting,
        "meetings",
        meeting_path,
        [
            F("title", "title"),
            F("date", "date", "date", always=True),
            F("attendees", "attendees", "list"),
            # M8 (pro, lane 4): the meeting this one follows up, as a wikilink
            F("follow_up_of", "follow_up_of_id", "ref", to=("meeting",)),
        ],
        body="notes",
        sections=[("Raw minutes", "raw")],
        title_col=None,
        search=lambda o: (o.title or f"Meeting {o.date}", o.notes or ""),
        write_extra=_meeting_write,
        read_extra=_meeting_read,
    )
)


def _doc_read(db: Session, project: Any, fm: dict[str, Any], body: str, values: dict) -> str:
    if not values.get("slug"):
        path = current_path(db)
        values["slug"] = vctx.stem(path) if path else slugify(str(fm.get("title") or "doc"))
    return body


register(
    Spec(
        "doc",
        Doc,
        "docs",
        lambda o: f"docs/{slugify(o.slug or o.title, 60)}.md",
        [
            F("title", "title"),
            F(
                "kind",
                "kind",
                "choice",
                choices=("note", "report", "paper", "rebuttal", "readme", "other"),
                always=True,
            ),
            F("slug", "slug"),
            F("version", "version", "int", always=True),
        ],
        body="body",
        read_extra=_doc_read,
    )
)

register(
    Spec(
        "paper",
        Paper,
        "literature/papers",
        lambda o: f"literature/papers/{slugify(o.title, 60)}.md",
        [
            F("title", "title"),
            F(
                "status",
                "status",
                "choice",
                choices=("to_read", "reading", "read", "relevant", "used", "not_relevant"),
                always=True,
            ),
            F("authors", "authors", "list"),
            F("year", "year", "int"),
            F("venue", "venue"),
            F("tags", "tags", "list"),
            F("url", "url"),
            F("arxiv_id", "arxiv_id"),
            F("doi", "doi"),
            F("citekey", "citekey"),
        ],
        body="why",
        sections=[("Notes", "notes"), ("Abstract", "abstract")],
    )
)

# Literature suggestions (radar results) are not files (SPEC-V2 S.5.11): they live only in the
# database; an accepted suggestion becomes a paper file. Older folders may still have
# literature/suggestions/; Cairn ignores it and `cairn vault migrate-format` removes it.
SUGGESTIONS_DIR = "literature/suggestions"


# ideas + votes ---------------------------------------------------------------------------


def _idea_write(db: Session, obj: Idea, fm: dict[str, Any], body: str) -> str:
    """Votes as two flat lists of handles (SPEC-V2 S.5.4): `upvotes: [lena]`,
    `downvotes: [tom]` (Obsidian can edit lists, not nested maps)."""
    up: list[str] = []
    down: list[str] = []
    for uid, value in db.execute(
        select(IdeaVote.user_id, IdeaVote.value).where(IdeaVote.idea_id == obj.id)
    ):
        h = vctx.person(db, obj.project_id, uid)
        if h:
            (up if int(value) > 0 else down).append(h)
    if up:
        fm["upvotes"] = sorted(up)
    if down:
        fm["downvotes"] = sorted(down)
    return body


def _idea_read(db: Session, project: Any, fm: dict[str, Any], body: str, values: dict) -> str:
    votes: dict[str, int] = {}

    def bad(who: Any, text: str) -> None:
        values.setdefault(PROBLEMS, []).append(("upvotes", f"vote '{who}': {text}"))

    raw = fm.get("votes")  # the older map form {lena: 1, tom: -1}
    if isinstance(raw, dict):
        for who, v in raw.items():
            uid, _ = vctx.parse_person(db, project.id, who)
            try:
                iv = int(v)
            except (TypeError, ValueError):
                iv = 0
            if uid is None or iv not in (1, -1):
                values.setdefault(PROBLEMS, []).append(
                    ("votes", f"vote '{who}: {v}' is not valid (use a member handle and 1 or -1)")
                )
                continue
            votes[uid] = iv
    for key, value in (("upvotes", 1), ("downvotes", -1)):
        people = fm.get(key)
        if people in (None, ""):
            continue
        for who in people if isinstance(people, list) else [people]:
            uid, _ = vctx.parse_person(db, project.id, who)
            if uid is None:
                bad(who, "not a member of this project (use a handle from project.md)")
                continue
            votes[uid] = value
    values[CHILDREN] = {"votes": votes}
    values["score"] = sum(votes.values())
    return body


def _idea_apply(db: Session, project: Any, obj: Idea, payload: dict[str, Any]) -> None:
    votes: dict[str, int] = payload.get("votes", {})
    existing = {
        v.user_id: v for v in db.scalars(select(IdeaVote).where(IdeaVote.idea_id == obj.id))
    }
    for uid, value in votes.items():
        row = existing.pop(uid, None)
        if row is None:
            db.add(IdeaVote(idea_id=obj.id, user_id=uid, value=value))
        elif row.value != value:
            row.value = value
    for row in existing.values():
        db.delete(row)
    db.flush()


register(
    Spec(
        "idea",
        Idea,
        "ideas",
        lambda o: _num_path("ideas", o, o.title),
        [
            F("title", "title"),
            F(
                "status",
                "status",
                "choice",
                choices=(
                    "raw",
                    "discussing",
                    "planned",
                    "testing",
                    "validated",
                    "rejected",
                    "parked",
                ),
                always=True,
            ),
            F("owner", "owner_user_id", "person"),
            F("tags", "tags", "list"),
            F("effort", "effort", "choice", choices=("s", "m", "l")),
            F("risk", "risk", "choice", choices=("low", "medium", "high")),
            F("parent", "parent_idea_id", "ref", to=("idea",)),
            F("source", "source", "choice", choices=("web", "meeting", "agent", "brainstorm")),
            F("meeting", "source_meeting_id", "ref", to=("meeting",)),
            F("number", "number", "int", always=True),
        ],
        body="body",
        sections=[
            ("Motivation", "motivation"),
            ("Hypothesis", "hypothesis"),
            ("Expected outcome", "expected_outcome"),
        ],
        numbered=True,
        write_extra=_idea_write,
        read_extra=_idea_read,
        apply=_idea_apply,
        extra_keys=("upvotes", "downvotes", "votes"),
    )
)


# boards + notes (Obsidian Canvas) -----------------------------------------------------------

CANVAS_COLORS = {"red": "1", "orange": "2", "yellow": "3", "green": "4", "blue": "5", "purple": "6"}
CANVAS_BACK = {v: k for k, v in CANVAS_COLORS.items()}
NOTE_W, NOTE_H, PAD = 220, 140, 40


def canvas_path(board_path: str) -> str:
    if board_path.endswith(".canvas"):
        return board_path  # already the canvas (never "<slug>.canvas.canvas")
    return board_path[:-3] + ".canvas" if board_path.endswith(".md") else board_path + ".canvas"


_CANVAS_FM = re.compile(r"\A\ufeff?---[ \t]*\r?\n.*?^---[ \t]*\r?$\r?\n?", re.S | re.M)


def canvas_text(text: str) -> str:
    """The JSON of a canvas file. Older Cairn versions could put a YAML front matter (`id:`) on
    top of a canvas; that block is dropped here, so such a board can be read again."""
    text = text.lstrip("\ufeff")
    if text.startswith("---"):
        text = _CANVAS_FM.sub("", text, count=1)
    return text


def _notes_of(db: Session, board_id: str) -> list[BoardNote]:
    return list(
        db.scalars(
            select(BoardNote)
            .where(BoardNote.board_id == board_id)
            .order_by(BoardNote.created_at, BoardNote.id)
        )
    )


def _coord(v: float) -> int | float:
    v = float(v or 0.0)
    return int(v) if v.is_integer() else v


def board_canvas(db: Session, board: Board, existing: str | None = None) -> str:
    """JSON Canvas 1.0 text of a board: text nodes = notes, group nodes = clusters.

    `existing`: the canvas file as it is now. The layout belongs to the person (S.5.9): a note's
    node keeps the id, size and extra keys it has there, and nodes of other kinds (files, links)
    and edges that a person drew stay."""
    notes = _notes_of(db, board.id)
    groups: dict[str, list[BoardNote]] = {}
    for n in notes:
        if n.cluster:
            groups.setdefault(n.cluster, []).append(n)
    nodes: list[dict[str, Any]] = []
    used: set[str] = set()
    for label in sorted(groups):
        members = groups[label]
        x0 = min(float(n.x or 0) for n in members) - PAD
        y0 = min(float(n.y or 0) for n in members) - PAD
        x1 = max(float(n.x or 0) for n in members) + NOTE_W + PAD
        y1 = max(float(n.y or 0) for n in members) + NOTE_H + PAD
        gid = "group-" + slugify(label, 40, "cluster")
        base, k = gid, 2
        while gid in used:
            gid = f"{base}-{k}"
            k += 1
        used.add(gid)
        nodes.append(
            {
                "id": gid,
                "type": "group",
                "label": label,
                "x": _coord(x0),
                "y": _coord(y0),
                "width": _coord(x1 - x0),
                "height": _coord(y1 - y0),
            }
        )
    for n in notes:
        node: dict[str, Any] = {
            "id": n.node_id or n.id,
            "type": "text",
            "text": n.text or "",
            "x": _coord(n.x),
            "y": _coord(n.y),
            "width": NOTE_W,
            "height": NOTE_H,
        }
        color = CANVAS_COLORS.get(n.color or "")
        node["color"] = color if color else (n.color or "")
        nodes.append(node)
    out: dict[str, Any] = {"nodes": nodes, "edges": []}
    old = _canvas_json(existing)
    if old is not None:
        before = {str(x.get("id")): x for x in old["nodes"] if isinstance(x, dict)}
        for node in nodes:
            prev = before.get(node["id"])
            if node["type"] != "text" or not isinstance(prev, dict) or prev.get("type") != "text":
                continue
            for k in ("width", "height"):
                if isinstance(prev.get(k), (int, float)) and not isinstance(prev.get(k), bool):
                    node[k] = prev[k]
            for k, v in prev.items():
                node.setdefault(k, v)  # the person's own keys
        nodes += [
            x
            for x in old["nodes"]
            if isinstance(x, dict) and x.get("type") not in ("text", "group")
        ]
        ids = {str(x.get("id")) for x in nodes}
        out["edges"] = [
            e
            for e in old.get("edges") or []
            if isinstance(e, dict) and str(e.get("fromNode")) in ids and str(e.get("toNode")) in ids
        ]
        for k, v in old.items():
            if k not in out:
                out[k] = v
    return json.dumps(out, indent=2, ensure_ascii=False) + "\n"


def _canvas_json(text: str | None) -> dict[str, Any] | None:
    if not text or not text.strip():
        return None
    try:
        data = json.loads(canvas_text(text))
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("nodes"), list):
        return None
    return data


def _board_write(db: Session, obj: Board, fm: dict[str, Any], body: str) -> str:
    notes = _notes_of(db, obj.id)
    meta: dict[str, Any] = {}
    votes: dict[str, Any] = {}
    for n in notes:
        e: dict[str, Any] = {}
        _put_by(e, db, n)
        e["created"] = _created(n)
        _put(e, "cluster", n.cluster)
        if n.promoted_idea_id:
            e["promoted"] = vctx.ref_link(db, obj.project_id, "idea", n.promoted_idea_id)
        e.update(child_social(db, n.project_id, "note", n.id))
        if n.node_id:
            e["id"] = n.id  # the note's id in Cairn; the key is the node id of the canvas
        key = n.node_id or n.id
        meta[key] = e
        nv: dict[str, int] = {}
        for uid, count in sorted((n.votes or {}).items()):
            h = vctx.person(db, obj.project_id, uid)
            if h and int(count or 0):
                nv[h] = int(count)
        if nv:
            votes[key] = nv
    if meta:
        fm["notes"] = meta
    if votes:
        fm["votes"] = votes
    return body


def read_canvas(text: str) -> list[dict[str, Any]]:
    """Notes from a canvas: [{id, text, x, y, color, cluster}] (cluster = smallest group around
    the note's center; the md file's `cluster` wins when that group still holds the note)."""
    text = canvas_text(text)
    data = json.loads(text) if text.strip() else {}
    nodes = data.get("nodes") if isinstance(data, dict) else None
    if not isinstance(nodes, list):
        raise FileProblem("The canvas file has no 'nodes' list.")
    groups = [n for n in nodes if isinstance(n, dict) and n.get("type") == "group"]
    out = []
    for n in nodes:
        if not isinstance(n, dict) or n.get("type") != "text":
            continue
        x, y = float(n.get("x") or 0), float(n.get("y") or 0)
        w, h = float(n.get("width") or NOTE_W), float(n.get("height") or NOTE_H)
        cx, cy = x + w / 2, y + h / 2
        inside = []
        for g in groups:
            gx, gy = float(g.get("x") or 0), float(g.get("y") or 0)
            gw, gh = float(g.get("width") or 0), float(g.get("height") or 0)
            if gx <= cx <= gx + gw and gy <= cy <= gy + gh:
                inside.append((gw * gh, str(g.get("label") or "")))
        color = str(n.get("color") or "")
        out.append(
            {
                "id": str(n.get("id") or ""),
                "text": str(n.get("text") or ""),
                "x": x,
                "y": y,
                "color": CANVAS_BACK.get(color, color or "yellow"),
                "groups": [label for _a, label in sorted(inside)],
            }
        )
    return out


def _board_read(db: Session, project: Any, fm: dict[str, Any], body: str, values: dict) -> str:
    from cairn.vault import engine

    problems = values.setdefault(PROBLEMS, [])
    meta = fm.get("notes") if isinstance(fm.get("notes"), dict) else {}
    votes = fm.get("votes") if isinstance(fm.get("votes"), dict) else {}
    path = current_path(db)
    canvas = engine.read_extra_file(db, canvas_path(path)) if path else None
    rows: list[dict[str, Any]] = []
    if canvas is not None:
        try:
            nodes = read_canvas(canvas)
        except (ValueError, FileProblem) as exc:
            raise FileProblem(f"The canvas file could not be read: {exc}") from exc
        for n in nodes:
            m = meta.get(n["id"]) if isinstance(meta.get(n["id"]), dict) else {}
            want = str(m.get("cluster") or "")
            cluster = (
                want if want and want in n["groups"] else (n["groups"][0] if n["groups"] else "")
            )
            v: dict[str, Any] = {
                "text": n["text"],
                "x": n["x"],
                "y": n["y"],
                "color": n["color"],
                "cluster": cluster,
            }
            raw_votes = votes.get(n["id"]) if isinstance(votes.get(n["id"]), dict) else {}
            nv: dict[str, int] = {}
            for who, count in raw_votes.items():
                uid, _ = vctx.parse_person(db, project.id, who)
                if uid is not None:
                    try:
                        nv[uid] = int(count)
                    except (TypeError, ValueError):
                        problems.append(("votes", f"vote count '{count}' is not a number"))
            v["votes"] = dict(sorted(nv.items()))
            promoted = (
                vctx.parse_ref(db, project.id, m.get("promoted"), ("idea",))
                if m.get("promoted")
                else None
            )
            v["promoted_idea_id"] = promoted[1] if promoted else None
            nid = n["id"]
            real = str(m.get("id") or "") if isinstance(m.get("id"), str) else ""
            if not real and nid and (nid in meta or len(nid) == 26):
                real = nid
            if not real and nid:
                # a node a person made in Obsidian: the note Cairn made for it before
                real = _note_of_node(db, project, fm, nid) or ""
            # the person's node id stays in the canvas (S.0.4: Obsidian keeps its own ids)
            v["node_id"] = nid if nid and nid != real else None
            if real:
                m = {**m, "id": real}
            _entry_common(db, project, m, v)
            rows.append(v)
    values[CHILDREN] = {"notes": rows, "has_canvas": canvas is not None}
    if not problems:
        values.pop(PROBLEMS)
    return body


def _note_of_node(db: Session, project: Any, fm: dict[str, Any], node_id: str) -> str | None:
    board_id = str(fm.get("id") or "")
    if not board_id:
        path = current_path(db)
        ref = vctx.ref_of_path(db, project.id, path) if path else None
        board_id = ref[1] if ref and ref[0] == "board" and ref[1] else ""
    if not board_id:
        return None
    return db.scalar(
        select(BoardNote.id).where(
            BoardNote.project_id == project.id,
            BoardNote.board_id == board_id,
            BoardNote.node_id == node_id,
        )
    )


def _board_apply(db: Session, project: Any, obj: Board, payload: dict[str, Any]) -> None:
    if not payload.get("has_canvas"):
        if payload.get("notes") == [] and not _notes_of(db, obj.id):
            return
        if not payload.get("notes"):
            return  # no canvas file: keep the notes
    sync_children(
        db,
        project,
        BoardNote,
        _notes_of(db, obj.id),
        payload.get("notes", []),
        {"board_id": obj.id},
        "note",
    )


register(
    Spec(
        "board",
        Board,
        "boards",
        lambda o: f"boards/{slugify(o.title, 60)}.md",
        [
            F("title", "title"),
            F("status", "status", "choice", choices=("open", "voting", "closed"), always=True),
            F("votes_per_person", "votes_per_person", "int", always=True),
            F("closes", "closes_at", "dt"),
        ],
        body="prompt",
        write_extra=_board_write,
        read_extra=_board_read,
        apply=_board_apply,
        child_refs=lambda db, o: [
            ("note", i) for i in db.scalars(select(BoardNote.id).where(BoardNote.board_id == o.id))
        ],
        extra_keys=("notes", "votes"),
        search=lambda o: (o.title, o.prompt or ""),
    )
)


# threads + posts ----------------------------------------------------------------------------


def _posts_of(db: Session, thread_id: str) -> list[Post]:
    return list(
        db.scalars(
            select(Post).where(Post.thread_id == thread_id).order_by(Post.created_at, Post.id)
        )
    )


_MARKER_LINE = re.compile(r"^<!-- (?:post|comment):[A-Za-z0-9_-]+ -->[ \t]*$")


def defuse(text: str, head: re.Pattern[str]) -> str:
    """A body as Cairn writes it into a discussion or comments file: a line that looks like the
    start of another entry (a reply heading "### ana · 2026-11-18 10:32", a comment line
    "**ana** · 2026-11-18 10:32: ...", or a hidden marker line) gets a backslash in front, so it
    can never be read back as an entry by someone else. The real body is then kept in the front
    matter (it differs from the text), so nothing is lost."""
    if not text:
        return text
    lines = text.split("\n")
    changed = False
    for k, line in enumerate(lines):
        if head.match(line) or _MARKER_LINE.match(line):
            lines[k] = "\\" + line
            changed = True
    return "\n".join(lines) if changed else text


def render_posts(db: Session, project_id: str, posts: list[Post]) -> str:
    parts = []
    for i, p in enumerate(posts):
        text = defuse(p.body or "", _REPLY_HEAD)
        if i == 0:
            parts.append(f"{marker('post', p.id)}\n\n{text}")
        else:
            who = _by(db, p) or "someone"
            when = trunc_seconds(p.created_at)
            stamp = f"{when:%Y-%m-%d %H:%M}" if when else ""
            parts.append(f"### {who} · {stamp}\n{marker('post', p.id)}\n\n{text}")
    return "\n\n".join(parts)


def parse_posts(body: str) -> list[tuple[str | None, str]]:
    """[(post id or None, text)] from a discussion body."""
    marks = find_markers(body, "post")
    if not marks:
        return [(None, body)] if body.strip() else []
    out: list[tuple[str | None, str]] = []
    for i, (pid, _start, end) in enumerate(marks):
        if i + 1 < len(marks):
            nstart = marks[i + 1][1]
            before = body[:nstart]
            prev_nl = before.rstrip("\n").rfind("\n")
            line = before[prev_nl + 1 :].rstrip("\n")
            stop = prev_nl + 1 if line.startswith("### ") else nstart
            seg = body[end:stop]
        else:
            seg = body[end:]
        seg = seg[2:] if seg.startswith("\n\n") else seg.lstrip("\n")
        if i + 1 < len(marks):
            seg = seg[:-2] if seg.endswith("\n\n") else seg.rstrip("\n")
        out.append((pid, seg))
    head = body[: marks[0][1]].strip("\n")
    if head.strip():  # text before the first marker: part of the first post
        pid, text = out[0]
        out[0] = (pid, head + ("\n\n" + text if text else ""))
    return out


# A reply heading as Cairn writes it ("### lena · 2026-11-18 10:32"). One that a person typed
# without the hidden `<!-- post:ID -->` line after it is a new reply (not part of the post above).
_REPLY_HEAD = re.compile(
    r"^### +(?P<who>[^\n·]+?) +· +(?P<when>\d{4}-\d\d-\d\d(?:[ T]\d\d:\d\d(?::\d\d)?)?)[ \t]*$",
    re.M,
)


def split_new_replies(text: str) -> list[tuple[str, dict[str, Any]]]:
    """[(text, meta)]: the text of a post, then one entry per reply heading a person added by
    hand (meta = {"by", "created"}). Text inside code blocks is left alone."""
    heads = [m for m in _REPLY_HEAD.finditer(text) if not _in_code(text, m.start())]
    if not heads:
        return [(text, {})]
    out: list[tuple[str, dict[str, Any]]] = [(text[: heads[0].start()].rstrip("\n"), {})]
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        reply = text[m.end() : end].strip("\n")
        out.append((reply, {"by": m.group("who").strip(), "created": m.group("when")}))
    return out


def _in_code(text: str, pos: int) -> bool:
    return text[:pos].count("```") % 2 == 1 or text[:pos].count("~~~") % 2 == 1


def _thread_write(db: Session, obj: Thread, fm: dict[str, Any], body: str) -> str:
    posts = _posts_of(db, obj.id)
    if obj.target_type and obj.target_id:
        about = vctx.ref_link(db, obj.project_id, obj.target_type, obj.target_id)
        new: dict[str, Any] = {}
        for k, v in fm.items():
            new[k] = v
            if k == "pinned" or (k == "category" and "pinned" not in fm):
                new["about"] = about
        if "about" not in new:
            new["about"] = about
        fm.clear()
        fm.update(new)
    entries = []
    text = render_posts(db, obj.project_id, posts)
    parsed = dict(parse_posts(text)) if posts else {}
    for p in posts:
        e: dict[str, Any] = {"id": p.id}
        _put_by(e, db, p)
        e["created"] = _created(p)
        if p.parent_post_id:
            e["parent"] = p.parent_post_id
        if p.is_answer:
            e["answer"] = True
        if p.edited_at:
            e["edited"] = trunc_seconds(p.edited_at)
        e.update(child_social(db, p.project_id, "post", p.id))
        if parsed.get(p.id) != (p.body or ""):
            e["body"] = p.body or ""
        entries.append(e)
    if entries:
        fm["posts"] = entries
    return text


def _thread_read(db: Session, project: Any, fm: dict[str, Any], body: str, values: dict) -> str:
    about = fm.get("about")
    if about:
        hit = vctx.parse_ref(db, project.id, about)
        if hit is None:
            values.setdefault(PROBLEMS, []).append(
                ("about", f"about {about} points to nothing (broken link)")
            )
            values["target_type"], values["target_id"] = None, None
        else:
            values["target_type"], values["target_id"] = hit
    else:
        values["target_type"], values["target_id"] = None, None
    meta = [e for e in (fm.get("posts") or []) if isinstance(e, dict)]
    by_id = {str(e.get("id")): e for e in meta if e.get("id")}
    texts = parse_posts(body)
    if any(t[0] for t in texts):
        # replies typed by hand (a "### who · date" heading without a marker) are new posts
        split: list[tuple[str | None, str, dict[str, Any]]] = []
        for pid, text in texts:
            # a post whose real body is in the front matter: its own text is never read as
            # replies by other people (only what a person added after it)
            own = (by_id.get(pid or "") or {}).get("body")
            skip = len(own) if isinstance(own, str) and own and text.startswith(own) else 0
            parts = split_new_replies(text[skip:])
            split.append((pid, text[:skip] + parts[0][0], {}))
            split += [(None, t, extra) for t, extra in parts[1:]]
    else:
        split = [(pid, text, {}) for pid, text in texts]
    rows = []
    for i, (pid, text, extra) in enumerate(split):
        m = (
            extra
            or by_id.get(pid or "")
            or ({} if pid else (meta[i] if i < len(meta) and not any(t[0] for t in texts) else {}))
        )
        v: dict[str, Any] = {
            "body": m["body"] if isinstance(m.get("body"), str) else text,
            "parent_post_id": str(m["parent"]) if m.get("parent") else None,
            "is_answer": bool(m.get("answer")),
        }
        try:
            v["edited_at"] = parse_datetime(m.get("edited"))
        except ValueError:
            v["edited_at"] = None
        _entry_common(db, project, {**m, "id": pid or m.get("id")}, v)
        rows.append(v)
    values[CHILDREN] = {"posts": rows, "no_last_activity": "last_activity" not in fm}
    return ""


def _thread_apply(db: Session, project: Any, obj: Thread, payload: dict[str, Any]) -> None:
    rows = payload.get("posts", [])
    ids = {r.get("id") for r in rows if r.get("id")}
    for r in rows:  # replies to a post that is gone become top-level posts
        if r.get("parent_post_id") and r["parent_post_id"] not in ids:
            r["parent_post_id"] = None
    sync_children(db, project, Post, _posts_of(db, obj.id), rows, {"thread_id": obj.id}, "post")
    if payload.get("no_last_activity"):
        # an older file without `last_activity`: the time of the newest post (or the thread)
        times = [p.created_at for p in _posts_of(db, obj.id) if p.created_at is not None]
        if obj.created_at is not None:
            times.append(obj.created_at)
        if times:
            obj.last_activity_at = max(t.replace(tzinfo=None) if t.tzinfo else t for t in times)


register(
    Spec(
        "thread",
        Thread,
        "discussions",
        lambda o: _num_path("discussions", o, o.title),
        [
            F("title", "title"),
            F(
                "status",
                "status",
                "choice",
                choices=("open", "answered", "resolved", "closed"),
                always=True,
            ),
            F(
                "category",
                "category",
                "choice",
                choices=("question", "proposal", "result", "announcement", "general", "review"),
                always=True,
            ),
            F("pinned", "pinned", "bool"),
            F("resolution", "resolution"),
            F("decision", "resolved_decision_id", "ref", to=("decision",)),
            F("last_activity", "last_activity_at", "dt"),
            F("number", "number", "int", always=True),
        ],
        body=None,
        write_extra=_thread_write,
        read_extra=_thread_read,
        apply=_thread_apply,
        numbered=True,
        child_refs=lambda db, o: [
            ("post", i) for i in db.scalars(select(Post.id).where(Post.thread_id == o.id))
        ],
        extra_keys=("about", "posts"),
        search=lambda o: (o.title, o.resolution or ""),
    )
)

register_child(Pointer, lambda db, p: [(p.owner_type, p.owner_id)])
register_child(IdeaVote, lambda db, v: [("idea", v.idea_id)])
register_child(BoardNote, lambda db, n: [("board", n.board_id)])
register_child(Post, lambda db, p: [("thread", p.thread_id)])


# --------------------------------------------------------------------------- project.md


TIMEZONE_SETTING = "timezone"  # Project.settings key: the zone of times in files (S.5.2)


def project_tz(project: Any) -> str:
    """The project's time zone name (`timezone:` in project.md), "UTC" when none is set."""
    return str(((getattr(project, "settings", None) or {}).get(TIMEZONE_SETTING)) or "UTC")


def project_to_file(db: Session, project: Project) -> tuple[dict[str, Any], str]:
    """project.md (SPEC-V2 S.5.10): name, description, time zone and "Start here" (the body).
    `members` is a read-only copy (handle, name, role): who may do what is set in the app,
    never in files, so there is no `visibility`, no scopes and no user ids."""
    from cairn.vault.fmt import local_date

    fm: dict[str, Any] = {"title": project.name, "slug": project.slug}
    _put(fm, "description", project.description)
    fm["timezone"] = project_tz(project)
    if project.archived_at:
        fm["archived"] = local_date(project.archived_at)
    _put(fm, "vault_remote", project.vault_remote)
    _put(fm, "agent_rules", getattr(project, "agent_rules", None))
    members = []
    rows = db.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.project_id == project.id)
        .order_by(Membership.created_at, Membership.id)
    ).all()
    for m, u in rows:
        h = vctx.handle_of(db, project.id, u.id)
        members.append({"handle": h, "name": u.name, "role": m.role})
    fm["members"] = members
    settings = dict(project.settings or {})
    people = settings.pop(vctx.PEOPLE_SETTING, None) or {}
    settings.pop(TIMEZONE_SETTING, None)
    for key in [k for k in settings if k.startswith("vault_push_")]:
        settings.pop(key)  # instance state of the git remote (A11), not part of the project
    member_ids = {m.user_id for m, _u in rows}
    others = []
    for uid, h in sorted(people.items(), key=lambda kv: kv[1]):
        if uid in member_ids:
            continue
        u = db.get(User, uid)
        others.append({"handle": h, "name": u.name if u else h})
    if others:
        fm["people"] = others
    if settings:
        fm["settings"] = {k: settings[k] for k in sorted(settings)}
    fm["created"] = local_date(project.created_at)
    if project.created_by_user_id:
        _put(fm, "by", vctx.handle_of(db, project.id, project.created_by_user_id))
    fm["id"] = project.id
    return fm, project.start_here or ""


PROJECT_KEYS = {
    "title",
    "slug",
    "visibility",
    "description",
    "timezone",
    "archived",
    "vault_remote",
    "agent_rules",
    "members",
    "people",
    "settings",
    "created",
    "by",
    "created_by",
    "id",
    "cairn_type",
}


def project_from_file(fm: dict[str, Any], body: str) -> dict[str, Any]:
    """Column values of the project + "members" [{user_id (older files only), handle, name,
    role, scopes, prefs, joined}] + "people" [{user_id?, handle, name}] + "timezone".
    Raises FileProblem."""
    from cairn.vault.fmt import valid_tz

    if not fm.get("id"):
        raise FileProblem("project.md has no 'id'.")
    vis = str(fm.get("visibility") or "private")
    if vis not in ("private", "public"):
        raise FileProblem(f"visibility '{vis}' is unknown — use one of: private, public")
    values: dict[str, Any] = {
        "id": str(fm["id"]),
        "name": str(fm.get("title") or fm.get("name") or fm.get("slug") or "Project"),
        "slug": str(fm.get("slug") or ""),
        "visibility": vis,
        "has_visibility": "visibility" in fm,
        "description": str(fm.get("description") or ""),
        "archived_at": parse_datetime(fm.get("archived")),
        "vault_remote": str(fm["vault_remote"]) if fm.get("vault_remote") else None,
        "start_here": body,
        "agent_rules": str(fm.get("agent_rules") or ""),
    }
    tz = fm.get("timezone")
    values["timezone"] = str(tz).strip() if tz not in (None, "") else None
    if values["timezone"] and not valid_tz(values["timezone"]):
        raise FileProblem(
            f"timezone '{tz}' is unknown — use a name such as Europe/Zurich, America/New_York or UTC"
        )
    if fm.get("created"):
        values["created_at"] = parse_datetime(fm.get("created"))
    settings = plain(fm.get("settings")) if isinstance(fm.get("settings"), dict) else {}
    members = []
    for e in fm.get("members") or []:
        if not isinstance(e, dict) or not (e.get("user_id") or e.get("handle")):
            continue
        role = str(e.get("role") or "viewer")
        if role not in ("owner", "editor", "commenter", "viewer", "guest"):
            raise FileProblem(
                f"member role '{role}' is unknown — use one of: owner, editor, commenter, viewer, guest"
            )
        members.append(
            {
                "user_id": str(e["user_id"]) if e.get("user_id") else None,
                "handle": str(e.get("handle") or "") or None,
                "name": str(e.get("name") or ""),
                "role": role,
                "scopes": [str(x) for x in (e.get("scopes") or [])],
                "prefs": plain(e.get("prefs")) if isinstance(e.get("prefs"), dict) else {},
                "created_at": parse_datetime(e.get("joined")),
            }
        )
    people_list = [
        {
            "user_id": str(e["user_id"]) if e.get("user_id") else None,
            "handle": str(e.get("handle") or ""),
            "name": str(e.get("name") or ""),
        }
        for e in (fm.get("people") or [])
        if isinstance(e, dict) and e.get("handle")
    ]
    people = {e["user_id"]: e["handle"] for e in people_list if e["user_id"]}
    if people:
        settings[vctx.PEOPLE_SETTING] = people
    settings.pop(TIMEZONE_SETTING, None)
    values["settings"] = settings
    values["members"] = members
    values["people"] = people_list
    values["created_by"] = fm.get("by", fm.get("created_by"))
    return values


# --------------------------------------------------------------------------- radar.md

RADAR_PATH = "literature/radar.md"
OLD_RADAR_PATH = "literature/radar.yaml"  # older folders; read until migrate-format
RADAR_BODY = (
    "Saved literature searches. Cairn runs each search every `interval_days` days and shows "
    "new papers under Literature → Suggestions. Edit, add or remove searches here; "
    "`sources` can be arxiv and openalex."
)


def radar_to_text(db: Session, project_id: str) -> str | None:
    from cairn.vault.fmt import render_file

    rows = list(
        db.scalars(
            select(RadarQuery)
            .where(RadarQuery.project_id == project_id)
            .order_by(RadarQuery.created_at, RadarQuery.id)
        )
    )
    if not rows:
        return None
    queries = []
    for q in rows:
        e: dict[str, Any] = {"query": q.query, "sources": list(q.sources or [])}
        e["active"] = bool(q.active)
        e["interval_days"] = int(q.interval_days or 7)
        e["created"] = _created(q)
        _put_by(e, db, q)
        e["id"] = q.id
        queries.append(e)
    return render_file({"title": "Literature radar", "queries": queries}, RADAR_BODY)


def radar_from_text(db: Session, project: Any, text: str) -> list[dict[str, Any]]:
    """Queries from literature/radar.md (front matter `queries:`) or the older radar.yaml (a
    plain YAML file). `last_run` / `last_result` are not in files any more (churn, S.5.11);
    an older file that has them is still read."""
    from cairn.vault.fmt import load_yaml, parse_file

    if text.lstrip("\ufeff").startswith("---"):
        data, _body = parse_file(text)
    else:
        data = load_yaml(text) or {}
    if not isinstance(data, dict) or not isinstance(data.get("queries", []), list):
        raise FileProblem("radar.md must have a 'queries:' list.")
    out = []
    for e in data.get("queries") or []:
        if not isinstance(e, dict) or not str(e.get("query") or "").strip():
            continue
        v: dict[str, Any] = {
            "query": str(e["query"]),
            "sources": [str(s) for s in (e.get("sources") or ["arxiv", "openalex"])],
            "active": bool(e.get("active", True)),
            "interval_days": int(e.get("interval_days") or 7),
        }
        if "last_run" in e:
            v["last_run_at"] = parse_datetime(e.get("last_run"))
        if isinstance(e.get("last_result"), dict):
            v["last_result"] = plain(e.get("last_result"))
        _entry_common(db, project, e, v)
        out.append(v)
    return out


# --------------------------------------------------------------------------- comments sidecar


def comment_rows(db: Session, refs: list[tuple[str, str]]) -> list[Comment]:
    """All comments on these refs, top-level first and each followed by its replies."""
    if not refs:
        return []
    from sqlalchemy import and_, or_

    cond = or_(*[and_(Comment.target_type == t, Comment.target_id == i) for t, i in refs])
    rows = list(db.scalars(select(Comment).where(cond).order_by(Comment.created_at, Comment.id)))
    by_parent: dict[str | None, list[Comment]] = {}
    ids = {c.id for c in rows}
    for c in rows:
        parent = c.parent_id if c.parent_id in ids else None
        by_parent.setdefault(parent, []).append(c)
    out: list[Comment] = []

    def walk(parent: str | None) -> None:
        for c in by_parent.get(parent, []):
            out.append(c)
            walk(c.id)

    walk(None)
    return out


def _comment_header(db: Session, c: Comment) -> str:
    if c.guest_name and not c.created_by_user_id:
        who = f"{c.guest_name} (external)"
    else:
        who = _by(db, c) or "someone"
    when = trunc_seconds(c.created_at)
    meta = f" · {when:%Y-%m-%d %H:%M}" if when else ""
    if c.parent_id:
        meta += " (reply)"
    if c.resolved:
        meta += " (resolved)"
    return f"**{who}**{meta}: "


def render_comment_body(db: Session, rows: list[Comment]) -> str:
    parts = []
    for c in rows:
        seg = marker("comment", c.id) + "\n"
        quote = (c.anchor or {}).get("quote") if isinstance(c.anchor, dict) else None
        if quote and not c.parent_id:
            seg += (
                "\n".join("> " + line if line else ">" for line in str(quote).split("\n")) + "\n\n"
            )
        seg += _comment_header(db, c) + defuse(c.body or "", _NEW_COMMENT)
        parts.append(seg)
    return "\n\n".join(parts)


_HEADER = re.compile(r"\*\*[^\n]*?\*\*[^\n]*?: ")
# A comment line as Cairn writes it: "**lena** · 2026-11-18 10:32 (reply): text". One that a person
# typed without the hidden `<!-- comment:ID -->` line before it is a new comment.
_NEW_COMMENT = re.compile(
    r"^\*\*(?P<who>[^*\n]+)\*\* +· +(?P<when>\d{4}-\d\d-\d\d(?:[ T]\d\d:\d\d(?::\d\d)?)?)"
    r"(?P<flags>(?: \((?:reply|resolved)\))*): (?P<text>.*)$",
    re.M,
)


def _new_comment_starts(seg: str, offset: int) -> list[re.Match[str]]:
    return [
        m
        for m in _NEW_COMMENT.finditer(seg)
        if m.start() >= offset and not _in_code(seg, m.start())
    ]


def parse_new_comments(body: str, own: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Comments a person typed by hand (no marker): [{by, created, body, reply, after}] where
    `after` is the id of the comment above (a reply belongs to its thread). `own`: {id: body}
    of marked comments whose real body is in the front matter; their text is never read as
    comments by other people."""
    own = own or {}
    marks = find_markers(body, "comment")
    out: list[dict[str, Any]] = []
    segments = [(None, 0, marks[0][1] if marks else len(body))]
    for i, (cid, _start, end) in enumerate(marks):
        stop = marks[i + 1][1] if i + 1 < len(marks) else len(body)
        segments.append((cid, end, stop))
    for cid, start, stop in segments:
        seg = body[start:stop]
        # the first header after a marker belongs to that marked comment
        first = _HEADER.search(seg) if cid else None
        offset = first.end() if first else 0
        mine = own.get(cid or "")
        if mine and seg[offset:].startswith(mine):
            offset += len(mine)
        news = _new_comment_starts(seg, offset)
        for j, m in enumerate(news):
            end = news[j + 1].start() if j + 1 < len(news) else len(seg)
            text = (m.group("text") + seg[m.end() : end]).strip("\n")
            out.append(
                {
                    "by": m.group("who").strip(),
                    "created": m.group("when"),
                    "body": text,
                    "reply": "(reply)" in (m.group("flags") or ""),
                    "after": cid,
                    # the comment just above is also typed by hand (index in this list)
                    "after_new": len(out) - 1 if j > 0 else None,
                }
            )
    return out


def parse_comment_body(body: str) -> dict[str, str]:
    """{comment id: text} from a comments file body."""
    marks = find_markers(body, "comment")
    out: dict[str, str] = {}
    for i, (cid, _start, end) in enumerate(marks):
        stop = marks[i + 1][1] if i + 1 < len(marks) else len(body)
        seg = body[end:stop]
        first = _HEADER.search(seg)
        news = _new_comment_starts(seg, first.end() if first else 0)
        if news:  # a comment typed by hand below this one is not part of it
            seg = seg[: news[0].start()].rstrip("\n")
        if i + 1 < len(marks):
            seg = seg[:-2] if seg.endswith("\n\n") else seg.rstrip("\n")
        seg = seg[1:] if seg.startswith("\n") else seg
        lines = seg.split("\n")
        k = 0
        while k < len(lines) and (
            lines[k].startswith(">") or (lines[k] == "" and k > 0 and lines[k - 1].startswith(">"))
        ):
            k += 1
        rest = "\n".join(lines[k:])
        m = _HEADER.match(rest)
        out[cid] = rest[m.end() :] if m else rest
    return out


def comments_to_file(
    db: Session, project_id: str, owner: tuple[str, str], refs: list[tuple[str, str]]
) -> tuple[dict[str, Any], str] | None:
    rows = comment_rows(db, refs)
    if not rows:
        return None
    body = render_comment_body(db, rows)
    parsed = parse_comment_body(body)
    entries = []
    for c in rows:
        e: dict[str, Any] = {"id": c.id}
        if c.guest_name and not c.created_by_user_id:
            e["guest"] = c.guest_name
        else:
            _put_by(e, db, c)
        e["created"] = _created(c)
        if (c.target_type, c.target_id) != owner:
            e["on"] = f"{c.target_type}:{c.target_id}"
        if c.parent_id:
            e["parent"] = c.parent_id
        if isinstance(c.anchor, dict) and c.anchor:
            e["anchor"] = {k: c.anchor[k] for k in sorted(c.anchor)}
        if c.resolved:
            e["resolved"] = True
        if c.resolved_at:
            e["resolved_at"] = trunc_seconds(c.resolved_at)
        if c.resolved_by_user_id:
            _put(e, "resolved_by", vctx.handle_of(db, project_id, c.resolved_by_user_id))
        if c.edited_at:
            e["edited"] = trunc_seconds(c.edited_at)
        if c.suggestion is not None:
            e["suggestion"] = c.suggestion
        _put(e, "suggestion_status", c.suggestion_status)
        if c.is_answer:  # P9 (pro, lane 4): this reply answers the thread's question
            e["answer"] = True
        _put(e, "share", c.share_id)
        e.update(child_social(db, project_id, "comment", c.id))
        if parsed.get(c.id) != (c.body or ""):
            e["body"] = c.body or ""
        entries.append(e)
    fm: dict[str, Any] = {
        "target": vctx.ref_link(db, project_id, owner[0], owner[1])
        if owner[0] != "file"
        else f"[[{owner[1]}]]",
        "comments": entries,
    }
    return fm, body


def comments_from_file(
    db: Session, project: Any, fm: dict[str, Any], body: str, owner: tuple[str, str]
) -> list[dict[str, Any]]:
    texts = parse_comment_body(body)
    out = []
    for e in fm.get("comments") or []:
        if not isinstance(e, dict) or not e.get("id"):
            continue
        cid = str(e["id"])
        target = owner
        if e.get("on"):
            t, _, i = str(e["on"]).partition(":")
            target = (t, i)
        anchor = plain(e.get("anchor")) if isinstance(e.get("anchor"), dict) else None
        v: dict[str, Any] = {
            "target_type": target[0],
            "target_id": target[1],
            "parent_id": str(e["parent"]) if e.get("parent") else None,
            "anchor": anchor,
            "body": e["body"] if isinstance(e.get("body"), str) else texts.get(cid, ""),
            "resolved": bool(e.get("resolved")),
            "resolved_at": parse_datetime(e.get("resolved_at")),
            "resolved_by_user_id": vctx.parse_person(db, project.id, e.get("resolved_by"))[0],
            "edited_at": parse_datetime(e.get("edited")),
            "guest_name": str(e["guest"]) if e.get("guest") else None,
            "share_id": str(e["share"]) if e.get("share") else None,
            "suggestion": e["suggestion"] if isinstance(e.get("suggestion"), str) else None,
            "suggestion_status": str(e["suggestion_status"])
            if e.get("suggestion_status")
            else None,
            "is_answer": bool(e.get("answer")),
        }
        _entry_common(db, project, e, v)
        if "by" not in e:
            v["created_by_user_id"] = None
            v["created_by_agent_id"] = None
        out.append(v)
    # comments typed by hand without a marker: new comments (a "(reply)" joins the thread above)
    info = {
        str(e["id"]): (str(e["parent"]) if e.get("parent") else None, e.get("on"))
        for e in fm.get("comments") or []
        if isinstance(e, dict) and e.get("id")
    }
    own = {
        str(e["id"]): e["body"]
        for e in fm.get("comments") or []
        if isinstance(e, dict) and e.get("id") and isinstance(e.get("body"), str)
    }
    from cairn.db import utcnow

    now = utcnow()
    where: dict[int, int] = {}  # index in parse_new_comments -> index in `out`
    for k, n in enumerate(parse_new_comments(body, own)):
        if not n["body"].strip():
            continue
        above = n["after"]
        parent, on = info.get(above or "", (None, None))
        target = owner
        if on:
            t, _, i = str(on).partition(":")
            target = (t, i)
        v = {
            "target_type": target[0],
            "target_id": target[1],
            "parent_id": (parent or above) if n["reply"] and above else None,
            "anchor": None,
            "body": n["body"],
            "resolved": False,
            "_hand_made": True,
        }
        if n["reply"] and n.get("after_new") is not None and n["after_new"] in where:
            # "(reply)" answers the comment just above, also when that one is typed by hand
            prev = out[where[n["after_new"]]]
            v["target_type"], v["target_id"] = prev["target_type"], prev["target_id"]
            v["parent_id"] = None
            v["_reply_to"] = where[n["after_new"]]
        _entry_common(db, project, {"by": n["by"], "created": n["created"]}, v)
        created = v.get("created_at")
        if created is not None and _aware(created) > _aware(now):
            # a time "in the future" (often local time read as UTC): the comment is new now,
            # so it stays below the comments that were there when it was typed
            v["created_at"] = now
        where[k] = len(out)
        out.append(v)
    return out


def _aware(ts: datetime) -> datetime:
    from datetime import UTC

    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


# --------------------------------------------------------------------------- attachments


_OLD_ATTACHMENT = re.compile(r"^attachments/[0-9A-HJKMNP-TV-Z]{26}-")


def old_attachment_name(path: str) -> bool:
    """attachments/<id>-<name> (the older form, before SPEC-V2 S.5.8)."""
    return bool(_OLD_ATTACHMENT.match(path or ""))


def attachment_base(att: Any) -> str:
    """attachments/2026-11-18-loss-curve.png: the day it was added (project time zone) and
    its file name (SPEC-V2 S.5.8)."""
    from cairn.vault.fmt import local_date

    when = local_date(getattr(att, "created_at", None))
    if when is None:
        from cairn.db import utcnow

        when = local_date(utcnow())
    return f"attachments/{when.isoformat()}-{slugify_filename(att.filename)}"


def attachment_file(att: Any) -> str:
    """The path of an attachment's copy in the project folder. Its current file when it has
    one; else a file with the same bytes (sha256) that another attachment already has (one
    copy); else `attachment_base`, with -2, -3 ... when that name holds other bytes."""
    from sqlalchemy.orm import object_session

    db = object_session(att) if isinstance(att, Attachment) else None
    if db is None:
        return attachment_base(att)
    pid = att.project_id
    path = vctx.path_of(db, pid, "attachment", att.id)
    if path is not None:
        return path
    from cairn.vault import engine

    pdir = engine.project_dir(db.get(Project, pid).slug) if db.get(Project, pid) else None
    if att.sha256:
        for other_id in db.scalars(
            select(Attachment.id).where(
                Attachment.project_id == pid,
                Attachment.sha256 == att.sha256,
                Attachment.id != att.id,
            )
        ):
            other = vctx.path_of(db, pid, "attachment", other_id)
            if other is not None and (pdir is None or (pdir / other).is_file()):
                return other
    base = attachment_base(att)
    stem, dot, ext = base.rpartition(".")
    if not dot or "/" in ext:
        stem, ext = base, ""
    cand, n = base, 1
    while True:
        hit = vctx.ref_of_path(db, pid, cand)
        on_disk = pdir is not None and (pdir / cand).is_file()
        if hit is None and not on_disk:
            return cand
        if hit is not None and hit[0] == "attachment" and hit[1] == att.id:
            return cand
        if on_disk and hit is None and att.sha256:
            from cairn.vault.fmt import sha256_bytes

            try:
                if sha256_bytes((pdir / cand).read_bytes()) == att.sha256:  # type: ignore[operator]
                    return cand  # the same bytes (a rebuild, or a copy of this file)
            except OSError:
                pass
        n += 1
        cand = f"{stem}-{n}.{ext}" if ext else f"{stem}-{n}"


def slugify_filename(name: str) -> str:
    base, dot, ext = (name or "file").rpartition(".")
    if not dot:
        base, ext = name or "file", ""
    s = slugify(base, 60, "file")
    return f"{s}.{slugify(ext, 10, '')}" if ext else s


def attachments_fm(
    db: Session, project_id: str, owner: tuple[str, str], refs: list[tuple[str, str]]
) -> list[dict[str, Any]]:
    from sqlalchemy import and_, or_

    if not refs:
        return []
    cond = or_(*[and_(Attachment.target_type == t, Attachment.target_id == i) for t, i in refs])
    out = []
    pre = vctx.prefetched(db, project_id, "atts")
    if pre is not None:
        found = sorted(
            (a for ref in refs for a in pre.get(ref, [])), key=lambda a: (a.created_at, a.id)
        )
    else:
        found = list(
            db.scalars(
                select(Attachment).where(cond).order_by(Attachment.created_at, Attachment.id)
            )
        )
    for a in found:
        e: dict[str, Any] = {"file": attachment_file(a)}
        _put(e, "caption", a.caption)
        if (a.target_type, a.target_id) != owner:
            e["on"] = f"{a.target_type}:{a.target_id}"
        e["name"] = a.filename
        e["type"] = a.content_type
        e["size"] = int(a.size_bytes)
        e["sha256"] = a.sha256
        if getattr(a, "produced_by_run_id", None):
            # night build (item 8): the run that made the file
            e["produced_by"] = vctx.ref_link(db, project_id, "run", a.produced_by_run_id)
        e["created"] = _created(a)
        _put_by(e, db, a)
        e["id"] = a.id
        out.append(e)
    return out


def _date_or_none(v: Any) -> date | None:
    try:
        return parse_date(v)
    except ValueError:
        return None
