"""MCP tools of module O (SPEC-V2 O): paper submissions and review points, the weekly digest.

Tools: list_submissions, get_submission, add_review_point, draft_response, update_review_point,
get_digest, save_digest_as_doc.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select

from cairn import entities
from cairn.api import digest as digest_service
from cairn.api import submissions as sub_service
from cairn.enums import ReviewCategory, ReviewPointStatus
from cairn.mcp_tools import (
    Actor,
    Session,
    ToolFailed,
    absolute_url,
    info,
    project_for,
    tool,
)
from cairn.models.submissions import Submission

SECTION = "submissions"


def _sub(db: Session, project: Any, key: str) -> Submission:
    try:
        return sub_service.get_submission_or_404(db, project, str(key or ""))
    except HTTPException:
        raise ToolFailed(
            f"No submission {key!r} in project {project.slug}. Use list_submissions."
        ) from None


def _point(db: Session, sub: Submission, key: str) -> Any:
    try:
        return sub_service.get_point_or_404(db, sub, str(key or ""))
    except HTTPException:
        raise ToolFailed(
            f"No review point {key!r} in this submission. Use a label like 'R1.3' or the id."
        ) from None


def _point_dict(db: Session, project: Any, sub: Submission, p: Any) -> dict[str, Any]:
    out = sub_service.point_out(db, project, p)
    return {
        "id": p.id,
        "label": out.label,
        "reviewer": p.reviewer,
        "number": p.number,
        "category": p.category,
        "status": p.status,
        "quote": p.quote,
        "response": p.response,
        "linked": [f"{x.type}:{x.id}" for x in out.linked],
        "url": absolute_url(entities.entity_url(db, project.slug, "review_point", p)),
    }


def _sub_brief(db: Session, project: Any, s: Submission) -> dict[str, Any]:
    out = sub_service.submission_out(db, project, s)
    return info(
        db,
        project,
        "submission",
        s,
        slug=s.slug,
        venue=s.venue,
        track=s.track,
        deadline=s.deadline.isoformat() if s.deadline else None,
        days_left=out.days_left,
        decision_date=s.decision_date.isoformat() if s.decision_date else None,
        progress=out.progress.model_dump(),
        paper_doc=f"doc:{s.paper_doc_id}" if s.paper_doc_id else None,
    )


def _call(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except HTTPException as e:
        raise ToolFailed(str(e.detail)) from None


@tool(write=False, title="List paper submissions")
def list_submissions(
    db: Session, actor: Actor, project: str, status: str = "", active_only: bool = False
) -> dict[str, Any]:
    """List the paper submissions of a project: venue, deadline, status and how many review
    points are answered.

    Args:
        project: the project slug.
        status: only these statuses, comma-separated (drafting, submitted, under_review,
            rebuttal, accepted, rejected, withdrawn, camera_ready, published).
        active_only: true = only papers still in flight (not rejected, withdrawn or published).
    """
    p = project_for(db, actor, project, "viewer", section=SECTION)
    stmt = select(Submission).where(Submission.project_id == p.id)
    statuses = [s.strip() for s in (status or "").split(",") if s.strip()]
    if statuses:
        stmt = stmt.where(Submission.status.in_(statuses))
    if active_only:
        stmt = stmt.where(Submission.status.notin_(sub_service.CLOSED_STATUSES))
    rows = list(db.scalars(stmt.order_by(Submission.created_at.desc()).limit(200)))
    return {"project": p.slug, "submissions": [_sub_brief(db, p, s) for s in rows]}


@tool(write=False, title="Get a submission with its review points")
def get_submission(db: Session, actor: Actor, project: str, submission: str) -> dict[str, Any]:
    """Read one submission with all review points, grouped by reviewer, and the progress.

    Args:
        project: the project slug.
        submission: the submission id or slug (from list_submissions).
    """
    p = project_for(db, actor, project, "viewer", section=SECTION)
    s = _sub(db, p, submission)
    out = _sub_brief(db, p, s)
    out["notes"] = s.notes
    out["arxiv_url"] = s.arxiv_url
    out["openreview_url"] = s.openreview_url
    out["points"] = [_point_dict(db, p, s, x) for x in sub_service.sorted_points(db, s)]
    out["rebuttal_markdown_url"] = absolute_url(
        f"/api/projects/{p.slug}/submissions/{s.id}/rebuttal.md"
    )
    return out


@tool(write=True, title="Add a review point")
def add_review_point(
    db: Session,
    actor: Actor,
    project: str,
    submission: str,
    quote: str,
    reviewer: str = "R1",
    category: ReviewCategory = "other",
    response: str = "",
) -> dict[str, Any]:
    """Add one point a reviewer made to a submission. It gets the next number for that
    reviewer (R1.1, R1.2, ...).

    Args:
        project: the project slug.
        submission: the submission id or slug.
        quote: the reviewer's point, in their words.
        reviewer: R1, R2, ... (or AC for the area chair).
        category: clarity, experiment, related_work, novelty or other.
        response: a first draft of our answer (Markdown), optional.
    """
    p = project_for(db, actor, project, "editor", section=SECTION)
    s = _sub(db, p, submission)
    try:
        data = sub_service.ReviewPointIn(
            reviewer=reviewer, quote=quote, category=category, response=response
        )
    except ValueError as e:
        raise ToolFailed(f"Bad review point: {e}") from None
    point = _call(sub_service.add_review_point, db, p, actor, s, data)
    return _point_dict(db, p, s, point)


@tool(write=True, title="Draft a response to a review point")
def draft_response(
    db: Session, actor: Actor, project: str, submission: str, point: str, response: str
) -> dict[str, Any]:
    """Write (or replace) our response to a review point and mark it "drafted". A person
    reviews it and marks it done.

    Args:
        project: the project slug.
        submission: the submission id or slug.
        point: the point label ("R1.3") or id.
        response: the response in Markdown. Be specific: say what changed in the paper.
    """
    p = project_for(db, actor, project, "editor", section=SECTION)
    s = _sub(db, p, submission)
    pt = _point(db, s, point)
    if not (response or "").strip():
        raise ToolFailed("Please give the response text.")
    patch = sub_service.ReviewPointPatch(response=response, status="drafted")
    _call(sub_service.update_review_point, db, p, actor, s, pt, patch)
    return _point_dict(db, p, s, pt)


@tool(write=True, title="Update a review point")
def update_review_point(
    db: Session,
    actor: Actor,
    project: str,
    submission: str,
    point: str,
    status: ReviewPointStatus | None = None,
    category: ReviewCategory | None = None,
    quote: str | None = None,
    response: str | None = None,
    link_to: list[str] | None = None,
) -> dict[str, Any]:
    """Change a review point: its status, category, text or response, and link tasks or runs
    that address it.

    Args:
        project: the project slug.
        submission: the submission id or slug.
        point: the point label ("R2.1") or id.
        status: todo, drafted, done or wont_address.
        category: clarity, experiment, related_work, novelty or other.
        quote: the reviewer's text (to fix a typo).
        response: our response (Markdown).
        link_to: refs to link, e.g. ["task:12", "run:<id>", "result:<id>"].
    """
    p = project_for(db, actor, project, "editor", section=SECTION)
    s = _sub(db, p, submission)
    pt = _point(db, s, point)
    fields: dict[str, Any] = {}
    for name, value in (
        ("status", status),
        ("category", category),
        ("quote", quote),
        ("response", response),
    ):
        if value is not None:
            fields[name] = value
    if fields:
        _call(
            sub_service.update_review_point,
            db,
            p,
            actor,
            s,
            pt,
            sub_service.ReviewPointPatch(**fields),
        )
    for ref in link_to or []:
        _call(
            sub_service.link_to,
            db,
            p,
            actor,
            ("review_point", pt.id),
            ref,
            sub_service.POINT_LINK_TYPES,
        )
    if not fields and not link_to:
        raise ToolFailed("Nothing to change: give status, category, quote, response or link_to.")
    return _point_dict(db, p, s, pt)


def _range(since: str | None, until: str | None, days: int | None) -> tuple[date, date]:
    def parse(value: str | None, name: str) -> date | None:
        if not value:
            return None
        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            raise ToolFailed(f"Bad {name}: use a date like 2026-11-18") from None

    try:
        return digest_service.resolve_range(parse(since, "since"), parse(until, "until"), days)
    except HTTPException as e:
        raise ToolFailed(str(e.detail)) from None


@tool(write=False, title="Weekly digest")
def get_digest(
    db: Session,
    actor: Actor,
    project: str,
    since: str | None = None,
    until: str | None = None,
    days: int | None = None,
    format: str = "json",
) -> dict[str, Any]:
    """What happened in a project in a period (default: the last 7 days): new results,
    decisions, issues opened and fixed, ideas, steps per stage, who did what (people and
    agents) and upcoming deadlines. Made only from the project log. Use it to write a short
    narrative for the team, then save it with save_digest_as_doc.

    Args:
        project: the project slug.
        since: first day, e.g. 2026-11-11 (default: 7 days before `until`).
        until: last day (default: today).
        days: length of the period when only one end is given.
        format: "json" (default) or "markdown" (adds a ready-to-read "markdown" field).
    """
    p = digest_service.check_access(db, project.strip(), actor)
    first, last = _range(since, until, days)
    d = digest_service.build_digest(db, p, actor, first, last)
    out: dict[str, Any] = d.model_dump(mode="json")
    for key in ("results", "decisions", "issues_opened", "issues_fixed", "ideas", "submissions"):
        for item in out[key]:
            item["url"] = absolute_url(item["url"])
    for stage in out["steps_by_stage"]:
        for item in stage["steps"]:
            item["url"] = absolute_url(item["url"])
    for item in out["deadlines"]:
        item["url"] = absolute_url(item["url"])
    out["page_url"] = absolute_url(f"/p/{p.slug}/digest?since={first}&until={last}")
    if format == "markdown":
        out["markdown"] = digest_service.digest_markdown(d)
    return out


@tool(write=True, title="Save a digest as a doc")
def save_digest_as_doc(
    db: Session,
    actor: Actor,
    project: str,
    body: str = "",
    title: str = "",
    since: str | None = None,
    until: str | None = None,
) -> dict[str, Any]:
    """Save a weekly digest as a doc (kind "report"), so the team can read and comment on it.
    Give `body` with your narrative (Markdown); leave it empty to save the generated digest.

    Args:
        project: the project slug.
        body: the text of the doc (Markdown). Empty = the generated digest of the period.
        title: the doc title (default "Digest <since> to <until>").
        since, until: the period (default: the last 7 days).
    """
    p = project_for(db, actor, project, "editor", section="docs")
    first, last = _range(since, until, None)
    doc = _call(
        digest_service.save_digest_doc,
        db,
        p,
        actor,
        first,
        last,
        title=title or None,
        body=body or None,
    )
    return info(db, p, "doc", doc, slug=doc.slug)


def register(mcp: Any) -> None:
    """Extra MCP resources or prompts of this module (tools need nothing here)."""
    return None
