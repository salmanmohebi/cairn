"""Vault serializers of module O: submissions and review points (submissions/<slug>.md).

Register with cairn.vault.registry.register_serializer(...) at import time. This module is
imported by registry.load_serializers(); do not import it elsewhere.

File format (easy to read and edit by hand, SPEC-V2 S.0):

    ---
    title: Snow cover maps from coarse data
    status: rebuttal
    venue: Example Conference 2027
    track: Main
    deadline: 2026-11-20
    decision_date:
    paper: "[[paper-draft]]"
    arxiv_url: https://arxiv.org/abs/0000.00000
    openreview_url: ''
    slug: snow-cover-maps
    point_links:                   # links of the review points (written by Cairn)
      R1.1:
        related:
          - "[[0007-add-2022-test-year|#7]]"
    ---
    Free notes about the submission (Markdown).

    <!-- cairn:review-points -->
    ## Review points

    ### R1.1 · experiment · drafted
    <!-- point: 01J... -->

    > The reviewer's text, quoted.

    Our response (Markdown).

- The notes are the body above the `<!-- cairn:review-points -->` marker.
- Each point starts with a `### <reviewer>.<number> · <category> · <status>` heading. The hidden
  `<!-- point: <id> -->` line keeps the id (a hand-written point may leave it out: it gets a new
  id). The quoted lines (`> `) are the reviewer's point; the rest is our response.
- Category and status may be written in plain words ("Related work", "won't address").
- The order of the points in the file is their order in Cairn (`position`).

`from_file` returns the submission's column values plus `"points"`: a list of dicts with the
review point columns (`id` may be None for new points). The engine (module S) calls
`apply_points(db, project, submission, points)` (registered as options["apply"]) after it sets
the columns, to create, update and delete the review point rows.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn.models.docs import Doc
from cairn.models.submissions import ReviewPoint, Submission
from cairn.vault.registry import register_child, register_serializer

FOLDER = "submissions"
POINTS_MARKER = "<!-- cairn:review-points -->"
POINTS_HEADING = "## Review points"

STATUSES = (
    "drafting",
    "submitted",
    "under_review",
    "rebuttal",
    "accepted",
    "rejected",
    "withdrawn",
    "camera_ready",
    "published",
)
CATEGORIES = ("clarity", "experiment", "related_work", "novelty", "other")
POINT_STATUSES = ("todo", "drafted", "done", "wont_address")
# plain words people may type -> the stored value
_WORDS = {
    "wont address": "wont_address",
    "won't address": "wont_address",
    "will not address": "wont_address",
    "to do": "todo",
    "related work": "related_work",
    "under review": "under_review",
    "camera ready": "camera_ready",
}

_POINT_HEAD = re.compile(r"^### +(?P<label>\S+?)\.(?P<number>\d+)(?P<rest>.*)$")
_POINT_ID = re.compile(r"^<!-- *point: *(?P<id>[A-Za-z0-9_-]+) *-->$")


class SubmissionFileError(ValueError):
    """A problem in a submission file, with a friendly message (and a line number when known)."""


# --------------------------------------------------------------------------- small helpers


def _norm_word(value: Any, allowed: tuple[str, ...], what: str, default: str) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    v = " ".join(str(value).strip().lower().replace("_", " ").replace("-", " ").split())
    v = _WORDS.get(v, v.replace(" ", "_"))
    if v not in allowed:
        nice = ", ".join(allowed)
        raise SubmissionFileError(f"{what} {value!r} is unknown — use one of: {nice}")
    return v


def _date(value: Any, what: str) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        raise SubmissionFileError(
            f"{what} {value!r} is not a date — write it like 2026-11-18"
        ) from None


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _doc_ref(db: Session, doc_id: str | None) -> str | None:
    if not doc_id:
        return None
    doc = db.get(Doc, doc_id)
    if doc is None:
        return None
    return f"[[{doc.slug}]]"


def _doc_from_ref(db: Session, project: Any, value: Any) -> str | None:
    """'[[paper-draft]]', '[[doc:01J...]]', '[[paper-draft|label]]', a slug or an id -> doc id."""
    if value is None:
        return None
    key = str(value).strip()
    if not key:
        return None
    m = re.fullmatch(r"\[\[(?:doc:)?([^\]|]+)(?:\|[^\]]*)?\]\]", key)
    if m:
        key = m.group(1).strip()
    if key.startswith("doc:"):
        key = key[4:]
    key = key.removeprefix("docs/").removesuffix(".md")
    doc = db.scalar(
        select(Doc).where(Doc.project_id == project.id, (Doc.slug == key) | (Doc.id == key))
    )
    if doc is None:
        raise SubmissionFileError(f"paper {value!r} is not a doc of this project")
    return doc.id


def sorted_points(db: Session, sub: Submission) -> list[ReviewPoint]:
    rows = list(db.scalars(select(ReviewPoint).where(ReviewPoint.submission_id == sub.id)))
    return sorted(rows, key=lambda p: (p.position, p.reviewer, p.number, p.id))


# --------------------------------------------------------------------------- write

FM_KEYS = (
    "title",
    "status",
    "venue",
    "track",
    "deadline",
    "decision_date",
    "paper",
    "arxiv_url",
    "openreview_url",
    "slug",
)


def path_for(obj: Submission) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", (obj.slug or "submission").lower()).strip("-")
    return f"{FOLDER}/{slug or obj.id}.md"


def _point_block(p: ReviewPoint) -> str:
    lines = [f"### {p.reviewer}.{p.number} · {p.category} · {p.status}", f"<!-- point: {p.id} -->"]
    lines.append("")
    quote = p.quote or ""
    lines += [("> " + ln) if ln else ">" for ln in quote.split("\n")]
    if p.response:
        lines += ["", p.response]
    return "\n".join(lines)


def clean_md(text: str | None) -> str:
    """The form a Markdown field has after a trip through the file: no blank lines at the start,
    no white space at the end, LF line ends. The API stores fields in this form."""
    text = (text or "").replace("\r\n", "\n")
    return re.sub(r"\A(?:[ \t]*\n)+", "", text).rstrip()


def points_body(points: list[ReviewPoint], *, force: bool = False) -> str:
    if not points and not force:
        return ""
    blocks = [f"{POINTS_MARKER}\n{POINTS_HEADING}"] + [_point_block(p) for p in points]
    return "\n\n".join(blocks)


def to_file(db: Session, obj: Submission) -> tuple[dict[str, Any], str]:
    """(front matter, body). Deterministic: the same rows give the same bytes."""
    fm: dict[str, Any] = {
        "title": obj.title,
        "status": obj.status,
        "venue": obj.venue or "",
        "track": obj.track or "",
        "deadline": _iso(obj.deadline),
        "decision_date": _iso(obj.decision_date),
        "paper": _doc_ref(db, obj.paper_doc_id),
        "arxiv_url": obj.arxiv_url or "",
        "openreview_url": obj.openreview_url or "",
        "slug": obj.slug,
    }  # the engine adds created, by / via, the relations, reactions and id
    plinks = point_links(db, obj)
    if plinks:
        fm["point_links"] = plinks
    notes = (obj.notes or "").rstrip("\n")
    # write the marker also without points when the notes have a "### R1.1" heading of their own
    note_lines = notes.split("\n")
    force = any(_is_point_head(note_lines, i) for i in range(len(note_lines)))
    points = points_body(sorted_points(db, obj), force=force)
    body = "\n\n".join(x for x in (notes, points) if x)
    return fm, (body + "\n") if body else ""


def point_links(db: Session, obj: Submission) -> dict[str, Any]:
    """Links of the review points (to tasks, runs, ...), keyed by the point's label:
    `point_links: {R1.2: {related: ["[[0007-add-2022-test-year|#7]]"]}}` (SPEC-V2 S.5.3: links
    live in the file of their source; a point lives in its submission's file)."""
    from cairn.vault.serializers_v1 import links_fm

    out: dict[str, Any] = {}
    for p in sorted_points(db, obj):
        links = links_fm(db, obj.project_id, "review_point", p.id)
        if links:
            out[f"{p.reviewer}.{p.number}"] = links
    return out


# --------------------------------------------------------------------------- read


def _is_point_head(lines: list[str], i: int) -> bool:
    """A "### R1.2 ..." line starts a point when the next line is the point id marker, or when
    the rest of the heading is empty or uses "·" separators. So a response may contain a heading
    like "### R1.2 in more detail" without starting a new point."""
    m = _POINT_HEAD.match(lines[i])
    if not m:
        return False
    if i + 1 < len(lines) and _POINT_ID.match(lines[i + 1].strip()):
        return True
    rest = m.group("rest").strip()
    return not rest or rest.startswith("·")


def parse_points(text: str, line_offset: int = 0) -> list[dict[str, Any]]:
    """Parse the review points part of the body (after the marker). Raises SubmissionFileError."""
    lines = text.split("\n")
    heads = [i for i, ln in enumerate(lines) if _is_point_head(lines, i)]
    points: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for k, start in enumerate(heads):
        end = heads[k + 1] if k + 1 < len(heads) else len(lines)
        m = _POINT_HEAD.match(lines[start])
        assert m is not None
        line_no = start + 1 + line_offset
        reviewer = m.group("label").strip()
        number = int(m.group("number"))
        if (reviewer, number) in seen:
            raise SubmissionFileError(f"line {line_no}: point {reviewer}.{number} is written twice")
        seen.add((reviewer, number))
        rest = [x.strip() for x in m.group("rest").split("·")]
        rest = [x for x in rest if x]
        try:
            category = _norm_word(rest[0] if rest else None, CATEGORIES, "category", "other")
            status = _norm_word(
                rest[1] if len(rest) > 1 else None, POINT_STATUSES, "status", "todo"
            )
        except SubmissionFileError as e:
            raise SubmissionFileError(f"line {line_no}: {e}") from None
        block = lines[start + 1 : end]
        point_id = None
        if block and (mid := _POINT_ID.match(block[0].strip())):
            point_id = mid.group("id")
            block = block[1:]
        # one blank line, then the quote ("> " lines), then one blank line, then the response
        i = 0
        while i < len(block) and not block[i].strip():
            i += 1
        quote: list[str] = []
        while i < len(block) and block[i].startswith(">"):
            ln = block[i]
            quote.append(ln[2:] if ln.startswith("> ") else ln[1:])
            i += 1
        while i < len(block) and not block[i].strip():
            i += 1
        response = "\n".join(block[i:]).rstrip()
        points.append(
            {
                "id": point_id,
                "reviewer": reviewer,
                "number": number,
                "category": category,
                "status": status,
                "quote": "\n".join(quote),
                "response": response,
                "position": float(len(points)),
            }
        )
    return points


def split_body(body: str) -> tuple[str, str, int]:
    """(notes, points text, line number of the points text)."""
    text = (body or "").replace("\r\n", "\n")
    lines = text.split("\n")
    for i, ln in enumerate(lines):
        if ln.strip() == POINTS_MARKER:
            notes = "\n".join(lines[:i]).rstrip("\n")
            rest = lines[i + 1 :]
            offset = i + 1
            if rest and rest[0].strip() == POINTS_HEADING:
                rest, offset = rest[1:], offset + 1
            return notes, "\n".join(rest), offset
    # hand-written file without the marker: points start at the first "### R1.1" heading
    for i, _ln in enumerate(lines):
        if _is_point_head(lines, i):
            notes = "\n".join(lines[:i]).rstrip("\n")
            if notes.endswith(POINTS_HEADING):
                notes = notes[: -len(POINTS_HEADING)].rstrip("\n")
            return notes, "\n".join(lines[i:]), i
    return text.rstrip("\n"), "", len(lines)


def from_file(db: Session, project: Any, fm: dict[str, Any], body: str) -> dict[str, Any]:
    """Column values of the submission, plus "points" (list of review point dicts)."""
    fm = fm or {}
    title = " ".join(_text(fm.get("title")).split())
    notes, points_text, offset = split_body(body)
    if not title:
        # a hand-made file with only a heading: "# My paper"
        m = re.match(r"^# +(.+)$", notes, re.M)
        if m:
            title = m.group(1).strip()
            notes = notes[m.end() :].lstrip("\n")
    if not title:
        raise SubmissionFileError("title is missing — add a line 'title: ...' to the front matter")
    values: dict[str, Any] = {
        "title": title,
        "status": _norm_word(fm.get("status"), STATUSES, "status", "drafting"),
        "venue": _text(fm.get("venue")).strip(),
        "track": _text(fm.get("track")).strip(),
        "deadline": _date(fm.get("deadline"), "deadline"),
        "decision_date": _date(fm.get("decision_date"), "decision_date"),
        "paper_doc_id": _doc_from_ref(db, project, fm.get("paper")),
        "arxiv_url": _text(fm.get("arxiv_url")).strip(),
        "openreview_url": _text(fm.get("openreview_url")).strip(),
        "notes": re.sub(r"\A(?:[ \t]*\n)+", "", notes),
        "points": parse_points(points_text, offset),
    }
    if fm.get("id"):
        values["id"] = str(fm["id"])
    if fm.get("slug"):
        values["slug"] = str(fm["slug"])
    raw_links = fm.get("point_links")
    if isinstance(raw_links, dict):
        labels = {f"{d['reviewer']}.{d['number']}": d for d in values["points"]}
        for d in values["points"]:
            d["_links"] = {}  # the file lists the links of every point (none = no links)
        for label, links in raw_links.items():
            d = labels.get(str(label))
            if d is not None and isinstance(links, dict):
                d["_links"] = links
    return values


def apply_points(db: Session, project: Any, sub: Submission, points: list[dict[str, Any]]) -> None:
    """Make the review point rows of `sub` match `points` (from from_file). Rows whose id is not
    in the file are deleted; points without an id get a new row. Does not commit."""
    existing = {
        p.id: p for p in db.scalars(select(ReviewPoint).where(ReviewPoint.submission_id == sub.id))
    }
    wanted = {d["id"] for d in points if d.get("id")}
    for pid, row in existing.items():  # first remove, so labels are free again
        if pid not in wanted:
            db.delete(row)
    db.flush()
    rows: list[tuple[ReviewPoint, dict[str, Any]]] = []
    for data in points:
        row = existing.get(data.get("id") or "")
        if row is not None and (row.reviewer, row.number) != (data["reviewer"], data["number"]):
            row.number = -len(rows) - 1  # park it: two points may swap labels
        rows.append((row, data))
    db.flush()
    for row, data in rows:
        if row is None:
            row = ReviewPoint(project_id=project.id, submission_id=sub.id)
            if data.get("id"):
                row.id = data["id"]
            db.add(row)
        for col in ("reviewer", "number", "category", "status", "quote", "response", "position"):
            if getattr(row, col) != data[col]:
                setattr(row, col, data[col])
        db.flush()
        if "_links" in data:  # the reader (module S) syncs them like the links of a pointer
            from cairn.vault import engine

            engine.note_child_social(db, project, "review_point", row.id, data["_links"], None)


# key -> the value a submission file without that key reads as (from_file); the engine does not
# add such a key to a hand-made file that does not have it (one changed field = one changed line)
IMPLICIT = {
    "status": "drafting",
    "venue": "",
    "track": "",
    "deadline": None,
    "decision_date": None,
    "paper": None,
    "arxiv_url": "",
    "openreview_url": "",
    "point_links": {},
}


def implicit(key: str, value: Any, path: str | None) -> bool:
    if key == "slug":  # a file without `slug:` keeps the item's slug (the file name)
        return bool(path) and value == path.rsplit("/", 1)[-1].removesuffix(".md")
    return key in IMPLICIT and value == IMPLICIT[key]


register_serializer(
    "submission",
    FOLDER,
    path_for,
    to_file,
    from_file,
    model=Submission,
    options={
        "children": "points",
        "apply": apply_points,
        "keys": set(FM_KEYS) | {"point_links"},
        "implicit": implicit,
        "child_refs": lambda db, row: [("review_point", p.id) for p in sorted_points(db, row)],
        "search": lambda row: (
            row.title,
            "\n".join(x for x in (row.venue, row.track, row.notes) if x),
        ),
    },
)
# a review point lives in its submission's file: a change to one rewrites that file
register_child(ReviewPoint, lambda db, rp: [("submission", rp.submission_id)])
