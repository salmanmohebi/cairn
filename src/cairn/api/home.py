"""Home summary (PLAN C1): what the project Home page shows in its right column.

Prefix: /api/projects/{slug} (register in app.ROUTERS as ("cairn.api.home", "/api/projects/{slug}")).

GET  /home-summary              "Needs you", "Since your last visit", the first-run checklist,
                                and (pro round) Doing now, Waiting for you, tidy-up, first week.
POST /home-summary/seen         remember that I saw Home now (memberships.last_seen_at);
                                {all: true} = "Mark all seen" (empties "Since your last visit").
POST /home-summary/checklist    hide or show the first-run checklist again (owners and editors).
POST /home-summary/first-week   tick an item of my first-week list ({key}), or "dismissed".
GET  /doing                     Doing now: people and agents and what they work on right now.
GET  /waiting                   Waiting for you (D1) in this project.
POST /waiting/act               {ref, action}: accept / decline / share / discard (people only).
GET  /missing?ref=type:key      record health (P3) of one item, or of the project (no ref).
POST /task-agent-state/{key}    {state, note}: an agent says how its work on a task goes.
GET  /loose-ends, POST /loose-ends/ignore, GET /suspect, GET /for-against
                                graph Phase 2, in cairn.api.loose_ends (included at the end).

Pro round (lane 3): "Doing now" is live work only (open steps, running runs, agent activity in
the last 30 minutes, tasks in Doing with someone on them); an empty list hides the section.

"Since your last visit" stays the same during one visit: a visit ends after VISIT_GAP without a
"seen" call. The GET never writes (GET requests do not take the write gate); the page calls
POST /seen once after it has shown the summary.

The two writes use Core UPDATE statements on purpose: memberships and projects are mirrored to
project.md, and these two columns are not part of the file, so no file write is needed.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session

from cairn import notify
from cairn.auth import Actor, current_actor
from cairn.db import get_db, get_or_404, utcnow
from cairn.entities import entity_url
from cairn.enums import ROLE_RANK
from cairn.models.core import (
    Agent,
    ApiToken,
    Event,
    Follow,
    Link,
    MemberProgress,
    Membership,
    Notification,
    Project,
    actor_dict,
)
from cairn.models.data import Dataset, Issue
from cairn.models.log import Finding, Run, Step
from cairn.models.sharing import Invite
from cairn.models.tasks import Decision, Task
from cairn.permissions import membership_of, project_role, require_project_role, visibility_for
from cairn.record_health import ItemHealth, ProjectHealth, TidyItem
from cairn.waiting import ActIn, ActOut, WaitingItem

log = logging.getLogger(__name__)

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
    label: str = ""  # the short word before the line on Home ("Run failed", "Sweep done", ...)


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
    runs: list[HomeItem] = []  # unread "run failed" (M6)
    runs_total: int = 0
    total: int = 0


class SinceItem(BaseModel):
    kind: str  # result | decision | issue | idea | question
    title: str
    url: str
    by: dict[str, Any]
    at: datetime
    touches_you: bool = False
    why: str = ""  # "on data you use", "your item", "you follow it"


class SinceVisit(BaseModel):
    since: datetime | None
    first_visit: bool
    counts: dict[str, int]
    total: int
    by_people: int
    by_agents: int
    # pro round P2: "2 results, 1 decision, 1 data issue on data you use" and the items,
    # the ones that touch your work first
    summary: str = ""
    items: list[SinceItem] = []
    issues_on_your_data: int = 0


class DoingRow(BaseModel):
    kind: str  # step | run | task | session
    id: str
    who: dict[str, Any]  # {user, agent}: "claude-code (for Sara)"
    what: str
    url: str
    since: datetime | None
    state: str | None = None  # task: working | waiting | done | failed | quiet; run: lost
    state_label: str | None = None  # "Waiting for Lena", "No update for 7 days"
    state_person: str | None = None  # the user id the agent waits for ("Waiting for you")


class AgentState(BaseModel):
    state: str  # working | waiting | done | failed | quiet (working, but no update for days)
    label: str  # "Agent working", "Waiting for Lena", "No update for 7 days", ...
    since: datetime | None = None
    note: str = ""
    agent: dict[str, Any] | None = None
    # the person the agent acts for: the UI says "Waiting for you" only to this person
    person: dict[str, Any] | None = None


class DoingOut(BaseModel):
    items: list[DoingRow]
    total: int
    task_states: dict[str, AgentState] = {}  # task id -> agent state (open tasks with an agent)


class WaitingSummary(BaseModel):
    items: list[WaitingItem]
    total: int


class FirstWeekItem(BaseModel):
    key: str
    label: str
    done: bool
    url: str


class FirstWeek(BaseModel):
    show: bool
    items: list[FirstWeekItem]
    done: int
    total: int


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
    # pro round (lane 3)
    doing_now: DoingOut = DoingOut(items=[], total=0)
    waiting: WaitingSummary = WaitingSummary(items=[], total=0)
    tidy_up: list[TidyItem] = []
    first_week: FirstWeek = FirstWeek(show=False, items=[], done=0, total=0)


class SeenOut(BaseModel):
    last_seen_at: datetime


class SeenIn(BaseModel):
    all: bool = False  # "Mark all seen": "Since your last visit" starts again now


class FirstWeekIn(BaseModel):
    key: str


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
            title, url = _for_recipient(db, ev, reason), _event_url(db, slug, ev)
            label = ""
            if reason == "run":  # 0.2.0: one item per run group (cairn.notify folds them)
                group = notify.run_group_alert(db, project.id, notify.run_group_of_event(db, ev))
                if group:
                    title = f"Runs in {group['name']}: {group['text']}"
                    url = f"/p/{slug}/runs?group={quote(group['name'], safe='')}"
                label = _run_alert_label(ev, group)
            items.append(
                HomeItem(id=n.id, title=title, url=url, meta=reason, ts=ev.ts, label=label)
            )
        return items, total

    out.mentions, out.mentions_total = unread("mention")
    out.checks, out.checks_total = unread("review_requested", "finding")
    out.runs, out.runs_total = unread("run", "run")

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
        out.tasks_total
        + out.issues_total
        + out.mentions_total
        + out.checks_total
        + out.stale_total
        + out.runs_total
    )
    return out


def _who_short(ev: Event) -> str:
    """'Lena' or "Lena's agent" (the person an agent acts for)."""
    a = ev.actor if isinstance(ev.actor, dict) else {}
    user = _first_name((a.get("user") or {}).get("name"))
    return f"{user}'s agent" if a.get("agent") else user


def _run_alert_label(ev: Event, group: dict[str, Any] | None) -> str:
    """The short word for a run alert on Home. A run alert is not always a failure: a run group
    can end with every run done ("sweep finished: 2 done"), and someone can reproduce a run."""
    if group:
        if group["failed"]:
            return "Runs failed"
        if group["lost"]:
            return "Runs lost"
        return "Sweep done" if group["finished"] else "Runs"
    if ev.kind == "run.reproduced":
        return "Reproduced"
    status = (ev.payload or {}).get("status")
    if ev.kind == "run.lost" or status == "lost":
        return "Run lost"
    if ev.kind == "run.failed" or status == "failed":
        return "Run failed"
    if status == "done":
        return "Run done"
    return "Run"


def _for_recipient(db: Session, ev: Event, reason: str) -> str:
    """The line for the person it is for: "Lena's agent asks you to check “X”" instead of the
    log's "Asked <your name> to check result X"."""
    if reason == "review_requested" and ev.entity_type == "finding":
        row = db.get(Finding, ev.entity_id)
        if row is not None:
            return f"{_who_short(ev)} asks you to check “{row.title}”"
    if reason == "mention":
        return f"{_who_short(ev)} mentioned you: {ev.summary or ev.kind}"
    return ev.summary or ev.kind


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
    items, on_my_data = _since_items(db, project, actor, start)
    return SinceVisit(
        since=start,
        first_visit=False,
        counts=counts,
        total=total,
        by_people=max(0, sum(int(v) for v in by_kind.values()) - by_agents),
        by_agents=by_agents,
        summary=_since_summary(counts, on_my_data),
        items=items,
        issues_on_your_data=on_my_data,
    )


# "Since your last visit" items (P2): what was made, by kind of event
SINCE_ITEM_KINDS: dict[str, str] = {
    "finding.created": "result",
    "decision.created": "decision",
    "issue.opened": "issue",
    "issue.created": "issue",
    "idea.created": "idea",
    "thread.created": "question",
}
SINCE_ITEM_LIMIT = 8


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _since_summary(counts: dict[str, int], on_my_data: int) -> str:
    parts: list[str] = []
    if counts.get("results"):
        parts.append(_plural(counts["results"], "result"))
    if counts.get("decisions"):
        parts.append(_plural(counts["decisions"], "decision"))
    issues = counts.get("issues", 0)
    if on_my_data:
        parts.append(_plural(on_my_data, "data issue") + " on data you use")
    if issues - on_my_data > 0:
        parts.append(_plural(issues - on_my_data, "issue"))
    if counts.get("ideas"):
        parts.append(_plural(counts["ideas"], "idea"))
    if counts.get("discussions"):
        parts.append(_plural(counts["discussions"], "question"))
    return ", ".join(parts)


def my_data_ids(db: Session, project: Project, user_id: str, agent_ids: list[str]) -> set[str]:
    """Datasets I use: made by me (or my agents), or inputs/evidence of my runs, steps, results."""
    pid = project.id

    def mine(model: Any) -> Any:
        conds = [model.created_by_user_id == user_id]
        if agent_ids:
            conds.append(model.created_by_agent_id.in_(agent_ids))
        return or_(*conds)

    ids = set(db.scalars(select(Dataset.id).where(Dataset.project_id == pid, mine(Dataset))))
    srcs: list[str] = []
    for model in (Run, Step, Finding):
        srcs += list(
            db.scalars(
                select(model.id)
                .where(model.project_id == pid, mine(model))
                .order_by(model.created_at.desc())
                .limit(300)
            )
        )
    if srcs:
        hops = list(
            db.execute(
                select(Link.dst_type, Link.dst_id).where(
                    Link.project_id == pid,
                    Link.src_id.in_(srcs),
                    Link.rel.in_(("derived_from", "evidence")),
                )
            ).all()
        )
        ids |= {i for t, i in hops if t == "dataset"}
        runs = [i for t, i in hops if t == "run"]
        if runs:  # the data of the runs behind my results
            ids |= set(
                db.scalars(
                    select(Link.dst_id).where(
                        Link.project_id == pid,
                        Link.src_type == "run",
                        Link.src_id.in_(runs),
                        Link.rel == "derived_from",
                        Link.dst_type == "dataset",
                    )
                )
            )
    return ids


def _since_items(
    db: Session, project: Project, actor: Actor, start: datetime
) -> tuple[list[SinceItem], int]:
    """New results, decisions, issues, ideas and questions since `start` (not mine), the ones
    that touch my work first; and how many new issues affect data I use."""
    from cairn.entities import REGISTRY

    uid = actor.user_id or ""
    agent_ids = _my_agent_ids(db, uid) if uid else []
    not_me = or_(
        Event.actor_user_id.is_(None), Event.actor_user_id != uid, Event.actor_agent_id.is_not(None)
    )
    events = list(
        db.scalars(
            select(Event)
            .where(
                Event.project_id == project.id,
                Event.ts > start,
                Event.kind.in_(list(SINCE_ITEM_KINDS)),
                not_me,
            )
            .order_by(Event.seq.desc())
            .limit(100)
        )
    )
    if not events:
        return [], 0
    vis = visibility_for(db, project, actor)
    my_data = my_data_ids(db, project, uid, agent_ids) if uid else set()
    issue_ids = [e.entity_id for e in events if e.entity_type == "issue"]
    on_data: set[str] = set()
    if issue_ids and my_data:
        rows = db.execute(
            select(Link.src_id, Link.dst_type, Link.dst_id).where(
                Link.project_id == project.id,
                Link.src_type == "issue",
                Link.src_id.in_(issue_ids),
                Link.rel == "affects",
            )
        ).all()
        pointer_ids = [d for _s, t, d in rows if t == "pointer"]
        owners: dict[str, str] = {}
        if pointer_ids:
            from cairn.models.data import Pointer

            owners = dict(
                db.execute(
                    select(Pointer.id, Pointer.owner_id).where(Pointer.id.in_(pointer_ids))
                ).all()
            )
        for src, t, d in rows:
            if (t == "dataset" and d in my_data) or (t == "pointer" and owners.get(d) in my_data):
                on_data.add(src)
    followed = {
        (t, i)
        for t, i in db.execute(
            select(Follow.target_type, Follow.target_id).where(
                Follow.project_id == project.id, Follow.user_id == uid
            )
        ).all()
    }
    items: list[SinceItem] = []
    seen: set[tuple[str, str]] = set()
    for ev in events:
        key = (ev.entity_type, ev.entity_id)
        if key in seen or not vis.event(ev):
            continue
        seen.add(key)
        kind = REGISTRY.get(ev.entity_type)
        row = db.get(kind.model, ev.entity_id) if kind else None
        if row is None:
            continue
        why = ""
        if ev.entity_id in on_data:
            why = "on data you use"
        elif key in followed:
            why = "you follow it"
        elif getattr(row, "created_by_user_id", None) == uid and ev.actor_agent_id in agent_ids:
            why = "by your agent"
        items.append(
            SinceItem(
                kind=SINCE_ITEM_KINDS[ev.kind],
                title=_entity_title(ev.entity_type, row),
                url=entity_url(db, project.slug, ev.entity_type, row),
                by=ev.actor,
                at=ev.ts,
                touches_you=bool(why),
                why=why,
            )
        )
    items.sort(key=lambda i: (not i.touches_you, -i.at.timestamp()))
    return items[:SINCE_ITEM_LIMIT], len(on_data)


def _entity_title(etype: str, row: Any) -> str:
    from cairn.entities import entity_title

    return entity_title(etype, row)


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
            label="Invite one teammate",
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
    doing = (
        doing_now(db, project, actor) if m is not None or vis.full else DoingOut(items=[], total=0)
    )
    waiting = WaitingSummary(items=[], total=0)
    tidy: list[TidyItem] = []
    first_week = FirstWeek(show=False, items=[], done=0, total=0)
    if full_member and actor.user_id:
        from cairn.record_health import tidy_up
        from cairn.waiting import waiting_for

        w = waiting_for(db, project, actor, role)
        waiting = WaitingSummary(items=w[:LIST_LIMIT], total=len(w))
        tidy = tidy_up(db, project, actor.user_id, now)
        first_week = _first_week(db, project, m, actor, now)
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
        doing_now=doing,
        waiting=waiting,
        tidy_up=tidy,
        first_week=first_week,
    )


@router.post("/home-summary/seen", response_model=SeenOut)
def mark_seen(
    slug: str,
    body: SeenIn | None = None,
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
    if body is not None and body.all:
        visit_from = now.isoformat()  # "Mark all seen": nothing is new from now on
    elif m.last_seen_at is None or now - m.last_seen_at > VISIT_GAP:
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


# --------------------------------------------------------------------------- first week (P1)

FIRST_WEEK_KEYS = ("start_here", "decisions", "data")  # ticked by the person's own views
FIRST_WEEK_DAYS = 14


def _progress(db: Session, project: Project, user_id: str) -> MemberProgress | None:
    return db.scalar(
        select(MemberProgress).where(
            MemberProgress.user_id == user_id, MemberProgress.project_id == project.id
        )
    )


def _first_week(
    db: Session, project: Project, m: Membership | None, actor: Actor, now: datetime
) -> FirstWeek:
    """A new member's short list that ticks itself off (not for owners and guests)."""
    empty = FirstWeek(show=False, items=[], done=0, total=0)
    uid = actor.user_id
    if m is None or uid is None or m.role in ("owner", "guest") or m.created_at is None:
        return empty
    if now - m.created_at > timedelta(days=FIRST_WEEK_DAYS):
        return empty
    prog = _progress(db, project, uid)
    done = dict(prog.done or {}) if prog is not None else {}
    if done.get("dismissed"):
        return empty
    pid, base = project.id, f"/p/{project.slug}"
    agent_ids = _my_agent_ids(db, uid)
    items: list[FirstWeekItem] = []
    if (project.start_here or "").strip():
        items.append(
            FirstWeekItem(
                key="start_here", label="Read Start here", done="start_here" in done, url=base
            )
        )
    if db.scalar(select(Decision.id).where(Decision.project_id == pid).limit(1)):
        items.append(
            FirstWeekItem(
                key="decisions",
                label="Read the decisions in force",
                done="decisions" in done,
                url=f"{base}/decisions",
            )
        )
    if db.scalar(select(Dataset.id).where(Dataset.project_id == pid).limit(1)):
        items.append(
            FirstWeekItem(
                key="data",
                label="Find the data and how to get access",
                done="data" in done,
                url=f"{base}/datasets",
            )
        )
    agent_done = bool(agent_ids) and (
        db.scalar(
            select(Event.id)
            .where(Event.project_id == pid, Event.actor_agent_id.in_(agent_ids))
            .limit(1)
        )
        is not None
        or any(
            r[0] is None or pid in (r[0] or [])
            for r in db.execute(
                select(ApiToken.project_ids).where(
                    ApiToken.user_id == uid,
                    ApiToken.agent_id.is_not(None),
                    ApiToken.revoked_at.is_(None),
                )
            ).all()
        )
    )
    items.append(
        FirstWeekItem(
            key="agent",
            label="Connect your agent",
            done=agent_done,
            url=f"/agents/connect?project={project.slug}",
        )
    )
    mine = [Run.created_by_user_id == uid]
    if agent_ids:
        mine.append(Run.created_by_agent_id.in_(agent_ids))
    ran = db.scalar(select(Run.id).where(Run.project_id == pid, or_(*mine)).limit(1)) is not None
    items.append(
        FirstWeekItem(
            key="run",
            label="Rerun the reference run",
            done=ran,
            url=f"{base}/experiments",
        )
    )
    n_done = sum(1 for i in items if i.done)
    return FirstWeek(show=n_done < len(items), items=items, done=n_done, total=len(items))


@router.post("/home-summary/first-week", response_model=FirstWeek)
def tick_first_week(
    slug: str,
    body: FirstWeekIn,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> FirstWeek:
    """Tick one item of my first-week list (start_here, decisions, data), or hide the list
    ("dismissed"). Personal state: no event, no file."""
    if actor.is_anonymous or actor.user_id is None:
        raise HTTPException(401, "Log in first")
    if body.key not in (*FIRST_WEEK_KEYS, "dismissed"):
        raise HTTPException(422, f"Use one of: {', '.join((*FIRST_WEEK_KEYS, 'dismissed'))}")
    project = require_project_role(db, slug, actor, "viewer", section="home")
    m = membership_of(db, project, actor)
    if m is None:
        raise HTTPException(404, "You are not a member of this project")
    prog = _progress(db, project, actor.user_id)
    now = utcnow()
    if prog is None:
        prog = MemberProgress(user_id=actor.user_id, project_id=project.id, done={})
        db.add(prog)
    if body.key not in (prog.done or {}):
        prog.done = {**(prog.done or {}), body.key: now.isoformat()}
    db.commit()
    return _first_week(db, project, m, actor, now)


# --------------------------------------------------------------------------- doing now

SESSION_GAP = timedelta(minutes=30)  # an agent counts as active this long after its last action
LIVE_DAYS = 7  # a step or run open for longer is stale (tidy-up), not "now"
DOING_LIMIT = 8
AGENT_STATES = {
    "working": "Agent working",
    "waiting": "Waiting for a person",
    "done": "Agent done",
    "failed": "Agent failed",
}
# a "working" state with no sign of life for this long is shown as "No update for N days"
QUIET_AFTER = timedelta(hours=48)


def _aware(ts: datetime) -> datetime:
    from datetime import UTC

    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def _first_name(name: str | None) -> str:
    return (name or "").strip().split(" ")[0] or "someone"


def _state_label(state: str, since: datetime | None, person: dict[str, Any] | None) -> str:
    if state == "waiting":
        return f"Waiting for {_first_name(person['name'])}" if person else AGENT_STATES[state]
    if state == "quiet":
        days = max(2, int((utcnow() - _aware(since)).total_seconds() // 86400)) if since else 2
        return f"No update for {days} days"
    return AGENT_STATES[state]


def _who(user: Any, agent: Any) -> dict[str, Any]:
    return actor_dict(user, agent)


def doing_now(db: Session, project: Project, actor: Actor) -> DoingOut:
    """What people and agents work on right now in this project (newest first)."""
    from cairn.models.core import User
    from cairn.models.tasks import Task

    now = utcnow()
    pid = project.id
    vis = visibility_for(db, project, actor)
    live_from = now - timedelta(days=LIVE_DAYS)
    rows: list[DoingRow] = []
    busy_agents: set[str] = set()

    start = func.coalesce(Step.started_at, Step.created_at)
    steps = list(
        db.scalars(
            select(Step)
            .where(Step.project_id == pid, Step.status == "running", start >= live_from)
            .order_by(start.desc())
            .limit(50)
        )
    )
    step_runs = {s.run_id for s in steps if s.run_id}
    for s in steps:
        if not vis.allows("step", s.id):
            continue
        if s.created_by_agent_id:
            busy_agents.add(s.created_by_agent_id)
        rows.append(
            DoingRow(
                kind="step",
                id=s.id,
                who=s.created_by,
                what=s.title,
                url=entity_url(db, project.slug, "step", s),
                since=s.started_at or s.created_at,
            )
        )
    from cairn import experiments as xp

    rstart = func.coalesce(Run.started_at, Run.created_at)
    for r in db.scalars(
        select(Run)
        .where(Run.project_id == pid, Run.status == "running", rstart >= live_from)
        .order_by(rstart.desc())
        .limit(50)
    ):
        if r.id in step_runs or not vis.allows("run", r.id):
            continue
        if r.created_by_agent_id:
            busy_agents.add(r.created_by_agent_id)
        rows.append(
            DoingRow(
                kind="run",
                id=r.id,
                who=r.created_by,
                what=f"Run {r.name}",
                url=entity_url(db, project.slug, "run", r),
                since=r.started_at or r.created_at,
                # no sign of life for 48 h: computed, never written to the record
                state="lost" if xp.is_lost(r) else None,
            )
        )
    tasks = list(
        db.scalars(
            select(Task)
            .where(
                Task.project_id == pid,
                Task.status == "doing",
                or_(Task.assignee_user_id.is_not(None), Task.assignee_agent_id.is_not(None)),
            )
            .order_by(Task.updated_at.desc())
            .limit(50)
        )
    )
    states = task_agent_states(db, project, tasks)
    moved = _moved_to_doing(db, pid, [t.id for t in tasks])
    for t in tasks:
        if not vis.allows("task", t.id):
            continue
        agent = t.assignee_agent
        user = t.assignee_user or (agent.owner if agent is not None else None)
        st = states.get(t.id)
        rows.append(
            DoingRow(
                kind="task",
                id=t.id,
                who=_who(user, agent),
                what=t.title,
                url=entity_url(db, project.slug, "task", t),
                since=moved.get(t.id) or t.updated_at,
                state=st.state if st else None,
                state_label=st.label if st else None,
                state_person=(st.person or {}).get("id") if st else None,
            )
        )
        if agent is not None and st is not None and st.state == "working":
            busy_agents.add(agent.id)
    if vis.full:
        rows += _agent_sessions(db, project, now, busy_agents)
    rows.sort(key=lambda r: r.since or now, reverse=True)
    _ = User  # keep the model registry loaded for relationships
    return DoingOut(items=rows[:DOING_LIMIT], total=len(rows), task_states=states)


def _moved_to_doing(db: Session, project_id: str, task_ids: list[str]) -> dict[str, datetime]:
    """When each task last moved (or was created) into Doing, from the event log."""
    if not task_ids:
        return {}
    out: dict[str, datetime] = {}
    for eid, ts, payload in db.execute(
        select(Event.entity_id, Event.ts, Event.payload)
        .where(
            Event.project_id == project_id,
            Event.entity_type == "task",
            Event.entity_id.in_(task_ids),
            Event.kind.in_(("task.moved", "task.created", "task.updated")),
        )
        .order_by(Event.seq)
    ):
        p = payload or {}
        to = p.get("to") or p.get("status")
        if isinstance(to, dict):
            to = to.get("to")
        if to == "doing" or (isinstance(p.get("changes"), dict) and "status" in p["changes"]):
            out[eid] = ts
    return out


def _agent_sessions(db: Session, project: Project, now: datetime, busy: set[str]) -> list[DoingRow]:
    """Agents that did something in the last 30 minutes: one row per work session (D6, the
    index in cairn.agent_sessions), unless a step, run or task row already shows the agent.
    Links to the session card on the Agents page."""
    from cairn import agent_sessions

    try:
        with db.begin_nested():
            sessions = agent_sessions.active_sessions(db, project.id)
    except Exception:  # noqa: BLE001 - fall back to the plain event rule below
        log.exception("active agent sessions failed")
        sessions = None
    if sessions is not None:
        rows: list[DoingRow] = []
        for s in sessions:
            agent = s.get("agent") or None
            if agent and agent.get("id") in busy:
                continue
            what = s.get("last_summary") or "Working"
            if s.get("counts_text"):
                what = f"{what} ({s['counts_text']})"
            rows.append(
                DoingRow(
                    kind="session",
                    id=s["id"],
                    who={"user": s.get("for"), "agent": agent},
                    what=what,
                    url=f"/p/{project.slug}/agents?session={s['id']}",
                    since=s.get("started_at"),
                )
            )
        return rows
    return _agent_events(db, project, now, busy)


def _agent_events(db: Session, project: Project, now: datetime, busy: set[str]) -> list[DoingRow]:
    """Fallback without the session index: agents with events in the last 30 minutes."""
    recent = list(
        db.scalars(
            select(Event)
            .where(
                Event.project_id == project.id,
                Event.actor_agent_id.is_not(None),
                Event.ts >= now - timedelta(hours=6),
            )
            .order_by(Event.seq.desc())
            .limit(500)
        )
    )
    by_key: dict[str, list[Event]] = {}
    for ev in recent:
        if ev.actor_agent_id in busy:
            continue
        session = getattr(ev, "session_id", None)
        by_key.setdefault(f"{ev.actor_agent_id}:{session or ''}", []).append(ev)
    rows: list[DoingRow] = []
    for key, evs in by_key.items():
        last = evs[0]
        if now - last.ts > SESSION_GAP:
            continue
        first = last
        for ev in evs[1:]:  # newest first: walk back while the gaps are short
            if first.ts - ev.ts > SESSION_GAP:
                break
            first = ev
        rows.append(
            DoingRow(
                kind="session",
                id=key,
                who=last.actor,
                what=last.summary or last.kind,
                url=_event_url(db, project.slug, last),
                since=first.ts,
            )
        )
    return rows


def task_agent_states(db: Session, project: Project, tasks: list[Any]) -> dict[str, AgentState]:
    """The agent state of each task that an agent works on (or that has a state event).

    1. done task -> done; 2. the newest `task.agent_state` event (set by the agent) ->
    its state; 3. a running step of the agent linked to the task -> working; 4. in Review ->
    waiting for you; 5. the newest linked step failed -> failed; 6. in Doing -> working."""
    if not tasks:
        return {}
    ids = [t.id for t in tasks]
    explicit: dict[str, Event] = {}
    for ev in db.scalars(
        select(Event)
        .where(
            Event.project_id == project.id,
            Event.entity_type == "task",
            Event.entity_id.in_(ids),
            Event.kind == "task.agent_state",
        )
        .order_by(Event.seq)
    ):
        explicit[ev.entity_id] = ev
    linked = db.execute(
        select(Link.src_id, Link.dst_id).where(
            Link.project_id == project.id,
            or_(
                and_(Link.src_type == "step", Link.dst_type == "task", Link.dst_id.in_(ids)),
                and_(Link.src_type == "task", Link.src_id.in_(ids), Link.dst_type == "step"),
            ),
        )
    ).all()
    step_of: dict[str, set[str]] = {}
    for a, b in linked:
        task_id, step_id = (b, a) if b in ids else (a, b)
        step_of.setdefault(task_id, set()).add(step_id)
    all_steps = {s for v in step_of.values() for s in v}
    steps = (
        {s.id: s for s in db.scalars(select(Step).where(Step.id.in_(list(all_steps))))}
        if all_steps
        else {}
    )
    # when each agent last wrapped up a work session here: "working" before that is over
    agent_ids = {t.assignee_agent_id for t in tasks if t.assignee_agent_id} | {
        e.actor_agent_id for e in explicit.values() if e.actor_agent_id
    }
    wrapped: dict[str, datetime] = {}
    if agent_ids:
        for aid, ts in db.execute(
            select(Event.actor_agent_id, func.max(Event.ts))
            .where(
                Event.project_id == project.id,
                Event.kind == "session.wrapped_up",
                Event.actor_agent_id.in_(list(agent_ids)),
            )
            .group_by(Event.actor_agent_id)
        ):
            wrapped[aid] = _aware(ts)
    from cairn.models.core import Agent, User

    owners: dict[str, Any] = {}
    for a in db.scalars(select(Agent).where(Agent.id.in_(list(agent_ids) or [""]))):
        if a.owner_user_id:
            u = db.get(User, a.owner_user_id)
            if u is not None:
                owners[a.id] = {"id": u.id, "name": u.name}
    now = utcnow()
    out: dict[str, AgentState] = {}
    for t in tasks:
        ev = explicit.get(t.id)
        agent = t.assignee_agent
        if agent is None and ev is None:
            continue
        agent_out = (
            {"id": agent.id, "name": agent.name, "kind": agent.kind} if agent is not None else None
        )
        if ev is not None and agent_out is None and ev.actor_agent_id:
            agent_out = (ev.actor.get("agent") if isinstance(ev.actor, dict) else None) or None
        aid = (agent_out or {}).get("id") or (ev.actor_agent_id if ev is not None else None)
        mine = sorted(
            (steps[s] for s in step_of.get(t.id, ()) if s in steps),
            key=lambda s: s.started_at or s.created_at,
        )
        ended = [
            _aware(s.ended_at) for s in mine if s.ended_at is not None and s.status != "running"
        ]
        wrap = wrapped.get(aid or "")
        ev_state = (ev.payload or {}).get("state") if ev is not None else None
        if ev is not None and ev_state == "working":
            # "working" ends when the agent wraps up its session or finishes a step of the task
            if (wrap and wrap >= _aware(ev.ts)) or any(e >= _aware(ev.ts) for e in ended):
                ev_state = None
        state, since, note = None, None, ""
        if t.status == "done":
            state, since = "done", t.updated_at
        elif ev is not None and ev_state in AGENT_STATES:
            state, since, note = ev_state, ev.ts, (ev.payload or {}).get("note", "")
        elif any(s.status == "running" for s in mine):
            state = "working"
            since = next(s.started_at or s.created_at for s in mine if s.status == "running")
        elif t.status == "review":
            state, since = "waiting", t.updated_at
        elif mine and mine[-1].status == "failed":
            state, since = "failed", mine[-1].ended_at or mine[-1].created_at
        elif t.status == "doing" and not (wrap and wrap >= _aware(t.updated_at)):
            state, since = "working", t.updated_at
        if state is None:
            continue
        if state == "working" and since is not None and now - _aware(since) > QUIET_AFTER:
            state = "quiet"  # computed, never written: no sign of life for days
        person = owners.get(aid or "")
        out[t.id] = AgentState(
            state=state,
            label=_state_label(state, since, person),
            since=since,
            note=note,
            agent=agent_out,
            person=person,
        )
    return out


def set_task_agent_state(
    db: Session, project: Project, actor: Actor, task: Any, state: str, note: str = ""
) -> AgentState:
    """An agent (or a person) says how the agent's work on a task goes. Records the event
    `task.agent_state`; "waiting" and "failed" reach the agent's person in the Inbox. No commit.
    MCP: update_task(state=...) calls this."""
    from cairn.events import record_event

    if state not in AGENT_STATES:
        raise HTTPException(422, f"Use one of: {', '.join(AGENT_STATES)}")
    person = actor.user_id
    if task.assignee_agent is not None:
        person = task.assignee_agent.owner_user_id
    payload: dict[str, Any] = {"state": state, "stage": task.stage}
    if note.strip():
        payload["note"] = note.strip()[:500]
    if state in ("waiting", "failed") and person:
        payload["review_requested_user_ids"] = [person]
    from cairn.models.core import User

    who = db.get(User, person) if person else None
    words = {
        "working": "is working on",
        # the Log is read by everyone: name the person, never "you"
        "waiting": f"is waiting for {_first_name(who.name) if who else 'a person'} on",
        "done": "finished",
        "failed": "could not finish",
    }
    record_event(
        db,
        project.id,
        actor,
        "task.agent_state",
        "task",
        task.id,
        f'{words[state][0].upper()}{words[state][1:]} task #{task.number} "{task.title}"',
        payload,
    )
    return task_agent_states(db, project, [task])[task.id]


class AgentStateIn(BaseModel):
    state: str
    note: str = ""


@router.post("/task-agent-state/{key}", response_model=AgentState)
def post_task_agent_state(
    slug: str,
    key: str,
    body: AgentStateIn,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> AgentState:
    from cairn.models.tasks import Task

    project = require_project_role(db, slug, actor, "commenter", section="tasks")
    # a "log" token may say how its work goes (permissions.LOG_ROUTES), like MCP update_task(state=)
    from cairn.permissions import require_token_write

    require_token_write(db, project, actor)
    task = get_or_404(db, Task, project.id, key, "Task")
    out = set_task_agent_state(db, project, actor, task, body.state, body.note)
    db.commit()
    return out


@router.get("/doing", response_model=DoingOut)
def get_doing(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> DoingOut:
    """Doing now: open steps, running runs, active agents and tasks in Doing (with the agent
    state of tasks an agent works on)."""
    project = require_project_role(db, slug, actor, "viewer", section="home")
    return doing_now(db, project, actor)


# --------------------------------------------------------------------------- waiting (D1)


@router.get("/waiting", response_model=WaitingSummary)
def get_waiting(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> WaitingSummary:
    from cairn.waiting import waiting_for

    project = require_project_role(db, slug, actor, "viewer", section="home")
    vis = visibility_for(db, project, actor)
    items = waiting_for(
        db,
        project,
        actor,
        project_role(db, project, actor),
        visible=None if vis.full else vis.allows,
    )
    return WaitingSummary(items=items, total=len(items))


@router.post("/waiting/act", response_model=ActOut)
def post_waiting_act(
    slug: str, body: ActIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> ActOut:
    """Accept / decline (share / discard) one waiting item, through its normal write path."""
    from cairn.waiting import act

    if actor.is_anonymous:
        raise HTTPException(401, "Log in first")
    project = require_project_role(db, slug, actor, "commenter")
    out = act(db, project, actor, project_role(db, project, actor), body.ref, body.action)
    db.commit()
    return out


# --------------------------------------------------------------------------- record health (P3)


@router.get("/missing", response_model=ItemHealth | ProjectHealth)
def get_missing(
    slug: str,
    ref: str | None = None,
    limit: int = 50,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> ItemHealth | ProjectHealth:
    """What is missing on one item (`ref` = "type:key", e.g. "dataset:snow" or "result:<id>"),
    or on the whole project (items with gaps, newest first, and counts per gap)."""
    from cairn.entities import REGISTRY
    from cairn.permissions import section_for_entity
    from cairn.record_health import item_health, normalize_type, project_health

    if ref:
        etype, _, key = ref.partition(":")
        etype = normalize_type(etype.strip())
        kind = REGISTRY.get(etype)
        if kind is None or not key:
            raise HTTPException(422, 'Use ref="type:key", for example "dataset:snow-maps"')
        project = require_project_role(db, slug, actor, "viewer", section=section_for_entity(etype))
        row = get_or_404(db, kind.model, project.id, key.strip(), etype.capitalize())
        vis = visibility_for(db, project, actor)
        if not vis.allows(etype, row.id):
            raise HTTPException(404, f"{etype.capitalize()} not found")
        return item_health(db, project, etype, row)
    project = require_project_role(db, slug, actor, "viewer", section="home")
    vis = visibility_for(db, project, actor)
    return project_health(
        db, project, limit=max(0, min(limit, 200)), visible=None if vis.full else vis.allows
    )


# --------------------------------------------------------------------------- loose ends (graph P2)
# GET /loose-ends, POST /loose-ends/ignore, GET /suspect, GET /for-against live in their own
# module and ride on this router (same prefix), so app.ROUTERS needs no new line.
from cairn.api.loose_ends import router as _loose_ends_router  # noqa: E402

router.include_router(_loose_ends_router)
