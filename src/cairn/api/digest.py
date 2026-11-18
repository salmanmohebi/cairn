"""Module O2: weekly digest "This week" (SPEC-V2 O). Prefix: /api/projects/{slug}/digest

Routes:
  GET  ""               the digest of a date range (default: the last 7 days up to today)
                        ?since=YYYY-MM-DD&until=YYYY-MM-DD (both inclusive) or ?days=N
  GET  "/markdown"      the same digest as Markdown (text/markdown)
  POST "/doc"           save the digest (or an agent's narrative `body`) as a new doc
  GET  "/subscription"  {email_enabled, subscribed}: the weekly e-mail opt-in of the current member
  PUT  "/subscription"  {subscribed: bool}

The digest is made only from the event log (and the current titles of the things the events are
about), so the same range always gives the same digest. Each item is filtered with
permissions.can(), so a guest sees only the parts shared with them.

Weekly e-mail: off by default. When CAIRN_SMTP_HOST is set and background jobs are on,
`scheduler` sends each member who opted in (Membership.prefs["digest_email"]) the digest of the
last 7 days, once a week (Mondays from 07:00 UTC). `send_weekly_digests(now)` does one round
(tests call it with a fake `send_email`).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import smtplib
from collections import defaultdict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, time, timedelta
from email.message import EmailMessage
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn import entities
from cairn.auth import FULL_SCOPES, Actor
from cairn.config import Settings, get_settings, public_base_url
from cairn.db import session_scope, utcnow
from cairn.models.core import Agent, Event, Membership, Project, User
from cairn.models.log import Step
from cairn.models.submissions import Submission
from cairn.models.tasks import Task
from cairn.permissions import (
    ProjectContext,
    can,
    project_dep,
    project_role,
    require_project_role,
    section_for_entity,
)

router = APIRouter(tags=["digest"])
log = logging.getLogger(__name__)

MAX_DAYS = 366
DEADLINE_DAYS = 14  # "upcoming" = due within two weeks after the range
MAX_ITEMS = 50  # per list
STEPS_PER_STAGE = 5  # example steps shown per stage
STAGE_ORDER = (
    "data", "design", "code", "train", "eval", "write", "submit", "review", "release", "other"
)  # fmt: skip
CLOSED_SUBMISSIONS = frozenset({"accepted", "rejected", "withdrawn", "published", "camera_ready"})
# event entity type -> the "who did what" bucket
ACTIVITY_BUCKETS: dict[str, str] = {
    "step": "steps",
    "run": "runs",
    "finding": "results",
    "decision": "decisions",
    "issue": "issues",
    "idea": "ideas",
    "board": "ideas",
    "note": "ideas",
    "task": "tasks",
    "comment": "comments",
    "post": "comments",
    "thread": "comments",
    "doc": "docs",
    "meeting": "docs",
    "paper": "papers",
    "suggestion": "papers",
    "submission": "submissions",
    "review_point": "submissions",
    "chapter": "story",
    "repo": "repos",
    "github_issue": "repos",
}
BUCKET_LABELS: dict[str, tuple[str, str]] = {
    "steps": ("step", "steps"),
    "runs": ("run", "runs"),
    "results": ("result", "results"),
    "decisions": ("decision", "decisions"),
    "issues": ("issue change", "issue changes"),
    "ideas": ("idea change", "idea changes"),
    "tasks": ("task change", "task changes"),
    "comments": ("comment or post", "comments and posts"),
    "docs": ("doc or meeting edit", "doc and meeting edits"),
    "papers": ("paper change", "paper changes"),
    "submissions": ("submission change", "submission changes"),
    "story": ("story change", "story changes"),
    "repos": ("repo change", "repo changes"),
    "other": ("other change", "other changes"),
}
BUCKET_ORDER = tuple(BUCKET_LABELS)


# --------------------------------------------------------------------------- schemas


class DigestActor(BaseModel):
    user: dict[str, Any] | None = None
    agent: dict[str, Any] | None = None


class DigestItem(BaseModel):
    type: str
    id: str
    title: str
    url: str
    status: str | None = None
    number: int | None = None
    stage: str | None = None
    ts: datetime | None = None
    by: str = ""  # "Ana" or "claude-code (for Ana)"
    actor: DigestActor = DigestActor()


class StageSteps(BaseModel):
    stage: str
    count: int
    failed: int
    steps: list[DigestItem]


class PersonActivity(BaseModel):
    name: str
    is_agent: bool
    actor: DigestActor
    total: int
    counts: dict[str, int]
    summary: str


class Deadline(BaseModel):
    type: str  # task | submission
    id: str
    title: str
    url: str
    date: date
    days_left: int
    status: str
    who: str = ""


class DigestCounts(BaseModel):
    events: int = 0
    results: int = 0
    decisions: int = 0
    issues_opened: int = 0
    issues_fixed: int = 0
    ideas: int = 0
    steps: int = 0
    people: int = 0
    agents: int = 0


class DigestOut(BaseModel):
    project: dict[str, str]
    since: date
    until: date
    days: int
    counts: DigestCounts
    summary: str
    results: list[DigestItem]
    decisions: list[DigestItem]
    issues_opened: list[DigestItem]
    issues_fixed: list[DigestItem]
    ideas: list[DigestItem]
    submissions: list[DigestItem]
    steps_by_stage: list[StageSteps]
    people: list[PersonActivity]
    deadlines: list[Deadline]
    empty: bool


class SaveDigestIn(BaseModel):
    since: date | None = None
    until: date | None = None
    title: str | None = Field(None, max_length=300)
    # a narrative written by a person or an agent; empty = the generated Markdown digest
    body: str | None = Field(None, max_length=200000)


class SubscriptionIn(BaseModel):
    subscribed: bool


class SubscriptionOut(BaseModel):
    email_enabled: bool
    subscribed: bool


# --------------------------------------------------------------------------- range


def resolve_range(
    since: date | None, until: date | None, days: int | None = None, today: date | None = None
) -> tuple[date, date]:
    """(since, until), both inclusive. Default: the 7 days up to today."""
    today = today or utcnow().date()
    span = timedelta(days=(days or 7) - 1)
    if since is not None and until is None:
        until = since + span if days else today
    elif until is None:
        until = today
    if since is None:
        since = until - span
    if since > until:
        raise HTTPException(422, "The start date must be before the end date")
    if (until - since).days + 1 > MAX_DAYS:
        raise HTTPException(422, f"The range can be at most {MAX_DAYS} days")
    return since, until


def _bounds(since: date, until: date) -> tuple[datetime, datetime]:
    start = datetime.combine(since, time.min, tzinfo=UTC)
    end = datetime.combine(until + timedelta(days=1), time.min, tzinfo=UTC)
    return start, end


# --------------------------------------------------------------------------- build


def _actor_name(user: User | None, agent: Agent | None) -> str:
    if user is None and agent is None:
        return "Cairn"
    if agent is not None:
        return f"{agent.name} (for {user.name if user else 'someone'})"
    return user.name if user else "someone"


def _actor_of(ev: Event) -> DigestActor:
    return DigestActor(**ev.actor) if ev.actor else DigestActor()


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def build_digest(
    db: Session,
    project: Project,
    actor: Actor,
    since: date,
    until: date,
    *,
    today: date | None = None,
) -> DigestOut:
    """The digest of `project` from `since` to `until` (inclusive), as `actor` may see it."""
    start, end = _bounds(since, until)
    events = list(
        db.scalars(
            select(Event)
            .where(Event.project_id == project.id, Event.ts >= start, Event.ts < end)
            .order_by(Event.ts, Event.seq)
        )
    )
    section_ok: dict[str, bool] = {}

    def visible(entity_type: str) -> bool:
        section = section_for_entity(entity_type)
        if section not in section_ok:
            section_ok[section] = can(actor, project, "read", section, db=db)
        return section_ok[section]

    events = [e for e in events if visible(e.entity_type)]

    # first event per (kind group, entity): the item, its time and who did it
    def pick(kinds: set[str], entity_type: str, where: Callable[[Event], bool] | None = None):
        seen: dict[str, Event] = {}
        for ev in events:
            if ev.kind in kinds and ev.entity_type == entity_type and ev.entity_id not in seen:
                if where is None or where(ev):
                    seen[ev.entity_id] = ev
        return seen

    groups = {
        "results": pick({"finding.created"}, "finding"),
        "decisions": pick({"decision.created", "decision.accepted"}, "decision"),
        "issues_opened": pick({"issue.opened"}, "issue"),
        "issues_fixed": pick({"issue.resolved"}, "issue"),
        "ideas": pick({"idea.created"}, "idea"),
        "submissions": pick({"submission.created", "submission.status_changed"}, "submission"),
    }
    step_events = pick({"step.logged", "step.started", "step.finished", "step.updated"}, "step")

    refs = [(t, i) for g, t in _GROUP_TYPES.items() for i in groups[g]]
    refs += [("step", i) for i in step_events]
    infos = entities.resolve_many(db, project, refs)

    def item(entity_type: str, ev: Event) -> DigestItem | None:
        info = infos.get((entity_type, ev.entity_id))
        if info is None:  # deleted since
            return None
        return DigestItem(
            type=entity_type,
            id=info.id,
            title=info.title,
            url=info.url,
            status=info.status,
            number=info.number,
            stage=info.stage or ev.stage,
            ts=ev.ts,
            by=_actor_name(ev.actor_user, ev.actor_agent),
            actor=_actor_of(ev),
        )

    lists: dict[str, list[DigestItem]] = {}
    for g, entity_type in _GROUP_TYPES.items():
        rows = [item(entity_type, ev) for ev in groups[g].values()]
        lists[g] = [r for r in rows if r is not None]

    # steps per stage (stage of the step row; the event stage when the row has none)
    step_rows = (
        {s.id: s for s in db.scalars(select(Step).where(Step.id.in_(list(step_events))))}
        if step_events
        else {}
    )
    by_stage: dict[str, list[tuple[DigestItem, Step]]] = defaultdict(list)
    for sid, ev in step_events.items():
        row = step_rows.get(sid)
        it = item("step", ev)
        if row is None or it is None:
            continue
        by_stage[row.stage or ev.stage or "other"].append((it, row))
    steps_by_stage = [
        StageSteps(
            stage=stage,
            count=len(by_stage[stage]),
            failed=sum(1 for _i, r in by_stage[stage] if r.status == "failed"),
            steps=[i for i, _r in by_stage[stage][:STEPS_PER_STAGE]],
        )
        for stage in sorted(by_stage, key=lambda s: _stage_rank(s))
    ]

    # who did what (people and agents), most active first
    acts: dict[tuple[str | None, str | None], dict[str, Any]] = {}
    for ev in events:
        if ev.actor_user_id is None and ev.actor_agent_id is None:
            continue
        key = (ev.actor_user_id, ev.actor_agent_id)
        a = acts.setdefault(
            key,
            {
                "name": _actor_name(ev.actor_user, ev.actor_agent),
                "is_agent": ev.actor_agent_id is not None,
                "actor": _actor_of(ev),
                "counts": defaultdict(int),
                "total": 0,
            },
        )
        bucket = _bucket(ev)
        if bucket is None:
            continue
        a["counts"][bucket] += 1
        a["total"] += 1
    people = []
    for a in acts.values():
        if not a["total"]:
            continue
        counts = {b: a["counts"][b] for b in BUCKET_ORDER if a["counts"].get(b)}
        summary = ", ".join(_plural(n, *BUCKET_LABELS[b]) for b, n in counts.items())
        people.append(
            PersonActivity(
                name=a["name"],
                is_agent=a["is_agent"],
                actor=a["actor"],
                total=a["total"],
                counts=counts,
                summary=summary,
            )
        )
    people.sort(key=lambda p: (-p.total, p.name.lower()))

    deadlines = upcoming_deadlines(db, project, actor, until, today=today, visible=visible)

    counts = DigestCounts(
        events=len(events),
        results=len(lists["results"]),
        decisions=len(lists["decisions"]),
        issues_opened=len(lists["issues_opened"]),
        issues_fixed=len(lists["issues_fixed"]),
        ideas=len(lists["ideas"]),
        steps=sum(s.count for s in steps_by_stage),
        people=sum(1 for p in people if not p.is_agent),
        agents=sum(1 for p in people if p.is_agent),
    )
    return DigestOut(
        project={"slug": project.slug, "name": project.name},
        since=since,
        until=until,
        days=(until - since).days + 1,
        counts=counts,
        summary=summary_line(counts),
        results=lists["results"][:MAX_ITEMS],
        decisions=lists["decisions"][:MAX_ITEMS],
        issues_opened=lists["issues_opened"][:MAX_ITEMS],
        issues_fixed=lists["issues_fixed"][:MAX_ITEMS],
        ideas=lists["ideas"][:MAX_ITEMS],
        submissions=lists["submissions"][:MAX_ITEMS],
        steps_by_stage=steps_by_stage,
        people=people,
        deadlines=deadlines,
        empty=counts.events == 0,
    )


_GROUP_TYPES = {
    "results": "finding",
    "decisions": "decision",
    "issues_opened": "issue",
    "issues_fixed": "issue",
    "ideas": "idea",
    "submissions": "submission",
}


def _stage_rank(stage: str) -> int:
    return STAGE_ORDER.index(stage) if stage in STAGE_ORDER else len(STAGE_ORDER)


def _bucket(ev: Event) -> str | None:
    if ev.entity_type in ("link", "share") or ev.kind == "project.created":
        return None  # links are part of the change that made them
    if ev.entity_type == "finding" and ev.kind != "finding.created":
        return "other"
    return ACTIVITY_BUCKETS.get(ev.entity_type, "other")


def summary_line(c: DigestCounts) -> str:
    if c.events == 0:
        return "Nothing happened in this period."
    parts = [
        _plural(c.results, "new result", "new results") if c.results else "",
        _plural(c.decisions, "decision", "decisions") if c.decisions else "",
        _plural(c.issues_opened, "issue opened", "issues opened") if c.issues_opened else "",
        _plural(c.issues_fixed, "issue closed", "issues closed") if c.issues_fixed else "",
        _plural(c.ideas, "new idea", "new ideas") if c.ideas else "",
        _plural(c.steps, "step", "steps") if c.steps else "",
    ]
    parts = [p for p in parts if p]
    who = []
    if c.people:
        who.append(_plural(c.people, "person", "people"))
    if c.agents:
        who.append(_plural(c.agents, "agent", "agents"))
    text = ", ".join(parts) if parts else _plural(c.events, "change", "changes")
    return f"{text[0].upper()}{text[1:]}" + (f", by {' and '.join(who)}." if who else ".")


def upcoming_deadlines(
    db: Session,
    project: Project,
    actor: Actor,
    until: date,
    *,
    today: date | None = None,
    visible: Callable[[str], bool] | None = None,
) -> list[Deadline]:
    """Open tasks and submissions due up to DEADLINE_DAYS after `until` (overdue ones too, up to
    30 days late). days_left counts from today (or `until` for a range in the past)."""
    ref = min(today or utcnow().date(), until)
    last = until + timedelta(days=DEADLINE_DAYS)
    first = ref - timedelta(days=30)
    out: list[Deadline] = []
    if visible is None or visible("task"):
        tasks = db.scalars(
            select(Task).where(
                Task.project_id == project.id,
                Task.due_date.is_not(None),
                Task.due_date <= last,
                Task.due_date >= first,
                Task.status != "done",
            )
        )
        for t in tasks:
            assert t.due_date is not None
            who = ""
            if t.assignee_user_id:
                u = db.get(User, t.assignee_user_id)
                who = u.name if u else ""
            out.append(
                Deadline(
                    type="task",
                    id=t.id,
                    title=f"#{t.number} {t.title}",
                    url=entities.entity_url(db, project.slug, "task", t),
                    date=t.due_date,
                    days_left=(t.due_date - ref).days,
                    status=t.status,
                    who=who,
                )
            )
    if visible is None or visible("submission"):
        subs = db.scalars(
            select(Submission).where(
                Submission.project_id == project.id,
                Submission.deadline.is_not(None),
                Submission.deadline <= last,
                Submission.deadline >= first,
                Submission.status.notin_(CLOSED_SUBMISSIONS),
            )
        )
        for s in subs:
            assert s.deadline is not None
            out.append(
                Deadline(
                    type="submission",
                    id=s.id,
                    title=f"{s.title}" + (f" ({s.venue})" if s.venue else ""),
                    url=entities.entity_url(db, project.slug, "submission", s),
                    date=s.deadline,
                    days_left=(s.deadline - ref).days,
                    status=s.status,
                )
            )
    out.sort(key=lambda d: (d.date, d.type, d.title))
    return out[:MAX_ITEMS]


# --------------------------------------------------------------------------- Markdown


def _when(days_left: int) -> str:
    if days_left < 0:
        return f"{_plural(-days_left, 'day', 'days')} late"
    if days_left == 0:
        return "today"
    if days_left == 1:
        return "tomorrow"
    return f"in {days_left} days"


def digest_markdown(d: DigestOut, *, base_url: str = "") -> str:
    """The digest as Markdown. Links are relative (inside Cairn) unless base_url is given."""

    def link(it: DigestItem | Deadline) -> str:
        title = it.title.replace("[", "(").replace("]", ")")
        return f"[{title}]({base_url}{it.url})"

    span = (
        d.since.isoformat()
        if d.since == d.until
        else f"{d.since.isoformat()} to {d.until.isoformat()}"
    )
    out = [f"# This week in {d.project['name']}", "", f"_{span}_", "", d.summary, ""]

    def section(title: str, items: list[DigestItem], status: bool = False) -> None:
        if not items:
            return
        out.extend([f"## {title}", ""])
        for it in items:
            extra = f" ({it.status.replace('_', ' ')})" if status and it.status else ""
            out.append(f"- {link(it)}{extra} — {it.by}")
        out.append("")

    section("New results", d.results)
    section("Decisions", d.decisions, status=True)
    section("Issues opened", d.issues_opened, status=True)
    section("Issues fixed or closed", d.issues_fixed, status=True)
    section("New ideas", d.ideas)
    section("Submissions", d.submissions, status=True)
    if d.steps_by_stage:
        out.extend(["## Steps by stage", ""])
        for s in d.steps_by_stage:
            failed = f", {s.failed} failed" if s.failed else ""
            out.append(f"- **{s.stage}**: {_plural(s.count, 'step', 'steps')}{failed}")
        out.append("")
    if d.people:
        out.extend(["## Who did what", ""])
        for p in d.people:
            out.append(f"- {p.name}: {p.summary}")
        out.append("")
    if d.deadlines:
        out.extend(["## Upcoming deadlines", ""])
        for dl in d.deadlines:
            kind = "Task" if dl.type == "task" else "Submission"
            who = f" — {dl.who}" if dl.who else ""
            out.append(f"- {dl.date.isoformat()} ({_when(dl.days_left)}): {kind} {link(dl)}{who}")
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


# --------------------------------------------------------------------------- routes


def _range_params(
    since: date | None = Query(None, description="first day (inclusive), YYYY-MM-DD"),
    until: date | None = Query(None, description="last day (inclusive), YYYY-MM-DD"),
    days: int | None = Query(None, ge=1, le=MAX_DAYS, description="length when one end is open"),
) -> tuple[date, date]:
    return resolve_range(since, until, days)


@router.get("", response_model=DigestOut)
def get_digest(
    rng: tuple[date, date] = Depends(_range_params),
    ctx: ProjectContext = Depends(project_dep("viewer", "home")),
) -> DigestOut:
    return build_digest(ctx.db, ctx.project, ctx.actor, *rng)


@router.get("/markdown", response_class=PlainTextResponse)
def get_digest_markdown(
    rng: tuple[date, date] = Depends(_range_params),
    ctx: ProjectContext = Depends(project_dep("viewer", "home")),
) -> PlainTextResponse:
    d = build_digest(ctx.db, ctx.project, ctx.actor, *rng)
    return PlainTextResponse(digest_markdown(d), media_type="text/markdown; charset=utf-8")


def save_digest_doc(
    db: Session,
    project: Project,
    actor: Actor,
    since: date,
    until: date,
    *,
    title: str | None = None,
    body: str | None = None,
) -> Any:
    """Create a report doc with the digest (or the given narrative). No permission check, no
    commit. Returns the Doc. A taken title gets " (2)", " (3)"..."""
    from cairn.api.docs import _title_taken, create_doc

    if not (body or "").strip():
        body = digest_markdown(build_digest(db, project, actor, since, until))
    span = since.isoformat() if since == until else f"{since.isoformat()} to {until.isoformat()}"
    base = " ".join((title or f"Digest {span}").split())[:280] or f"Digest {span}"
    final, n = base, 2
    while _title_taken(db, project.id, final):
        final, n = f"{base} ({n})", n + 1
    return create_doc(
        db,
        project,
        actor,
        title=final,
        body=body or "",
        kind="report",
        message=f"Digest {span}",
    )


@router.post("/doc", status_code=201)
def save_digest_route(
    data: SaveDigestIn,
    ctx: ProjectContext = Depends(project_dep("editor", "docs")),
) -> dict[str, Any]:
    since, until = resolve_range(data.since, data.until)
    doc = save_digest_doc(
        ctx.db, ctx.project, ctx.actor, since, until, title=data.title, body=data.body
    )
    ctx.db.commit()
    return {
        "id": doc.id,
        "title": doc.title,
        "slug": doc.slug,
        "url": entities.entity_url(ctx.db, ctx.project.slug, "doc", doc),
    }


def _membership(ctx: ProjectContext) -> Membership | None:
    if ctx.actor.user is None:
        return None
    return ctx.db.scalar(
        select(Membership).where(
            Membership.project_id == ctx.project.id, Membership.user_id == ctx.actor.user.id
        )
    )


@router.get("/subscription", response_model=SubscriptionOut)
def get_subscription(
    ctx: ProjectContext = Depends(project_dep("viewer", "home")),
) -> SubscriptionOut:
    m = _membership(ctx)
    return SubscriptionOut(
        email_enabled=get_settings().smtp_enabled,
        subscribed=bool(m and (m.prefs or {}).get("digest_email")),
    )


@router.put("/subscription", response_model=SubscriptionOut)
def set_subscription(
    data: SubscriptionIn,
    ctx: ProjectContext = Depends(project_dep("viewer", "home")),
) -> SubscriptionOut:
    if ctx.actor.is_anonymous:
        raise HTTPException(401, "Please log in first")
    if not ctx.actor.can_write:
        raise HTTPException(403, "This token is read-only")
    if ctx.actor.agent is not None:
        raise HTTPException(403, "Agents cannot change e-mail settings")
    m = _membership(ctx)
    if m is None:
        raise HTTPException(403, "Only project members can get the weekly e-mail")
    prefs = dict(m.prefs or {})
    prefs["digest_email"] = data.subscribed
    m.prefs = prefs
    ctx.db.commit()
    return SubscriptionOut(email_enabled=get_settings().smtp_enabled, subscribed=data.subscribed)


# --------------------------------------------------------------------------- weekly e-mail


def send_email(to: str, subject: str, text: str, settings: Settings | None = None) -> None:
    """Send one plain-text e-mail with the CAIRN_SMTP_* settings."""
    s = settings or get_settings()
    msg = EmailMessage()
    msg["From"] = s.smtp_from or s.smtp_user or "cairn@localhost"
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30) as smtp:
        if s.smtp_tls:
            smtp.starttls()
        if s.smtp_user:
            smtp.login(s.smtp_user, s.smtp_password)
        smtp.send_message(msg)


def _week_key(day: date) -> str:
    y, w, _ = day.isocalendar()
    return f"{y}-W{w:02d}"


def send_weekly_digests(
    now: datetime | None = None,
    *,
    settings: Settings | None = None,
    sender: Callable[[str, str, str], None] | None = None,
    force: bool = False,
) -> int:
    """Send the weekly digest e-mail to members who opted in. Returns how many were sent.

    Runs on Mondays from 07:00 UTC (or any time with force=True), once per member, project and
    ISO week. The digest covers the 7 days before `now`. Empty digests are not sent.
    """
    s = settings or get_settings()
    if not s.smtp_enabled:
        return 0
    now = now or utcnow()
    if not force and (now.weekday() != 0 or now.hour < 7):
        return 0
    week = _week_key(now.date())
    until = now.date() - timedelta(days=1)
    since = until - timedelta(days=6)
    base = public_base_url(s)
    send = sender or (lambda to, subject, text: send_email(to, subject, text, s))
    outbox: list[tuple[str, str, str, str]] = []  # (membership id, to, subject, text)
    with session_scope() as db:
        rows = db.execute(
            select(Membership, Project)
            .join(Project, Project.id == Membership.project_id)
            .where(Project.archived_at.is_(None))
            .order_by(Project.slug, Membership.created_at)
        ).all()
        for m, project in rows:
            prefs = m.prefs or {}
            if not prefs.get("digest_email") or prefs.get("digest_last_week") == week:
                continue
            user = db.get(User, m.user_id)
            if user is None or not user.email:
                continue
            actor = Actor(user=user, scopes=FULL_SCOPES)
            if project_role(db, project, actor) is None:
                continue
            d = build_digest(db, project, actor, since, until, today=now.date())
            if d.empty:
                continue
            text = digest_markdown(d, base_url=base)
            text += (
                f"\nYou get this e-mail because you asked for the weekly digest of "
                f"{project.name}. Turn it off on {base}/p/{project.slug}/digest\n"
            )
            outbox.append((m.id, user.email, f"This week in {project.name}", text))
    sent: list[str] = []
    for mid, to, subject, text in outbox:  # network outside any transaction
        try:
            send(to, subject, text)
            sent.append(mid)
        except Exception:  # noqa: BLE001 - one bad address must not stop the others
            log.exception("digest: could not send the weekly e-mail")
    if sent:
        with session_scope(write=True) as db:
            for mid in sent:
                m = db.get(Membership, mid)
                if m is not None:
                    m.prefs = {**(m.prefs or {}), "digest_last_week": week}
    return len(sent)


def digest_email_enabled(settings: Settings) -> bool:
    return bool(settings.background_jobs and settings.smtp_enabled)


async def _loop(settings: Settings, interval: float) -> None:
    await asyncio.sleep(60)
    while True:
        try:
            n = await asyncio.to_thread(send_weekly_digests, None, settings=settings)
            if n:
                log.info("digest: sent %d weekly e-mails", n)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("digest: weekly run failed")
        await asyncio.sleep(interval)


@asynccontextmanager
async def scheduler(settings: Settings) -> AsyncIterator[None]:
    """Weekly digest e-mails (CAIRN_SMTP_* set, members opted in, CAIRN_BACKGROUND_JOBS true).
    Run in the app lifespan. Checks once an hour; sends on Mondays (see send_weekly_digests)."""
    task = None
    if digest_email_enabled(settings):
        task = asyncio.get_running_loop().create_task(_loop(settings, 3600.0), name="cairn-digest")
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task


def check_access(db: Session, slug: str, actor: Actor) -> Project:
    """Project for the digest (MCP), same rule as the REST route."""
    return require_project_role(db, slug, actor, "viewer", section="home")
