"""Home summary (PLAN C1): what the project Home page shows in its right column.

Prefix: /api/projects/{slug} (register in app.ROUTERS as ("cairn.api.home", "/api/projects/{slug}")).

GET  /home-summary              "Needs you", "Since your last visit", the first-run checklist.
POST /home-summary/seen         remember that I saw Home now (memberships.last_seen_at).
POST /home-summary/checklist    hide or show the first-run checklist again (owners and editors).

"Since your last visit" stays the same during one visit: a visit ends after VISIT_GAP without a
"seen" call. The GET never writes (GET requests do not take the write gate); the page calls
POST /seen once after it has shown the summary.

The two writes use Core UPDATE statements on purpose: memberships and projects are mirrored to
project.md, and these two columns are not part of the file, so no file write is needed.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from cairn.auth import Actor, current_actor
from cairn.db import get_db, utcnow
from cairn.entities import entity_url
from cairn.enums import ROLE_RANK
from cairn.models.core import Agent, ApiToken, Event, Membership, Notification, Project
from cairn.models.data import Dataset, Issue
from cairn.models.log import Finding, Step
from cairn.models.sharing import Invite
from cairn.models.tasks import Task
from cairn.permissions import membership_of, project_role, require_project_role, visibility_for

router = APIRouter(tags=["home"])

# A new visit starts when Home was not seen for this long.
VISIT_GAP = timedelta(minutes=30)
# A running step of my agent older than this is "stale" (finish it or mark it abandoned).
STALE_AFTER = timedelta(hours=24)
# Members who joined less than this long ago see the "New here?" banner (until they dismiss it).
NEW_MEMBER_DAYS = 14
LIST_LIMIT = 5

# "Since your last visit": new things, by the event kind that creates them.
SINCE_KINDS: dict[str, tuple[str, ...]] = {
    "results": ("finding.created",),
    "ideas": ("idea.created",),
    "discussions": ("thread.created",),
    "replies": ("post.added",),
    "comments": ("comment.added",),
    "decisions": ("decision.created",),
    "issues": ("issue.opened", "issue.created"),
    "tasks": ("task.created",),
    "steps": ("step.logged", "step.started"),
    "runs": ("run.registered",),
    "docs": ("doc.created", "meeting.created"),
    "papers": ("paper.added",),
}


# --------------------------------------------------------------------------- response models


class HomeItem(BaseModel):
    id: str
    title: str
    url: str
    meta: str = ""
    ts: datetime | None = None


class NeedsYou(BaseModel):
    tasks: list[HomeItem] = []
    tasks_total: int = 0
    mentions: list[HomeItem] = []
    mentions_total: int = 0
    issues: list[HomeItem] = []
    issues_total: int = 0
    checks: list[HomeItem] = []
    checks_total: int = 0
    stale_steps: list[HomeItem] = []
    stale_total: int = 0
    total: int = 0


class SinceVisit(BaseModel):
    since: datetime | None
    first_visit: bool
    counts: dict[str, int]
    total: int
    by_people: int
    by_agents: int


class ChecklistItem(BaseModel):
    key: str
    label: str
    done: bool
    url: str


class Checklist(BaseModel):
    show: bool
    can_dismiss: bool
    dismissed_at: datetime | None
    items: list[ChecklistItem]
    done: int
    total: int


class HomeSummaryOut(BaseModel):
    member: bool
    role: str | None
    new_member: bool
    needs_you: NeedsYou
    since: SinceVisit | None
    checklist: Checklist
    last_seen_at: datetime | None


class SeenOut(BaseModel):
    last_seen_at: datetime


class ChecklistIn(BaseModel):
    dismissed: bool = True


# --------------------------------------------------------------------------- helpers


def _since_start(m: Membership | None, now: datetime) -> tuple[datetime | None, bool]:
    """(start of "since your last visit", first visit?). Stable within one visit."""
    if m is None or m.last_seen_at is None:
        return None, True
    seen = m.last_seen_at
    if now - seen > VISIT_GAP:
        return seen, False  # a new visit: everything since the last time Home was seen
    visit_from = _VISIT_START.get(m.id)
    if visit_from:
        try:
            return datetime.fromisoformat(visit_from), False
        except ValueError:
            pass
    return seen, False


def _my_agent_ids(db: Session, user_id: str) -> list[str]:
    return list(db.scalars(select(Agent.id).where(Agent.owner_user_id == user_id)))


def _needs_you(db: Session, project: Project, actor: Actor, now: datetime) -> NeedsYou:
    out = NeedsYou()
    uid = actor.user_id
    if not uid:
        return out
    slug = project.slug
    agent_ids = _my_agent_ids(db, uid)

    # my open tasks (assigned to me, or to one of my agents)
    task_cond = [Task.assignee_user_id == uid]
    if agent_ids:
        task_cond.append(Task.assignee_agent_id.in_(agent_ids))
    tq = select(Task).where(Task.project_id == project.id, Task.status != "done", or_(*task_cond))
    out.tasks_total = db.scalar(select(func.count()).select_from(tq.subquery())) or 0
    rows = db.scalars(
        tq.order_by(Task.due_date.is_(None), Task.due_date, Task.updated_at.desc()).limit(
            LIST_LIMIT
        )
    )
    out.tasks = [
        HomeItem(
            id=t.id,
            title=t.title,
            url=entity_url(db, slug, "task", t),
            meta=_task_meta(t, now.date()),
        )
        for t in rows
    ]

    # issues assigned to me that are still open
    iq = select(Issue).where(
        Issue.project_id == project.id,
        Issue.assignee_user_id == uid,
        Issue.status.in_(("open", "confirmed")),
    )
    out.issues_total = db.scalar(select(func.count()).select_from(iq.subquery())) or 0
    out.issues = [
        HomeItem(id=i.id, title=i.title, url=entity_url(db, slug, "issue", i), meta=i.severity)
        for i in db.scalars(iq.order_by(Issue.updated_at.desc()).limit(LIST_LIMIT))
    ]

    # unread mentions, and results someone asked me to check (C3: review_requested)
    def unread(reason: str, entity_type: str | None = None) -> tuple[list[HomeItem], int]:
        q = (
            select(Notification)
            .join(Event, Event.id == Notification.event_id)
            .where(
                Notification.user_id == uid,
                Notification.project_id == project.id,
                Notification.read_at.is_(None),
                Notification.reason == reason,
            )
        )
        if entity_type:
            q = q.where(Event.entity_type == entity_type)
        total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
        items: list[HomeItem] = []
        for n in db.scalars(q.order_by(Notification.created_at.desc()).limit(LIST_LIMIT)):
            ev = n.event
            items.append(
                HomeItem(
                    id=n.id,
                    title=ev.summary or ev.kind,
                    url=_event_url(db, slug, ev),
                    meta=reason,
                    ts=ev.ts,
                )
            )
        return items, total

    out.mentions, out.mentions_total = unread("mention")
    out.checks, out.checks_total = unread("review_requested", "finding")

    # running steps of my agents that have run for a long time
    if agent_ids:
        cutoff = now - STALE_AFTER
        start = func.coalesce(Step.started_at, Step.created_at)
        sq = select(Step).where(
            Step.project_id == project.id,
            Step.status == "running",
            Step.created_by_agent_id.in_(agent_ids),
            start < cutoff,
        )
        out.stale_total = db.scalar(select(func.count()).select_from(sq.subquery())) or 0
        out.stale_steps = [
            HomeItem(
                id=s.id,
                title=s.title,
                url=entity_url(db, slug, "step", s),
                meta="running for more than a day",
                ts=s.started_at or s.created_at,
            )
            for s in db.scalars(sq.order_by(start).limit(LIST_LIMIT))
        ]
    out.total = (
        out.tasks_total + out.issues_total + out.mentions_total + out.checks_total + out.stale_total
    )
    return out


def _task_meta(t: Task, today: date) -> str:
    if t.due_date is None:
        return t.status
    if t.due_date < today:
        return "overdue"
    if t.due_date == today:
        return "due today"
    return f"due {t.due_date.isoformat()}"


def _event_url(db: Session, slug: str, ev: Event) -> str:
    from cairn.entities import REGISTRY

    kind = REGISTRY.get(ev.entity_type)
    if kind is None:
        return f"/p/{slug}"
    row = db.get(kind.model, ev.entity_id)
    if row is None:
        return f"/p/{slug}/timeline"
    return entity_url(db, slug, ev.entity_type, row)


def _since(db: Session, project: Project, actor: Actor, start: datetime | None) -> SinceVisit:
    counts = {k: 0 for k in SINCE_KINDS}
    if start is None:
        return SinceVisit(
            since=None, first_visit=True, counts=counts, total=0, by_people=0, by_agents=0
        )
    # not my own work (things my agents did count: they happened while I was away)
    not_me = or_(Event.actor_user_id.is_(None), Event.actor_user_id != actor.user_id)
    base = (Event.project_id == project.id, Event.ts > start)
    others = or_(not_me, Event.actor_agent_id.is_not(None))
    by_kind = dict(
        db.execute(select(Event.kind, func.count()).where(*base, others).group_by(Event.kind)).all()
    )
    for key, kinds in SINCE_KINDS.items():
        counts[key] = sum(int(by_kind.get(k, 0)) for k in kinds)
    total = sum(int(v) for k, v in by_kind.items() if not k.startswith("reaction."))
    by_agents = (
        db.scalar(
            select(func.count())
            .select_from(Event)
            .where(*base, others, Event.actor_agent_id.is_not(None))
        )
        or 0
    )
    return SinceVisit(
        since=start,
        first_visit=False,
        counts=counts,
        total=total,
        by_people=max(0, sum(int(v) for v in by_kind.values()) - by_agents),
        by_agents=by_agents,
    )


def _checklist(db: Session, project: Project, role: str | None) -> Checklist:
    pid = project.id
    base = f"/p/{project.slug}"
    members = db.scalar(select(func.count()).where(Membership.project_id == pid)) or 0
    invites = db.scalar(select(func.count()).where(Invite.project_id == pid)) or 0
    datasets = db.scalar(select(func.count()).where(Dataset.project_id == pid)) or 0
    agent_events = (
        db.scalar(
            select(func.count())
            .select_from(Event)
            .where(Event.project_id == pid, Event.actor_agent_id.is_not(None))
        )
        or 0
    )
    agent_ready = agent_events > 0 or _has_project_agent_token(db, project)
    results = db.scalar(select(func.count()).where(Finding.project_id == pid)) or 0
    items = [
        ChecklistItem(
            key="start_here",
            label="Write the Start here",
            done=bool((project.start_here or "").strip()),
            url=f"{base}?edit=start-here",
        ),
        ChecklistItem(
            key="invite",
            label="Invite a teammate",
            done=members > 1 or invites > 0,
            url=f"{base}/settings/sharing",
        ),
        ChecklistItem(
            key="dataset",
            label="Add a dataset",
            done=datasets > 0,
            url=f"{base}/datasets",
        ),
        ChecklistItem(
            key="agent",
            label="Connect your agent",
            done=agent_ready,
            url=f"/agents/connect?project={project.slug}",
        ),
        ChecklistItem(
            key="result",
            label="Share a first result",
            done=results > 0,
            url=f"{base}/experiments?new=result",
        ),
    ]
    done = sum(1 for i in items if i.done)
    can_edit = role is not None and ROLE_RANK.get(role, 0) >= ROLE_RANK["editor"]
    show = (
        can_edit
        and project.checklist_dismissed_at is None
        and done < len(items)
        and project.archived_at is None
    )
    return Checklist(
        show=show,
        can_dismiss=can_edit,
        dismissed_at=project.checklist_dismissed_at,
        items=items,
        done=done,
        total=len(items),
    )


def _has_project_agent_token(db: Session, project: Project) -> bool:
    """An unrevoked agent token of a member that is limited to this project."""
    rows = db.execute(
        select(ApiToken.project_ids)
        .join(Membership, Membership.user_id == ApiToken.user_id)
        .where(
            Membership.project_id == project.id,
            ApiToken.agent_id.is_not(None),
            ApiToken.revoked_at.is_(None),
            ApiToken.project_ids.is_not(None),
        )
    ).all()
    return any(project.id in (r[0] or []) for r in rows)


# --------------------------------------------------------------------------- endpoints


@router.get("/home-summary", response_model=HomeSummaryOut)
def home_summary(
    slug: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> HomeSummaryOut:
    """What needs me, what is new since my last visit, and the first-run checklist."""
    project = require_project_role(db, slug, actor, "viewer", section="home")
    m = None if actor.is_anonymous else membership_of(db, project, actor)
    role = None if actor.is_anonymous else project_role(db, project, actor)
    now = utcnow()
    vis = visibility_for(db, project, actor)
    full_member = m is not None and vis.full
    needs = _needs_you(db, project, actor, now) if full_member else NeedsYou()
    start, _first = _since_start(m, now)
    since = _since(db, project, actor, start) if full_member else None
    checklist = _checklist(db, project, role)
    new_member = bool(
        m is not None
        and m.role != "owner"
        and m.created_at is not None
        and now - m.created_at < timedelta(days=NEW_MEMBER_DAYS)
        and m.last_seen_at is None
    )
    return HomeSummaryOut(
        member=m is not None,
        role=role,
        new_member=new_member,
        needs_you=needs,
        since=since,
        checklist=checklist,
        last_seen_at=m.last_seen_at if m is not None else None,
    )


@router.post("/home-summary/seen", response_model=SeenOut)
def mark_seen(
    slug: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> SeenOut:
    """Remember that I saw Home now. Members only (others get 404/401 like other writes)."""
    if actor.is_anonymous:
        raise HTTPException(401, "Log in first")
    project = require_project_role(db, slug, actor, "viewer", section="home")
    m = membership_of(db, project, actor)
    if m is None:
        raise HTTPException(404, "You are not a member of this project")
    now = utcnow()
    start, _first = _since_start(m, now)
    values: dict[str, Any] = {"last_seen_at": now}
    # a new visit: keep where it started, so "Since your last visit" stays the same for a while
    if m.last_seen_at is None or now - m.last_seen_at > VISIT_GAP:
        visit_from = (start or now).isoformat()
    else:
        visit_from = _VISIT_START.get(m.id)
    tbl = Membership.__table__
    db.execute(update(tbl).where(tbl.c.id == m.id).values(**values))
    _remember_visit_start(db, m, visit_from)
    db.commit()
    return SeenOut(last_seen_at=now)


def _remember_visit_start(db: Session, m: Membership, visit_from: str | None) -> None:
    """Keep the start of the current visit next to last_seen_at.

    It lives in a small in-process map, not in the DB: Membership.prefs is mirrored to
    project.md, and a value that changes on every visit must not churn the project folder.
    Cairn runs one process (decision D3), so the map is the same for every request.
    """
    if visit_from:
        _VISIT_START[m.id] = visit_from
    else:
        _VISIT_START.pop(m.id, None)


# membership id -> ISO time of the start of the current visit (lost on restart: then the
# summary simply counts from the last time Home was seen, which is close enough)
_VISIT_START: dict[str, str] = {}


@router.post("/home-summary/checklist", response_model=Checklist)
def set_checklist(
    slug: str,
    body: ChecklistIn,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> Checklist:
    """Hide the first-run checklist for everyone (or show it again). Owners and editors."""
    project = require_project_role(db, slug, actor, "editor")
    value = utcnow() if body.dismissed else None
    tbl = Project.__table__
    db.execute(update(tbl).where(tbl.c.id == project.id).values(checklist_dismissed_at=value))
    db.commit()
    db.refresh(project)
    return _checklist(db, project, project_role(db, project, actor))
