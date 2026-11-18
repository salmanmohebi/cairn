"""Shared helpers for importers: the result object, events with source "import", search indexing.

Importers write rows directly (not through other modules' routers) so that they can match on
natural keys and stay idempotent. Every write still follows the rule:
change -> record_event (payload has "source": "import") -> search.index_entity. The caller commits.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from typing import Any, get_args

import yaml
from sqlalchemy.orm import Session

from cairn import search
from cairn.auth import Actor
from cairn.entities import entity_title, entity_url
from cairn.events import record_event
from cairn.models.core import Project

# Largest text an importer accepts (API and CLI).
MAX_TEXT_BYTES = 5 * 1024 * 1024


class ImportFormatError(ValueError):
    """The input cannot be imported at all (bad format). Shown to the user as a 422."""


# YAML anchors/aliases let a tiny file stand for a huge tree ("billion laughs"): `&a [x, x]`,
# `&b [*a, *a]`, ... doubles at every level, and copying it (JSON, events, search) would use all
# memory. PyYAML shares aliased objects, so parsing is cheap; we count the expanded tree with
# early exit before anything copies it. A recursive alias (`&a [*a]`) hits the depth limit.
MAX_YAML_NODES = 200_000
MAX_YAML_DEPTH = 100


def check_yaml_tree(
    data: Any, max_nodes: int = MAX_YAML_NODES, max_depth: int = MAX_YAML_DEPTH
) -> None:
    """Raise ImportFormatError if `data` (after alias expansion) is too large or too deep."""
    count = 0
    stack: list[tuple[Any, int]] = [(data, 0)]
    while stack:
        value, depth = stack.pop()
        count += 1
        if count > max_nodes:
            raise ImportFormatError(
                "The YAML is too large once its anchors and aliases are expanded "
                f"(more than {max_nodes} values)."
            )
        if depth > max_depth:
            raise ImportFormatError(
                f"The YAML is nested too deeply (more than {max_depth} levels), "
                "or an alias points to itself."
            )
        if isinstance(value, dict):
            for k, v in value.items():
                stack.append((k, depth + 1))
                stack.append((v, depth + 1))
        elif isinstance(value, list | tuple | set):
            stack.extend((v, depth + 1) for v in value)


def safe_load_yaml(text: str) -> Any:
    """yaml.safe_load plus check_yaml_tree. Raises yaml.YAMLError or ImportFormatError."""
    data = yaml.safe_load(text)
    check_yaml_tree(data)
    return data


@dataclass
class ImportItem:
    type: str
    id: str
    title: str
    action: str  # created | updated | skipped
    url: str = ""


@dataclass
class ImportResult:
    """What an importer did. Counts are per entity (meeting, task, step, run, pointer, ...)."""

    kind: str = ""
    created: int = 0
    updated: int = 0
    skipped: int = 0
    warnings: list[str] = field(default_factory=list)
    items: list[ImportItem] = field(default_factory=list)

    def add(self, db: Session | None, project: Project, etype: str, row: Any, action: str) -> None:
        if action == "created":
            self.created += 1
        elif action == "updated":
            self.updated += 1
        else:
            self.skipped += 1
        if len(self.items) < 2000:
            self.items.append(
                ImportItem(
                    type=etype,
                    id=row.id,
                    title=entity_title(etype, row),
                    action=action,
                    url=entity_url(db, project.slug, etype, row),
                )
            )

    def warn(self, message: str) -> None:
        if len(self.warnings) < 500:
            self.warnings.append(message)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def record(
    db: Session,
    project: Project,
    actor: Actor | None,
    importer: str,
    kind: str,
    entity_type: str,
    entity_id: str,
    summary: str,
    payload: dict[str, Any] | None = None,
    *,
    stage: str | None = None,
) -> None:
    """record_event with source "import" and the importer name in the payload."""
    data = {**(payload or {}), "source": "import", "importer": importer}
    record_event(db, project.id, actor, kind, entity_type, entity_id, summary, data, stage=stage)


def index(db: Session, etype: str, row: Any, title: str, *body_parts: Any) -> None:
    body = "\n".join(str(p) for p in body_parts if p)
    search.index_entity(db, row.project_id, etype, row.id, title, body)


# --------------------------------------------------------------------------- small utilities


def enum_value(value: Any, literal: Any, default: str, what: str, result: ImportResult) -> str:
    """Return `value` if it is allowed by the Literal type, else warn and return `default`."""
    if value is None or value == "":
        return default
    allowed = get_args(literal)
    v = str(value).strip().lower()
    if v in allowed:
        return v
    result.warn(f"Unknown {what} {value!r}; using {default!r}. Allowed: {', '.join(allowed)}")
    return default


def slugify(text: str, max_len: int = 80) -> str:
    v = unicodedata.normalize("NFKD", text or "")
    v = "".join(c for c in v if not unicodedata.combining(c)).lower()
    v = re.sub(r"[^a-z0-9]+", "-", v).strip("-")
    return (v[:max_len].strip("-")) or "item"


def short(text: str | None, n: int = 80) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


def parse_datetime(value: Any) -> datetime | None:
    """ISO date/datetime (or datetime/date object) -> aware UTC datetime. None if unreadable."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime(value.year, value.month, value.day)
    else:
        s = str(value).strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def same_dt(a: datetime | None, b: datetime | None) -> bool:
    if a is None or b is None:
        return a is b
    if a.tzinfo is None:
        a = a.replace(tzinfo=UTC)
    if b.tzinfo is None:
        b = b.replace(tzinfo=UTC)
    return abs((a - b).total_seconds()) < 1


def apply_fields(row: Any, values: dict[str, Any]) -> list[str]:
    """Set attributes that differ. Returns the names of the fields that changed."""
    changed: list[str] = []
    for key, value in values.items():
        old = getattr(row, key)
        if isinstance(old, datetime) or isinstance(value, datetime):
            if same_dt(old, value):
                continue
        elif old == value:
            continue
        setattr(row, key, value)
        changed.append(key)
    return changed


def is_text(data: bytes) -> bool:
    """Rough check that uploaded bytes are text (no NUL bytes, valid UTF-8)."""
    if b"\x00" in data[:65536]:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True
