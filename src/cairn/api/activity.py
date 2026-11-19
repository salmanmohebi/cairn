"""Module B (log): timeline and live activity. Prefix: /api/projects/{slug}.

Routes:
  GET /timeline          events + steps, newest first, grouped by day (UTC, or ?utc_offset_min=).
                         Filters: stage, actor, actor_kind (user|agent), kind (prefixes, "step"
                         = step cards), q, since, until; paging with ?before=<ts>&limit=.
                         ?step_status=failed,abandoned shows only step cards with those
                         statuses (no events), e.g. "what did not work".
  GET /timeline/stages   stage swimlanes of the lifecycle (data -> ... -> release):
                         counts per stage and per time bucket (?bucket=day|week|month).
  GET /activity          recent events with entity titles + who was active in the last minutes.
  GET /activity/stream   Server-Sent Events: one `event` message per new project event.
                         Starts after ?after_seq= or the Last-Event-ID header (else "now").
                         Sends a keep-alive comment every 15 s. Ends after ?max_s= seconds
                         (default 600); browsers reconnect by themselves with Last-Event-ID.

Steps are shown as step cards at their own time (started_at, else created_at); the
"step.logged" / "step.started" events are left out because the step card shows the same thing.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from typing import Any, get_args

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from cairn.api.steps import duration_s, infos, parse_dt, split_csv
from cairn.db import SessionLocal, utcnow
from cairn.enums import STAGES, StepStatus
from cairn.models.core import ApiToken, Event, Project
from cairn.models.log import Step
from cairn.permissions import (
    GuestScope,
    ProjectContext,
    Visibility,
    guest_scope,
    project_dep,
    visibility_for,
)
from cairn.schemas.core import ActorOut, EntityInfoOut, EventOut
from cairn.schemas.log import (
    ActiveActor,
    ActivityItem,
    ActivityOut,
    LifecycleOut,
    StageLane,
    StepBrief,
    TimelineDay,
    TimelineItem,
    TimelineOut,
)

STEP_STATUSES = set(get_args(StepStatus))

router = APIRouter(tags=["log"])

HIDDEN_STEP_KINDS = ("step.logged", "step.started")
# Noisy events left out of the timeline unless asked for by kind (each sticky-note drag is one).
NOISY_KINDS = ("note.moved",)
POLL_SECONDS = 1.5  # how often the stream looks for new events
PING_SECONDS = 15.0  # keep-alive comment interval
RECHECK_SECONDS = 30.0  # how often the stream re-checks that the viewer may still see the project
MAX_LIFECYCLE_ROWS = 50_000


# --------------------------------------------------------------------------- helpers


def step_brief(s: Step) -> StepBrief:
    return StepBrief(
        id=s.id,
        title=s.title,
        stage=s.stage,
        status=s.status,
        why=s.why,
        command=s.command,
        source=s.source,
        exit_code=s.exit_code,
        started_at=s.started_at,
        ended_at=s.ended_at,
        duration_s=duration_s(s.started_at, s.ended_at),
    )


def _step_when(s: Step) -> datetime:
    return s.started_at or s.created_at


def _kinds_filter(kinds: list[str]) -> tuple[Any, bool]:
    """(SQL condition on Event.kind or None, include step cards?)."""
    if not kinds:
        return None, True
    include_steps = any(
        k in ("step", "step.", "step.*", "step.logged", "step.started") for k in kinds
    )
    conds = []
    for k in kinds:
        k = k.rstrip("*")
        if k == "step":
            k = "step."
        conds.append(Event.kind.startswith(k) if k.endswith(".") else Event.kind == k)
    return or_(*conds), include_steps


def _entities_for_events(
    db: Session, project: Project, events: list[Event]
) -> dict[tuple[str, str], EntityInfoOut]:
    return infos(db, project, [(e.entity_type, e.entity_id) for e in events])


# --------------------------------------------------------------------------- timeline


@router.get("/timeline", response_model=TimelineOut)
def timeline(
    stage: str | None = Query(None, description="comma-separated stages"),
    kind: str | None = Query(
        None, description="kind prefixes, comma-separated; 'step' = step cards"
    ),
    actor_id: str | None = Query(None, alias="actor", description="user id or agent id"),
    actor_kind: str | None = Query(None, pattern="^(user|agent)$"),
    step_status: str | None = Query(
        None, description="comma-separated step statuses; only step cards with them, no events"
    ),
    q: str | None = None,
    since: str | None = None,
    until: str | None = None,
    before: str | None = Query(None, description="cursor: only items older than this time"),
    limit: int = Query(100, ge=1, le=500),
    utc_offset_min: int = Query(
        0, ge=-14 * 60, le=14 * 60, description="group days in this time zone (minutes east of UTC)"
    ),
    ctx: ProjectContext = Depends(project_dep("viewer", "project")),
) -> TimelineOut:
    db, project = ctx.db, ctx.project
    stages = split_csv(stage)
    kind_cond, include_steps = _kinds_filter(split_csv(kind))
    step_statuses = split_csv(step_status)
    if bad := [s for s in step_statuses if s not in STEP_STATUSES]:
        raise HTTPException(422, f"Unknown step status: {', '.join(bad)}")
    since_dt, until_dt = parse_dt(since, "since"), parse_dt(until, "until")
    before_dt = parse_dt(before, "before")
    upper = min((d for d in (until_dt, before_dt) if d is not None), default=None)

    ev = select(Event).where(Event.project_id == project.id, Event.kind.not_in(HIDDEN_STEP_KINDS))
    if kind_cond is not None:
        ev = ev.where(kind_cond)
    else:
        ev = ev.where(Event.kind.not_in(NOISY_KINDS))
    if stages:
        ev = ev.where(Event.stage.in_(stages))
    if actor_id:
        ev = ev.where(or_(Event.actor_user_id == actor_id, Event.actor_agent_id == actor_id))
    if actor_kind == "agent":
        ev = ev.where(Event.actor_agent_id.is_not(None))
    elif actor_kind == "user":
        ev = ev.where(Event.actor_agent_id.is_(None))
    if q:
        ev = ev.where(Event.summary.ilike(f"%{q.strip()}%"))
    if since_dt is not None:
        ev = ev.where(Event.ts >= since_dt)
    if upper is not None:
        ev = ev.where(Event.ts < upper)
    events: list[Event] = []
    if not step_statuses:
        events = list(db.scalars(ev.order_by(Event.ts.desc(), Event.seq.desc()).limit(limit + 1)))

    steps: list[Step] = []
    if include_steps or step_statuses:
        when = func.coalesce(Step.started_at, Step.created_at)
        st = select(Step).where(Step.project_id == project.id)
        if stages:
            st = st.where(Step.stage.in_(stages))
        if step_statuses:
            st = st.where(Step.status.in_(step_statuses))
        if actor_id:
            st = st.where(
                or_(Step.created_by_user_id == actor_id, Step.created_by_agent_id == actor_id)
            )
        if actor_kind == "agent":
            st = st.where(Step.created_by_agent_id.is_not(None))
        elif actor_kind == "user":
            st = st.where(Step.created_by_agent_id.is_(None))
        if q:
            like = f"%{q.strip()}%"
            st = st.where(
                or_(Step.title.ilike(like), Step.why.ilike(like), Step.command.ilike(like))
            )
        # compare on the two columns (SQLite stores naive UTC strings; coalesce keeps that format)
        if since_dt is not None:
            st = st.where(
                or_(
                    Step.started_at >= since_dt,
                    and_(Step.started_at.is_(None), Step.created_at >= since_dt),
                )
            )
        if upper is not None:
            st = st.where(
                or_(
                    Step.started_at < upper,
                    and_(Step.started_at.is_(None), Step.created_at < upper),
                )
            )
        steps = list(db.scalars(st.order_by(when.desc(), Step.id.desc()).limit(limit + 1)))

    vis = visibility_for(db, project, ctx.actor)
    if not vis.full:  # guests (module L): only what they may see
        events = [e for e in events if vis.event(e)]
        steps = [s for s in steps if vis.allows("step", s.id)]
    merged: list[tuple[datetime, int, Any]] = [(e.ts, 0, e) for e in events]
    merged += [(_step_when(s), 1, s) for s in steps]
    merged.sort(key=lambda t: (t[0], -t[1]), reverse=True)
    has_more = len(merged) > limit
    merged = merged[:limit]

    info = _entities_for_events(db, project, [m[2] for m in merged if m[1] == 0])
    step_info = infos(db, project, [("step", m[2].id) for m in merged if m[1] == 1])
    days: dict[str, list[TimelineItem]] = {}
    for ts, is_step, row in merged:
        if is_step:
            item = TimelineItem(
                kind="step",
                ts=ts,
                stage=row.stage,
                actor=ActorOut.model_validate(row.created_by),
                summary=row.title,
                entity=step_info.get(("step", row.id)),
                step=step_brief(row),
            )
        else:
            item = TimelineItem(
                kind=row.kind,
                ts=ts,
                stage=row.stage,
                actor=ActorOut.model_validate(row.actor),
                summary=row.summary,
                entity=info.get((row.entity_type, row.entity_id)),
                event=EventOut.model_validate(row),
            )
        local_day = (ts.astimezone(UTC) + timedelta(minutes=utc_offset_min)).date()
        days.setdefault(local_day.isoformat(), []).append(item)
    return TimelineOut(
        days=[TimelineDay(date=d, items=items) for d, items in days.items()],
        count=len(merged),
        next_before=merged[-1][0] if has_more and merged else None,
    )


# --------------------------------------------------------------------------- lifecycle swimlanes


def _bucket_start(d: date, bucket: str) -> date:
    if bucket == "day":
        return d
    if bucket == "month":
        return d.replace(day=1)
    return d - timedelta(days=d.weekday())  # week starts on Monday


def _next_bucket(d: date, bucket: str) -> date:
    if bucket == "day":
        return d + timedelta(days=1)
    if bucket == "month":
        return (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return d + timedelta(days=7)


@router.get("/timeline/stages", response_model=LifecycleOut)
def lifecycle(
    bucket: str = Query("week", pattern="^(day|week|month)$"),
    actor_kind: str | None = Query(None, pattern="^(user|agent)$"),
    ctx: ProjectContext = Depends(project_dep("viewer", "project")),
) -> LifecycleOut:
    db, project = ctx.db, ctx.project
    ev = select(Event.ts, Event.stage).where(
        Event.project_id == project.id,
        Event.stage.is_not(None),
        Event.kind.not_in(HIDDEN_STEP_KINDS),
        Event.entity_type != "step",
    )
    st = select(Step).where(Step.project_id == project.id)
    if actor_kind == "agent":
        ev = ev.where(Event.actor_agent_id.is_not(None))
        st = st.where(Step.created_by_agent_id.is_not(None))
    elif actor_kind == "user":
        ev = ev.where(Event.actor_agent_id.is_(None))
        st = st.where(Step.created_by_agent_id.is_(None))
    ev_rows = db.execute(ev.order_by(Event.ts.desc()).limit(MAX_LIFECYCLE_ROWS)).all()
    steps = list(db.scalars(st.limit(MAX_LIFECYCLE_ROWS)))
    vis = visibility_for(db, project, ctx.actor)
    if not vis.full:  # guests (module L): count only what they may see
        guest_ev = ev.add_columns(Event.entity_type, Event.entity_id)
        ev_rows = [
            (r[0], r[1])
            for r in db.execute(guest_ev.order_by(Event.ts.desc()).limit(MAX_LIFECYCLE_ROWS))
            if r[2] != "project" and vis.allows(r[2], r[3])
        ]
        steps = [s for s in steps if vis.allows("step", s.id)]

    points: list[tuple[str, datetime]] = [(s, ts) for ts, s in ev_rows if s in STAGES]
    points += [(s.stage, _step_when(s)) for s in steps if s.stage in STAGES]
    buckets: list[date] = []
    if points:
        lo = _bucket_start(min(p[1] for p in points).astimezone(UTC).date(), bucket)
        hi = _bucket_start(max(p[1] for p in points).astimezone(UTC).date(), bucket)
        d = lo
        while d <= hi and len(buckets) < 400:
            buckets.append(d)
            d = _next_bucket(d, bucket)
        if buckets and buckets[-1] < hi:  # too many buckets: keep the most recent ones
            buckets = []
            d = hi
            while len(buckets) < 400:
                buckets.insert(0, d)
                d = _bucket_start(d - timedelta(days=1), bucket)
    index = {b: i for i, b in enumerate(buckets)}

    lanes: dict[str, StageLane] = {
        s: StageLane(
            stage=s,
            steps=0,
            events=0,
            done=0,
            running=0,
            failed=0,
            first=None,
            last=None,
            counts=[0] * len(buckets),
            recent=[],
        )
        for s in STAGES
    }

    def touch(lane: StageLane, ts: datetime) -> None:
        lane.first = ts if lane.first is None or ts < lane.first else lane.first
        lane.last = ts if lane.last is None or ts > lane.last else lane.last
        i = index.get(_bucket_start(ts.astimezone(UTC).date(), bucket))
        if i is not None:
            lane.counts[i] += 1

    for ts, s in ev_rows:
        if s in lanes:
            lanes[s].events += 1
            touch(lanes[s], ts)
    for s in sorted(steps, key=_step_when, reverse=True):
        lane = lanes.get(s.stage)
        if lane is None:
            continue
        lane.steps += 1
        if s.status == "done":
            lane.done += 1
        elif s.status == "running":
            lane.running += 1
        elif s.status == "failed":
            lane.failed += 1
        touch(lane, _step_when(s))
        if len(lane.recent) < 5:
            lane.recent.append(step_brief(s))
    return LifecycleOut(
        bucket=bucket, buckets=[b.isoformat() for b in buckets], lanes=[lanes[s] for s in STAGES]
    )


# --------------------------------------------------------------------------- activity


def activity_items(db: Session, project: Project, events: list[Event]) -> list[ActivityItem]:
    info = _entities_for_events(db, project, events)
    return [
        ActivityItem(
            event=EventOut.model_validate(e), entity=info.get((e.entity_type, e.entity_id))
        )
        for e in events
    ]


@router.get("/activity", response_model=ActivityOut)
def activity(
    limit: int = Query(50, ge=1, le=200),
    minutes: int = Query(30, ge=1, le=24 * 60, description="'active now' window"),
    actor_kind: str | None = Query(None, pattern="^(user|agent)$"),
    ctx: ProjectContext = Depends(project_dep("viewer", "project")),
) -> ActivityOut:
    db, project = ctx.db, ctx.project
    stmt = select(Event).where(Event.project_id == project.id)
    if actor_kind == "agent":
        stmt = stmt.where(Event.actor_agent_id.is_not(None))
    elif actor_kind == "user":
        stmt = stmt.where(Event.actor_agent_id.is_(None))
    vis = visibility_for(db, project, ctx.actor)
    if vis.full:
        events = list(db.scalars(stmt.order_by(Event.seq.desc()).limit(limit)))
    else:  # guests (module L): only events about what they may see
        scan = db.scalars(stmt.order_by(Event.seq.desc()).limit(GUEST_SCAN))
        events = [e for e in scan if vis.event(e)][:limit]
    last_seq = db.scalar(select(func.max(Event.seq)).where(Event.project_id == project.id)) or 0

    window = list(
        db.scalars(
            select(Event)
            .where(
                Event.project_id == project.id, Event.ts >= utcnow() - timedelta(minutes=minutes)
            )
            .order_by(Event.seq.desc())
            .limit(2000)
        )
    )
    active: dict[tuple[str | None, str | None], ActiveActor] = {}
    if not vis.full:
        window = [e for e in window if vis.event(e)]
    for e in window:
        if e.actor_user_id is None and e.actor_agent_id is None:
            continue
        key = (e.actor_user_id, e.actor_agent_id)
        if key not in active:
            active[key] = ActiveActor(
                actor=ActorOut.model_validate(e.actor),
                last_ts=e.ts,
                count=0,
                last_summary=e.summary,
            )
        active[key].count += 1
    return ActivityOut(
        items=activity_items(db, project, events),
        active=sorted(active.values(), key=lambda a: a.last_ts, reverse=True),
        last_seq=last_seq,
    )


# --------------------------------------------------------------------------- SSE stream


def _still_allowed(project_id: str, user_id: str | None, token_id: str | None) -> bool:
    """Re-check access while a stream is open (membership removed, project made private, token
    revoked or expired, account disabled). Uses the same rule as every read: permissions.can()."""
    from cairn.auth import FULL_SCOPES, Actor, token_usable
    from cairn.models.core import User
    from cairn.permissions import PROJECT_WIDE, can

    with SessionLocal() as db:
        project = db.get(Project, project_id)
        if project is None:
            return False
        actor = Actor(user=None)
        if token_id is not None:
            tok = db.get(ApiToken, token_id)
            if tok is None or not token_usable(tok):
                return False
            actor = Actor(
                user=tok.user, agent=tok.agent, scopes=frozenset(tok.scopes or ["read"]), token=tok
            )
        elif user_id is not None:
            user = db.get(User, user_id)
            if user is None or user.disabled_at is not None:
                return False
            actor = Actor(user=user, scopes=FULL_SCOPES)
        return can(actor, project, "read", PROJECT_WIDE, db=db)


GUEST_SCAN = 2000  # guests: events looked at per request (filtered in Python)


def _poll(
    project_id: str, after_seq: int, limit: int = 100, scope: GuestScope | None = None
) -> tuple[list[dict[str, Any]], int]:
    """New events after `after_seq` as JSON-ready dicts (with entity info), and the new last seq.
    `scope`: a guest's scope (module L); only events about what they may see are sent."""
    with SessionLocal() as db:
        project = db.get(Project, project_id)
        if project is None:
            return [], after_seq
        events = list(
            db.scalars(
                select(Event)
                .where(Event.project_id == project_id, Event.seq > after_seq)
                .order_by(Event.seq)
                .limit(limit)
            )
        )
        if not events:
            return [], after_seq
        last = events[-1].seq
        if scope is not None:
            vis = Visibility(db, project, scope)
            events = [e for e in events if vis.event(e)]
        items = activity_items(db, project, events)
        return [i.model_dump(mode="json") for i in items], last


def _sse(
    data: dict[str, Any] | None = None,
    *,
    event: str | None = None,
    id: int | None = None,
    comment: str | None = None,
) -> str:
    if comment is not None:
        return f": {comment}\n\n"
    lines = []
    if id is not None:
        lines.append(f"id: {id}")
    if event:
        lines.append(f"event: {event}")
    lines.append("data: " + json.dumps(data, separators=(",", ":"), default=str))
    return "\n".join(lines) + "\n\n"


# At most this many open live streams per person (or per IP for visitors), PLAN A6.
MAX_STREAMS = 5


def _stream_counts(request: Request) -> dict[str, int]:
    counts = getattr(request.app.state, "open_streams", None)
    if counts is None:
        counts = request.app.state.open_streams = {}
    return counts


@router.get("/activity/stream")
async def activity_stream(
    request: Request,
    after_seq: int | None = Query(None, ge=0, description="send events with seq > after_seq"),
    max_s: float = Query(
        600, ge=0.5, le=3600, description="close the stream after this many seconds"
    ),
    last_event_id: str | None = Header(None, alias="Last-Event-ID"),
    ctx: ProjectContext = Depends(project_dep("viewer", "project")),
) -> StreamingResponse:
    """Live feed of new events (Server-Sent Events). Same read rules as the rest of the project.
    At most MAX_STREAMS open streams per person (or IP); more get 429."""
    db, project, actor = ctx.db, ctx.project, ctx.actor
    counts = _stream_counts(request)
    ip = request.client.host if request.client else "unknown"
    stream_key = f"u:{actor.user_id}" if actor.user_id else f"ip:{ip}"
    if counts.get(stream_key, 0) >= MAX_STREAMS:
        raise HTTPException(
            429, "Too many live views are open. Close some tabs and try again in a minute."
        )
    # On an automatic browser reconnect the URL still has the first after_seq, and the
    # Last-Event-ID header has the last event the browser got: use the later one.
    resume = int(last_event_id) if last_event_id and last_event_id.isdigit() else None
    seqs = [s for s in (after_seq, resume) if s is not None]
    start = max(seqs) if seqs else None
    if start is None:
        start = db.scalar(select(func.max(Event.seq)).where(Event.project_id == project.id)) or 0
    project_id, user_id = project.id, actor.user_id
    token_id = actor.token.id if actor.token is not None else None
    scope = guest_scope(db, project, actor)  # guests: filter the stream (module L)
    db.close()  # do not hold the request session open while streaming

    async def gen() -> AsyncIterator[str]:
        counts[stream_key] = counts.get(stream_key, 0) + 1
        try:
            async for chunk in _events():
                yield chunk
        finally:
            left = counts.get(stream_key, 1) - 1
            if left > 0:
                counts[stream_key] = left
            else:
                counts.pop(stream_key, None)

    async def _events() -> AsyncIterator[str]:
        seq = start
        t0 = last_ping = last_check = time.monotonic()
        yield "retry: 3000\n\n"
        yield _sse({"last_seq": seq}, event="hello", id=seq)
        while True:
            now = time.monotonic()
            if now - t0 >= max_s:
                yield _sse({"reason": "timeout"}, event="bye")
                return
            if await request.is_disconnected():
                return
            if now - last_check >= RECHECK_SECONDS:
                last_check = now
                if not await run_in_threadpool(_still_allowed, project_id, user_id, token_id):
                    yield _sse({"reason": "forbidden"}, event="bye")
                    return
            items, new_seq = await run_in_threadpool(_poll, project_id, seq, 100, scope)
            for item in items:
                yield _sse(item, event="event", id=item["event"]["seq"])
            seq = new_seq
            if now - last_ping >= PING_SECONDS:
                last_ping = now
                yield _sse(comment="ping")
            await asyncio.sleep(min(POLL_SECONDS, max(0.05, max_s - (time.monotonic() - t0))))

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
