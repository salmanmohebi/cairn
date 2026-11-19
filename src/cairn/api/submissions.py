"""Module O1: paper submissions and review points (SPEC-V2 O). Prefix: /api/projects/{slug}/submissions

Routes (section "submissions"; read = viewer, write = editor, delete a submission = owner):
  GET    ""                                  list; filters: status (comma-separated), q, active
  POST   ""                                  create (SubmissionIn)
  GET    "/{key}"                            one submission (key = id or slug) with its review
                                             points grouped by reviewer, progress and links
  PATCH  "/{key}"                            change fields (SubmissionPatch)
  DELETE "/{key}"                            delete with its review points (owners only)
  GET    "/{key}/rebuttal.md"                the rebuttal as Markdown (text/markdown)
  POST   "/{key}/rebuttal/doc"               save the rebuttal as a new doc (kind "rebuttal")
  POST   "/{key}/links"                      link a repo, task, run, doc... {ref: "repo:o/n"}
  DELETE "/{key}/links/{type}/{id}"          remove that link
  POST   "/{key}/points"                     add a review point (ReviewPointIn)
  POST   "/{key}/points/bulk"                paste a review: one point per list item/paragraph
  PATCH  "/{key}/points/{point}"             change a point (point = id or label "R1.3")
  DELETE "/{key}/points/{point}"             delete a point
  POST   "/{key}/points/{point}/links"       link a task, run, result... to the point
  DELETE "/{key}/points/{point}/links/{type}/{id}"
  POST   "/{key}/points/{point}/task"        make a task for the point (linked with `relates`)

Service functions (create_submission, update_submission, add_review_point, update_review_point,
...) do change -> record_event -> index_entity and do not commit. The MCP tools of module O call
them after their own permission check.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cairn import entities, search
from cairn.auth import Actor
from cairn.db import PageParams, apply_text_filter, get_in_project, page_params
from cairn.enums import ReviewCategory, ReviewPointStatus, SubmissionStatus
from cairn.events import record_event
from cairn.links import LinkError, Ref, add_link, links_of, remove_link, remove_links_of
from cairn.models.core import Link, Project
from cairn.models.docs import Doc
from cairn.models.submissions import ReviewPoint, Submission
from cairn.permissions import ProjectContext, project_dep, require_project_role
from cairn.schemas.core import EntityOut, Page, check_http_url
from cairn.vault.serializers_o import clean_md

router = APIRouter(tags=["submissions"])

SECTION = "submissions"
STATUSES: tuple[str, ...] = (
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
# statuses after which the paper is no longer "in flight"
CLOSED_STATUSES = frozenset({"rejected", "withdrawn", "published"})
DECIDED_STATUSES = frozenset({"accepted", "rejected"})
CATEGORIES: tuple[str, ...] = ("clarity", "experiment", "related_work", "novelty", "other")
POINT_STATUSES: tuple[str, ...] = ("todo", "drafted", "done", "wont_address")
STATUS_LABELS = {
    "drafting": "drafting",
    "submitted": "submitted",
    "under_review": "under review",
    "rebuttal": "in rebuttal",
    "accepted": "accepted",
    "rejected": "rejected",
    "withdrawn": "withdrawn",
    "camera_ready": "camera ready",
    "published": "published",
}
CATEGORY_LABELS = {
    "clarity": "Clarity",
    "experiment": "Experiment",
    "related_work": "Related work",
    "novelty": "Novelty",
    "other": "Other",
}
POINT_STATUS_LABELS = {
    "todo": "to do",
    "drafted": "drafted",
    "done": "done",
    "wont_address": "won't address",
}
# what a submission or a review point may be linked to (relates links)
SUBMISSION_LINK_TYPES = frozenset(
    {"repo", "task", "run", "doc", "finding", "decision", "issue", "dataset", "paper", "chapter"}
)
POINT_LINK_TYPES = frozenset({"task", "run", "finding", "doc", "decision", "issue", "step"})
MAX_BULK_POINTS = 100


# --------------------------------------------------------------------------- schemas


def _clean_title(v: str) -> str:
    v = " ".join((v or "").split())
    if not v:
        raise ValueError("Title cannot be empty")
    return v


_REVIEWER = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")


def normalize_reviewer(v: str | None) -> str:
    """'r2' -> 'R2', ' Reviewer 3 ' -> 'R3', 'AC' -> 'AC', 'meta' -> 'meta'."""
    v = " ".join((v or "").split())
    if not v:
        return "R1"
    m = re.fullmatch(r"(?i)(?:r|reviewer)\s*#?\s*(\d{1,4})", v)
    if m:
        return f"R{int(m.group(1))}"
    v = v.replace(" ", "-")
    if not _REVIEWER.match(v):
        raise ValueError("Reviewer must be a short name like R1, R2 or AC")
    return v


class SubmissionIn(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    venue: str = Field("", max_length=200)
    track: str = Field("", max_length=200)
    deadline: date | None = None
    status: SubmissionStatus = "drafting"
    paper_doc_id: str | None = None  # a doc id or slug
    arxiv_url: str = ""
    openreview_url: str = ""
    decision_date: date | None = None
    notes: str = ""
    slug: str | None = Field(None, max_length=200)
    repos: list[str] = []  # refs ("owner/name", "repo:owner/name" or ids) -> relates links

    _t = field_validator("title")(_clean_title)

    @field_validator("arxiv_url", "openreview_url")
    @classmethod
    def _url(cls, v: str) -> str:
        return check_http_url(v or "")


class SubmissionPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=500)
    venue: str | None = Field(None, max_length=200)
    track: str | None = Field(None, max_length=200)
    deadline: date | None = None
    status: SubmissionStatus | None = None
    paper_doc_id: str | None = None
    arxiv_url: str | None = None
    openreview_url: str | None = None
    decision_date: date | None = None
    notes: str | None = None

    @field_validator("title")
    @classmethod
    def _t(cls, v: str | None) -> str | None:
        return None if v is None else _clean_title(v)

    @field_validator("arxiv_url", "openreview_url")
    @classmethod
    def _url(cls, v: str | None) -> str | None:
        return None if v is None else check_http_url(v)


class ReviewPointIn(BaseModel):
    reviewer: str = "R1"
    quote: str = Field(min_length=1, max_length=20000)
    category: ReviewCategory = "other"
    response: str = Field("", max_length=50000)
    status: ReviewPointStatus | None = None  # default: drafted when a response is given
    number: int | None = Field(None, ge=1, le=9999)

    _r = field_validator("reviewer")(normalize_reviewer)

    @field_validator("quote")
    @classmethod
    def _q(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("The point cannot be empty")
        return v


class ReviewPointPatch(BaseModel):
    reviewer: str | None = None
    number: int | None = Field(None, ge=1, le=9999)
    quote: str | None = Field(None, max_length=20000)
    category: ReviewCategory | None = None
    response: str | None = Field(None, max_length=50000)
    status: ReviewPointStatus | None = None

    @field_validator("reviewer")
    @classmethod
    def _r(cls, v: str | None) -> str | None:
        return None if v is None else normalize_reviewer(v)


class BulkPointsIn(BaseModel):
    reviewer: str = "R1"
    text: str = Field(min_length=1, max_length=100000)
    category: ReviewCategory = "other"

    _r = field_validator("reviewer")(normalize_reviewer)


class RefIn(BaseModel):
    ref: str = Field(min_length=1, max_length=300)
    note: str = Field("", max_length=500)


class PointTaskIn(BaseModel):
    title: str | None = Field(None, max_length=500)


class RebuttalDocIn(BaseModel):
    title: str | None = Field(None, max_length=300)
    only_ready: bool = False


class LinkedRef(BaseModel):
    type: str
    id: str
    title: str
    url: str
    status: str | None = None
    rel: str = "relates"


class Progress(BaseModel):
    total: int = 0
    todo: int = 0
    drafted: int = 0
    done: int = 0
    wont_address: int = 0
    addressed: int = 0  # done + wont_address
    percent: int = 0  # addressed / total, 0..100


class ReviewPointOut(EntityOut):
    submission_id: str
    reviewer: str
    number: int
    label: str = ""
    quote: str
    category: str
    response: str
    status: str
    position: float
    linked: list[LinkedRef] = []


class ReviewerGroup(BaseModel):
    reviewer: str
    progress: Progress
    points: list[ReviewPointOut]


class SubmissionOut(EntityOut):
    slug: str
    title: str
    venue: str
    track: str
    deadline: date | None
    days_left: int | None = None
    status: str
    paper_doc_id: str | None
    paper_doc: LinkedRef | None = None
    arxiv_url: str
    openreview_url: str
    decision_date: date | None
    notes: str
    url: str = ""
    progress: Progress = Progress()


class SubmissionDetailOut(SubmissionOut):
    reviewers: list[ReviewerGroup] = []
    linked: list[LinkedRef] = []


# --------------------------------------------------------------------------- helpers


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (s or "submission")[:80].strip("-")


def _unique_slug(db: Session, project_id: str, wanted: str, exclude_id: str | None = None) -> str:
    base = _slugify(wanted)
    slug, n = base, 2
    while True:
        stmt = select(Submission.id).where(
            Submission.project_id == project_id, Submission.slug == slug
        )
        if exclude_id:
            stmt = stmt.where(Submission.id != exclude_id)
        if db.scalar(stmt) is None:
            return slug
        slug, n = f"{base}-{n}", n + 1


def reviewer_key(reviewer: str) -> tuple[Any, ...]:
    """Natural sort: R1 < R2 < R10 < AC < meta."""
    m = re.fullmatch(r"R(\d+)", reviewer)
    if m:
        return (0, int(m.group(1)), "")
    return (1, 0, reviewer.lower())


def point_label(p: ReviewPoint) -> str:
    return f"{p.reviewer}.{p.number}"


def _short(text: str | None, n: int = 80) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _label(s: Submission) -> str:
    return f'"{_short(s.title, 100)}"'


def sorted_points(db: Session, sub: Submission) -> list[ReviewPoint]:
    rows = list(db.scalars(select(ReviewPoint).where(ReviewPoint.submission_id == sub.id)))
    return sorted(rows, key=lambda p: (reviewer_key(p.reviewer), p.number, p.id))


def renumber_positions(db: Session, sub: Submission) -> None:
    """Keep `position` equal to the order in the file (reviewer, then number)."""
    for i, p in enumerate(sorted_points(db, sub)):
        if p.position != float(i):
            p.position = float(i)


def progress_of(points: list[ReviewPoint]) -> Progress:
    pr = Progress(total=len(points))
    for p in points:
        if p.status in POINT_STATUSES:
            setattr(pr, p.status, getattr(pr, p.status) + 1)
    pr.addressed = pr.done + pr.wont_address
    pr.percent = round(100 * pr.addressed / pr.total) if pr.total else 0
    return pr


def _index_submission(db: Session, s: Submission) -> None:
    body = "\n".join(x for x in (s.venue, s.track, s.notes) if x)
    search.index_entity(db, s.project_id, "submission", s.id, s.title, body)


def _index_point(db: Session, sub: Submission, p: ReviewPoint) -> None:
    title = f"{point_label(p)} {_short(p.quote, 80)} ({sub.title})"
    search.index_entity(db, p.project_id, "review_point", p.id, title, f"{p.quote}\n\n{p.response}")


def _mentions(db: Session, project: Project, actor: Actor, ref: tuple[str, str], *texts: str):
    from cairn.wikilinks import sync_mentions_safe

    return sync_mentions_safe(db, project.id, actor, ref, *texts)


def _find_doc(db: Session, project: Project, key: str | None) -> str | None:
    if not key:
        return None
    key = key.strip()
    if key.startswith("doc:"):
        key = key[4:]
    m = re.fullmatch(r"\[\[(?:doc:)?([^\]|]+)(?:\|[^\]]*)?\]\]", key)
    if m:
        key = m.group(1).strip()
    doc = get_in_project(db, Doc, project.id, key)
    if doc is None:
        raise HTTPException(422, "The paper doc was not found in this project")
    return doc.id


TYPE_ALIASES = {"result": "finding", "discussion": "thread", "gh": "github_issue"}


def parse_ref(db: Session, project: Project, ref: str, allowed: frozenset[str]) -> tuple[str, Any]:
    """'task:3', 'run:<id>', 'repo:owner/name' (or 'owner/name' for repos) -> (type, row)."""
    ref = (ref or "").strip()
    etype, sep, key = ref.partition(":")
    if not sep:
        if "/" in ref and "repo" in allowed:
            etype, key = "repo", ref
        else:
            raise HTTPException(422, f"Use a ref like 'task:3' or 'run:<id>', not {ref!r}")
    etype = TYPE_ALIASES.get(etype.strip().lower(), etype.strip().lower())
    key = key.strip().lstrip("#")
    if etype not in allowed:
        names = ", ".join(sorted("result" if t == "finding" else t for t in allowed))
        raise HTTPException(422, f"You can link only these kinds here: {names}")
    row = entities.get_entity(db, project.id, etype, key)
    if row is None:
        raise HTTPException(422, f"Not found in this project: {ref}")
    return etype, row


def _linked(db: Session, project: Project, ref: tuple[str, str]) -> list[LinkedRef]:
    """Things linked to `ref` with `relates`, `tracks`, `evidence` or `part_of` (both ways)."""
    found = links_of(db, Ref(*ref))
    pairs: list[tuple[str, str, str]] = []
    for link in found["outgoing"]:
        if link.rel != "mentions":
            pairs.append((link.dst_type, link.dst_id, link.rel))
    for link in found["incoming"]:
        if link.rel in ("relates", "evidence", "part_of"):
            pairs.append((link.src_type, link.src_id, link.rel))
    infos = entities.resolve_many(db, project, [(t, i) for t, i, _ in pairs])
    out: list[LinkedRef] = []
    seen: set[tuple[str, str]] = set()
    for t, i, rel in pairs:
        info = infos.get((t, i))
        if info is None or (t, i) in seen:
            continue
        seen.add((t, i))
        out.append(
            LinkedRef(type=t, id=i, title=info.title, url=info.url, status=info.status, rel=rel)
        )
    return out


def point_out(db: Session, project: Project, p: ReviewPoint, *, with_links: bool = True):
    out = ReviewPointOut.model_validate(p, from_attributes=True)
    out.label = point_label(p)
    if with_links:
        out.linked = _linked(db, project, ("review_point", p.id))
    return out


def submission_out(db: Session, project: Project, s: Submission) -> SubmissionOut:
    data = SubmissionOut.model_validate(s, from_attributes=True)
    data.url = entities.entity_url(db, project.slug, "submission", s)
    data.progress = progress_of(sorted_points(db, s))
    if s.deadline is not None:
        data.days_left = (s.deadline - date.today()).days
    if s.paper_doc_id:
        doc = db.get(Doc, s.paper_doc_id)
        if doc is not None:
            data.paper_doc = LinkedRef(
                type="doc",
                id=doc.id,
                title=doc.title,
                url=entities.entity_url(db, project.slug, "doc", doc),
            )
    return data


def submission_detail(db: Session, project: Project, s: Submission) -> SubmissionDetailOut:
    base = submission_out(db, project, s)
    groups: dict[str, list[ReviewPoint]] = {}
    for p in sorted_points(db, s):
        groups.setdefault(p.reviewer, []).append(p)
    reviewers = [
        ReviewerGroup(
            reviewer=r,
            progress=progress_of(points),
            points=[point_out(db, project, p) for p in points],
        )
        for r, points in groups.items()
    ]
    return SubmissionDetailOut(
        **base.model_dump(),
        reviewers=reviewers,
        linked=_linked(db, project, ("submission", s.id)),
    )


def get_submission_or_404(db: Session, project: Project, key: str) -> Submission:
    key = (key or "").strip()
    if key.startswith("submission:"):
        key = key.split(":", 1)[1]
    row = get_in_project(db, Submission, project.id, key)
    if row is None:
        raise HTTPException(404, "Submission not found")
    return row


def get_point_or_404(db: Session, sub: Submission, key: str) -> ReviewPoint:
    """A point of `sub` by id or by label ("R1.3", "r1.3")."""
    key = (key or "").strip()
    row = db.scalar(
        select(ReviewPoint).where(ReviewPoint.submission_id == sub.id, ReviewPoint.id == key)
    )
    if row is None:
        m = re.fullmatch(r"(.+)\.(\d+)", key)
        if m:
            try:
                reviewer = normalize_reviewer(m.group(1))
            except ValueError:
                reviewer = m.group(1)
            row = db.scalar(
                select(ReviewPoint).where(
                    ReviewPoint.submission_id == sub.id,
                    ReviewPoint.reviewer == reviewer,
                    ReviewPoint.number == int(m.group(2)),
                )
            )
    if row is None:
        raise HTTPException(404, "Review point not found")
    return row


# --------------------------------------------------------------------------- services


def create_submission(
    db: Session, project: Project, actor: Actor, data: SubmissionIn
) -> Submission:
    """Create a submission (no permission check, no commit)."""
    s = Submission(
        project_id=project.id,
        slug=_unique_slug(db, project.id, data.slug or data.title),
        title=data.title,
        venue=data.venue.strip(),
        track=data.track.strip(),
        deadline=data.deadline,
        status=data.status,
        paper_doc_id=_find_doc(db, project, data.paper_doc_id),
        arxiv_url=data.arxiv_url,
        openreview_url=data.openreview_url,
        decision_date=data.decision_date,
        notes=clean_md(data.notes),
        **actor.creator_fields(),
    )
    if s.status in DECIDED_STATUSES and s.decision_date is None:
        s.decision_date = date.today()
    db.add(s)
    db.flush()
    repos = [parse_ref(db, project, r, frozenset({"repo"})) for r in data.repos]
    synced = _mentions(db, project, actor, ("submission", s.id), s.notes)
    record_event(
        db,
        project.id,
        actor,
        "submission.created",
        "submission",
        s.id,
        f"Added submission {_label(s)}" + (f" to {s.venue}" if s.venue else ""),
        {
            "stage": "submit",
            "title": s.title,
            "venue": s.venue,
            "status": s.status,
            "deadline": s.deadline.isoformat() if s.deadline else None,
            **synced,
        },
    )
    for _t, repo in repos:
        add_link(db, project.id, actor, ("submission", s.id), "relates", ("repo", repo.id))
    _index_submission(db, s)
    return s


def update_submission(
    db: Session, project: Project, actor: Actor, s: Submission, patch: SubmissionPatch
) -> Submission:
    sent = patch.model_fields_set
    changes: dict[str, Any] = {}
    for field in ("title", "venue", "track", "arxiv_url", "openreview_url", "notes"):
        if field in sent:
            value = getattr(patch, field)
            if value is None:
                if field == "title":
                    raise HTTPException(422, "title cannot be null")
                value = ""
            value = value.strip() if field in ("venue", "track") else value
            value = clean_md(value) if field == "notes" else value
            if value != getattr(s, field):
                changes[field] = [getattr(s, field), value] if field != "notes" else ["…", "…"]
                setattr(s, field, value)
    for field in ("deadline", "decision_date"):
        if field in sent and getattr(patch, field) != getattr(s, field):
            old, new = getattr(s, field), getattr(patch, field)
            changes[field] = [old.isoformat() if old else None, new.isoformat() if new else None]
            setattr(s, field, new)
    if "paper_doc_id" in sent:
        doc_id = _find_doc(db, project, patch.paper_doc_id)
        if doc_id != s.paper_doc_id:
            changes["paper_doc_id"] = [s.paper_doc_id, doc_id]
            s.paper_doc_id = doc_id
    old_status = s.status
    if "status" in sent and patch.status is not None and patch.status != s.status:
        s.status = patch.status
        if s.status in DECIDED_STATUSES and s.decision_date is None and "decision_date" not in sent:
            s.decision_date = date.today()
    db.flush()
    if s.status != old_status:
        stage = "review" if s.status in ("under_review", "rebuttal") else "submit"
        if s.status in ("accepted", "camera_ready", "published"):
            stage = "release" if s.status == "published" else "review"
        record_event(
            db,
            project.id,
            actor,
            "submission.status_changed",
            "submission",
            s.id,
            f"Submission {_label(s)} is now {STATUS_LABELS[s.status]}",
            {"stage": stage, "from": old_status, "to": s.status},
        )
    if changes:
        synced = (
            _mentions(db, project, actor, ("submission", s.id), s.notes)
            if "notes" in changes
            else {}
        )
        record_event(
            db,
            project.id,
            actor,
            "submission.updated",
            "submission",
            s.id,
            f"Updated submission {_label(s)} ({', '.join(changes)})",
            {"stage": "submit", "changes": changes, **synced},
        )
    if changes or s.status != old_status:
        _index_submission(db, s)
    return s


def delete_submission(db: Session, project: Project, actor: Actor, s: Submission) -> None:
    points = sorted_points(db, s)
    record_event(
        db,
        project.id,
        actor,
        "submission.deleted",
        "submission",
        s.id,
        f"Deleted submission {_label(s)}",
        {"stage": "submit", "title": s.title, "points": len(points)},
    )
    for p in points:
        search.remove_entity(db, "review_point", p.id)
        remove_links_of(db, ("review_point", p.id))
        db.delete(p)
    search.remove_entity(db, "submission", s.id)
    remove_links_of(db, ("submission", s.id))
    db.flush()
    db.delete(s)
    db.flush()


def _next_point_number(db: Session, sub: Submission, reviewer: str) -> int:
    current = db.scalar(
        select(func.max(ReviewPoint.number)).where(
            ReviewPoint.submission_id == sub.id, ReviewPoint.reviewer == reviewer
        )
    )
    return (current or 0) + 1


def _check_free_label(
    db: Session, sub: Submission, reviewer: str, number: int, exclude_id: str | None = None
) -> None:
    stmt = select(ReviewPoint.id).where(
        ReviewPoint.submission_id == sub.id,
        ReviewPoint.reviewer == reviewer,
        ReviewPoint.number == number,
    )
    if exclude_id:
        stmt = stmt.where(ReviewPoint.id != exclude_id)
    if db.scalar(stmt) is not None:
        raise HTTPException(409, f"There is already a point {reviewer}.{number}")


def add_review_point(
    db: Session,
    project: Project,
    actor: Actor,
    sub: Submission,
    data: ReviewPointIn,
    *,
    record: bool = True,
) -> ReviewPoint:
    """Add one review point (no permission check, no commit)."""
    number = data.number or _next_point_number(db, sub, data.reviewer)
    _check_free_label(db, sub, data.reviewer, number)
    status = data.status or ("drafted" if data.response.strip() else "todo")
    p = ReviewPoint(
        project_id=project.id,
        submission_id=sub.id,
        reviewer=data.reviewer,
        number=number,
        quote=clean_md(data.quote),
        category=data.category,
        response=clean_md(data.response),
        status=status,
        position=0.0,
        **actor.creator_fields(),
    )
    db.add(p)
    db.flush()
    renumber_positions(db, sub)
    if record:
        record_event(
            db,
            project.id,
            actor,
            "review_point.added",
            "review_point",
            p.id,
            f"Added review point {point_label(p)} to {_label(sub)}",
            {
                "stage": "review",
                "submission_id": sub.id,
                "label": point_label(p),
                "category": p.category,
                "status": p.status,
            },
        )
    _index_point(db, sub, p)
    return p


def split_review_text(text: str) -> list[str]:
    """Split a pasted review into points: numbered or bulleted items when there are at least two,
    else paragraphs (blank-line separated). Deterministic; empty parts are dropped."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    item = re.compile(r"^\s{0,3}(?:\(?\d{1,3}[.)]|[-*•])\s+(.*)$")
    starts = [i for i, line in enumerate(lines) if item.match(line)]
    parts: list[str] = []
    if len(starts) >= 2:
        for k, start in enumerate(starts):
            end = starts[k + 1] if k + 1 < len(starts) else len(lines)
            m = item.match(lines[start])
            first = m.group(1) if m else lines[start]
            rest = [ln.strip() for ln in lines[start + 1 : end]]
            parts.append("\n".join([first.strip(), *rest]).strip())
    else:
        buf: list[str] = []
        for line in [*lines, ""]:
            if line.strip():
                buf.append(line.strip())
            elif buf:
                parts.append("\n".join(buf))
                buf = []
    return [p for p in parts if p][:MAX_BULK_POINTS]


def update_review_point(
    db: Session,
    project: Project,
    actor: Actor,
    sub: Submission,
    p: ReviewPoint,
    patch: ReviewPointPatch,
) -> ReviewPoint:
    sent = patch.model_fields_set
    changes: dict[str, Any] = {}
    old_label, old_status = point_label(p), p.status
    reviewer = patch.reviewer if "reviewer" in sent and patch.reviewer else p.reviewer
    number = patch.number if "number" in sent and patch.number else p.number
    if reviewer != p.reviewer and not ("number" in sent and patch.number):
        number = _next_point_number(db, sub, reviewer)
    if (reviewer, number) != (p.reviewer, p.number):
        _check_free_label(db, sub, reviewer, number, exclude_id=p.id)
        changes["label"] = [old_label, f"{reviewer}.{number}"]
        p.reviewer, p.number = reviewer, number
    if "quote" in sent and patch.quote is not None:
        quote = clean_md(patch.quote)
        if not quote:
            raise HTTPException(422, "The point cannot be empty")
        if quote != p.quote:
            changes["quote"] = ["…", "…"]
            p.quote = quote
    if "category" in sent and patch.category and patch.category != p.category:
        changes["category"] = [p.category, patch.category]
        p.category = patch.category
    response_changed = False
    response = clean_md(patch.response) if patch.response is not None else None
    if "response" in sent and response is not None and response != p.response:
        changes["response"] = ["…", "…"]
        response_changed = True
        p.response = response
    if "status" in sent and patch.status:
        p.status = patch.status
    elif response_changed and p.status == "todo" and p.response.strip():
        p.status = "drafted"  # writing a response drafts the point
    db.flush()
    if "label" in changes:
        renumber_positions(db, sub)
    if not changes and p.status == old_status:
        return p
    payload: dict[str, Any] = {
        "stage": "review",
        "submission_id": sub.id,
        "label": point_label(p),
        "changes": changes,
    }
    if p.status != old_status:
        payload["status"] = {"from": old_status, "to": p.status}
        summary = (
            f"Marked review point {point_label(p)} of {_label(sub)} as "
            f"{POINT_STATUS_LABELS[p.status]}"
        )
    elif response_changed:
        summary = f"Wrote the response to {point_label(p)} of {_label(sub)}"
    else:
        summary = f"Updated review point {point_label(p)} of {_label(sub)} ({', '.join(changes)})"
    if response_changed:
        payload.update(_mentions(db, project, actor, ("review_point", p.id), p.response))
        payload["response"] = p.response[:2000]
    record_event(
        db, project.id, actor, "review_point.updated", "review_point", p.id, summary, payload
    )
    _index_point(db, sub, p)
    return p


def delete_review_point(
    db: Session, project: Project, actor: Actor, sub: Submission, p: ReviewPoint
) -> None:
    record_event(
        db,
        project.id,
        actor,
        "review_point.deleted",
        "review_point",
        p.id,
        f"Deleted review point {point_label(p)} of {_label(sub)}",
        {"stage": "review", "submission_id": sub.id, "label": point_label(p)},
    )
    search.remove_entity(db, "review_point", p.id)
    remove_links_of(db, ("review_point", p.id))
    db.delete(p)
    db.flush()
    renumber_positions(db, sub)


def link_to(
    db: Session,
    project: Project,
    actor: Actor,
    src: tuple[str, str],
    ref: str,
    allowed: frozenset[str],
    note: str = "",
) -> tuple[str, Any]:
    etype, row = parse_ref(db, project, ref, allowed)
    try:
        add_link(db, project.id, actor, src, "relates", (etype, row.id), note)
    except LinkError as e:
        raise HTTPException(422, str(e)) from None
    return etype, row


def unlink(
    db: Session, project: Project, actor: Actor, src: tuple[str, str], etype: str, eid: str
) -> None:
    rows = list(
        db.scalars(
            select(Link).where(
                Link.project_id == project.id,
                Link.src_type == src[0],
                Link.src_id == src[1],
                Link.dst_type == etype,
                Link.dst_id == eid,
                Link.rel != "mentions",
            )
        )
    )
    if not rows:
        raise HTTPException(404, "Link not found")
    for link in rows:
        remove_link(db, project.id, actor, link)


# --------------------------------------------------------------------------- rebuttal export


def rebuttal_markdown(
    db: Session, project: Project, sub: Submission, *, only_ready: bool = False
) -> str:
    """The rebuttal as Markdown: one section per reviewer, one sub-section per point (the
    reviewer's text quoted, then our response). Deterministic."""
    out: list[str] = [f"# Rebuttal: {sub.title}", ""]
    meta = " · ".join(x for x in (sub.venue, sub.track) if x)
    if meta:
        out += [meta, ""]
    points = sorted_points(db, sub)
    if only_ready:
        points = [p for p in points if p.status == "done"]
    else:
        points = [p for p in points if p.status != "wont_address" or p.response.strip()]
    if not points:
        out += ["_No review points yet._", ""]
        return "\n".join(out).rstrip("\n") + "\n"
    current = None
    for p in points:
        if p.reviewer != current:
            current = p.reviewer
            out += [f"## Reviewer {p.reviewer}", ""]
        out += [f"### {point_label(p)} ({CATEGORY_LABELS.get(p.category, p.category)})", ""]
        out += [("> " + line) if line else ">" for line in p.quote.split("\n")]
        out.append("")
        response = p.response.strip()
        # a draft (often written by an agent) must not read like a final answer
        if response and p.status == "drafted":
            out += ["**[Draft: not checked yet]**", ""]
        elif p.status == "wont_address":
            out += ["**[Won't address]**", ""]
        out += [response if response else "_No response yet._", ""]
    return "\n".join(out).rstrip("\n") + "\n"


# --------------------------------------------------------------------------- routes


def _split(value: str | None) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


@router.get("", response_model=Page[SubmissionOut])
def list_submissions(
    status: str | None = Query(None, description="comma-separated statuses"),
    active: bool | None = Query(None, description="true: only papers still in flight"),
    page: PageParams = Depends(page_params),
    ctx: ProjectContext = Depends(project_dep("viewer", SECTION)),
) -> Page[SubmissionOut]:
    db, project = ctx.db, ctx.project
    stmt = select(Submission).where(Submission.project_id == project.id)
    if statuses := _split(status):
        stmt = stmt.where(Submission.status.in_(statuses))
    if active is True:
        stmt = stmt.where(Submission.status.notin_(CLOSED_STATUSES))
    elif active is False:
        stmt = stmt.where(Submission.status.in_(CLOSED_STATUSES))
    stmt = apply_text_filter(
        stmt, page.q, Submission.title, Submission.venue, Submission.track, Submission.notes
    )
    stmt = stmt.order_by(
        Submission.deadline.is_(None), Submission.deadline.desc(), Submission.created_at.desc()
    )
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = list(db.scalars(stmt.limit(page.limit).offset(page.offset)))
    return Page(items=[submission_out(db, project, s) for s in rows], total=total)


@router.post("", response_model=SubmissionDetailOut, status_code=201)
def create_submission_route(
    data: SubmissionIn, ctx: ProjectContext = Depends(project_dep("editor", SECTION))
) -> SubmissionDetailOut:
    s = create_submission(ctx.db, ctx.project, ctx.actor, data)
    ctx.db.commit()
    return submission_detail(ctx.db, ctx.project, s)


@router.get("/{key}", response_model=SubmissionDetailOut)
def get_submission(
    key: str, ctx: ProjectContext = Depends(project_dep("viewer", SECTION))
) -> SubmissionDetailOut:
    s = get_submission_or_404(ctx.db, ctx.project, key)
    return submission_detail(ctx.db, ctx.project, s)


@router.patch("/{key}", response_model=SubmissionDetailOut)
def patch_submission(
    key: str,
    patch: SubmissionPatch,
    ctx: ProjectContext = Depends(project_dep("editor", SECTION)),
) -> SubmissionDetailOut:
    s = get_submission_or_404(ctx.db, ctx.project, key)
    update_submission(ctx.db, ctx.project, ctx.actor, s, patch)
    ctx.db.commit()
    return submission_detail(ctx.db, ctx.project, s)


@router.delete("/{key}", status_code=204)
def delete_submission_route(
    key: str, ctx: ProjectContext = Depends(project_dep("owner", SECTION))
) -> None:
    s = get_submission_or_404(ctx.db, ctx.project, key)
    delete_submission(ctx.db, ctx.project, ctx.actor, s)
    ctx.db.commit()


@router.get("/{key}/rebuttal.md", response_class=PlainTextResponse)
def rebuttal_md(
    key: str,
    only_ready: bool = False,
    download: bool = False,
    ctx: ProjectContext = Depends(project_dep("viewer", SECTION)),
) -> PlainTextResponse:
    s = get_submission_or_404(ctx.db, ctx.project, key)
    text = rebuttal_markdown(ctx.db, ctx.project, s, only_ready=only_ready)
    headers = {}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="rebuttal-{s.slug}.md"'
    return PlainTextResponse(text, media_type="text/markdown; charset=utf-8", headers=headers)


@router.post("/{key}/rebuttal/doc", status_code=201)
def rebuttal_to_doc(
    key: str,
    data: RebuttalDocIn | None = None,
    ctx: ProjectContext = Depends(project_dep("editor", SECTION)),
) -> dict[str, Any]:
    from cairn.api.docs import _title_taken, create_doc

    data = data or RebuttalDocIn()
    db, project = ctx.db, ctx.project
    require_project_role(db, project.slug, ctx.actor, "editor", section="docs")
    s = get_submission_or_404(db, project, key)
    base = (data.title or f"Rebuttal: {s.title}").strip()[:280]
    title, n = base, 2
    while _title_taken(db, project.id, title):
        title, n = f"{base} ({n})", n + 1
    doc = create_doc(
        db,
        project,
        ctx.actor,
        title=title,
        body=rebuttal_markdown(db, project, s, only_ready=data.only_ready),
        kind="rebuttal",
        message="Exported from the review points",
    )
    add_link(db, project.id, ctx.actor, ("doc", doc.id), "relates", ("submission", s.id))
    db.commit()
    return {
        "id": doc.id,
        "title": doc.title,
        "slug": doc.slug,
        "url": entities.entity_url(db, project.slug, "doc", doc),
    }


@router.post("/{key}/links", response_model=SubmissionDetailOut, status_code=201)
def add_submission_link(
    key: str, data: RefIn, ctx: ProjectContext = Depends(project_dep("editor", SECTION))
) -> SubmissionDetailOut:
    s = get_submission_or_404(ctx.db, ctx.project, key)
    link_to(
        ctx.db,
        ctx.project,
        ctx.actor,
        ("submission", s.id),
        data.ref,
        SUBMISSION_LINK_TYPES,
        data.note,
    )
    ctx.db.commit()
    return submission_detail(ctx.db, ctx.project, s)


@router.delete("/{key}/links/{etype}/{eid}", response_model=SubmissionDetailOut)
def remove_submission_link(
    key: str, etype: str, eid: str, ctx: ProjectContext = Depends(project_dep("editor", SECTION))
) -> SubmissionDetailOut:
    s = get_submission_or_404(ctx.db, ctx.project, key)
    unlink(ctx.db, ctx.project, ctx.actor, ("submission", s.id), etype, eid)
    ctx.db.commit()
    return submission_detail(ctx.db, ctx.project, s)


@router.post("/{key}/points", response_model=ReviewPointOut, status_code=201)
def add_point_route(
    key: str, data: ReviewPointIn, ctx: ProjectContext = Depends(project_dep("editor", SECTION))
) -> ReviewPointOut:
    s = get_submission_or_404(ctx.db, ctx.project, key)
    p = add_review_point(ctx.db, ctx.project, ctx.actor, s, data)
    ctx.db.commit()
    return point_out(ctx.db, ctx.project, p)


@router.post("/{key}/points/bulk", response_model=list[ReviewPointOut], status_code=201)
def add_points_bulk(
    key: str, data: BulkPointsIn, ctx: ProjectContext = Depends(project_dep("editor", SECTION))
) -> list[ReviewPointOut]:
    db, project = ctx.db, ctx.project
    s = get_submission_or_404(db, project, key)
    parts = split_review_text(data.text)
    if not parts:
        raise HTTPException(422, "No points found in the text")
    rows = [
        add_review_point(
            db,
            project,
            ctx.actor,
            s,
            ReviewPointIn(reviewer=data.reviewer, quote=part, category=data.category),
            record=False,
        )
        for part in parts
    ]
    record_event(
        db,
        project.id,
        ctx.actor,
        "review_point.added",
        "submission",
        s.id,
        f"Added {len(rows)} review points from {data.reviewer} to {_label(s)}",
        {
            "stage": "review",
            "submission_id": s.id,
            "reviewer": data.reviewer,
            "labels": [point_label(p) for p in rows],
            "point_ids": [p.id for p in rows],
        },
    )
    db.commit()
    return [point_out(db, project, p) for p in rows]


@router.patch("/{key}/points/{point}", response_model=ReviewPointOut)
def patch_point_route(
    key: str,
    point: str,
    patch: ReviewPointPatch,
    ctx: ProjectContext = Depends(project_dep("editor", SECTION)),
) -> ReviewPointOut:
    s = get_submission_or_404(ctx.db, ctx.project, key)
    p = get_point_or_404(ctx.db, s, point)
    update_review_point(ctx.db, ctx.project, ctx.actor, s, p, patch)
    ctx.db.commit()
    return point_out(ctx.db, ctx.project, p)


@router.delete("/{key}/points/{point}", status_code=204)
def delete_point_route(
    key: str, point: str, ctx: ProjectContext = Depends(project_dep("editor", SECTION))
) -> None:
    s = get_submission_or_404(ctx.db, ctx.project, key)
    p = get_point_or_404(ctx.db, s, point)
    delete_review_point(ctx.db, ctx.project, ctx.actor, s, p)
    ctx.db.commit()


@router.post("/{key}/points/{point}/links", response_model=ReviewPointOut, status_code=201)
def add_point_link(
    key: str,
    point: str,
    data: RefIn,
    ctx: ProjectContext = Depends(project_dep("editor", SECTION)),
) -> ReviewPointOut:
    s = get_submission_or_404(ctx.db, ctx.project, key)
    p = get_point_or_404(ctx.db, s, point)
    link_to(
        ctx.db,
        ctx.project,
        ctx.actor,
        ("review_point", p.id),
        data.ref,
        POINT_LINK_TYPES,
        data.note,
    )
    ctx.db.commit()
    return point_out(ctx.db, ctx.project, p)


@router.delete("/{key}/points/{point}/links/{etype}/{eid}", response_model=ReviewPointOut)
def remove_point_link(
    key: str,
    point: str,
    etype: str,
    eid: str,
    ctx: ProjectContext = Depends(project_dep("editor", SECTION)),
) -> ReviewPointOut:
    s = get_submission_or_404(ctx.db, ctx.project, key)
    p = get_point_or_404(ctx.db, s, point)
    unlink(ctx.db, ctx.project, ctx.actor, ("review_point", p.id), etype, eid)
    ctx.db.commit()
    return point_out(ctx.db, ctx.project, p)


@router.post("/{key}/points/{point}/task", response_model=ReviewPointOut, status_code=201)
def point_task(
    key: str,
    point: str,
    data: PointTaskIn | None = None,
    ctx: ProjectContext = Depends(project_dep("editor", SECTION)),
) -> ReviewPointOut:
    from cairn.api.tasks import create_task
    from cairn.schemas.tasks import TaskIn

    db, project = ctx.db, ctx.project
    require_project_role(db, project.slug, ctx.actor, "editor", section="tasks")
    s = get_submission_or_404(db, project, key)
    p = get_point_or_404(db, s, point)
    title = (data.title if data and data.title else "") or (
        f"Rebuttal {point_label(p)}: {_short(p.quote, 70)}"
    )
    url = entities.entity_url(db, project.slug, "review_point", p)
    body = "\n".join(
        [
            *(("> " + ln) if ln else ">" for ln in p.quote.split("\n")),
            "",
            f"From [{s.title}]({url}).",
        ]
    )
    task = create_task(db, project, ctx.actor, TaskIn(title=title[:500], body=body, stage="review"))
    add_link(db, project.id, ctx.actor, ("review_point", p.id), "relates", ("task", task.id))
    db.commit()
    return point_out(db, project, p)
