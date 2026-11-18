"""Module G (overview): the project dashboard. Prefix: /api/projects/{slug}/overview.

GET "" returns one summary of the project for the Overview page and for agents:
- start_here (markdown; edited with PATCH /api/projects/{slug})
- counts of the main things (ideas, discussions, results, tasks, issues, data, runs, papers, ...)
- stage progress: steps per lifecycle stage (by status) and the last activity per stage
- open issues by severity (+ the most urgent ones)
- tasks by status (+ the active ones: doing and review)
- latest steps, recent decisions, pending paper suggestions
- who is active now: people and agents with events in the last `active_minutes` minutes

This router only reads. The response models live here (there is no schemas/overview.py).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from cairn.auth import Actor, current_actor
from cairn.db import get_db, utcnow
from cairn.entities import REGISTRY, entity_url
from cairn.enums import Stage
from cairn.models.core import Agent, Event, Membership, Project, User, actor_dict
from cairn.models.data import Dataset, Issue
from cairn.models.docs import Doc, Meeting
from cairn.models.ideas import Board, Idea
from cairn.models.lit import Paper, Suggestion
from cairn.models.log import Finding, Run, Step
from cairn.models.talk import Thread
from cairn.models.tasks import Decision, Task
from cairn.permissions import require_project_role, visibility_for
from cairn.schemas.core import ActorOut

router = APIRouter(tags=["overview"])

STAGES: list[str] = list(Stage.__args__)  # type: ignore[attr-defined]
SEVERITIES = ["critical", "high", "medium", "low"]
OPEN_ISSUE_STATUSES = ("open", "confirmed")
TASK_STATUSES = ["backlog", "todo", "doing", "review", "done"]
STEP_STATUSES = ["planned", "running", "done", "failed", "abandoned"]


# --------------------------------------------------------------------------- response models


class Counts(BaseModel):
    ideas: int = 0
    ideas_open: int = 0
    boards_open: int = 0
    threads_open: int = 0
    results: int = 0
    tasks_open: int = 0
    issues_open: int = 0
    decisions: int = 0
    datasets: int = 0
    runs: int = 0
    steps: int = 0
    papers: int = 0
    docs: int = 0
    meetings: int = 0
    members: int = 0
    events: int = 0


class StageProgress(BaseModel):
    stage: str
    steps: int
    by_status: dict[str, int]
    last_activity_at: datetime | None
    last_summary: str = ""


class IssueItem(BaseModel):
    id: str
    number: int
    title: str
    severity: str
    status: str
    kind: str
    stage: str | None
    url: str
    created_at: datetime


class IssuesBlock(BaseModel):
    open_total: int
    by_severity: dict[str, int]
    items: list[IssueItem]


class TaskItem(BaseModel):
    id: str
    number: int
    title: str
    status: str
    priority: str
    stage: str | None
    due_date: date | None
    assignee: ActorOut
    url: str
    updated_at: datetime


class TasksBlock(BaseModel):
    total: int
    by_status: dict[str, int]
    active: list[TaskItem]


class StepItem(BaseModel):
    id: str
    title: str
    stage: str
    status: str
    source: str
    created_at: datetime
    created_by: ActorOut
    url: str


class DecisionItem(BaseModel):
    id: str
    number: int
    title: str
    status: str
    decided_on: date | None
    created_at: datetime
    url: str


class SuggestionItem(BaseModel):
    id: str
    title: str
    source: str
    reason: str
    score: float | None
    year: int | None
    url: str
    created_at: datetime


class SuggestionsBlock(BaseModel):
    pending_total: int
    items: list[SuggestionItem]


class ActiveActor(BaseModel):
    actor: ActorOut
    last_seen: datetime
    events: int
    last_summary: str
    last_url: str


class OverviewOut(BaseModel):
    project_id: str
    slug: str
    start_here: str
    counts: Counts
    stages: list[StageProgress]
    issues: IssuesBlock
    tasks: TasksBlock
    latest_steps: list[StepItem]
    recent_decisions: list[DecisionItem]
    suggestions: SuggestionsBlock
    active_now: list[ActiveActor]
    active_minutes: int
    last_event_at: datetime | None
    generated_at: datetime


# --------------------------------------------------------------------------- helpers


def _count(db: Session, model: Any, project_id: str, *where: Any) -> int:
    stmt = select(func.count()).select_from(model).where(model.project_id == project_id, *where)
    return db.scalar(stmt) or 0


def _group_count(db: Session, model: Any, column: Any, project_id: str) -> dict[str, int]:
    rows = db.execute(
        select(column, func.count()).where(model.project_id == project_id).group_by(column)
    )
    return {str(k): int(v) for k, v in rows if k is not None}


def _counts(db: Session, pid: str) -> Counts:
    return Counts(
        ideas=_count(db, Idea, pid),
        ideas_open=_count(db, Idea, pid, Idea.status.not_in(("rejected", "parked", "validated"))),
        boards_open=_count(db, Board, pid, Board.status != "closed"),
        threads_open=_count(db, Thread, pid, Thread.status.in_(("open", "answered"))),
        results=_count(db, Finding, pid, Finding.status != "retracted"),
        tasks_open=_count(db, Task, pid, Task.status != "done"),
        issues_open=_count(db, Issue, pid, Issue.status.in_(OPEN_ISSUE_STATUSES)),
        decisions=_count(db, Decision, pid),
        datasets=_count(db, Dataset, pid),
        runs=_count(db, Run, pid),
        steps=_count(db, Step, pid),
        papers=_count(db, Paper, pid),
        docs=_count(db, Doc, pid),
        meetings=_count(db, Meeting, pid),
        members=_count(db, Membership, pid),
        events=_count(db, Event, pid),
    )


def _stages(db: Session, pid: str) -> list[StageProgress]:
    by_stage: dict[str, dict[str, int]] = {s: {} for s in STAGES}
    rows = db.execute(
        select(Step.stage, Step.status, func.count())
        .where(Step.project_id == pid)
        .group_by(Step.stage, Step.status)
    )
    for stage, status, n in rows:
        by_stage.setdefault(stage or "other", {})[status] = int(n)

    # Last activity per stage: the newest event with that stage (events carry the stage of the
    # entity they touch) or the newest step in that stage, whichever is later.
    last: dict[str, tuple[datetime, str]] = {}
    ev_max = (
        select(Event.stage, func.max(Event.seq).label("seq"))
        .where(Event.project_id == pid, Event.stage.is_not(None))
        .group_by(Event.stage)
        .subquery()
    )
    for stage, ts, summary in db.execute(
        select(Event.stage, Event.ts, Event.summary).join(
            ev_max,
            (Event.project_id == pid)
            & (Event.stage == ev_max.c.stage)
            & (Event.seq == ev_max.c.seq),
        )
    ):
        last[stage] = (ts, summary)
    for stage, ts in db.execute(
        select(Step.stage, func.max(Step.updated_at))
        .where(Step.project_id == pid)
        .group_by(Step.stage)
    ):
        if ts is None:
            continue
        ts = _aware(ts)
        if stage not in last or ts > _aware(last[stage][0]):
            title = db.scalar(
                select(Step.title)
                .where(Step.project_id == pid, Step.stage == stage)
                .order_by(Step.updated_at.desc())
                .limit(1)
            )
            last[stage] = (ts, f"Step: {title}" if title else "")

    order = STAGES + [s for s in by_stage if s not in STAGES]
    out = []
    for stage in order:
        counts = by_stage.get(stage, {})
        ts, summary = last.get(stage, (None, ""))
        out.append(
            StageProgress(
                stage=stage,
                steps=sum(counts.values()),
                by_status={s: counts.get(s, 0) for s in STEP_STATUSES}
                | {k: v for k, v in counts.items() if k not in STEP_STATUSES},
                last_activity_at=_aware(ts) if ts else None,
                last_summary=summary or "",
            )
        )
    return out


def _aware(ts: datetime) -> datetime:
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def _issues(db: Session, project: Project, limit: int) -> IssuesBlock:
    pid = project.id
    open_cond = Issue.status.in_(OPEN_ISSUE_STATUSES)
    by_sev = {s: 0 for s in SEVERITIES}
    for sev, n in db.execute(
        select(Issue.severity, func.count())
        .where(Issue.project_id == pid, open_cond)
        .group_by(Issue.severity)
    ):
        by_sev[sev] = by_sev.get(sev, 0) + int(n)
    rank = case(
        {s: i for i, s in enumerate(SEVERITIES)}, value=Issue.severity, else_=len(SEVERITIES)
    )
    rows = db.scalars(
        select(Issue)
        .where(Issue.project_id == pid, open_cond)
        .order_by(rank, Issue.created_at.desc())
        .limit(limit)
    )
    items = [
        IssueItem(
            id=i.id,
            number=i.number,
            title=i.title,
            severity=i.severity,
            status=i.status,
            kind=i.kind,
            stage=i.stage,
            url=entity_url(db, project.slug, "issue", i),
            created_at=i.created_at,
        )
        for i in rows
    ]
    return IssuesBlock(open_total=sum(by_sev.values()), by_severity=by_sev, items=items)


def _tasks(db: Session, project: Project, limit: int) -> TasksBlock:
    counts = _group_count(db, Task, Task.status, project.id)
    by_status = {s: counts.get(s, 0) for s in TASK_STATUSES} | {
        k: v for k, v in counts.items() if k not in TASK_STATUSES
    }
    prio = case({"high": 0, "normal": 1, "low": 2}, value=Task.priority, else_=3)
    stat = case({"doing": 0, "review": 1}, value=Task.status, else_=2)
    rows = db.scalars(
        select(Task)
        .where(Task.project_id == project.id, Task.status.in_(("doing", "review")))
        .order_by(stat, prio, Task.updated_at.desc())
        .limit(limit)
    )
    active = [
        TaskItem(
            id=t.id,
            number=t.number,
            title=t.title,
            status=t.status,
            priority=t.priority,
            stage=t.stage,
            due_date=t.due_date,
            assignee=ActorOut.model_validate(actor_dict(t.assignee_user, t.assignee_agent)),
            url=entity_url(db, project.slug, "task", t),
            updated_at=t.updated_at,
        )
        for t in rows
    ]
    return TasksBlock(total=sum(by_status.values()), by_status=by_status, active=active)


def _steps(db: Session, project: Project, limit: int) -> list[StepItem]:
    rows = db.scalars(
        select(Step)
        .where(Step.project_id == project.id)
        .order_by(Step.created_at.desc(), Step.id.desc())
        .limit(limit)
    )
    return [
        StepItem(
            id=s.id,
            title=s.title,
            stage=s.stage,
            status=s.status,
            source=s.source,
            created_at=s.created_at,
            created_by=ActorOut.model_validate(s.created_by),
            url=entity_url(db, project.slug, "step", s),
        )
        for s in rows
    ]


def _decisions(db: Session, project: Project, limit: int) -> list[DecisionItem]:
    rows = db.scalars(
        select(Decision)
        .where(Decision.project_id == project.id)
        .order_by(Decision.created_at.desc(), Decision.number.desc())
        .limit(limit)
    )
    return [
        DecisionItem(
            id=d.id,
            number=d.number,
            title=d.title,
            status=d.status,
            decided_on=d.decided_on,
            created_at=d.created_at,
            url=entity_url(db, project.slug, "decision", d),
        )
        for d in rows
    ]


def _suggestions(db: Session, project: Project, limit: int) -> SuggestionsBlock:
    pending = Suggestion.status == "pending"
    total = _count(db, Suggestion, project.id, pending)
    rows = db.scalars(
        select(Suggestion)
        .where(Suggestion.project_id == project.id, pending)
        .order_by(Suggestion.score.desc().nulls_last(), Suggestion.created_at.desc())
        .limit(limit)
    )
    items = [
        SuggestionItem(
            id=s.id,
            title=s.title,
            source=s.source,
            reason=s.reason,
            score=s.score,
            year=s.year,
            url=s.url,
            created_at=s.created_at,
        )
        for s in rows
    ]
    return SuggestionsBlock(pending_total=total, items=items)


def _active_now(db: Session, project: Project, minutes: int) -> list[ActiveActor]:
    since = utcnow() - timedelta(minutes=minutes)
    rows = db.execute(
        select(
            Event.actor_user_id,
            Event.actor_agent_id,
            func.max(Event.seq).label("last_seq"),
            func.count().label("n"),
        )
        .where(Event.project_id == project.id, Event.ts >= since)
        .group_by(Event.actor_user_id, Event.actor_agent_id)
    ).all()
    if not rows:
        return []
    last_events = {
        e.seq: e
        for e in db.scalars(
            select(Event).where(
                Event.project_id == project.id, Event.seq.in_([r.last_seq for r in rows])
            )
        )
    }
    user_ids = {r.actor_user_id for r in rows if r.actor_user_id}
    agent_ids = {r.actor_agent_id for r in rows if r.actor_agent_id}
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids)))}
    agents = {a.id: a for a in db.scalars(select(Agent).where(Agent.id.in_(agent_ids)))}
    out: list[ActiveActor] = []
    for r in rows:
        ev = last_events.get(r.last_seq)
        if ev is None:
            continue
        actor = actor_dict(users.get(r.actor_user_id or ""), agents.get(r.actor_agent_id or ""))
        if actor["user"] is None and actor["agent"] is None:
            continue
        out.append(
            ActiveActor(
                actor=ActorOut.model_validate(actor),
                last_seen=_aware(ev.ts),
                events=int(r.n),
                last_summary=ev.summary,
                last_url=_event_url(db, project, ev),
            )
        )
    out.sort(key=lambda a: a.last_seen, reverse=True)
    return out


def _event_url(db: Session, project: Project, ev: Event) -> str:
    kind = REGISTRY.get(ev.entity_type)
    if kind is None:
        return f"/p/{project.slug}"
    row = db.get(kind.model, ev.entity_id)
    if row is None:
        return f"/p/{project.slug}/timeline"
    return entity_url(db, project.slug, ev.entity_type, row)


# --------------------------------------------------------------------------- endpoint


@router.get("", response_model=OverviewOut)
def get_overview(
    slug: str,
    active_minutes: int = Query(15, ge=1, le=1440, description="window for 'active now'"),
    limit: int = Query(6, ge=1, le=50, description="max items in each list"),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> OverviewOut:
    """Project dashboard: start here, progress by stage, issues, tasks, latest work, who is active."""
    project = require_project_role(db, slug, actor, "viewer", section="home")
    last_event_at = db.scalar(select(func.max(Event.ts)).where(Event.project_id == project.id))
    vis = visibility_for(db, project, actor)
    if not vis.full:
        return _guest_overview(db, project, vis, active_minutes, limit, last_event_at)
    return OverviewOut(
        project_id=project.id,
        slug=project.slug,
        start_here=project.start_here or "",
        counts=_counts(db, project.id),
        stages=_stages(db, project.id),
        issues=_issues(db, project, limit),
        tasks=_tasks(db, project, limit),
        latest_steps=_steps(db, project, limit),
        recent_decisions=_decisions(db, project, limit),
        suggestions=_suggestions(db, project, limit),
        active_now=_active_now(db, project, active_minutes),
        active_minutes=active_minutes,
        last_event_at=_aware(last_event_at) if last_event_at else None,
        generated_at=utcnow(),
    )


def _guest_overview(
    db: Session,
    project: Project,
    vis: Any,
    active_minutes: int,
    limit: int,
    last_event_at: datetime | None,
) -> OverviewOut:
    """The overview for a guest (module L): only the blocks of sections they may see in full.
    Counts and stage progress are hidden; "active now" is left out."""
    issues = _issues(db, project, limit)
    if not vis.section("issues"):
        issues = IssuesBlock.model_validate(
            {**issues.model_dump(), **_empty_like(issues.model_dump())}
        )
    tasks = _tasks(db, project, limit)
    if not vis.section("tasks"):
        tasks = TasksBlock.model_validate({**tasks.model_dump(), **_empty_like(tasks.model_dump())})
    suggestions = _suggestions(db, project, limit)
    if not vis.section("literature"):
        suggestions = SuggestionsBlock(pending_total=0, items=[])
    counts = _counts(db, project.id)
    counts = Counts.model_validate(_empty_like(counts.model_dump()))
    return OverviewOut(
        project_id=project.id,
        slug=project.slug,
        start_here=project.start_here or "",
        counts=counts,
        stages=[],
        issues=issues,
        tasks=tasks,
        latest_steps=_steps(db, project, limit) if vis.section("steps") else [],
        recent_decisions=_decisions(db, project, limit) if vis.section("decisions") else [],
        suggestions=suggestions,
        active_now=[],
        active_minutes=active_minutes,
        last_event_at=None,
        generated_at=utcnow(),
    )


def _empty_like(data: dict[str, Any]) -> dict[str, Any]:
    """Zero every number, empty every list and dict (same shape)."""
    out: dict[str, Any] = {}
    for k, v in data.items():
        if isinstance(v, bool):
            out[k] = v
        elif isinstance(v, int | float):
            out[k] = 0
        elif isinstance(v, list):
            out[k] = []
        elif isinstance(v, dict):
            out[k] = _empty_like(v)
        else:
            out[k] = v
    return out
