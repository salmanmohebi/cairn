"""Read path of project folders (SPEC-V2 S.3): files -> DB.

- `ingest_path(db, project, path)`: one changed / new / deleted file (the watcher, the Files
  editor, tests). Records `<type>.edited_in_file` (or created_in_file / deleted_in_file) with the
  system actor; never writes the file back (ids of hand-made files are written later, when
  Cairn next writes that file). A bad file goes to Vault health (`vault_problems`).
- `rebuild_project(db, project_dir)`: parse every file and make the project-content tables and
  the search index match the folder. Events come from `.cairn/events/YYYY-MM.jsonl` (each event
  once, in time order; the database makes the hash chain again). Instance tables are not touched.
- `export_project(db, project)`: write every file from the DB (idempotent).
- `export_missing()`: export each project that has no folder yet (app startup).
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.orm import Session

from cairn.vault import context as vctx
from cairn.vault import engine, gitops, registry
from cairn.vault.fmt import (
    VaultParseError,
    is_date_only,
    local_date,
    parse_date,
    parse_datetime,
    parse_file,
    sha256_bytes,
    split_front_matter,
    trunc_seconds,
)

log = logging.getLogger(__name__)

TEXT_SUFFIXES = (".md", ".markdown", ".txt", ".yaml", ".yml", ".canvas", ".json", ".jsonl", ".csv")
_SYSTEM_FILES = {engine.README, engine.GITIGNORE, "project.md"}


# --------------------------------------------------------------------------- path helpers


# Top folders that Cairn never reads or serves. `shares/` held share-link settings in early v2
# folders; share links live only in the database now (SPEC-V2 S.5.10: permissions never come
# from files), so an old `shares/` folder is left alone and ignored.
RESERVED_DIRS = frozenset({"shares"})
# Folders deeper down that Cairn no longer reads (SPEC-V2 S.5.11: radar suggestions are not
# files). `cairn vault migrate-format` removes them.
RESERVED_SUBDIRS = ("literature/suggestions/",)


MAX_MD_BYTES = 5 * 1024 * 1024  # A11: a Markdown file larger than this is not read
MAX_IMPORT_FILES = 50_000  # A11: an imported folder with more files is refused


def walk(pdir: Path) -> list[str]:
    """All files of a project folder (POSIX paths), without ignored folders and temp files
    (the same rule as `ignored`, used by the watcher: editor lock files like `.#x.md` are not
    items). Cairn's own `.gitignore` is kept. Symbolic links are skipped (A11)."""
    out: list[str] = []
    for root, dirs, files in os.walk(pdir):
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in engine.IGNORED_DIRS
            and not d.startswith(".")
            and not (Path(root) / d).is_symlink()
        )
        rel_root = Path(root).relative_to(pdir)
        for f in sorted(files):
            if f.startswith(".cairn-") or f == ".DS_Store":
                continue
            if (Path(root) / f).is_symlink():
                continue
            rel = (rel_root / f).as_posix()
            rel = rel[2:] if rel.startswith("./") else rel
            if ignored(rel) and rel not in _SYSTEM_FILES:
                continue
            out.append(rel)
    return out


def ignored(path: str) -> bool:
    parts = path.split("/")
    return (
        any(p in engine.IGNORED_DIRS or (p.startswith(".") and p != ".") for p in parts[:-1])
        or parts[-1].startswith(".")
        or parts[-1].startswith("~")
        or parts[-1].endswith(("~", ".swp", ".swx", ".tmp"))
        or (len(parts) > 1 and parts[0] in RESERVED_DIRS)
        or path.startswith(RESERVED_SUBDIRS)
    )


def kind_of(path: str) -> tuple[str, Any]:
    """("project" | "radar" | "comments" | "canvas" | "entity" | "attachment" | "readme" |
    "free" | "other", serializer or None)."""
    from cairn.vault.serializers_v1 import OLD_RADAR_PATH, RADAR_PATH

    if path == "project.md":
        return "project", None
    if path == engine.README:
        return "readme", None
    if path in (RADAR_PATH, OLD_RADAR_PATH):
        return "radar", None
    if path.startswith("comments/"):
        return ("comments", None) if path.endswith(".md") else ("other", None)
    if path.startswith("attachments/"):
        return "attachment", None
    if path.endswith(".canvas"):
        ser = registry.serializer_for_path(path)
        return (
            ("canvas", ser) if ser is not None and ser.entity_type == "board" else ("other", None)
        )
    if path.endswith(".md"):
        ser = registry.serializer_for_path(path)
        if ser is not None:
            return "entity", ser
        return "free", None
    return "other", None


# --------------------------------------------------------------------------- problems


def set_problem(db: Session, project: Any, path: str, error: str) -> None:
    from cairn.models import VaultProblem

    row = db.scalar(
        select(VaultProblem).where(VaultProblem.project_id == project.id, VaultProblem.path == path)
    )
    if row is None:
        row = VaultProblem(project_id=project.id, path=path)
        db.add(row)
    row.error = error[:2000]
    row.seen_at = datetime.now(UTC)


def clear_problem(db: Session, project: Any, path: str) -> None:
    from cairn.models import VaultProblem

    db.execute(
        delete(VaultProblem).where(VaultProblem.project_id == project.id, VaultProblem.path == path)
    )


def _line_of(text: str, key: str | None) -> int | None:
    if not key:
        return None
    for i, line in enumerate(text.replace("\r\n", "\n").split("\n"), start=1):
        if re.match(rf"^{re.escape(key)}\s*:", line):
            return i
        if i > 400:
            break
    return None


def describe(problems: list[tuple[str | None, str]], text: str) -> str:
    parts = []
    for key, msg in problems:
        line = _line_of(text, key)
        parts.append(f"{msg} (line {line})" if line else msg)
    return "This file has a problem: " + "; ".join(parts)


# --------------------------------------------------------------------------- applying one entity


def _columns(model: Any) -> dict[str, Any]:
    return {c.key: c for c in model.__mapper__.column_attrs}


_SKIP_COLS = {"project_id", "updated_at"}


def _fk_target(model: Any, col: str) -> Any:
    column = model.__table__.columns.get(col)
    if column is None or not column.foreign_keys:
        return None
    fk = next(iter(column.foreign_keys))
    table = fk.column.table
    for mapper in model.registry.mappers:
        if mapper.local_table is table:
            return mapper.class_
    return None


def foreign_row(row: Any, other: Any) -> bool:
    """True when `other` is a content row of another project than `row` (a file may never point
    at, or take over, the rows of another project)."""
    mine = getattr(row, "project_id", None)
    theirs = getattr(other, "project_id", None)
    return mine is not None and theirs is not None and mine != theirs


def inside_folder(pdir: Path, rel: str, sub: str = "") -> Path | None:
    """The file `rel` inside the project folder (and inside `sub`, when given), or None when the
    path leaves it (`..`, an absolute path, a symlink that points out)."""
    if not rel or rel.startswith("/") or "\\" in rel or "\x00" in rel:
        return None
    if any(part in ("..", "") for part in rel.split("/")):
        return None
    try:
        base = (pdir / sub).resolve() if sub else pdir.resolve()
        full = (pdir / rel).resolve()
    except (OSError, RuntimeError):
        return None
    if full != base and base not in full.parents:
        return None
    return full


def set_values(
    db: Session, row: Any, values: dict[str, Any], deferred: list | None, problems: list
) -> None:
    """Set column values on a row; foreign keys are checked (a missing target -> None + a
    problem). In a rebuild (`deferred` is a list) foreign keys to content rows are set at the
    end, when every row exists."""
    model = type(row)
    cols = _columns(model)
    for key, value in values.items():
        if key not in cols or key in _SKIP_COLS or key == "id":
            continue
        target = _fk_target(model, key) if value else None
        if target is not None:
            if deferred is not None and target.__tablename__ not in ("users", "agents", "projects"):
                deferred.append((row, key, value, target))
                if getattr(row, key) is not None and db.get(target, getattr(row, key)) is None:
                    setattr(row, key, None)
                continue
            hit = db.get(target, value)
            if hit is None or foreign_row(row, hit):
                problems.append((None, f"{key} points to something that does not exist"))
                value = None
        if getattr(row, key) != value:
            setattr(row, key, value)


def _desired_links(
    db: Session, project: Any, raw: Any, problems: list
) -> set[tuple[str, str, str, str, str | None]]:
    """{(rel, dst_type, dst_id, note, stance)} from {rel: [wikilinks]}. `supports:` /
    `opposes:` / `informs:` are evidence links with that stance."""
    from cairn.enums import RELS
    from cairn.vault.serializers_v1 import FILE_RELS, STANCE_KEYS

    out: set[tuple[str, str, str, str, str | None]] = set()
    if not isinstance(raw, dict):
        return out
    for key, items in raw.items():
        rel = FILE_RELS.get(key, key)  # `related:` in files is the rel "relates"
        stance = key if key in STANCE_KEYS else None
        if rel not in RELS:
            continue
        if not isinstance(items, list):
            items = [items]
        for item in items:
            target, rest = vctx.split_link(item)
            hit = vctx.parse_ref(db, project.id, item)
            if hit is None:
                problems.append((rel, f"{rel} {item} points to nothing (broken link)"))
                continue
            note = rest[1:] if rest.startswith(" ") else rest
            if rel == "mentions" and rest == "":
                note = "wikilink"
            out.add((rel, hit[0], hit[1], note, stance))
    return out


def sync_links(
    db: Session, project: Any, src: tuple[str, str], desired: set[tuple[Any, ...]]
) -> None:
    """Make the links from `src` equal to `desired`: (rel, dst_type, dst_id, note) or
    (rel, dst_type, dst_id, note, stance) tuples. When the same evidence link is listed with
    and without a stance, the stance wins."""
    from cairn.models import Link

    existing = list(db.scalars(select(Link).where(Link.src_type == src[0], Link.src_id == src[1])))
    have = {(link.rel, link.dst_type, link.dst_id): link for link in existing}
    want: dict[tuple[str, str, str], str] = {}
    stances: dict[tuple[str, str, str], str | None] = {}
    for item in sorted(desired, key=lambda d: (len(d) > 4 and d[4] is not None, d)):
        r, t, i, note = item[:4]
        if (t, i) == src:
            continue
        want[(r, t, i)] = note
        stances[(r, t, i)] = item[4] if len(item) > 4 and r == "evidence" else None
    for key, link in have.items():
        if key not in want:
            db.delete(link)
            continue
        if link.note != want[key]:
            link.note = want[key]
        if (link.stance or None) != stances[key]:
            link.stance = stances[key]
    for key, note in want.items():
        if key not in have:
            db.add(
                __import__("cairn.models", fromlist=["Link"]).Link(
                    project_id=project.id,
                    src_type=src[0],
                    src_id=src[1],
                    rel=key[0],
                    dst_type=key[1],
                    dst_id=key[2],
                    note=note,
                    stance=stances[key],
                )
            )


def sync_reactions(
    db: Session, project: Any, target: tuple[str, str], raw: Any, problems: list
) -> None:
    from cairn.enums import REACTION_KINDS
    from cairn.models import Reaction

    want: set[tuple[str, str, str | None]] = set()
    if isinstance(raw, dict):
        for kind, people in raw.items():
            if kind not in REACTION_KINDS:
                problems.append(
                    (
                        "reactions",
                        f"reaction '{kind}' is unknown — use one of: {', '.join(REACTION_KINDS)}",
                    )
                )
                continue
            for who in people if isinstance(people, list) else [people]:
                uid, aid = vctx.parse_person(db, project.id, who)
                if uid is None:
                    problems.append(
                        ("reactions", f"reaction by '{who}': not a member of this project")
                    )
                    continue
                want.add((kind, uid, aid))
    existing = list(
        db.scalars(
            select(Reaction).where(
                Reaction.target_type == target[0], Reaction.target_id == target[1]
            )
        )
    )
    have = {(r.kind, r.user_id, r.agent_id): r for r in existing}
    for key, r in have.items():
        if key not in want:
            db.delete(r)
    for key in want:
        if key not in have:
            db.add(
                Reaction(
                    project_id=project.id,
                    target_type=target[0],
                    target_id=target[1],
                    kind=key[0],
                    user_id=key[1],
                    agent_id=key[2],
                )
            )


ATT_PATHS = "cairn_vault_att_paths"  # db.info: {attachment file: attachment id} (rebuild)


def sync_attachments(
    db: Session, project: Any, owner: tuple[str, str], raw: Any, pdir: Path, problems: list
) -> set[str]:
    """Update captions; in a rebuild, add rows (and stored bytes) for attachments that exist in
    the folder but not in the DB. Returns the attachment ids listed in the file."""
    from cairn import attachments as atts
    from cairn.models import Attachment

    seen: set[str] = set()
    if not isinstance(raw, list):
        return seen
    for e in raw:
        if not isinstance(e, dict) or not e.get("id"):
            continue
        aid = str(e["id"])
        seen.add(aid)
        if isinstance(e.get("file"), str) and e["file"].startswith("attachments/"):
            # the file name stays what it is (a rebuild keeps it, SPEC-V2 S.5.8)
            db.info.setdefault(ATT_PATHS, {}).setdefault(e["file"], aid)
        target = owner
        if e.get("on"):
            t, _, i = str(e["on"]).partition(":")
            target = (t, i)
        row = db.get(Attachment, aid)
        if row is not None and row.project_id != project.id:
            problems.append(("attachments", f"attachment {aid} belongs to another project"))
            continue
        if row is None:
            rel = str(e.get("file") or "")
            src = (
                inside_folder(pdir, rel, "attachments") if rel.startswith("attachments/") else None
            )
            if src is None or not src.is_file():
                problems.append(("attachments", f"attachment file {rel} is missing"))
                continue
            data = src.read_bytes()
            sha = sha256_bytes(data)
            suffix = Path(str(e.get("name") or rel)).suffix.lower()
            storage = Path(project.id) / sha[:2] / f"{aid}{suffix}"
            dest = atts.storage_root() / storage
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists():
                dest.write_bytes(data)
            uid, agent = vctx.parse_by_via(db, project.id, e.get("by"), e.get("via"))
            row = Attachment(
                id=aid,
                project_id=project.id,
                target_type=target[0],
                target_id=target[1],
                filename=str(e.get("name") or Path(rel).name),
                content_type=str(e.get("type") or "application/octet-stream"),
                size_bytes=len(data),
                sha256=sha,
                storage_path=storage.as_posix(),
                caption=str(e.get("caption") or ""),
                created_by_user_id=uid,
                created_by_agent_id=agent,
            )
            try:
                created = parse_datetime(e.get("created"))
            except ValueError:
                created = None
            if created:
                row.created_at = created
            row.produced_by_run_id = _produced_by(db, project, e, problems)
            db.add(row)
            continue
        caption = str(e.get("caption") or "")
        if row.caption != caption:
            row.caption = caption
        produced = _produced_by(db, project, e, problems)
        if row.produced_by_run_id != produced:
            row.produced_by_run_id = produced
        if not atts.file_path(row).exists():
            rel = str(e.get("file") or "")
            src = (
                inside_folder(pdir, rel, "attachments") if rel.startswith("attachments/") else None
            )
            if src is not None and src.is_file():
                dest = atts.file_path(row)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(src.read_bytes())
    return seen


def _produced_by(db: Session, project: Any, e: dict, problems: list) -> str | None:
    """Night build (item 8): the run of an attachment's `produced_by: "[[run]]"` (or None)."""
    raw = e.get("produced_by")
    if raw in (None, ""):
        return None
    hit = vctx.parse_ref(db, project.id, raw, ("run",))
    if hit is None:
        # in a rebuild the run may come later in the folder: keep the id of a "run:<id>" ref
        text = str(raw).strip().strip("[]")
        if text.startswith("run:") and len(text) > 4:
            return text[4:]
        problems.append(("attachments", f"produced_by {raw} points to nothing"))
        return None
    return hit[1]


_BAD: Any = object()
CREATED_HINTS = "cairn_vault_created_hints"  # db.info: {(type, id): first event time} (rebuild)


def created_value(db: Session, etype: str, row: Any, eid: str | None, raw: Any) -> Any:
    """The created_at for a `created:` value. Files hold a date (SPEC-V2 S.5.2): when the item
    has that date already, its exact time stays; in a rebuild the time of the item's first
    event is taken when it falls on that date. Returns None (keep), a datetime, or _BAD."""
    try:
        dt = parse_datetime(raw)
    except ValueError:
        return _BAD
    if dt is None or not is_date_only(raw):
        return dt
    try:
        day = parse_date(raw)
    except ValueError:
        return _BAD
    if row is not None and getattr(row, "created_at", None) is not None:
        if local_date(row.created_at) == day:
            return None  # same day: keep the exact time from the database
    hint = (db.info.get(CREATED_HINTS) or {}).get((etype, eid or getattr(row, "id", None)))
    if hint is not None and local_date(hint) == day:
        return trunc_seconds(hint)
    return dt


def reactions_of(fm: dict[str, Any]) -> dict[str, Any]:
    """{kind: [people]} from `reactions_like: [lena]` lists (and the older `reactions:` map)."""
    out: dict[str, Any] = {}
    old = fm.get("reactions")
    if isinstance(old, dict):
        for kind, people in old.items():
            out[str(kind)] = list(people) if isinstance(people, list) else [people]
    for key, people in fm.items():
        if key.startswith("reactions_") and len(key) > len("reactions_"):
            kind = key[len("reactions_") :]
            items = people if isinstance(people, list) else ([] if people is None else [people])
            out.setdefault(kind, [])
            out[kind] = list(dict.fromkeys([*out[kind], *items]))
    return out


def apply_entity(
    db: Session,
    project: Any,
    ser: registry.Serializer,
    path: str,
    fm: dict[str, Any],
    body: str,
    *,
    deferred: list | None = None,
) -> tuple[Any, list[tuple[str | None, str]], bool]:
    """Create or update the entity of one file. Returns (row, problems, created).
    Raises ValueError (FileProblem, VaultParseError) when the file cannot be used."""
    from cairn.db import next_number
    from cairn.vault.serializers_v1 import PROBLEMS

    db.info["cairn_vault_current_path"] = path
    db.info["cairn_vault_current_dir"] = str(engine.project_dir(project.slug))
    db.info.pop(engine.CHILD_SOCIAL_KEY, None)
    try:
        values = ser.from_file(db, project, fm, body)
    finally:
        db.info.pop("cairn_vault_current_path", None)
    values = dict(values or {})
    problems: list[tuple[str | None, str]] = list(values.pop(PROBLEMS, []) or [])
    child_key = ser.options.get("children")
    payload = values.pop(child_key, None) if child_key else None
    model = ser.model
    # which row?
    row = None
    ref = vctx.ref_of_path(db, project.id, path)
    if ref and ref[0] == ser.entity_type and ref[1]:
        row = db.get(model, ref[1])
    fid = str(values.get("id") or fm.get("id") or "").strip() or None
    if row is not None and fid and fid != row.id:
        problems.append(
            ("id", f"id {fid} does not match this file's item; the id was kept as {row.id}")
        )
    if row is None and fid:
        cand = db.get(model, fid)
        if cand is not None and cand.project_id == project.id:
            other = vctx.path_of(db, project.id, ser.entity_type, fid)
            pdir = engine.project_dir(project.slug)
            if other is not None and other != path and (pdir / other).exists():
                problems.append(
                    ("id", "this file is a copy of another item's file; it got a new id")
                )
                fid = None
            else:
                row = cand  # moved or renamed in Obsidian: the same item
        elif cand is not None:
            fid = None
    created = row is None
    if row is None:
        row = model(project_id=project.id)
        if fid:
            row.id = fid
    # standard keys
    if "created_at" not in values and "created" in fm and hasattr(row, "created_at"):
        dt = created_value(db, ser.entity_type, row if not created else None, fid, fm["created"])
        if dt is _BAD:
            problems.append(("created", f"created '{fm.get('created')}' is not a date"))
        elif dt is not None:
            values["created_at"] = dt
    if hasattr(row, "created_by_user_id") and "created_by_user_id" not in values:
        if "by" in fm or "created_by" in fm:
            uid, aid = vctx.parse_by_via(
                db, project.id, fm.get("by", fm.get("created_by")), fm.get("via")
            )
            values["created_by_user_id"] = uid
            values["created_by_agent_id"] = aid
        elif created:
            values["created_by_user_id"] = None
    if not created and values.get("number") is None and getattr(row, "number", None) is not None:
        values.pop("number", None)  # a hand-made file without a number keeps the item's number
    old_number = None if created else getattr(row, "number", None)
    if ser.entity_type == "finding" and engine._mode(db) == "ingest":
        _guard_check(row, created, values, problems)
    if ser.entity_type == "meeting" and not created and not values.get("raw"):
        values.pop("raw", None)  # the file holds the notes only; the app keeps the pasted text
    with db.no_autoflush:  # the new number is checked below, before the row is flushed
        set_values(db, row, values, deferred, problems)
        _fill_required(db, project, model, row, path, fm)
    if ser.options.get("numbered") and hasattr(row, "number"):
        num = getattr(row, "number", None)
        clash = None
        if num is not None:
            with db.no_autoflush:
                clash = (
                    db.scalar(
                        select(model.id).where(
                            model.project_id == project.id,
                            model.number == num,
                            model.id != row.id,
                        )
                    )
                    if row.id
                    else db.scalar(
                        select(model.id).where(model.project_id == project.id, model.number == num)
                    )
                )
        if clash is not None and old_number is not None and old_number != num:
            # a person changed the number by hand to one in use: the item keeps its number
            problems.append(
                ("number", f"number {num} is already used; this item keeps number {old_number}")
            )
            row.number = old_number
        elif num is None or clash is not None:
            if clash is not None:
                problems.append(
                    ("number", f"number {num} is already used; this item got a new number")
                )
            with db.no_autoflush:
                row.number = next_number(db, model, project.id)
    if created:
        db.add(row)
    db.flush()
    _remember_bad_values(db, project, ser, path, fm, row, problems)
    if payload is not None and ser.options.get("apply"):
        ser.options["apply"](db, project, row, payload)
    # links, reactions, attachments of the entity and of its children
    from cairn.enums import RELS
    from cairn.vault.serializers_v1 import FILE_RELS

    link_raw = {key: fm[key] for key in (*RELS, *FILE_RELS) if key in fm}
    desired = _desired_links(db, project, link_raw, problems)
    if ser.entity_type == "run" and getattr(row, "rerun_of_id", None):
        # night build (item 9): the `reruns` link is kept from `rerun_of:` / `rerun_kind:`
        desired = {d for d in desired if d[0] != "reruns"}
        desired.add(("reruns", "run", row.rerun_of_id, row.rerun_kind or "redo", None))
    sync_links(db, project, (ser.entity_type, row.id), desired)
    sync_reactions(db, project, (ser.entity_type, row.id), reactions_of(fm), problems)
    for (ct, cid), (links, reactions) in (db.info.pop(engine.CHILD_SOCIAL_KEY, None) or {}).items():
        sync_links(db, project, (ct, cid), _desired_links(db, project, links or {}, problems))
        sync_reactions(db, project, (ct, cid), reactions or {}, problems)
    sync_attachments(
        db,
        project,
        (ser.entity_type, row.id),
        fm.get("attachments"),
        engine.project_dir(project.slug),
        problems,
    )
    db.flush()
    return row, problems, created


_CHECK_KEYS = (
    "checked_by_user_id",
    "checked_at",
    "check_note",
    "check_items",
    "checked_sha",
    "checked_evidence_sha",
    "checked_commit",
)


def _guard_check(row: Any, created: bool, values: dict[str, Any], problems: list) -> None:
    """Decision D5: only a person other than the author marks a result as checked, in the app
    (it records who and when, with a check note). A file edit cannot do it: the result keeps
    its last status and Vault health says why. Who checked it and when cannot be changed in a
    file either. (A rebuild from the files keeps the checks the files hold.)"""
    old = None if created else row.status
    if values.get("status") == "checked" and old != "checked":
        keep = old or "draft"
        values["status"] = keep
        problems.append(
            (
                "status",
                "status 'checked' needs a check in the app by a person other than the author "
                f"(with a check note); the result stays '{keep}'",
            )
        )
    for k in _CHECK_KEYS:
        if created:
            values.pop(k, None)
        elif k in values and values[k] != getattr(row, k):
            values[k] = getattr(row, k)


_DATE_PREFIX = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")


def _fill_required(
    db: Session, project: Any, model: Any, row: Any, path: str, fm: dict[str, Any]
) -> None:
    """Defaults for keys a hand-made file may leave out (S.0.6: only `title` is needed): the slug
    comes from the file name, a meeting's date from the date at the start of the file name (or
    today). Without them the database refuses the row."""
    if hasattr(row, "slug") and "slug" in model.__table__.c and not getattr(row, "slug", None):
        from cairn.vault.fmt import slugify

        base = slugify(vctx.stem(path), 60, "") or slugify(
            str(getattr(row, "title", None) or getattr(row, "name", None) or ""), 60, "item"
        )
        slug, k = base, 2
        while db.scalar(
            select(model.id).where(
                model.project_id == project.id, model.slug == slug, model.id != (row.id or "")
            )
        ):
            slug, k = f"{base}-{k}", k + 1
        row.slug = slug
    if (
        model.__tablename__ == "meetings"
        and hasattr(row, "date")
        and getattr(row, "date", None) is None
    ):
        from datetime import date as _date

        m = _DATE_PREFIX.match(vctx.stem(path))
        day = None
        if m:
            try:
                day = _date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                day = None
        row.date = day or _date.today()


def _friendly_error(exc: Exception) -> str:
    """A short message for a file problem; database errors never show SQL to people."""
    from sqlalchemy.exc import IntegrityError

    if isinstance(exc, IntegrityError):
        msg = str(getattr(exc, "orig", exc))
        m = re.search(r"NOT NULL constraint failed: \w+\.(\w+)", msg)
        if m:
            return f"'{m.group(1)}' is missing — add a line '{m.group(1)}: ...' to the front matter"
        m = re.search(r"UNIQUE constraint failed: [\w.]+\.(\w+)", msg)
        if m:
            return (
                f"another item already uses this {m.group(1)}; change '{m.group(1)}:' in the file"
            )
        return "the file's values do not fit together (the database refused them)"
    return str(exc)


def _remember_bad_values(
    db: Session,
    project: Any,
    ser: registry.Serializer,
    path: str,
    fm: dict[str, Any],
    row: Any,
    problems: list[tuple[str | None, str]],
) -> None:
    """A key with a value Cairn cannot use (an unknown status, a typo) keeps the item's last
    good state. Remember that state, so Cairn's next write of the file keeps the person's text
    for that key as long as nobody changed the key in the app (engine.keep_bad_values)."""
    from cairn.vault.fmt import plain
    from cairn.vault.serializers_v1 import KEEP_ON_BAD_KINDS, SPECS, encode

    spec = SPECS.get(ser.entity_type)
    bad = {k for k, _m in problems if k}
    kept: dict[str, Any] = {}
    if spec is not None and bad:
        for f in spec.fields:
            if f.key in bad and f.key in fm and f.kind in KEEP_ON_BAD_KINDS:
                try:
                    kept[f.key] = plain(encode(db, row, f))
                except Exception:  # noqa: BLE001 - nothing to keep
                    continue
    engine.set_bad_values(project.id, path, kept)


def sync_text_mentions(db: Session, project: Any, etype: str, row: Any) -> None:
    """A person may add [[wikilinks]] in an editor: make the `mentions` links follow the text
    (like the API does). Discussions: each post."""
    from cairn.models import Post
    from cairn.vault.serializers_v1 import MENTION_FIELDS
    from cairn.wikilinks import sync_mentions

    targets: list[tuple[str, Any]] = []
    if etype in MENTION_FIELDS:
        targets.append((etype, row))
    if etype == "thread":
        targets += [("post", p) for p in db.scalars(select(Post).where(Post.thread_id == row.id))]
    for t, r in targets:
        texts = [getattr(r, f, "") or "" for f in MENTION_FIELDS[t]]
        try:
            with db.begin_nested():
                sync_mentions(db, project.id, None, (t, r.id), *texts)
        except Exception:  # noqa: BLE001 - mentions are a convenience
            log.exception("vault: could not sync mentions of %s", t)


def add_text_mentions(db: Session, project: Any) -> int:
    """Rebuild: [[wikilinks]] typed in a body (and not yet in its `mentions:` list) become
    `mentions` links again, like the live read path makes them. Only adds links."""
    from cairn.links import LinkError, Ref, add_link
    from cairn.models import Link, Post
    from cairn.vault.serializers_v1 import MENTION_FIELDS
    from cairn.wikilinks import WIKILINK_NOTE, resolve_all

    n = 0
    for etype, fields in MENTION_FIELDS.items():
        ser = registry.get_serializer(etype)
        model = ser.model if ser is not None else (Post if etype == "post" else None)
        if model is None or not hasattr(model, "project_id"):
            continue
        for row in db.scalars(select(model).where(model.project_id == project.id)):
            texts = [getattr(row, f, "") or "" for f in fields]
            if not any("[[" in t for t in texts):
                continue
            src = Ref(etype, row.id)
            have = {
                (lk.dst_type, lk.dst_id)
                for lk in db.scalars(
                    select(Link).where(
                        Link.src_type == etype, Link.src_id == row.id, Link.rel == "mentions"
                    )
                )
            }
            for text in texts:
                try:
                    found, _missing = resolve_all(db, project.id, text)
                except Exception:  # noqa: BLE001 - mentions are a convenience
                    continue
                for _w, ref in found:
                    if ref == src or (ref.type, ref.id) in have:
                        continue
                    try:
                        with db.begin_nested():
                            add_link(
                                db,
                                project.id,
                                None,
                                src,
                                "mentions",
                                ref,
                                WIKILINK_NOTE,
                                record=False,
                            )
                        have.add((ref.type, ref.id))
                        n += 1
                    except (LinkError, Exception):  # noqa: BLE001
                        continue
    return n


def index_row(db: Session, project: Any, ser: registry.Serializer, row: Any) -> None:
    from cairn.entities import entity_title
    from cairn.search import index_entity

    search = ser.options.get("search")
    if search is not None:
        title, body = search(row)
    else:
        title = entity_title(ser.entity_type, row)
        body = ""
        for col in ("body", "summary", "why", "notes", "description", "intent", "prompt"):
            if isinstance(getattr(row, col, None), str):
                body = getattr(row, col)
                break
    index_entity(db, project.id, ser.entity_type, row.id, title or "", body or "")


def _index_note(db: Session, note: Any, board: Any) -> None:
    """Search entry of a sticky note on an (old) idea board. Boards have no pages any more, but
    their files stay in the project folder and their notes stay searchable."""
    from cairn.search import index_entity

    text = " ".join((note.text or "").split())
    title = text if len(text) <= 120 else text[:119] + "…"
    body = "\n".join(x for x in (note.cluster, f"Board: {board.title}") if x)
    index_entity(db, note.project_id, "note", note.id, title, body)


def index_children(db: Session, project: Any, owner: tuple[str, str] | None = None) -> int:
    """Put the rows that live inside other files in the search index, the same way the app
    does: posts (and the thread with its first post), board notes, review points, pointers,
    attachments, comments and the project itself. `owner` = only the rows of one item (after
    a hand edit of its file); None = the whole project (rebuild). Returns how many rows."""
    from cairn.api.data import _index_pointer
    from cairn.api.submissions import _index_point
    from cairn.api.threads import _index_post, _index_thread
    from cairn.entities import entity_title, get_entity
    from cairn.models import Attachment, Board, BoardNote, Comment, Post, Thread
    from cairn.models.data import Pointer
    from cairn.models.submissions import ReviewPoint, Submission
    from cairn.search import index_entity

    pid = project.id
    n = 0
    otype, oid = owner if owner else (None, None)

    def want(t: str) -> bool:
        return otype is None or otype == t

    if want("thread"):
        stmt = select(Thread).where(Thread.project_id == pid)
        if oid:
            stmt = stmt.where(Thread.id == oid)
        for t in db.scalars(stmt):
            _index_thread(db, t)
            for p in db.scalars(select(Post).where(Post.thread_id == t.id)):
                _index_post(db, t, p)
                n += 1
    if want("board"):
        stmt = select(Board).where(Board.project_id == pid)
        if oid:
            stmt = stmt.where(Board.id == oid)
        for b in db.scalars(stmt):
            for note in db.scalars(select(BoardNote).where(BoardNote.board_id == b.id)):
                _index_note(db, note, b)
                n += 1
    if want("submission"):
        stmt = select(Submission).where(Submission.project_id == pid)
        if oid:
            stmt = stmt.where(Submission.id == oid)
        for sub in db.scalars(stmt):
            for rp in db.scalars(select(ReviewPoint).where(ReviewPoint.submission_id == sub.id)):
                _index_point(db, sub, rp)
                n += 1
    stmt = select(Pointer).where(Pointer.project_id == pid)
    if otype:
        stmt = stmt.where(Pointer.owner_type == otype, Pointer.owner_id == oid)
    for ptr in db.scalars(stmt):
        _index_pointer(db, ptr)
        n += 1
    stmt = select(Attachment).where(Attachment.project_id == pid)
    if otype:
        stmt = stmt.where(Attachment.target_type == otype, Attachment.target_id == oid)
    for a in db.scalars(stmt):
        index_entity(db, pid, "attachment", a.id, a.caption or a.filename, a.filename)
        n += 1
    stmt = select(Comment).where(Comment.project_id == pid)
    if otype:
        stmt = stmt.where(Comment.target_type == otype, Comment.target_id == oid)
    titles: dict[tuple[str, str], str] = {}
    for c in db.scalars(stmt):
        key = (c.target_type, c.target_id)
        if key not in titles:
            row = get_entity(db, pid, c.target_type, c.target_id) if c.target_type else None
            titles[key] = (
                entity_title(c.target_type, row) if row is not None else str(c.target_id or "")
            )
        body = "\n".join(x for x in (c.body, c.suggestion or "") if x)
        index_entity(db, pid, "comment", c.id, f"Comment on {titles[key]}", body)
        n += 1
    if otype is None or otype == "project":
        index_entity(
            db,
            pid,
            "project",
            pid,
            project.name,
            f"{project.description or ''}\n{project.start_here or ''}",
        )
        n += 1
    return n


def _event(
    db: Session, project: Any, kind: str, etype: str, eid: str, summary: str, payload: dict
) -> None:
    from cairn.events import record_event

    # the person who saved the file in the Files editor, else the system actor ("files")
    record_event(
        db, project.id, db.info.get("cairn_vault_actor"), kind, etype, eid, summary, payload
    )


# --------------------------------------------------------------------------- ingest one file


def ingest_path(db: Session, project: Any, path: str) -> dict[str, Any] | None:
    """Apply one changed / new / deleted file. Returns {"action", "path", ...} or None when the
    file did not change since Cairn last wrote or read it. A file that was read (or found
    deleted) is staged in the next git commit (only such paths are staged, SPEC-V2 S.5.13)."""
    path = path.replace("\\", "/").lstrip("/")
    if not path or ignored(path) or ".." in path.split("/"):
        return None
    if (engine.project_dir(project.slug) / path).is_dir():
        return None  # a folder is never staged by name (git would take every file in it)
    with engine.project_scope(project):
        result = _ingest_path(db, project, path)
    if result is not None or kind_of(path)[0] in ("readme", "other", "attachment"):
        engine.touch(db, project.id, path)
    return result


def _ingest_path(db: Session, project: Any, path: str) -> dict[str, Any] | None:
    from cairn.models import VaultFile

    pdir = engine.project_dir(project.slug)
    full = pdir / path
    kind, ser = kind_of(path)
    vf = db.scalar(
        select(VaultFile).where(VaultFile.project_id == project.id, VaultFile.path == path)
    )
    if kind in ("readme", "other"):
        return None
    if full.is_symlink() or any(
        (pdir / Path(*Path(path).parts[:i])).is_symlink() for i in range(1, len(Path(path).parts))
    ):
        # A11: a link could point anywhere on the server; Cairn never reads through one
        set_problem(db, project, path, "This is a symbolic link. Cairn does not read links.")
        return {"action": "problem", "path": path}
    if not full.exists():
        return _ingest_deleted(db, project, path, kind, ser, vf)
    if not full.is_file():
        return None
    if kind in ("entity", "free", "comments", "project", "radar") and (
        full.stat().st_size > MAX_MD_BYTES
    ):
        set_problem(db, project, path, "This file is larger than 5 MB, so Cairn does not read it.")
        return {"action": "problem", "path": path}
    try:
        data = full.read_bytes()
    except OSError as exc:
        set_problem(db, project, path, f"Could not read the file: {exc}")
        return {"action": "problem", "path": path}
    sha = sha256_bytes(data)
    if vf is not None and vf.sha256 == sha:
        return None
    if kind == "attachment":
        engine._record(
            db, project, path, sha, (vf.entity_type, vf.entity_id) if vf else (None, None)
        )
        return None
    if kind == "entity" and vf is None and ser is not None:
        _follow_rename(db, project, pdir, path, sha, ser)
    if kind == "canvas":
        md = path[: -len(".canvas")] + ".md"
        engine._record(db, project, path, sha, (None, None))
        # the canvas is the source here: Cairn does not write it back while reading it
        db.info.setdefault(engine.SKIP_KEY, set()).add((project.id, path))
        if (pdir / md).exists():
            return _ingest_text(
                db, project, md, (pdir / md).read_bytes(), "entity", ser, force=True
            )
        return None
    return _ingest_text(db, project, path, data, kind, ser)


def _rewrite_inbound(db: Session, project: Any, etype: str, eid: str) -> None:
    """The file of an item got a new name (renamed or moved by hand). Cairn stores ids, so the
    links still work in the app, but other files name the item by its old file name in the
    lists Cairn writes (`mentions:`, `relates:`, comment `target:`). Write those files again,
    so a rebuild finds the links (S.0.6). Text a person typed in a body is never changed."""
    from cairn.models import Comment, Link

    st = engine._state(db)
    for src_type, src_id in db.execute(
        select(Link.src_type, Link.src_id).where(
            Link.project_id == project.id, Link.dst_type == etype, Link.dst_id == eid
        )
    ).all():
        st.pending.append(("ref", project.id, src_type, src_id))
    if db.scalar(
        select(Comment.id).where(Comment.target_type == etype, Comment.target_id == eid).limit(1)
    ):
        st.pending.append(("ref_comments", project.id, etype, eid))


def _merge_waiting_write(db: Session, project: Any, ser: Any, path: str, text: str) -> str:
    """The person saved the file again while an app change to it waited for the quiet window
    (S.0.6). Their editor did not see the app change (a vote, the id, the number), so a key
    missing in their save is not a deletion: merge per key with their previous save as the base
    (engine.three_way). Returns the text to read."""
    base = engine.hand_base(project.id, path)
    if base is None or engine.deferred_for(project.id, path) is None:
        return text
    ref = vctx.ref_of_path(db, project.id, path)
    if not ref or ref[0] != ser.entity_type or not ref[1] or ser.model is None:
        return text
    row = db.get(ser.model, ref[1])
    if row is None:
        return text
    base_parts, disk_parts = engine._parts(base), engine._parts(text)
    if base_parts is None or disk_parts is None:
        return text
    try:
        fm_s, body = ser.to_file(db, row)
        new = engine._parts(engine.render_file(engine.assemble(db, ser, row, fm_s), body))
    except Exception:  # noqa: BLE001 - read the file as it is
        log.exception("vault: could not merge %s", path)
        return text
    if new is None:
        return text
    out_fm, out_body, _took, _conflicts = engine.three_way(base_parts, disk_parts, new)
    return engine.render_file(out_fm, out_body)


def _follow_rename(db: Session, project: Any, pdir: Path, path: str, sha: str, ser: Any) -> None:
    """A new file with the same content as a file that is gone (a rename or move in Obsidian of
    a hand-made file that has no `id:` yet): the same item (SPEC-V2 S.0.6)."""
    from cairn.models import VaultFile

    for vf in db.scalars(
        select(VaultFile).where(
            VaultFile.project_id == project.id,
            VaultFile.sha256 == sha,
            VaultFile.entity_type == ser.entity_type,
            VaultFile.path != path,
        )
    ):
        if vf.entity_id and not (pdir / vf.path).exists():
            vctx.remember_path(db, project.id, path, vf.entity_type, vf.entity_id)
            return


def _ingest_text(
    db: Session, project: Any, path: str, data: bytes, kind: str, ser: Any, force: bool = False
) -> dict[str, Any] | None:
    from cairn.models import VaultFile

    sha = sha256_bytes(data)
    vf = db.scalar(
        select(VaultFile).where(VaultFile.project_id == project.id, VaultFile.path == path)
    )
    if not force and vf is not None and vf.sha256 == sha:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        set_problem(db, project, path, "This file is not UTF-8 text.")
        return {"action": "problem", "path": path}
    if kind == "entity" and ser is not None:
        text = _merge_waiting_write(db, project, ser, path, text)
    skip = {(project.id, path)}
    try:
        with db.begin_nested(), engine.mode(db, "ingest", skip):
            result = _apply_text(db, project, path, text, kind, ser)
            engine._record(db, project, path, sha, result.pop("_entity", (None, None)), data)
            if vf is None and result.get("action") == "edited" and result.get("type"):
                # a renamed or moved file: other files name it by its old file name
                _rewrite_inbound(db, project, result["type"], result["id"])
    except (ValueError, VaultParseError) as exc:
        set_problem(db, project, path, f"This file could not be read: {_friendly_error(exc)}")
        return {"action": "problem", "path": path, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - never crash on a file
        from sqlalchemy.exc import IntegrityError

        if isinstance(exc, IntegrityError):
            log.warning("vault: could not ingest %s: %s", path, exc.orig)
        else:
            log.exception("vault: could not ingest %s", path)
        msg = _friendly_error(exc)
        set_problem(db, project, path, f"This file could not be read: {msg}")
        return {"action": "problem", "path": path, "error": msg}
    problems = result.pop("problems", [])
    if kind in ("entity", "free") and path.endswith(".md"):
        problems = [*problems, *_same_name_problem(db, project, path)]
    if problems:
        set_problem(db, project, path, describe(problems, text))
    else:
        clear_problem(db, project, path)
    return result


def _same_name(db: Session, project: Any, path: str) -> list[str]:
    """Other note files of the project with the same file name (case-insensitive). Obsidian
    resolves `[[name]]` by name, so two such files make links ambiguous (S.5.3)."""
    pdir = engine.project_dir(project.slug)
    vctx.ref_of_path(db, project.id, path)  # loads the names
    c = vctx.ctx(db, project.id)
    return [
        p
        for p in c.by_name.get(vctx.stem(path).lower(), [])
        if p != path and p != engine.README and (pdir / p).exists()
    ]


def _same_name_problem(db: Session, project: Any, path: str) -> list[tuple[str | None, str]]:
    same = _same_name(db, project, path)
    if not same:
        return []
    name = vctx.stem(path)
    return [
        (
            None,
            f"another file has the same name '{name}' ({', '.join(same)}); in Obsidian "
            f"the link [[{name}]] may open the wrong file — rename one of them",
        )
    ]


def _apply_text(
    db: Session, project: Any, path: str, text: str, kind: str, ser: Any
) -> dict[str, Any]:
    from cairn.models import Comment
    from cairn.search import index_entity

    if kind == "project":
        fm, body = parse_file(text)
        db.info.pop("cairn_vault_tz_changed", None)
        drift = apply_project(db, project, fm, body, update_only=True)
        if db.info.pop("cairn_vault_tz_changed", None):
            # times in files are in the project's time zone: write them again in the new one
            # (the database keeps UTC, so nothing changes in the app)
            rewrite_all(db, project)
        index_children(db, project, ("project", project.id))
        _event(
            db,
            project,
            "project.edited_in_file",
            "project",
            project.id,
            "Edited the project file project.md",
            {"path": path},
        )
        return {
            "action": "edited",
            "path": path,
            "_entity": ("project", project.id),
            "problems": drift,
        }
    if kind == "radar":
        n = apply_radar(db, project, text)
        _event(
            db,
            project,
            "radar.edited_in_file",
            "project",
            project.id,
            f"Edited the literature radar file ({n} searches)",
            {"path": path},
        )
        return {"action": "edited", "path": path}
    if kind == "comments":
        fm, body = parse_file(text)
        owner = _comments_owner(db, project, path, fm)
        if owner is None:
            raise ValueError("The comments file does not belong to any item (check 'target').")
        apply_comments(db, project, owner, fm, body, None)
        index_children(db, project, owner)
        _event(
            db,
            project,
            "comment.edited_in_file",
            owner[0],
            owner[1],
            f"Edited comments in the file {path}",
            {"path": path},
        )
        return {"action": "edited", "path": path}
    if kind == "free":
        fm, body = _safe_parse(text)
        title = str(fm.get("title") or "") if isinstance(fm, dict) else ""
        if not title:
            m = re.search(r"(?m)^# +(.+)$", body)
            title = m.group(1).strip() if m else vctx.stem(path)
        index_entity(db, project.id, "file", path, title, body)
        return {"action": "indexed", "path": path}
    if kind == "entity":
        fm, body = parse_file(text)
        row, problems, created = apply_entity(db, project, ser, path, fm, body)
        sync_text_mentions(db, project, ser.entity_type, row)
        if created:
            restore_inbound_links(db, project, ser.entity_type, row.id)
        index_row(db, project, ser, row)
        index_children(db, project, (ser.entity_type, row.id))
        from cairn.entities import entity_title

        title = entity_title(ser.entity_type, row)
        verb = "created_in_file" if created else "edited_in_file"
        what = "Created" if created else "Edited"
        payload: dict[str, Any] = {"path": path}
        if problems:  # values Cairn could not use: the item kept its last good state
            payload["problems"] = [m for _k, m in problems][:20]
        if getattr(row, "stage", None) and isinstance(row.stage, str):
            payload["stage"] = row.stage
        _event(
            db,
            project,
            f"{ser.entity_type}.{verb}",
            ser.entity_type,
            row.id,
            f'{what} "{title}" in the file {path}',
            payload,
        )
        if ser.entity_type == "meeting" and not created:
            from cairn.api.meetings import sync_done_items

            # a box ticked in the file (`- [x] ...`) closes the task made from that line
            sync_done_items(db, project, db.info.get("cairn_vault_actor"), row)
        # comments on this item may now have a file to live next to
        if db.scalar(
            select(Comment.id)
            .where(Comment.target_type == ser.entity_type, Comment.target_id == row.id)
            .limit(1)
        ):
            pass
        return {
            "action": "created" if created else "edited",
            "path": path,
            "type": ser.entity_type,
            "id": row.id,
            "problems": problems,
            "_entity": (ser.entity_type, row.id),
        }
    return {"action": "ignored", "path": path}


def _safe_parse(text: str) -> tuple[dict[str, Any], str]:
    try:
        return parse_file(text)
    except ValueError:
        return {}, text


def _ingest_deleted(
    db: Session, project: Any, path: str, kind: str, ser: Any, vf: Any
) -> dict[str, Any] | None:
    from cairn.entities import entity_title
    from cairn.links import remove_links_of
    from cairn.search import remove_entity

    clear_problem(db, project, path)
    if vf is None:
        return None
    result: dict[str, Any] = {"action": "deleted", "path": path}
    if kind == "entity" and vf.entity_type and vf.entity_id:
        from cairn.models import VaultFile

        others = db.scalars(
            select(VaultFile.path).where(
                VaultFile.project_id == project.id,
                VaultFile.entity_type == vf.entity_type,
                VaultFile.entity_id == vf.entity_id,
                VaultFile.path != path,
            )
        )
        pdir = engine.project_dir(project.slug)
        now = next((o for o in others if (pdir / o).exists()), None)
        if now:
            # renamed or moved (e.g. in Obsidian): the item lives on in its new file
            db.delete(vf)
            vctx.drop_vf_row(db, project.id, path)
            vctx.forget_path(db, project.id, path)
            vctx.remember_path(db, project.id, now, vf.entity_type, vf.entity_id)
            db.flush()
            _move_comments_file(db, project, pdir, path, now)
            return {"action": "moved", "path": path, "to": now}
    skip = {(project.id, path)}
    with engine.mode(db, "ingest", skip):
        if kind == "entity" and ser is not None and vf.entity_id:
            row = db.get(ser.model, vf.entity_id)
            if row is not None and row.project_id == project.id:
                title = entity_title(ser.entity_type, row)
                # links that other files have to this item: kept in the event, so they come
                # back when the file comes back (an undo, Obsidian's .trash, a git checkout)
                inbound = _inbound_links(db, project, ser.entity_type, row.id)
                remove_links_of(db, (ser.entity_type, row.id))
                remove_entity(db, ser.entity_type, row.id)
                db.delete(row)
                db.flush()
                _event(
                    db,
                    project,
                    f"{ser.entity_type}.deleted_in_file",
                    ser.entity_type,
                    vf.entity_id,
                    f'Deleted "{title}": its file {path} was removed',
                    {"path": path, **({"inbound_links": inbound} if inbound else {})},
                )
                result.update({"type": ser.entity_type, "id": vf.entity_id})
        elif kind == "free":
            remove_entity(db, "file", path)
        elif kind == "comments":
            # files are the truth: a comments file removed by hand removes its comments
            n = _delete_comments_of_file(db, project, path)
            if n:
                result["comments_deleted"] = n
        elif kind == "project":
            set_problem(db, project, path, "project.md was removed. Cairn will write it again.")
        db.delete(vf)
        vctx.drop_vf_row(db, project.id, path)
        vctx.forget_path(db, project.id, path)
        db.flush()
    return result


def _delete_comments_of_file(db: Session, project: Any, path: str) -> int:
    """The comments file `path` was removed by hand: remove the comments it held (only when it
    was the item's current comments file). Returns how many comments went away."""
    from cairn.models import Comment

    owner = _comments_owner(db, project, path, {})
    if owner is None or owner[0] == "project":
        return 0
    pdir = engine.project_dir(project.slug)
    current = engine.comments_path(db, project, owner)
    if current != path and (pdir / current).exists():
        return 0  # an old copy; the item's comments live in the other file
    refs = engine.comment_refs(db, owner) if owner[0] != "file" else [owner]
    cond = or_(*[and_(Comment.target_type == t, Comment.target_id == i) for t, i in refs])
    before = db.scalar(
        select(func.count()).select_from(Comment).where(Comment.project_id == project.id, cond)
    )
    if not before:
        return 0
    apply_comments(db, project, owner, {}, "", None)
    index_children(db, project, owner)
    _event(
        db,
        project,
        "comment.deleted_in_file",
        owner[0],
        owner[1],
        f"Deleted {before} comment{'s' if before != 1 else ''}: the file {path} was removed",
        {"path": path},
    )
    return int(before)


def _move_comments_file(db: Session, project: Any, pdir: Path, old: str, new: str) -> None:
    """The comments of an item live in `comments/<same path>.md`: when the item's file is
    renamed or moved, its comments file moves with it (else a rebuild could not tell whose
    comments they are, and the next comment would make a second file)."""
    new_c = engine.sidecar_path(new)
    old_c = engine.sidecar_path(old)
    if not (pdir / old_c).is_file():
        old_c = engine.legacy_sidecar_path(old)
    src, dest = pdir / old_c, pdir / new_c
    if not src.is_file() or dest.exists():
        return
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src, dest)
    except OSError:
        log.exception("vault: could not move %s to %s", old_c, new_c)
        return
    row = vctx.vf_row(db, project.id, old_c)
    if row is not None:
        db.delete(row)
    vctx.drop_vf_row(db, project.id, old_c)
    vctx.forget_path(db, project.id, old_c)
    clear_problem(db, project, old_c)
    engine.touch(db, project.id, old_c)
    db.flush()
    ingest_path(db, project, new_c)


def _inbound_links(db: Session, project: Any, etype: str, eid: str) -> list[list[str]]:
    """[[src_type, src_id, rel, note]] of the links from other items to this one."""
    from cairn.models import Link

    return [
        [lk.src_type, lk.src_id, lk.rel, lk.note or ""]
        for lk in db.scalars(
            select(Link)
            .where(
                Link.project_id == project.id,
                Link.dst_type == etype,
                Link.dst_id == eid,
            )
            .order_by(Link.created_at, Link.id)
        )
        if (lk.src_type, lk.src_id) != (etype, eid)
    ]


def restore_inbound_links(db: Session, project: Any, etype: str, eid: str) -> int:
    """An item whose file came back (same id): add again the links other items had to it when
    its file was removed (from the last `<type>.deleted_in_file` event). The files of those
    items are written again with the links. Returns how many came back."""
    from cairn import entities
    from cairn.links import LinkError, add_link
    from cairn.models import Event

    ev = db.scalar(
        select(Event)
        .where(
            Event.project_id == project.id,
            Event.kind == f"{etype}.deleted_in_file",
            Event.entity_id == eid,
        )
        .order_by(Event.seq.desc())
        .limit(1)
    )
    if ev is None:
        return 0
    n = 0
    for item in (ev.payload or {}).get("inbound_links") or []:
        try:
            st, sid, rel, note = (str(x) for x in item)
        except (TypeError, ValueError):
            continue
        if entities.get_entity(db, project.id, st, sid) is None:
            continue
        try:
            add_link(db, project.id, None, (st, sid), rel, (etype, eid), note, record=False)
            n += 1
        except LinkError:
            continue
    db.flush()
    return n


def _comments_owner(
    db: Session, project: Any, path: str, fm: dict[str, Any]
) -> tuple[str, str] | None:
    inner = path[len("comments/") :]
    m = re.match(r"^_other/([a-z_]+)/(.+)\.md$", inner)
    if m:
        return m.group(1), m.group(2)
    for cand in engine.sidecar_targets(inner):
        ref = vctx.ref_of_path(db, project.id, cand)
        if ref and ref[0] and ref[1]:
            return ref[0], ref[1]
        if (engine.project_dir(project.slug) / cand).exists() and kind_of(cand)[0] == "free":
            return "file", cand
    hit = vctx.parse_ref(db, project.id, fm.get("target")) if fm.get("target") else None
    if hit is None:
        # an old comments file left behind by a rename: its comments still know their item
        from cairn.models import Comment

        for e in fm.get("comments") or []:
            if not isinstance(e, dict) or not e.get("id") or e.get("on"):
                continue
            c = db.get(Comment, str(e["id"]))
            if c is None or c.project_id != project.id:
                continue
            own = engine.owner_of(db, project.id, c.target_type, c.target_id)
            if own is None:
                continue
            # only when the item has no comments file of its own (else two files would fight)
            current = engine.comments_path(db, project, own)
            if current != path and (engine.project_dir(project.slug) / current).exists():
                return None
            return own
    return hit


# --------------------------------------------------------------------------- special files


def apply_project(
    db: Session,
    project: Any,
    fm: dict[str, Any],
    body: str,
    *,
    update_only: bool,
    restore_access: bool = False,
) -> list[tuple[str | None, str]]:
    """Apply project.md. Returns soft problems (for Vault health).

    Permissions never come from an edited file (SPEC-V2 L, S.5.10): members, visibility,
    archiving, the git remote and the sharing settings change only in the app. The members list
    in project.md is a read-only mirror. Only `restore_access=True` (a rebuild that has to
    create the project because the database does not have it: a restore or an import by an
    admin) takes them from the folder, as a starting point."""
    from cairn.models import Membership, User
    from cairn.vault.serializers_v1 import TIMEZONE_SETTING, project_from_file

    values = project_from_file(fm, body)
    if values["id"] != project.id:
        raise ValueError("project.md has the id of another project.")
    keys: tuple[str, ...] = ("name", "description", "start_here")
    if hasattr(project, "agent_rules") and (project.agent_rules or "") != values["agent_rules"]:
        project.agent_rules = values["agent_rules"]
    if restore_access:
        keys += ("archived_at", "vault_remote", "settings")
        if values.get("has_visibility"):
            keys += ("visibility",)
    for key in keys:
        if getattr(project, key) != values[key]:
            setattr(project, key, values[key])
    # the time zone of the times in files is not a permission: it follows the file
    tz = values.get("timezone")
    if tz is not None and (project.settings or {}).get(TIMEZONE_SETTING, "UTC") != tz:
        settings = dict(project.settings or {})
        before = settings.get(TIMEZONE_SETTING, "UTC")
        if tz == "UTC":
            settings.pop(TIMEZONE_SETTING, None)
        else:
            settings[TIMEZONE_SETTING] = tz
        project.settings = settings
        if before != tz and not restore_access:
            db.info["cairn_vault_tz_changed"] = True
    if not restore_access:
        # handles of past contributors (not members) only help to read authors: keep them
        people = (values.get("settings") or {}).get(vctx.PEOPLE_SETTING) or {}
        have = dict((project.settings or {}).get(vctx.PEOPLE_SETTING) or {})
        extra = {k: v for k, v in people.items() if k not in have}
        if extra and not update_only:
            settings = dict(project.settings or {})
            settings[vctx.PEOPLE_SETTING] = {**have, **extra}
            project.settings = settings
    if values.get("created_at") and not update_only:
        raw = fm.get("created")
        same_day = (
            is_date_only(raw)
            and project.created_at is not None
            and local_date(project.created_at) == parse_date(raw)
        )
        if not same_day:  # a date in the file: the exact time stays when it is the same day
            project.created_at = values["created_at"]
    if values.get("created_by") and not update_only:
        uid = (
            next(
                (
                    m["user_id"]
                    for m in values["members"]
                    if m["user_id"]
                    and (m["handle"] or "").lower() == str(values["created_by"]).lower()
                ),
                None,
            )
            or vctx.parse_person(db, project.id, values["created_by"])[0]
        )
        if uid and db.get(User, uid) is not None:
            project.created_by_user_id = uid
    members = values["members"]
    if not restore_access:
        return _access_drift(db, project, values)
    if not members:
        return []  # never remove every member
    if not any(m["role"] == "owner" for m in members):
        raise ValueError("project.md must list at least one owner.")
    existing = {
        m.user_id: m
        for m in db.scalars(select(Membership).where(Membership.project_id == project.id))
    }
    wanted: set[str] = set()
    for m in members:
        if not m["user_id"] or db.get(User, m["user_id"]) is None:
            continue  # a person of another Cairn instance
        wanted.add(m["user_id"])
        row = existing.get(m["user_id"])
        if row is None:
            row = Membership(project_id=project.id, user_id=m["user_id"], role=m["role"])
            db.add(row)
        for key in ("role", "handle", "scopes", "prefs"):
            if getattr(row, key) != m[key]:
                setattr(row, key, m[key])
        if m.get("created_at"):
            row.created_at = m["created_at"]
    for uid, row in existing.items():
        if uid not in wanted:
            db.delete(row)
    db.flush()
    vctx.drop_cache(db)
    return []


def rewrite_all(db: Session, project: Any) -> None:
    """Write every file of the project again at the next commit (from the database)."""
    st = engine._state(db)
    for u in export_units(db, project):
        if u[0] == "e":
            st.pending.append(("e", project.id, u[1], u[2]))
        elif u[0] == "c":
            st.pending.append(("ref_comments", project.id, u[1], u[2]))
        elif u[0] == "radar":
            st.pending.append(("radar", project.id))


def _access_drift(
    db: Session, project: Any, values: dict[str, Any]
) -> list[tuple[str | None, str]]:
    """Where project.md says something else than the app about who may see the project: a
    note for Vault health (the app's value counts; nothing is changed)."""
    from cairn.models import Membership

    out: list[tuple[str | None, str]] = []
    if values.get("has_visibility") and values["visibility"] != project.visibility:
        out.append(
            (
                "visibility",
                f"visibility '{values['visibility']}' in this file is ignored: the project is "
                f"{project.visibility}. Change it in Settings",
            )
        )
    rows = list(db.scalars(select(Membership).where(Membership.project_id == project.id)))
    roles = {m.user_id: m.role for m in rows}
    by_handle = {(m.handle or "").lower(): m.role for m in rows if m.handle}
    for m in values["members"]:
        have = (
            roles.get(m["user_id"]) if m["user_id"] else by_handle.get((m["handle"] or "").lower())
        )
        if have is not None and have != m["role"]:
            who = m["handle"] or m["user_id"]
            out.append(
                (
                    "members",
                    f"role '{m['role']}' of {who} in this file is ignored: their role is "
                    f"{have}. Change roles in Settings → Members",
                )
            )
    return out


def apply_radar(db: Session, project: Any, text: str) -> int:
    from cairn.models import RadarQuery
    from cairn.vault.serializers_v1 import radar_from_text

    rows = radar_from_text(db, project, text)
    existing = {
        q.id: q for q in db.scalars(select(RadarQuery).where(RadarQuery.project_id == project.id))
    }
    keep = set()
    for v in rows:
        rid = v.pop("id", None)
        row = existing.get(rid) if rid else None
        if row is None:
            row = RadarQuery(project_id=project.id)
            if rid:
                row.id = rid
            db.add(row)
        set_values(db, row, v, None, [])
        db.flush()
        keep.add(row.id)
    for rid, row in existing.items():
        if rid not in keep:
            db.delete(row)
    db.flush()
    return len(rows)


def _target_ok(db: Session, project: Any, target: tuple[str, str]) -> bool:
    """A comment target named in a comments file (`on: type:id`) must be an item of this
    project (or a file path in it); else a file could move comments of other projects."""
    from cairn import entities

    t, i = target
    if not t or not i:
        return False
    if t == "file":
        return inside_folder(engine.project_dir(project.slug), i) is not None
    if entities.get_entity(db, project.id, t, i) is not None:
        return True
    pending = db.info.get("cairn_vault_pending_ids") or set()
    if (t, i) in pending:
        return True  # a rebuild: the item is made later in the same run
    kind = entities.REGISTRY.get(t)
    if kind is None or kind.model is None:
        return False
    other = db.get(kind.model, i) if hasattr(kind.model, "id") else None
    return other is None or getattr(other, "project_id", project.id) == project.id


def apply_comments(
    db: Session,
    project: Any,
    owner: tuple[str, str],
    fm: dict[str, Any],
    body: str,
    deferred: list | None,
) -> set[str]:
    from cairn.models import Comment
    from cairn.vault.engine import comment_refs
    from cairn.vault.serializers_v1 import comments_from_file

    rows = comments_from_file(db, project, fm, body, owner)
    refs = comment_refs(db, owner) if owner[0] != "file" else [owner]
    cond = or_(*[and_(Comment.target_type == t, Comment.target_id == i) for t, i in refs])
    existing = {
        c.id: c for c in db.scalars(select(Comment).where(Comment.project_id == project.id, cond))
    }
    keep: set[str] = set()
    problems: list = []
    by_index: dict[int, Any] = {}
    for index, v in enumerate(rows):
        links = v.pop("_links", None)
        reactions = v.pop("_reactions", None)
        hand_made = v.pop("_hand_made", False)
        reply_to = v.pop("_reply_to", None)
        if reply_to is not None and reply_to in by_index:
            above = by_index[reply_to]  # a reply to a comment typed by hand just above
            v["parent_id"] = above.parent_id or above.id
        cid = v.get("id")
        row = existing.get(cid) or (db.get(Comment, cid) if cid else None)
        if row is None and hand_made:
            # typed by hand and read before: the same author, item and text is the same comment
            row = next(
                (
                    c
                    for c in existing.values()
                    if c.id not in keep
                    and (c.target_type, c.target_id) == (v["target_type"], v["target_id"])
                    and c.created_by_user_id == v.get("created_by_user_id")
                    and (c.body or "").strip() == v["body"].strip()
                ),
                None,
            )
        if row is not None and row.project_id != project.id:
            problems.append(("comments", f"comment {cid} belongs to another project"))
            continue
        target = (v["target_type"], v["target_id"])
        if target not in refs and not _target_ok(db, project, target):
            problems.append(("comments", f"comment {cid}: its item is not in this project"))
            continue
        if row is None:
            row = Comment(
                project_id=project.id, target_type=v["target_type"], target_id=v["target_id"]
            )
            if cid:
                row.id = cid
            db.add(row)
        parent = v.pop("parent_id", None)
        set_values(db, row, v, deferred, problems)
        if deferred is not None:
            if parent:
                deferred.append((row, "parent_id", parent, Comment))
        else:
            hit = db.get(Comment, parent) if parent else None
            row.parent_id = parent if hit is not None and hit.project_id == project.id else None
        db.flush()
        keep.add(row.id)
        by_index[index] = row
        sync_links(
            db, project, ("comment", row.id), _desired_links(db, project, links or {}, problems)
        )
        sync_reactions(db, project, ("comment", row.id), reactions or {}, problems)
    for cid, row in existing.items():
        if cid not in keep:
            db.delete(row)
    db.flush()
    return keep


# --------------------------------------------------------------------------- export


def export_units(db: Session, project: Any) -> set[tuple]:
    """Every file unit of a project (for a full export)."""
    from cairn.models import Attachment, Comment, Doc, DocVersion, Link

    units: set[tuple] = {("p",), ("events",), ("radar",), ("orphans",)}
    for ser in registry.all_serializers():
        if ser.model is None or not hasattr(ser.model, "project_id"):
            continue
        for rid in db.scalars(select(ser.model.id).where(ser.model.project_id == project.id)):
            units.add(("e", ser.entity_type, rid))
    for t, i in db.execute(
        select(Comment.target_type, Comment.target_id)
        .where(Comment.project_id == project.id)
        .distinct()
    ):
        own = engine.owner_of(db, project.id, t, i)
        if own is None and t == "file":
            own = ("file", i)
        if own is not None and own[0] != "project":
            units.add(("c", own[0], own[1]))
    for did in db.scalars(
        select(Doc.id).where(Doc.project_id == project.id, Doc.id.in_(select(DocVersion.doc_id)))
    ):
        units.add(("version", did))
    for a in db.scalars(select(Attachment).where(Attachment.project_id == project.id)):
        units.add(("att", a.id, False, a.storage_path, a.filename))
    _ = Link
    return units


def export_project(db: Session, project: Any) -> dict[str, Any]:
    """Write every file of a project from the DB (idempotent). Stale entity files (their row is
    gone) are removed. Does not commit."""
    from cairn.models import VaultFile

    pdir = engine.ensure_folder(project)
    from cairn.vault.obsidian_graph import ensure_graph_json

    ensure_graph_json(pdir)  # only when missing (never overwritten)
    st = engine._State()
    units = export_units(db, project)
    db.info[engine.FORCE_KEY] = True  # an export writes the database's version of every file
    try:
        engine.write_units(db, project, units, st)
    finally:
        db.info.pop(engine.FORCE_KEY, None)
    # files of entities that no longer exist
    for vf in list(
        db.scalars(
            select(VaultFile).where(
                VaultFile.project_id == project.id, VaultFile.entity_type.is_not(None)
            )
        )
    ):
        ser = registry.get_serializer(vf.entity_type or "")
        if ser is None or ser.model is None or not vf.entity_id:
            continue
        if db.get(ser.model, vf.entity_id) is None:
            engine._remove_file(db, project, vf.path, st)
    db.flush()
    written = sorted(st.changed.get(project.id, set()))
    if written:  # the session's commit hook makes one git commit for them
        cur = engine._state(db)
        cur.changed.setdefault(project.id, set()).update(written)
        cur.summaries.setdefault(project.id, []).append(
            f"Export the project folder ({len(written)} files)"
        )
    return {
        "project": project.slug,
        "written": len(written),
        "dir": str(engine.project_dir(project.slug)),
    }


def export_missing() -> list[str]:
    """Export each project without a folder (startup). Returns the slugs exported."""
    from cairn.db import session_scope
    from cairn.models import Project
    from cairn.vault import gitops

    done = []
    with session_scope(write=False) as db:
        slugs = [(p.id, p.slug) for p in db.scalars(select(Project))]
    for pid, slug in slugs:
        pdir = engine.project_dir(slug)
        if (pdir / "project.md").exists():
            if gitops.enabled() and not gitops.is_repo(pdir):
                # git was turned on after the folder was written: start its history now
                gitops.init(pdir)
                gitops.commit(pdir, "Start the history of the project folder")
            continue
        with session_scope(write=True) as db:
            p = db.get(Project, pid)
            if p is not None:
                export_project(db, p)
                done.append(slug)
    return done


# --------------------------------------------------------------------------- reconcile

# Mass-delete guard (SPEC-V2 S.5.14): when this many files are gone at once, Cairn does not
# delete their items; it shows a problem and waits for a person (or `cairn vault rebuild`).
MASS_DELETE_FILES = 20
MASS_DELETE_SHARE = 0.10
MASS_DELETE_MIN = 5
MASS_DELETE_PATH = ".cairn/missing-files"


def reconcile_project(db: Session, project: Any) -> dict[str, Any]:
    """Read every change made to a project folder while Cairn did not watch it (the server was
    stopped, a git pull, Obsidian or iCloud sync, a restored database): events that are in
    `.cairn/events.jsonl` but not in the database come back first, then each file whose sha256
    differs from `vault_files` (or that is new) is read, and items whose file is gone are deleted
    (unless many files are gone at once). Does not commit."""
    from cairn.models import VaultFile

    pdir = engine.project_dir(project.slug)
    report: dict[str, Any] = {
        "project": project.slug,
        "events": 0,
        "changed": 0,
        "deleted": 0,
        "held": 0,
    }
    if not (pdir / "project.md").exists():
        return report
    why = gitops.busy(pdir)
    if why is not None:  # S.5.14: a merge in progress or an old version: read nothing now
        set_problem(db, project, ".git", why)
        report["busy"] = why
        return report
    clear_problem(db, project, ".git")
    report["events"] = recover_events(db, project, pdir)
    known = {
        vf.path: vf.sha256
        for vf in db.scalars(select(VaultFile).where(VaultFile.project_id == project.id))
    }
    files = walk(pdir)
    present = set(files)
    changed = []
    for rel in files:
        if ignored(rel):
            continue
        try:
            sha = sha256_bytes((pdir / rel).read_bytes())
        except OSError:
            continue
        if known.get(rel) != sha:
            changed.append(rel)
    missing = sorted(p for p in known if p not in present and not ignored(p))
    for rel in changed:  # new and changed files first, so a rename keeps the item
        try:
            with db.begin_nested():
                if ingest_path(db, project, rel) is not None:
                    report["changed"] += 1
        except Exception:  # noqa: BLE001 - one bad file never blocks the others
            log.exception("vault: could not read %s", rel)
    too_many = len(missing) > MASS_DELETE_FILES or (
        len(missing) >= MASS_DELETE_MIN and len(missing) > MASS_DELETE_SHARE * max(1, len(known))
    )
    if too_many:
        report["held"] = len(missing)
        set_problem(
            db,
            project,
            MASS_DELETE_PATH,
            f"{len(missing)} files of this project are missing from the folder (for example "
            f"{', '.join(missing[:3])}). Cairn did not delete their items. Put the files back, "
            "or run `cairn vault rebuild` to make the app match the folder.",
        )
    else:
        clear_problem(db, project, MASS_DELETE_PATH)
        for rel in missing:
            try:
                with db.begin_nested():
                    if ingest_path(db, project, rel) is not None:
                        report["deleted"] += 1
            except Exception:  # noqa: BLE001
                log.exception("vault: could not apply the deletion of %s", rel)
    db.flush()
    return report


def reconcile_all() -> list[dict[str, Any]]:
    """reconcile_project for every project that has a folder (app startup, and every few
    minutes while the watcher runs)."""
    from cairn.db import session_scope
    from cairn.models import Project

    out = []
    with session_scope(write=False) as db:
        ids = [p.id for p in db.scalars(select(Project))]
    for pid in ids:
        try:
            with session_scope(write=True) as db:
                p = db.get(Project, pid)
                if p is not None:
                    out.append(reconcile_project(db, p))
        except Exception:  # noqa: BLE001 - one project never blocks the others
            log.exception("vault: reconcile failed for project %s", pid)
    return out


def recover_events(db: Session, project: Any, pdir: Path) -> int:
    """Events in the log files that come after the newest event of the database (a database
    restored from a backup): add them back in (time, id) order, so the log goes on where the
    files end. Only when the files hold the database's newest event (they continue its
    history). Returns how many were added."""
    from cairn.events import compute_hash
    from cairn.models import Agent, Event, User

    if not engine.event_files(pdir):
        return 0
    last = db.scalar(
        select(Event).where(Event.project_id == project.id).order_by(Event.seq.desc()).limit(1)
    )
    rows, _bad = engine.read_event_lines(pdir)
    if not rows:
        return 0
    if last is not None:
        ids = [d.get("id") for d in rows]
        if last.id not in ids:
            return 0  # the files do not continue the database's history
    good = []
    for d in rows:
        try:
            d["_ts"] = _parse_iso(str(d["ts"]))
        except (KeyError, ValueError, TypeError):
            continue
        good.append(d)
    ordered = _event_order(good)
    pos = next((n for n, d in enumerate(ordered) if last is not None and d["id"] == last.id), -1)
    newer = ordered[pos + 1 :]
    if not newer:
        return 0
    last_seq = last.seq if last is not None else 0
    prev = last.hash if last is not None else ""
    added = 0
    for d in newer:
        if db.get(Event, d.get("id")) is not None:
            continue
        uid, aid = d.get("actor_user_id"), d.get("actor_agent_id")
        last_seq += 1
        ev = Event(
            id=d["id"],
            project_id=project.id,
            seq=last_seq,
            ts=d["_ts"],
            kind=d["kind"],
            entity_type=d["entity_type"],
            entity_id=d["entity_id"],
            stage=d.get("stage"),
            summary=d.get("summary") or "",
            payload=d.get("payload") or {},
            actor_user_id=uid if uid and db.get(User, uid) is not None else None,
            actor_agent_id=aid if aid and db.get(Agent, aid) is not None else None,
            prev_hash=prev,
        )
        ev.hash = compute_hash(prev, ev)
        if d.get("created_at"):
            ev.created_at = _parse_iso(d["created_at"])
        db.add(ev)
        db.flush()
        prev = ev.hash
        added += 1
    return added


# --------------------------------------------------------------------------- rebuild


def read_project_md(pdir: Path) -> tuple[dict[str, Any], str]:
    text = (pdir / "project.md").read_text("utf-8")
    return parse_file(text)


PLACEHOLDER_DOMAIN = "restored.cairn.local"
_AGENT_ACTOR = re.compile(r"^(?P<agent>.+?) \(for (?P<user>[^()]*)\)$")


def restore_people(db: Session, pdir: Path, fm: dict[str, Any]) -> dict[str, int]:
    """People live only in the database (SPEC-V2 S.1). A folder read into a database that does
    not know them (a lost database, a folder from another server) would lose every author,
    member, vote and reaction, and the next write would erase them from the files too.

    The event log names each actor by id and name. project.md lists members and other people
    by handle and name only (S.5.10), so a member is matched to an actor of the event log by
    name; a member who never did anything gets a new id. For each person and agent that this
    database does not have, Cairn makes a placeholder account (same id and name). It cannot
    log in (no password; email `<id>@restored.cairn.local`). An admin can give it a real email
    and password later (`python -m cairn.manage set-email` and `set-password`). The members and
    people of `fm` get their `user_id` filled in. Returns {"people", "agents"}."""
    from cairn.ids import new_id
    from cairn.models import Agent, User

    names: dict[str, str] = {}
    agents: dict[str, tuple[str, str]] = {}
    for d in engine.read_event_lines(pdir)[0]:
        if True:
            uid, aid, actor = d.get("actor_user_id"), d.get("actor_agent_id"), d.get("actor")
            actor = str(actor or "")
            if aid and uid:
                m = _AGENT_ACTOR.match(actor)
                agent_name = m.group("agent") if m else (actor or "agent")
                user_name = m.group("user") if m and m.group("user") != "?" else ""
                agents.setdefault(str(aid), (str(uid), agent_name))
                if user_name:
                    names.setdefault(str(uid), user_name)
                else:
                    names.setdefault(str(uid), "Someone")
            elif uid:
                names.setdefault(str(uid), actor or "Someone")
    by_name: dict[str, str] = {}
    for uid, name in names.items():
        by_name.setdefault(name.strip().lower(), uid)
    for key in ("members", "people"):
        for e in fm.get(key) or []:
            if not isinstance(e, dict):
                continue
            if e.get("user_id"):  # an older project.md
                uid = str(e["user_id"])
            else:
                name = str(e.get("name") or e.get("handle") or "").strip()
                uid = by_name.get(name.lower()) if name else None
                if uid is None:
                    uid = new_id()
                    if name:
                        by_name[name.lower()] = uid
                e["user_id"] = uid
            names.setdefault(uid, str(e.get("name") or e.get("handle") or "Someone"))
    made = {"people": 0, "agents": 0}
    for uid, name in sorted(names.items()):
        if not uid or db.get(User, uid) is not None:
            continue
        db.add(
            User(
                id=uid,
                email=f"{uid.lower()}@{PLACEHOLDER_DOMAIN}",
                name=(name or "Someone")[:200],
                password_hash="!",  # no password can match: the account cannot log in
                is_admin=False,
            )
        )
        made["people"] += 1
    db.flush()
    for aid, (uid, name) in sorted(agents.items()):
        if db.get(Agent, aid) is not None or db.get(User, uid) is None:
            continue
        kind = name if name in ("claude-code", "codex", "cursor") else "custom"
        db.add(Agent(id=aid, owner_user_id=uid, name=name[:200], kind=kind))
        made["agents"] += 1
    db.flush()
    return made


def rebuild_project(db: Session, pdir: Path, project: Any = None) -> dict[str, Any]:
    """Make the DB match a project folder. Creates the project when it does not exist yet
    (import). Returns a report {project, entities, files, problems, events: {...}}. Times
    without an offset are read in the time zone of project.md (`timezone:`)."""
    from cairn.vault.fmt import tz_scope

    try:
        tz = read_project_md(Path(pdir))[0].get("timezone")
    except (OSError, ValueError):
        tz = None
    with tz_scope(str(tz) if tz else None), engine.lock_owner():
        return _rebuild_project(db, pdir, project)


def _rebuild_project(db: Session, pdir: Path, project: Any = None) -> dict[str, Any]:
    from cairn.models import (
        Attachment,
        Comment,
        Link,
        Project,
        Reaction,
        VaultFile,
        VaultProblem,
    )
    from cairn.search import index_entity, remove_project

    pdir = Path(pdir)
    fm, body = read_project_md(pdir)
    pid = str(fm.get("id") or "")
    if not pid:
        raise ValueError("project.md has no id.")
    if project is None:
        project = db.get(Project, pid)
    fresh = project is None  # a restore or an import: access comes from the folder this once
    if project is None:
        slug = str(fm.get("slug") or pdir.name)
        if db.scalar(select(Project.id).where(Project.slug == slug)) is not None:
            raise ValueError(f"A project with the slug '{slug}' exists already.")
        project = Project(id=pid, slug=slug, name=str(fm.get("title") or slug))
        db.add(project)
        db.flush()
    elif project.id != pid:
        raise ValueError("project.md has the id of another project.")
    report: dict[str, Any] = {"project": project.slug, "entities": 0, "files": 0, "problems": []}
    from cairn.vault.obsidian_graph import ensure_graph_json

    ensure_graph_json(pdir)  # Obsidian graph colours, only when the folder has none
    with engine.mode(db, "off"):
        if fresh:
            report["placeholders"] = restore_people(db, pdir, fm)
        drift = apply_project(db, project, fm, body, update_only=False, restore_access=fresh)
        vctx.drop_cache(db)
        files = walk(pdir)
        parsed: dict[str, tuple[Any, dict[str, Any], str, str]] = {}
        problems: dict[str, str] = {}
        # 1. the file index (so links between files resolve), and parse every entity file.
        # A hand-made file gets its id written only later; until then, the old index says
        # which item it is (else a rebuild would make a second item, or clash on a unique key).
        known = {
            vf.path: (vf.entity_type, vf.entity_id)
            for vf in db.scalars(select(VaultFile).where(VaultFile.project_id == project.id))
        }
        db.execute(delete(VaultFile).where(VaultFile.project_id == project.id))
        db.execute(delete(VaultProblem).where(VaultProblem.project_id == project.id))
        db.flush()
        vctx.drop_cache(db)
        if drift:
            problems["project.md"] = describe(drift, (pdir / "project.md").read_text("utf-8"))
        pending_ids: set[tuple[str, str]] = set()
        shas: dict[str, str] = {}
        for path in files:
            data = (pdir / path).read_bytes()
            shas[path] = sha256_bytes(data)
            kind, ser = kind_of(path)
            if kind != "entity":
                continue
            try:
                text = data.decode("utf-8")
                efm, ebody = parse_file(text)
            except (UnicodeDecodeError, ValueError) as exc:
                problems[path] = f"This file could not be read: {_friendly_error(exc)}"
                continue
            parsed[path] = (ser, efm, ebody, text)
        # Who keeps an id or a number that two files claim? The OLDER file (SPEC-V2 S.5.14):
        # first added in git, else the older modification time; never the file-name order.
        added = gitops.first_added(pdir)

        def age(path: str) -> tuple[float, str]:
            if path in added:
                return float(added[path]), path
            try:
                return (pdir / path).stat().st_mtime, path
            except OSError:
                return float("inf"), path

        by_age = sorted(parsed, key=age)
        claimed_ids: dict[tuple[str, str], str] = {}
        claimed_numbers: dict[tuple[str, int], str] = {}
        renumber: dict[str, str] = {}  # path -> the file that keeps its number
        copies: dict[str, str] = {}  # path -> the older file that keeps the id
        for path in by_age:
            ser, efm, ebody, text = parsed[path]
            eid = str(efm.get("id") or "") or None
            if eid is not None and (ser.entity_type, eid) in claimed_ids:
                copies[path] = claimed_ids[(ser.entity_type, eid)]
                eid = None  # a copy of an older file: it gets an id of its own
            if eid is None and ser.model is not None:
                et, old_id = known.get(path) or (None, None)
                if (
                    et == ser.entity_type
                    and old_id
                    and (ser.entity_type, old_id) not in claimed_ids
                    and db.get(ser.model, old_id) is not None
                ):
                    eid = old_id
            vctx.remember_path(db, project.id, path, ser.entity_type, eid)
            if eid:
                claimed_ids[(ser.entity_type, eid)] = path
                pending_ids.add((ser.entity_type, eid))
            num = efm.get("number") if ser.options.get("numbered") else None
            if isinstance(num, int) and not isinstance(num, bool):
                if (ser.entity_type, num) in claimed_numbers:
                    renumber[path] = claimed_numbers[(ser.entity_type, num)]
                else:
                    claimed_numbers[(ser.entity_type, num)] = path
        db.info["cairn_vault_pending_ids"] = pending_ids
        # 2. events
        report["events"] = load_events(db, project, pdir)
        hint = (db.info.get(CREATED_HINTS) or {}).get(("project", project.id))
        if (
            hint is not None
            and is_date_only(fm.get("created"))
            and local_date(hint) == parse_date(fm.get("created"))
            and local_date(project.created_at) == local_date(hint)
        ):
            project.created_at = trunc_seconds(hint)
        # 3. radar (suggestions point to it), then entities in registration order
        from cairn.vault.serializers_v1 import OLD_RADAR_PATH, RADAR_PATH

        for rpath in (RADAR_PATH, OLD_RADAR_PATH):
            if (pdir / rpath).exists():
                try:
                    apply_radar(db, project, (pdir / rpath).read_text("utf-8"))
                except ValueError as exc:
                    problems[rpath] = f"This file could not be read: {_friendly_error(exc)}"
                break
        deferred: list = []
        seen: dict[Any, set[str]] = {}
        order = {s.entity_type: n for n, s in enumerate(registry.all_serializers())}
        entity_of: dict[str, tuple[str, str]] = {}
        rank = {path: n for n, path in enumerate(by_age)}

        def phase(path: str) -> int:
            # files with a number of their own first, so a file without one (or with a number
            # an older file has) never takes the number of another item
            efm = parsed[path][1]
            has_number = isinstance(efm.get("number"), int) and path not in renumber
            return 0 if has_number or not parsed[path][0].options.get("numbered") else 1

        for path in sorted(
            parsed,
            key=lambda p: (order.get(parsed[p][0].entity_type, 99), phase(p), rank[p]),
        ):
            ser, efm, ebody, text = parsed[path]
            extra_probs: list[tuple[str | None, str]] = []
            if path in copies:
                efm = {k: v for k, v in efm.items() if k != "id"}
                extra_probs.append(
                    ("id", f"this file is a copy of {copies[path]}; it got a new id")
                )
            if path in renumber:
                efm = {k: v for k, v in efm.items() if k != "number"}
                extra_probs.append(
                    (
                        "number",
                        f"number {parsed[path][1].get('number')} is already used by the older "
                        f"file {renumber[path]}; this item got a new number",
                    )
                )
            try:
                with db.begin_nested():
                    row, probs, _created = apply_entity(
                        db, project, ser, path, efm, ebody, deferred=deferred
                    )
                    probs = extra_probs + probs
            except Exception as exc:  # noqa: BLE001 - one bad file never blocks the others
                if not isinstance(exc, ValueError):
                    log.exception("vault: rebuild could not read %s", path)
                problems[path] = f"This file could not be read: {_friendly_error(exc)}"
                continue
            seen.setdefault(ser.model, set()).add(row.id)
            entity_of[path] = (ser.entity_type, row.id)
            vctx.remember_path(db, project.id, path, ser.entity_type, row.id)
            if probs:
                problems[path] = describe(probs, text)
            report["entities"] += 1
        # 4. comments files
        kept_comments: set[str] = set()
        for path in files:
            kind, _ser = kind_of(path)
            if kind != "comments":
                continue
            try:
                cfm, cbody = parse_file((pdir / path).read_text("utf-8"))
                owner = _comments_owner(db, project, path, cfm)
                if owner is None:
                    raise ValueError("it does not belong to any item")
                with db.begin_nested():
                    kept_comments |= apply_comments(db, project, owner, cfm, cbody, deferred)
            except Exception as exc:  # noqa: BLE001
                problems[path] = f"This file could not be read: {_friendly_error(exc)}"
        # 5. foreign keys between rows, now that every row exists
        for row, key, value, target in deferred:
            hit = db.get(target, value)
            if hit is not None and not foreign_row(row, hit):
                if getattr(row, key) != value:
                    setattr(row, key, value)
        db.flush()
        # 6. rows that have no file any more
        for ser in registry.all_serializers():
            if ser.model is None or not hasattr(ser.model, "project_id"):
                continue
            keep = seen.get(ser.model, set())
            for row in list(
                db.scalars(select(ser.model).where(ser.model.project_id == project.id))
            ):
                if row.id not in keep:
                    db.delete(row)
        for c in list(db.scalars(select(Comment).where(Comment.project_id == project.id))):
            if (
                c.id not in kept_comments
                and engine.owner_of(db, project.id, c.target_type, c.target_id) is not None
            ):
                db.delete(c)
        db.flush()
        orphan_links = load_orphan_links(db, project, pdir)
        valid_src = set(entity_of.values()) | orphan_links
        for link in list(db.scalars(select(Link).where(Link.project_id == project.id))):
            src = (link.src_type, link.src_id)
            if src in valid_src:
                continue
            if engine.owner_of(db, project.id, *src) is None and src not in orphan_links:
                db.delete(link)
        for r in list(db.scalars(select(Reaction).where(Reaction.project_id == project.id))):
            if (
                engine.owner_of(db, project.id, r.target_type, r.target_id) is None
                and r.target_type != "comment"
            ):
                db.delete(r)
            elif r.target_type == "comment" and db.get(Comment, r.target_id) is None:
                db.delete(r)
        for a in list(db.scalars(select(Attachment).where(Attachment.project_id == project.id))):
            if engine.owner_of(
                db, project.id, a.target_type, a.target_id
            ) is None and a.target_type not in ("comment", "file"):
                db.delete(a)
        load_versions(db, project, pdir)
        db.flush()
        if fresh:
            # follows live only in the database; those of a handover (who took over a step,
            # dataset or result) come back from the event log (0.2.0)
            from cairn.handover import restore_follows

            report["follows"] = restore_follows(db, project)
        # 7. the file index and problems
        att_paths = db.info.pop(ATT_PATHS, None) or {}
        for path in files:
            et, eid = entity_of.get(path, (None, None))
            if path == "project.md":
                et, eid = "project", project.id
            elif path in att_paths and db.get(Attachment, att_paths[path]) is not None:
                et, eid = "attachment", att_paths[path]
            db.add(
                VaultFile(
                    project_id=project.id,
                    path=path,
                    sha256=shas[path],
                    entity_type=et,
                    entity_id=eid,
                )
            )
        for path, err in sorted(problems.items()):
            db.add(VaultProblem(project_id=project.id, path=path, error=err[:2000]))
        db.flush()
        # wikilinks typed in bodies (the live read path makes them; S.0.1)
        add_text_mentions(db, project)
        db.flush()
        # 8. search
        remove_project(db, project.id)
        for ser in registry.all_serializers():
            if ser.model is None or not hasattr(ser.model, "project_id"):
                continue
            for row in db.scalars(select(ser.model).where(ser.model.project_id == project.id)):
                index_row(db, project, ser, row)
        # rows inside other files (posts, comments, notes, review points, ...): as the app does
        index_children(db, project)
        for path in files:
            if kind_of(path)[0] == "free":
                try:
                    ffm, fbody = _safe_parse((pdir / path).read_text("utf-8"))
                except (OSError, UnicodeDecodeError):
                    continue
                title = str(ffm.get("title") or "") or (
                    re.search(r"(?m)^# +(.+)$", fbody).group(1).strip()
                    if re.search(r"(?m)^# +(.+)$", fbody)
                    else vctx.stem(path)
                )
                index_entity(db, project.id, "file", path, title, fbody)
        db.info.pop("cairn_vault_pending_ids", None)
        db.info.pop(CREATED_HINTS, None)
        db.flush()
    vctx.drop_cache(db)
    report["files"] = len(files)
    report["problems"] = [{"path": p, "error": e} for p, e in sorted(problems.items())]
    return report


def _event_order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The order of the events in the database. SPEC-V2 S.5.5: by (time, id). An older
    single-file log keeps its own order (seq), so its chain stays the same."""
    seqs = [d.get("seq") for d in rows]
    if rows and all(isinstance(x, int) and not isinstance(x, bool) for x in seqs):
        if len(set(seqs)) == len(seqs):
            return sorted(rows, key=lambda d: int(d["seq"]))
    return sorted(rows, key=lambda d: (str(d.get("ts") or ""), str(d.get("id") or "")))


def load_events(db: Session, project: Any, pdir: Path) -> dict[str, Any]:
    """Make the project's events match the event log files (SPEC-V2 S.5.5): every event once
    (by id), in (time, id) order, numbered 1..n, and the hash chain made again in the
    database (files have no hashes; git keeps them tamper-evident). Also notes the time of each
    item's first event (CREATED_HINTS), so a `created:` date gets its exact time back."""
    from cairn.events import compute_hash
    from cairn.models import Agent, Event, User

    rows, bad_lines = engine.read_event_lines(pdir)
    existing = {e.id: e for e in db.scalars(select(Event).where(Event.project_id == project.id))}
    keep: set[str] = set()
    users: dict[str, bool] = {}
    agents: dict[str, bool] = {}
    hints: dict[tuple[str, str], datetime] = {}
    broken: list[int] = []
    good = []
    for d in rows:
        try:
            d["_ts"] = _parse_iso(str(d["ts"]))
            str(d["kind"]), str(d["entity_type"]), str(d["entity_id"])
        except (KeyError, ValueError, TypeError):
            bad_lines += 1
            continue
        good.append(d)
    ordered = _event_order(good)
    # seq values must stay unique while rows are renumbered: move the old ones out of the way
    with db.no_autoflush:
        for ev in existing.values():
            ev.seq = -abs(ev.seq or 0) - 1
    db.flush()
    prev = ""
    with db.no_autoflush:
        for n, d in enumerate(ordered, start=1):
            uid, aid = d.get("actor_user_id"), d.get("actor_agent_id")
            if uid and uid not in users:
                users[uid] = db.get(User, uid) is not None
            if aid and aid not in agents:
                agents[aid] = db.get(Agent, aid) is not None
            values = {
                "seq": n,
                "ts": d["_ts"],
                "kind": d["kind"],
                "entity_type": d["entity_type"],
                "entity_id": d["entity_id"],
                "stage": d.get("stage"),
                "summary": d.get("summary") or "",
                "payload": d.get("payload") or {},
                "actor_user_id": uid if uid and users.get(uid) else None,
                "actor_agent_id": aid if aid and agents.get(aid) else None,
            }
            if d.get("created_at"):
                try:
                    values["created_at"] = _parse_iso(str(d["created_at"]))
                except ValueError:
                    pass
            ev = existing.get(d["id"])
            if ev is None:
                ev = Event(id=d["id"], project_id=project.id, **values)
                db.add(ev)
            else:
                for k, v in values.items():
                    if getattr(ev, k) != v:
                        setattr(ev, k, v)
            ev.prev_hash = prev
            ev.hash = compute_hash(prev, ev)
            prev = ev.hash
            keep.add(ev.id)
            key = (str(d["entity_type"]), str(d["entity_id"]))
            if key not in hints or d["_ts"] < hints[key]:
                hints[key] = d["_ts"]
    db.flush()
    removed = 0
    for eid, ev in existing.items():
        if eid not in keep:
            db.delete(ev)
            removed += 1
    db.flush()
    db.info[CREATED_HINTS] = hints
    missing_people = sorted({u for u, ok in users.items() if not ok})
    missing_agents = sorted({a for a, ok in agents.items() if not ok})
    return {
        "count": len(rows),
        "ok": not bad_lines,
        "broken_at": broken,
        "bad_lines": bad_lines,
        "removed": removed,
        "missing_people": len(missing_people),
        "missing_agents": len(missing_agents),
        "recomputed": True,
    }


def _parse_iso(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)


def load_versions(db: Session, project: Any, pdir: Path) -> None:
    from cairn.models import Doc, DocVersion

    vdir = pdir / engine.VERSIONS_DIR
    docs = {d.id for d in db.scalars(select(Doc).where(Doc.project_id == project.id))}
    for doc_id in docs:
        path = vdir / f"{doc_id}.jsonl"
        existing = {
            v.version: v for v in db.scalars(select(DocVersion).where(DocVersion.doc_id == doc_id))
        }
        if not path.exists():
            continue
        keep = set()
        for line in path.read_text("utf-8").splitlines():
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            v = existing.get(int(d["version"]))
            if v is None:
                v = DocVersion(id=d["id"], doc_id=doc_id, version=int(d["version"]))
                db.add(v)
            v.title = d.get("title") or ""
            v.body = d.get("body") or ""
            v.kind = d.get("kind") or "note"
            v.message = d.get("message") or ""
            v.author_user_id = (
                d.get("author_user_id")
                if d.get("author_user_id")
                and db.get(__import__("cairn.models", fromlist=["User"]).User, d["author_user_id"])
                else None
            )
            v.author_agent_id = (
                d.get("author_agent_id")
                if d.get("author_agent_id")
                and db.get(
                    __import__("cairn.models", fromlist=["Agent"]).Agent, d["author_agent_id"]
                )
                else None
            )
            if d.get("created_at"):
                v.created_at = _parse_iso(d["created_at"])
            keep.add(v.version)
        for ver, v in existing.items():
            if ver not in keep:
                db.delete(v)
    db.flush()


def load_orphan_links(db: Session, project: Any, pdir: Path) -> set[tuple[str, str]]:
    from cairn.enums import RELS
    from cairn.models import Link
    from cairn.vault.fmt import load_yaml

    path = pdir / engine.ORPHAN_LINKS
    if not path.exists():
        return set()
    data = load_yaml(path.read_text("utf-8")) or {}
    srcs: set[tuple[str, str]] = set()
    want: dict[tuple[str, str], set[tuple[str, str, str, str]]] = {}
    for e in data.get("links") or []:
        if not isinstance(e, dict) or e.get("rel") not in RELS:
            continue
        st, _, si = str(e.get("from") or "").partition(":")
        dt, _, di = str(e.get("to") or "").partition(":")
        if not (st and si and dt and di):
            continue
        srcs.add((st, si))
        want.setdefault((st, si), set()).add((str(e["rel"]), dt, di, str(e.get("note") or "")))
    for src, desired in want.items():
        sync_links(db, project, src, desired)
    _ = Link
    return srcs


# --------------------------------------------------------------------------- import / lint


def import_folder(db: Session, src: Path, slug: str | None = None) -> dict[str, Any]:
    """Copy a project folder (e.g. from another Cairn) into the vault and rebuild it."""
    src = Path(src).expanduser().resolve()
    if not (src / "project.md").is_file():
        raise ValueError("This folder has no project.md, so it is not a Cairn project folder.")
    fm, _body = read_project_md(src)
    slug = slug or str(fm.get("slug") or src.name)
    from cairn.models import Project

    if db.scalar(select(Project.id).where(Project.slug == slug)) is not None:
        raise ValueError(f"A project with the slug '{slug}' exists already.")
    if fm.get("id") and db.get(Project, str(fm["id"])) is not None:
        raise ValueError("A project with the same id exists already on this server.")
    dest = engine.project_dir(slug)
    from cairn.vault import gitops

    check_import_safe(src)
    if dest.exists() and dest.resolve() == src:
        # the folder is in the vault already (for example after the database was deleted):
        # read it where it is, with its git history
        _check_ids_free(db, src)
        report = rebuild_project(db, dest)
        report["in_place"] = True
        return report
    if dest.exists():
        raise ValueError(
            f"The folder {dest} exists already. To read the folder that is there, run "
            f"'cairn vault import {dest}' (or 'cairn vault rebuild')."
        )
    _check_ids_free(db, src)
    history = _copy_with_history(src, dest)
    if slug != fm.get("slug"):
        text = (dest / "project.md").read_text("utf-8")
        text = re.sub(r"(?m)^slug:.*$", f"slug: {slug}", text, count=1)
        (dest / "project.md").write_text(text, "utf-8")
    report = rebuild_project(db, dest)
    gitops.init(dest)
    gitops.commit(dest, f"Import the project folder from {src.name}")
    report["history"] = history
    return report


def check_import_safe(src: Path) -> None:
    """A11: refuse a folder that could harm the server when Cairn copies and reads it: symbolic
    links (they point anywhere), Markdown files over 5 MB, more than 50,000 files, a `.git`
    that is a file (a worktree pointing elsewhere). Raises ValueError (simple English)."""
    n = 0
    git = src / ".git"
    if git.exists() and not git.is_dir():
        raise ValueError("The folder's .git is a file (a git worktree). Copy a normal folder.")
    for root, dirs, files in os.walk(src):
        rel_root = Path(root).relative_to(src)
        if rel_root.parts[:1] == (".git",):
            dirs[:] = []
            continue
        for name in list(dirs) + list(files):
            full = Path(root) / name
            if full.is_symlink():
                raise ValueError(
                    f"The folder has a symbolic link ({(rel_root / name).as_posix()}). "
                    "Remove links before you import the folder."
                )
        for name in files:
            n += 1
            if n > MAX_IMPORT_FILES:
                raise ValueError(f"The folder has more than {MAX_IMPORT_FILES} files.")
            full = Path(root) / name
            if name.endswith(".md") and full.stat().st_size > MAX_MD_BYTES:
                raise ValueError(
                    f"{(rel_root / name).as_posix()} is larger than 5 MB. Cairn reads Markdown "
                    "files up to 5 MB."
                )


def _copy_with_history(src: Path, dest: Path) -> bool:
    """Copy a project folder. When it is a git repository and git is on, its history comes
    along (a fresh clone: no hooks or settings of the source repository), then the files as
    they are now (also changes not committed yet) are copied on top. Returns True when the
    history was kept."""
    from cairn.vault import gitops

    if gitops.enabled() and (src / ".git").exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            gitops.run(
                dest.parent,
                "-c",
                "protocol.file.allow=always",
                "clone",
                "-q",
                "--no-hardlinks",
                "--",
                str(src),
                str(dest),
                env={"GIT_ALLOW_PROTOCOL": "file"},  # this one local copy only
            )
            gitops.run(dest, "remote", "remove", "origin", check=False)
            shutil.copytree(src, dest, ignore=shutil.ignore_patterns(".git"), dirs_exist_ok=True)
            return True
        except gitops.GitError as exc:
            log.warning("vault: could not keep the git history of %s: %s", src, exc)
            shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns(".git"))
    return False


def orphan_folders(db: Session) -> list[Path]:
    """Project folders in the vault whose project is not in the database (a deleted or new
    database). `cairn vault rebuild` reads them."""
    from cairn.models import Project

    root = engine.vault_root(engine.get_settings())
    out = []
    if not root.is_dir():
        return out
    for pdir in sorted(root.iterdir()):
        if not (pdir / "project.md").is_file():
            continue
        try:
            fm, _b = read_project_md(pdir)
        except (OSError, ValueError):
            continue
        pid = str(fm.get("id") or "")
        if pid and db.get(Project, pid) is None:
            out.append(pdir)
    return out


def _check_ids_free(db: Session, src: Path) -> None:
    """A folder copied from this same server has items whose ids exist here already."""
    from cairn.models import Event

    if engine.event_files(src):
        ids = [d["id"] for d in engine.read_event_lines(src)[0][:200]]
        if ids and db.scalar(select(Event.id).where(Event.id.in_(ids)).limit(1)):
            raise ValueError(
                "The items in this folder exist on this server already (it is a copy of a "
                "project here). Use the project itself, or import the folder on another server."
            )
    for rel in walk(src):
        kind, ser = kind_of(rel)
        if kind != "entity":
            continue
        try:
            fm, _b = parse_file((src / rel).read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if fm.get("id") and db.get(ser.model, str(fm["id"])) is not None:
            raise ValueError(f"The item in {rel} exists on this server already (same id).")


def _file_names(paths: list[str]) -> set[str]:
    """The names a plain [[link]] may use for a file of the project folder (as Obsidian reads
    them, lower case): the path and the file name, each with and without ".md"."""
    names: set[str] = set()
    for path in paths:
        low = path.lower()
        base = low.rsplit("/", 1)[-1]
        names.update((low, base))
        if low.endswith(".md"):
            names.update((low[:-3], base[:-3]))
    return names


def _body_of(text: str) -> str:
    """The Markdown text after the front matter (the whole text when there is none)."""
    if text.startswith("---"):
        try:
            return parse_file(text)[1] or ""
        except (ValueError, VaultParseError):
            return ""  # the file problem itself is reported
    return text


def broken_body_links(db: Session, project: Any, body: str, files: set[str]) -> list[str]:
    """The [[links]] in a Markdown text that point to nothing in the project: no item with that
    type and key, and (for a plain [[name]]) no doc title and no file of that name. Links inside
    code are ignored. Returns the links as written."""
    from cairn.wikilinks import parse_wikilinks, resolve_wikilink

    if "[[" not in (body or ""):
        return []
    bad: list[str] = []
    for w in parse_wikilinks(body):
        if w.type is None:
            # [[Note#Heading]], [[Note^block]]: the note is what must exist
            key = re.split(r"[#^]", w.key, maxsplit=1)[0].strip()
            if not key or key.lower() in files or key.lower().lstrip("/") in files:
                continue  # a link inside the note itself, or a file of the folder
            if key != w.key:
                w = type(w)(raw=w.raw, type=None, key=key, label=w.label)
        try:
            hit = resolve_wikilink(db, project.id, w)
        except Exception:  # noqa: BLE001 - lint reports; it never stops on one link
            log.debug("lint: could not resolve %r", w.raw, exc_info=True)
            continue
        if hit is None:
            raw = w.raw if w.label is None else w.raw.split("|", 1)[0] + "]]"
            if raw not in bad:
                bad.append(raw)
    return bad


def lint_project(db: Session, project: Any) -> list[dict[str, Any]]:
    """Check every file without changing anything. [{path, error}]. Besides what a file says
    in its front matter, the [[links]] in the text of items, comments and free notes are
    checked: a link to nothing in the project is reported."""
    pdir = engine.project_dir(project.slug)
    out = []
    paths = walk(pdir)
    files = _file_names(paths)
    sp = db.begin_nested()
    try:
        with engine.mode(db, "off"):
            for path in paths:
                kind, ser = kind_of(path)
                if kind not in ("entity", "project", "comments", "radar", "free"):
                    continue
                text = (pdir / path).read_text("utf-8", errors="replace")
                if kind in ("entity", "project", "comments", "free"):
                    bad = broken_body_links(db, project, _body_of(text), files)
                    if bad:
                        out.append(
                            {
                                "path": path,
                                "error": "Broken [[links]] in the text (nothing in this "
                                f"project has that name): {', '.join(bad[:10])}"
                                + (f" and {len(bad) - 10} more" if len(bad) > 10 else ""),
                            }
                        )
                if kind == "free":
                    continue
                try:
                    if kind == "entity":
                        fm, body = parse_file(text)
                        db.info["cairn_vault_current_path"] = path
                        values = ser.from_file(db, project, fm, body)
                        probs = list((values or {}).get("_problems") or [])
                        # broken [[links]] in the front matter (vault status lists them too)
                        from cairn.enums import RELS
                        from cairn.vault.serializers_v1 import FILE_RELS

                        link_raw = {k: fm[k] for k in (*RELS, *FILE_RELS) if k in fm}
                        _desired_links(db, project, link_raw, probs)
                        if probs:
                            out.append({"path": path, "error": describe(probs, text)})
                    elif kind == "radar":
                        from cairn.vault.serializers_v1 import radar_from_text

                        radar_from_text(db, project, text)
                    else:
                        parse_file(text)
                except (ValueError, VaultParseError) as exc:
                    out.append(
                        {
                            "path": path,
                            "error": f"This file could not be read: {_friendly_error(exc)}",
                        }
                    )
                finally:
                    db.info.pop("cairn_vault_current_path", None)
    finally:
        sp.rollback()
    merged: dict[str, dict[str, Any]] = {}
    for prob in out:  # one entry per file
        have = merged.get(prob["path"])
        if have is None:
            merged[prob["path"]] = dict(prob)
        else:
            have["error"] = f"{have['error']}; {prob['error']}"
    return list(merged.values())


def recheck_path(db: Session, project: Any, path: str) -> None:
    """Check one item file again without changing any row, and set or clear its problem on
    Vault health (used after Cairn wrote a file that had a problem)."""
    kind, ser = kind_of(path)
    if kind != "entity" or ser is None:
        return
    text = text_of(engine.project_dir(project.slug), path)
    if text is None:
        return
    probs: list = []
    error: str | None = None
    sp = db.begin_nested()
    try:
        with engine.mode(db, "off"):
            db.info["cairn_vault_current_path"] = path
            fm, body = parse_file(text)
            values = ser.from_file(db, project, fm, body)
            probs = list((values or {}).get("_problems") or [])
            if ser.entity_type == "finding" and (values or {}).get("status") == "checked":
                ref = vctx.ref_of_path(db, project.id, path)
                row = db.get(ser.model, ref[1]) if ref and ref[1] else None
                if row is not None and row.status != "checked":
                    probs.append(
                        (
                            "status",
                            "status 'checked' needs a check in the app by a person other "
                            f"than the author (with a check note); the result stays '{row.status}'",
                        )
                    )
    except (ValueError, VaultParseError) as exc:
        error = f"This file could not be read: {_friendly_error(exc)}"
    finally:
        db.info.pop("cairn_vault_current_path", None)
        sp.rollback()
    if not error:
        probs += _same_name_problem(db, project, path)
    if error:
        set_problem(db, project, path, error)
    elif probs:
        set_problem(db, project, path, describe(probs, text))
    else:
        clear_problem(db, project, path)
        engine.set_bad_values(project.id, path, {})


def problems_of(db: Session, project: Any) -> list[dict[str, Any]]:
    from cairn.models import VaultProblem

    return [
        {"path": p.path, "error": p.error, "seen_at": p.seen_at.isoformat() if p.seen_at else None}
        for p in db.scalars(
            select(VaultProblem)
            .where(VaultProblem.project_id == project.id)
            .order_by(VaultProblem.path)
        )
    ]


def text_of(pdir: Path, path: str) -> str | None:
    try:
        return (pdir / path).read_text("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


_ = split_front_matter


# --------------------------------------------------------------------------- migrate-format

_OLD_STEP = re.compile(r"^steps/\d{4}-\d\d/.+-[0-9a-z]{8}(-\d+)?\.md$")
MIGRATE_MESSAGE = "Migrate file format"


def _has_id_suffix(path: str, step_id: str) -> bool:
    """steps/2026-11/2026-11-18-regrid-era5-01abcdef.md: the name ends with the step's id8."""
    m = re.search(r"-([0-9a-z]{8})(-\d+)?\.md$", path)
    return bool(m and step_id and m.group(1) == step_id[-8:].lower())


def _old_step_file(pdir: Path, full: Path) -> bool:
    rel = full.relative_to(pdir).as_posix()
    if not _OLD_STEP.match(rel):
        return False
    try:
        fm, _b = parse_file(full.read_text("utf-8"))
    except (OSError, ValueError):
        return False
    return _has_id_suffix(rel, str(fm.get("id") or ""))


def needs_migration(pdir: Path) -> list[str]:
    """What in a folder is still in the format before SPEC-V2 S.5 (a short list of reasons)."""
    out = []
    if (pdir / engine.EVENTS_FILE).exists():
        out.append("one .cairn/events.jsonl with a hash chain")
    if (pdir / engine.ORPHAN_LINKS).exists():
        out.append(".cairn/links.yaml")
    from cairn.vault.serializers_v1 import OLD_RADAR_PATH, SUGGESTIONS_DIR, old_attachment_name

    if (pdir / OLD_RADAR_PATH).exists():
        out.append("literature/radar.yaml")
    if (pdir / SUGGESTIONS_DIR).is_dir() and any((pdir / SUGGESTIONS_DIR).iterdir()):
        out.append("literature/suggestions/")
    att = pdir / "attachments"
    if att.is_dir() and any(old_attachment_name(f"attachments/{f.name}") for f in att.iterdir()):
        out.append("attachments named <id>-<name>")
    steps = pdir / "steps"
    if steps.is_dir() and any(_old_step_file(pdir, p) for p in steps.rglob("*.md")):
        out.append("step files with an id in the name")
    cdir = pdir / "comments"
    if cdir.is_dir() and any(
        not p.name.endswith(engine.SIDECAR_SUFFIX)
        and not p.relative_to(cdir).as_posix().startswith("_other/")
        for p in cdir.rglob("*.md")
    ):
        out.append("comment files with the same name as their item (now <name>.comments.md)")
    try:
        head = (pdir / "project.md").read_text("utf-8")
    except OSError:
        head = ""
    if "cairn_type:" in head or "user_id:" in head:
        out.append("project.md with cairn_type / user ids")
    return out


def migrate_format(db: Session, project: Any) -> dict[str, Any]:
    """Move a project folder to the frozen file format of SPEC-V2 S.5, once. Safe to run
    again: a folder in the new format is not changed. Steps:

    1. read changes made by hand first (nothing typed in a file is lost);
    2. step files lose the id in their name (`-2` on a clash), comment files move with them;
       attachments get `<date>-<name>` names (one copy per content);
    3. every file is written again from the database: no `cairn_type`, `by` / `via`, dates,
       `upvotes` / `downvotes`, `reactions_<kind>`, relations as lists, members as a copy
       without ids (unknown keys and YAML comments of people stay);
    4. the event log becomes monthly files without hashes; `.cairn/links.yaml`,
       `literature/radar.yaml` and `literature/suggestions/` go away.

    Does not commit the database or git: the caller commits the session, then calls
    `commit_migration`. Returns {project, reasons, renamed, written, removed}."""
    from cairn.models import Attachment, Step, VaultFile
    from cairn.vault.serializers_v1 import SUGGESTIONS_DIR, old_attachment_name, step_path

    pdir = engine.project_dir(project.slug)
    report: dict[str, Any] = {
        "project": project.slug,
        "reasons": [],
        "renamed": [],
        "written": 0,
        "removed": [],
    }
    if not (pdir / "project.md").exists():
        out = export_project(db, project)
        report["written"] = out["written"]
        return report
    report["reasons"] = needs_migration(pdir)
    from cairn.vault import gitops

    gitops.flush(pdir)
    reconcile_project(db, project)
    db.flush()
    vctx.drop_cache(db)
    with engine.project_scope(project):
        # 2a. step files: no id in the name
        for vf in list(
            db.scalars(
                select(VaultFile).where(
                    VaultFile.project_id == project.id, VaultFile.entity_type == "step"
                )
            )
        ):
            if not vf.entity_id or not _OLD_STEP.match(vf.path):
                continue
            if not _has_id_suffix(vf.path, vf.entity_id):
                continue  # a name that only looks like it (a word of 8 letters at the end)
            step = db.get(Step, vf.entity_id)
            if step is None:
                continue
            old = vf.path
            vctx.forget_path(db, project.id, old)
            new = engine.unique_path(db, project, engine.clean_rel(step_path(step)))
            if (pdir / old).exists():
                (pdir / new).parent.mkdir(parents=True, exist_ok=True)
                (pdir / old).rename(pdir / new)
            vf.path = new
            vctx.drop_cache(db)
            for c_old in (engine.sidecar_path(old), engine.legacy_sidecar_path(old)):
                if (pdir / c_old).exists():
                    c_new = engine.sidecar_path(new)
                    (pdir / c_new).parent.mkdir(parents=True, exist_ok=True)
                    (pdir / c_old).rename(pdir / c_new)
                    cvf = db.scalar(
                        select(VaultFile).where(
                            VaultFile.project_id == project.id, VaultFile.path == c_old
                        )
                    )
                    if cvf is not None:
                        db.delete(cvf)
            report["renamed"].append([old, new])
            db.flush()
        # 2b. attachments: forget the old names, so the new ones are made
        old_atts = [
            vf
            for vf in db.scalars(
                select(VaultFile).where(
                    VaultFile.project_id == project.id, VaultFile.path.like("attachments/%")
                )
            )
            if old_attachment_name(vf.path)
        ]
        for vf in old_atts:
            db.delete(vf)
        db.flush()
        vctx.drop_cache(db)
    # .gitattributes (events merge=union, S.5.5) and .obsidian/ settings (S.5.16): folders made
    # by an older Cairn do not have them; only missing files are added
    engine.init_folder_files(pdir)
    # 3. every file again, in the new format
    out = export_project(db, project)
    report["written"] = out["written"]
    # 4. the event log and the files that are not part of the format any more
    report["removed"] += [
        p for p in engine.write_event_shards(db, project) if not (pdir / p).exists()
    ]
    keep = set()
    for a in db.scalars(select(Attachment).where(Attachment.project_id == project.id)):
        path = vctx.path_of(db, project.id, "attachment", a.id)
        if path:
            keep.add(path)
    att_dir = pdir / "attachments"
    for f in sorted(att_dir.iterdir()) if att_dir.is_dir() else []:
        rel = f"attachments/{f.name}"
        if f.is_file() and old_attachment_name(rel) and rel not in keep:
            f.unlink()
            report["removed"].append(rel)
    sug = pdir / SUGGESTIONS_DIR
    if sug.is_dir():
        for f in sorted(sug.rglob("*")):
            if f.is_file() and not f.is_symlink():
                f.unlink()
                report["removed"].append(f.relative_to(pdir).as_posix())
        for d in sorted((p for p in sug.rglob("*") if p.is_dir()), reverse=True):
            try:
                d.rmdir()
            except OSError:
                pass
        try:
            sug.rmdir()
        except OSError:
            pass
    for rel in (engine.ORPHAN_LINKS,):
        if (pdir / rel).exists():
            (pdir / rel).unlink()
            report["removed"].append(rel)
    for vf in list(db.scalars(select(VaultFile).where(VaultFile.project_id == project.id))):
        if not (pdir / vf.path).exists():
            db.delete(vf)
    db.flush()
    report["reasons_left"] = needs_migration(pdir)
    return report


def commit_migration(project_slug: str) -> str | None:
    """One git commit "Migrate file format" with every change of the folder (call after the
    database commit). Returns the commit sha, or None when nothing changed."""
    from cairn.vault import gitops

    pdir = engine.project_dir(project_slug)
    gitops.forget(pdir)  # the export's own pending commit: it is part of this one
    return gitops.commit(pdir, MIGRATE_MESSAGE, gitops.SYSTEM_AUTHOR, paths=None)
