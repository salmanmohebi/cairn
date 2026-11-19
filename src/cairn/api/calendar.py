"""Calendar feed (PLAN C5): a private .ics link to subscribe to in a calendar app. Prefix: /api.

Routes:
  GET    /api/me/calendar-feeds              my feed links (the secret is never shown again)
  POST   /api/me/calendar-feeds  {project}   make a link (project slug, or null = all projects);
                                             returns the URL once. Replaces my older link for the
                                             same project.
  DELETE /api/me/calendar-feeds/{id}         turn a link off
  GET    /api/calendar/{secret}.ics          the feed (no login: the secret is the key)

The feed holds, for projects where you are a member (not a guest):
  - your open tasks with a due date (assigned to you or to your agents)
  - paper submission deadlines and decision dates
  - meetings
All are all-day events. Only the SHA-256 of the secret is stored. A turned-off link, or a link of
a turned-off account, answers 404. Answers are never cached (Cache-Control: no-store).
"""

from __future__ import annotations

import secrets
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from cairn.api.account import require_browser_user
from cairn.auth import Actor, sha256_hex
from cairn.config import public_base_url
from cairn.db import get_db, utcnow
from cairn.entities import entity_url
from cairn.models.account import CalendarFeed
from cairn.models.core import Membership, Project, User
from cairn.models.docs import Meeting
from cairn.models.submissions import Submission
from cairn.models.tasks import Task
from cairn.ratelimit import Limit, RateLimited, client_ip, limiter_of, message

router = APIRouter(tags=["calendar"])

FEED_LIMITS = {
    "calendar_feed": Limit(60, 3600),  # per feed link (calendar apps poll every 15 min or more)
    "calendar_ip": Limit(600, 3600),  # per IP (many feeds can come from one calendar service)
}
# Past items older than this are left out (keeps the feed small).
PAST_DAYS = 180
MAX_EVENTS = 2000


# --------------------------------------------------------------------------- manage links


class FeedIn(BaseModel):
    project: str | None = Field(None, max_length=100, description="Project slug; null = all")


class FeedOut(BaseModel):
    id: str
    project: str | None
    project_name: str | None
    created_at: datetime
    url: str | None = None  # only in the answer to POST (the secret is not stored)
    webcal_url: str | None = None


def feed_url(secret: str) -> str:
    return f"{public_base_url()}/api/calendar/{secret}.ics"


def _webcal(url: str) -> str:
    parts = urlsplit(url)
    return "webcal://" + url[len(parts.scheme) + 3 :] if parts.scheme else url


def _member_projects(db: Session, user_id: str) -> list[Project]:
    return list(
        db.scalars(
            select(Project)
            .join(Membership, Membership.project_id == Project.id)
            .where(
                Membership.user_id == user_id,
                Membership.role != "guest",
                Project.archived_at.is_(None),
            )
            .order_by(Project.name)
        )
    )


@router.get("/me/calendar-feeds", response_model=list[FeedOut])
def my_feeds(
    actor: Actor = Depends(require_browser_user), db: Session = Depends(get_db)
) -> list[FeedOut]:
    rows = db.execute(
        select(CalendarFeed, Project)
        .outerjoin(Project, Project.id == CalendarFeed.project_id)
        .where(CalendarFeed.user_id == actor.user_id, CalendarFeed.revoked_at.is_(None))
        .order_by(CalendarFeed.created_at.desc())
    ).all()
    return [
        FeedOut(
            id=f.id,
            project=p.slug if p else None,
            project_name=p.name if p else None,
            created_at=f.created_at,
        )
        for f, p in rows
    ]


@router.post("/me/calendar-feeds", response_model=FeedOut, status_code=201)
def create_feed(
    body: FeedIn, actor: Actor = Depends(require_browser_user), db: Session = Depends(get_db)
) -> FeedOut:
    """Make a private calendar link. Copy the URL now: it is shown only once."""
    project: Project | None = None
    if body.project:
        project = db.scalar(select(Project).where(Project.slug == body.project))
        member = (
            db.scalar(
                select(Membership.role).where(
                    Membership.project_id == project.id, Membership.user_id == actor.user_id
                )
            )
            if project is not None
            else None
        )
        if project is None or member is None or member == "guest":
            raise HTTPException(404, "Project not found")
    now = utcnow()
    old = update(CalendarFeed).where(
        CalendarFeed.user_id == actor.user_id, CalendarFeed.revoked_at.is_(None)
    )
    old = old.where(
        CalendarFeed.project_id == project.id
        if project is not None
        else CalendarFeed.project_id.is_(None)
    )
    db.execute(old.values(revoked_at=now))
    secret = secrets.token_urlsafe(32)
    feed = CalendarFeed(
        user_id=actor.user_id,
        project_id=project.id if project else None,
        secret_hash=sha256_hex(secret),
    )
    db.add(feed)
    db.commit()
    url = feed_url(secret)
    return FeedOut(
        id=feed.id,
        project=project.slug if project else None,
        project_name=project.name if project else None,
        created_at=feed.created_at,
        url=url,
        webcal_url=_webcal(url),
    )


@router.delete("/me/calendar-feeds/{feed_id}", status_code=204)
def revoke_feed(
    feed_id: str, actor: Actor = Depends(require_browser_user), db: Session = Depends(get_db)
) -> None:
    feed = db.get(CalendarFeed, feed_id)
    if feed is None or feed.user_id != actor.user_id:
        raise HTTPException(404, "Calendar link not found")
    if feed.revoked_at is None:
        feed.revoked_at = utcnow()
    db.commit()


# --------------------------------------------------------------------------- iCalendar text


def ics_escape(text: str) -> str:
    """Escape a TEXT value (RFC 5545 3.3.11)."""
    return (
        (text or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace("\r", "\\n")
    )


def fold(line: str) -> str:
    """Fold a content line at 75 octets (RFC 5545 3.1): CRLF + one space."""
    data = line.encode("utf-8")
    if len(data) <= 75:
        return line
    parts: list[str] = []
    cur = b""
    limit = 75
    for ch in line:
        b = ch.encode("utf-8")
        if len(cur) + len(b) > limit:
            parts.append(cur.decode("utf-8"))
            cur = b""
            limit = 74  # continuation lines start with a space
        cur += b
    parts.append(cur.decode("utf-8"))
    return "\r\n ".join(parts)


def _d(day: date) -> str:
    return day.strftime("%Y%m%d")


def _stamp(ts: datetime) -> str:
    return ts.strftime("%Y%m%dT%H%M%SZ")


def all_day_event(
    uid: str, day: date, summary: str, url: str, description: str, stamp: datetime
) -> list[str]:
    lines = [
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{_stamp(stamp)}",
        f"DTSTART;VALUE=DATE:{_d(day)}",
        f"DTEND;VALUE=DATE:{_d(day + timedelta(days=1))}",
        f"SUMMARY:{ics_escape(summary)}",
    ]
    if description:
        lines.append(f"DESCRIPTION:{ics_escape(description)}")
    if url:
        lines.append(f"URL:{url}")
    lines += ["TRANSP:TRANSPARENT", "END:VEVENT"]
    return lines


def feed_events(db: Session, user: User, projects: list[Project]) -> list[list[str]]:
    """The VEVENT blocks of a user's feed."""
    if not projects:
        return []
    base = public_base_url()
    host = urlsplit(base).hostname or "cairn"
    since = (utcnow() - timedelta(days=PAST_DAYS)).date()
    stamp = utcnow()
    by_id = {p.id: p for p in projects}
    ids = list(by_id)
    events: list[tuple[date, list[str]]] = []
    many = len(projects) > 1

    def where(p: Project) -> str:
        return f" ({p.name})" if many else ""

    tasks = db.scalars(
        select(Task).where(
            Task.project_id.in_(ids),
            Task.assignee_user_id == user.id,
            Task.due_date.is_not(None),
            Task.due_date >= since,
            Task.status != "done",
        )
    )
    for t in tasks:
        p = by_id[t.project_id]
        events.append(
            (
                t.due_date,
                all_day_event(
                    f"task-{t.id}@{host}",
                    t.due_date,
                    f"Due: #{t.number} {t.title}{where(p)}",
                    base + entity_url(db, p.slug, "task", t),
                    f"Task in {p.name}. Status: {t.status}.",
                    stamp,
                ),
            )
        )
    subs = db.scalars(
        select(Submission).where(Submission.project_id.in_(ids), Submission.status != "withdrawn")
    )
    for s in subs:
        p = by_id[s.project_id]
        url = base + entity_url(db, p.slug, "submission", s)
        venue = f" ({s.venue})" if s.venue else ""
        if s.deadline and s.deadline >= since:
            events.append(
                (
                    s.deadline,
                    all_day_event(
                        f"submission-deadline-{s.id}@{host}",
                        s.deadline,
                        f"Deadline: {s.title}{venue}",
                        url,
                        f"Paper submission in {p.name}. Status: {s.status.replace('_', ' ')}.",
                        stamp,
                    ),
                )
            )
        if s.decision_date and s.decision_date >= since:
            events.append(
                (
                    s.decision_date,
                    all_day_event(
                        f"submission-decision-{s.id}@{host}",
                        s.decision_date,
                        f"Decision: {s.title}{venue}",
                        url,
                        f"Decision date of a paper submission in {p.name}.",
                        stamp,
                    ),
                )
            )
    meetings = db.scalars(select(Meeting).where(Meeting.project_id.in_(ids), Meeting.date >= since))
    for m in meetings:
        p = by_id[m.project_id]
        events.append(
            (
                m.date,
                all_day_event(
                    f"meeting-{m.id}@{host}",
                    m.date,
                    f"Meeting: {m.title or 'Meeting'}{where(p)}",
                    base + entity_url(db, p.slug, "meeting", m),
                    f"Meeting notes in {p.name}.",
                    stamp,
                ),
            )
        )
    events.sort(key=lambda e: e[0])
    return [e[1] for e in events[:MAX_EVENTS]]


def build_ics(db: Session, user: User, project: Project | None) -> str:
    projects = _member_projects(db, user.id)
    if project is not None:
        projects = [p for p in projects if p.id == project.id]
    name = f"Cairn: {project.name}" if project is not None else "Cairn"
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Cairn//Calendar feed//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{ics_escape(name)}",
        "REFRESH-INTERVAL;VALUE=DURATION:PT1H",
        "X-PUBLISHED-TTL:PT1H",
    ]
    for block in feed_events(db, user, projects):
        lines += block
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(line) for line in lines) + "\r\n"


def _check_limits(request: Request, secret_hash: str) -> None:
    lim = limiter_of(request.app)
    for kind, key in (
        ("calendar_ip", client_ip(request)),
        ("calendar_feed", secret_hash[:32]),
    ):
        if kind not in lim.limits:
            lim.limits[kind] = FEED_LIMITS[kind]
        try:
            lim.check(kind, key)
        except RateLimited as e:
            raise HTTPException(
                429, message(e.retry_after), headers={"Retry-After": str(int(e.retry_after) + 1)}
            ) from None


NO_STORE: dict[str, Any] = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
}


@router.get("/calendar/{secret}.ics")
def calendar_feed(secret: str, request: Request, db: Session = Depends(get_db)) -> Response:
    """The private calendar feed. No login: the secret in the URL is the key."""
    secret_hash = sha256_hex(secret)
    _check_limits(request, secret_hash)
    feed = db.scalar(select(CalendarFeed).where(CalendarFeed.secret_hash == secret_hash))
    if feed is None or feed.revoked_at is not None:
        raise HTTPException(404, "Not found", headers=NO_STORE)
    user = db.get(User, feed.user_id)
    if user is None or user.disabled_at is not None:
        raise HTTPException(404, "Not found", headers=NO_STORE)
    project = db.get(Project, feed.project_id) if feed.project_id else None
    if feed.project_id and project is None:
        raise HTTPException(404, "Not found", headers=NO_STORE)
    body = build_ics(db, user, project)
    return Response(
        body,
        media_type="text/calendar; charset=utf-8",
        headers={**NO_STORE, "Content-Disposition": 'inline; filename="cairn.ics"'},
    )
