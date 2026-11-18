"""Vault serializers of module M: story chapters (story/<NN>-<slug>.md).

A chapter file looks like this (front matter first, the summary is the body):

    ---
    title: Global evaluation
    status: active
    stage: eval
    start: 2026-10-01
    end: 2026-10-20
    created: 2026-10-01T09:30:00Z
    created_by: lena
    number: 3
    position: 3
    id: 01JC...
    cairn_type: chapter
    ---
    We test the model on all regions. The first results look good.

Items join a chapter with a `part_of` link that lives in the item's own file (module S writes
links in the source file as `part_of: ["[[03-global-evaluation]]"]`).

People are written by handle (`lena`), agents as `claude-code (for lena)`; never user ids.
Registered at import time; registry.load_serializers() imports this module.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import UTC, date, datetime, time
from typing import Any, get_args

from sqlalchemy.orm import Session

from cairn.enums import STAGES, ChapterStatus
from cairn.models.story import Chapter
from cairn.vault import context as vctx
from cairn.vault.fmt import trunc_seconds
from cairn.vault.registry import register_serializer

CHAPTER_STATUSES: tuple[str, ...] = get_args(ChapterStatus)
FOLDER = "story"


# --------------------------------------------------------------------------- small helpers


def slugify(text: str, max_len: int = 60) -> str:
    v = unicodedata.normalize("NFKD", text or "")
    v = "".join(c for c in v if not unicodedata.combining(c)).lower()
    v = re.sub(r"[^a-z0-9]+", "-", v).strip("-")
    return (v[:max_len].strip("-")) or "chapter"


def chapter_path(c: Chapter) -> str:
    """story/<NN>-<slug>.md (two digits at least; the name never changes after creation)."""
    return f"{FOLDER}/{int(c.number or 0):02d}-{slugify(c.title)}.md"


def person_label(
    db: Session, project_id: str, user_id: str | None, agent_id: str | None
) -> str | None:
    """'lena', 'claude-code (for lena)', or None when nobody is known (the shared handle helper
    of module S, cairn.vault.context.person)."""
    if not user_id:
        return None
    return vctx.person(db, project_id, user_id, agent_id)


def parse_person(db: Session, project_id: str, label: Any) -> dict[str, str | None]:
    """Inverse of person_label: {created_by_user_id, created_by_agent_id} ({} if unknown)."""
    if not isinstance(label, str) or not label.strip():
        return {}
    user_id, agent_id = vctx.parse_person(db, project_id, label)
    if user_id is None:
        return {}
    return {"created_by_user_id": user_id, "created_by_agent_id": agent_id}


def _as_date(value: Any, key: str) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        raise ValueError(f"{key} {value!r} is not a date. Write it like 2026-11-18.") from None


def _number(value: Any) -> float | int:
    f = float(value)
    return int(f) if f.is_integer() else f


# --------------------------------------------------------------------------- to / from file


def chapter_to_file(db: Session, c: Chapter) -> tuple[dict[str, Any], str]:
    fm: dict[str, Any] = {"title": c.title, "status": c.status}
    if c.stage:
        fm["stage"] = c.stage
    if c.start_date:
        fm["start"] = c.start_date
    if c.end_date:
        fm["end"] = c.end_date
    if c.created_at is not None:
        fm["created"] = trunc_seconds(c.created_at)  # exact (round-trip, SPEC-V2 S.3)
    who = person_label(db, c.project_id, c.created_by_user_id, c.created_by_agent_id)
    if who:
        fm["created_by"] = who
    fm["number"] = int(c.number)
    fm["position"] = _number(c.position if c.position is not None else c.number)
    fm["id"] = c.id
    fm["cairn_type"] = "chapter"
    body = c.summary or ""
    return fm, body if not body or body.endswith("\n") else body + "\n"


def chapter_from_file(db: Session, project: Any, fm: dict[str, Any], body: str) -> dict[str, Any]:
    """Column values of a chapter from its file. Raises ValueError with a friendly message."""
    fm = dict(fm or {})
    summary = (body or "").strip("\n")
    title = str(fm.get("title") or "").strip()
    if not title:
        # a hand-made file with only a heading: "# My chapter"
        lines = summary.splitlines()
        if lines and lines[0].startswith("# "):
            title = lines[0][2:].strip()
            summary = "\n".join(lines[1:]).strip("\n")
    if not title:
        raise ValueError("The chapter has no title. Add 'title: ...' at the top of the file.")

    status = str(fm.get("status") or "planned").strip().lower()
    if status not in CHAPTER_STATUSES:
        raise ValueError(
            f"status '{status}' is unknown. Use one of: {', '.join(CHAPTER_STATUSES)}."
        )
    stage = fm.get("stage")
    stage = str(stage).strip().lower() if stage not in (None, "") else None
    if stage is not None and stage not in STAGES:
        raise ValueError(f"stage '{stage}' is unknown. Use one of: {', '.join(STAGES)}.")
    start = _as_date(fm.get("start", fm.get("start_date")), "start")
    end = _as_date(fm.get("end", fm.get("end_date")), "end")
    if start and end and end < start:
        raise ValueError("end is before start. The end date must be on or after the start date.")

    out: dict[str, Any] = {
        "title": title[:300],
        "status": status,
        "stage": stage,
        "summary": summary,
        "start_date": start,
        "end_date": end,
    }
    if fm.get("id"):
        out["id"] = str(fm["id"]).strip()
    if fm.get("number") not in (None, ""):
        try:
            out["number"] = int(fm["number"])
        except (TypeError, ValueError):
            raise ValueError(f"number {fm['number']!r} is not a whole number.") from None
    if fm.get("position") not in (None, ""):
        try:
            out["position"] = float(fm["position"])
        except (TypeError, ValueError):
            raise ValueError(f"position {fm['position']!r} is not a number.") from None
    exact = fm.get("created")
    created = None if isinstance(exact, datetime) else _as_date(exact, "created")
    if isinstance(exact, datetime):
        existing = db.get(Chapter, out["id"]) if out.get("id") else None
        same = existing is not None and trunc_seconds(existing.created_at) == trunc_seconds(exact)
        out["created_at"] = existing.created_at if same else trunc_seconds(exact)
    elif created is not None:
        existing = db.get(Chapter, out["id"]) if out.get("id") else None
        if existing is not None and existing.created_at.date() == created:
            out["created_at"] = existing.created_at  # keep the exact time from the database
        else:
            out["created_at"] = datetime.combine(created, time(0, 0), tzinfo=UTC)
    out.update(parse_person(db, project.id, fm.get("created_by")))
    return out


register_serializer(
    "chapter",
    FOLDER,
    path_for=chapter_path,
    to_file=chapter_to_file,
    from_file=chapter_from_file,
    model=Chapter,
    # numbered: a hand-made file without `number` gets the next chapter number
    options={
        "numbered": True,
        "body_field": "summary",
        "keys": {
            "title",
            "status",
            "stage",
            "start",
            "end",
            "created",
            "created_by",
            "number",
            "position",
            "id",
            "cairn_type",
        },
    },
)
