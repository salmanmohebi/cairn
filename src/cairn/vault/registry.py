"""Serializer registry for project folders (SPEC-V2 S.2).

Each entity type that lives in a file registers one Serializer:

    from cairn.vault.registry import register_serializer, register_child

    register_serializer(
        "chapter",                         # entity type (enums.ENTITY_TYPES)
        "story",                           # folder inside the project folder
        path_for=lambda obj: f"story/{obj.number:02d}-{slugify(obj.title)}.md",
        to_file=chapter_to_file,           # (db, obj) -> (front_matter: dict, body: str)
        from_file=chapter_from_file,       # (db, project, front_matter, body) -> {column: value}
        model=Chapter,                     # the SQLAlchemy model (lets the engine find the type)
    )
    # child rows that live inside another entity's file (review points in the submission file):
    register_child(ReviewPoint, lambda db, rp: [("submission", rp.submission_id)])

Rules (the engine relies on them):
- path_for(obj) returns a POSIX path relative to the project folder, inside `folder`. It is called
  only when an entity has no file yet: file names are stable (a title change does not rename).
- to_file must be deterministic (same row -> same bytes), so export -> rebuild -> export is
  byte-identical. Put the main Markdown field in the body; other long Markdown fields as
  "## <Field name>" sections that from_file splits back exactly.
- from_file returns column values for the model (it does not add or commit rows). Keys that are
  not columns are ignored, except the ones named by options below. Raise ValueError with a
  friendly sentence for a file that cannot be used (it goes to Vault health; the DB keeps the
  last good state). Soft problems: put [(front matter key, message)] in values["_problems"].

What the engine adds for every entity file (do not write these yourself; SPEC-V2 S.5):
`created` (a date), `by` (a handle) and `via` (an agent), one list per link rel
(`derived_from: ["[[file]]"]`, `related:` for the rel "relates" ...), `reactions_<kind>` lists,
`attachments`, `id`. There is no type key: the folder decides the type. It reads them back too
(also the older `created_by`, `reactions` and `cairn_type`; from_file may still return
created_at / created_by_user_id / created_by_agent_id to override).

Options (all optional):
- "numbered": True     the model has a per-project `number`; a hand-made file without one gets
                       the next number (and a clash gets a new number + a problem).
- "children": "<key>"  from_file returns child rows under values[<key>]; after the row is saved
  "apply": fn          the engine calls apply(db, project, row, values[<key>]) to sync them.
- "keys": {...}        every front matter key this serializer may write. When the person's file
                       is updated, keys in this set that the new front matter lacks are removed;
                       other unknown keys (the person's own properties) are kept.
- "child_refs": fn     (db, row) -> [(type, id)] of child things in the same file (their comments
                       and attachments live with this file).
- "search": fn         row -> (title, body) for the search index after a rebuild.
- "implicit": fn       (key, value, path) -> True when a file without `key` reads back to
                       `value` (a default or empty value). The engine does not add such a key to
                       a hand-made file that does not have it (one changed field = one line).

Helpers for serializers (people by handle, wikilinks to other files): see
cairn.vault.context (person, parse_person, ref_link, parse_ref) and cairn.vault.fmt
(slugify, parse_date, parse_datetime, join_sections, split_sections).

Module S writes serializers for all v1 types in serializers_v1.py; modules K, L, M, O register
theirs in serializers_k.py, serializers_l.py, serializers_m.py, serializers_o.py. Those modules
are imported by load_serializers() (called by the engine), never by hand.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

PathFor = Callable[[Any], str]
ToFile = Callable[[Session, Any], tuple[dict[str, Any], str]]
FromFile = Callable[[Session, Any, dict[str, Any], str], dict[str, Any]]
# (db, child_row) -> [(owner_entity_type, owner_entity_id), ...] whose files must be rewritten
OwnerFn = Callable[[Session, Any], list[tuple[str, str]]]

# The serializer modules, imported in this order by load_serializers().
SERIALIZER_MODULES: tuple[str, ...] = (
    "cairn.vault.serializers_v1",  # S: all v1 entity types
    "cairn.vault.serializers_k",  # K: repos
    "cairn.vault.serializers_l",  # L: nothing (share links are never in files, S.5.10)
    "cairn.vault.serializers_m",  # M: story chapters
    "cairn.vault.serializers_o",  # O: submissions + review points
)


@dataclass(frozen=True)
class Serializer:
    entity_type: str
    folder: str
    path_for: PathFor
    to_file: ToFile
    from_file: FromFile
    model: Any = None
    # free-form options for the engine (e.g. {"numbered": True}); serializers document theirs
    options: dict[str, Any] = field(default_factory=dict)


_BY_TYPE: dict[str, Serializer] = {}
_BY_MODEL: dict[Any, Serializer] = {}
_CHILDREN: dict[Any, OwnerFn] = {}
_loaded = False


def _norm_folder(folder: str) -> str:
    folder = folder.strip().strip("/")
    if not folder or ".." in folder.split("/") or folder.startswith("."):
        raise ValueError(f"Bad vault folder {folder!r}")
    return folder


def register_serializer(
    entity_type: str,
    folder: str,
    path_for: PathFor,
    to_file: ToFile,
    from_file: FromFile,
    *,
    model: Any = None,
    options: dict[str, Any] | None = None,
) -> Serializer:
    """Register (or replace) the serializer of an entity type. Returns it."""
    old = _BY_TYPE.get(entity_type)
    if old is not None and old.model is not None:
        _BY_MODEL.pop(old.model, None)
    s = Serializer(
        entity_type=entity_type,
        folder=_norm_folder(folder),
        path_for=path_for,
        to_file=to_file,
        from_file=from_file,
        model=model,
        options=dict(options or {}),
    )
    _BY_TYPE[entity_type] = s
    if model is not None:
        _BY_MODEL[model] = s
    return s


def register_child(model: Any, owners: OwnerFn) -> None:
    """Rows of `model` live inside other entities' files: a change to one rewrites those files."""
    _CHILDREN[model] = owners


def unregister(entity_type: str) -> None:
    """Remove a serializer (tests)."""
    s = _BY_TYPE.pop(entity_type, None)
    if s is not None and s.model is not None:
        _BY_MODEL.pop(s.model, None)


def get_serializer(entity_type: str) -> Serializer | None:
    return _BY_TYPE.get(entity_type)


def serializer_for_model(model: Any) -> Serializer | None:
    """The serializer for a model class (or an instance of one)."""
    cls = model if isinstance(model, type) else type(model)
    return _BY_MODEL.get(cls)


def child_owners(model: Any) -> OwnerFn | None:
    cls = model if isinstance(model, type) else type(model)
    return _CHILDREN.get(cls)


def serializer_for_path(path: str) -> Serializer | None:
    """The serializer whose folder holds `path` (longest folder wins), else None.

    Example: "literature/papers/x.md" -> the "paper" serializer (folder "literature/papers").
    """
    path = path.strip().lstrip("/")
    best: Serializer | None = None
    for s in _BY_TYPE.values():
        if path.startswith(s.folder + "/") and (best is None or len(s.folder) > len(best.folder)):
            best = s
    return best


def all_serializers() -> list[Serializer]:
    """All serializers: v1 types first, then modules K, L, M, O (the order of
    SERIALIZER_MODULES), each in registration order. A rebuild reads files in this order, so a
    submission finds its paper doc whatever the import order was (tests import modules early)."""

    def rank(item: tuple[int, Serializer]) -> tuple[int, int]:
        mod = getattr(item[1].to_file, "__module__", "")
        pos = (
            SERIALIZER_MODULES.index(mod) if mod in SERIALIZER_MODULES else len(SERIALIZER_MODULES)
        )
        return pos, item[0]

    return [s for _i, s in sorted(enumerate(_BY_TYPE.values()), key=rank)]


def load_serializers() -> None:
    """Import every serializer module once (they register themselves on import)."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    for name in SERIALIZER_MODULES:
        importlib.import_module(name)
