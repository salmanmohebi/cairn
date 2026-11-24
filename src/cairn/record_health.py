"""Record health (pro round P3): what is missing on an item, with built-in rules.

One quiet line under the item title ("Missing: license, location"), the same list for agents
(MCP `whats_missing`) and a count in `briefing`. The rules are built in, with no settings
(principle 3: one computed signal, no configuration):

| type      | rule                                                     | key            |
|-----------|----------------------------------------------------------|----------------|
| result    | no linked run (evidence)                                 | run            |
| result    | built on data with an open issue                         | open_issue     |
| run       | finished or running, no git commit                       | commit         |
| run       | finished or running, no environment                      | environment    |
| run       | finished, no exit code (no step of the run has one)      | exit_code      |
| dataset   | no license                                               | license        |
| dataset   | no location (no data file pointer and no source URL)     | location       |
| decision  | proposed or accepted, no alternatives                    | alternatives   |
| meeting   | action items that are not tasks yet (and not ticked)     | action_items   |
| result, run, decision | rests on something with a problem (cairn.suspect: a retracted result, a superseded decision, deprecated or changed data; for decisions also an open issue upstream) | suspect |

Each gap has a `fix` URL: the item page with `?fix=<key>` (the page opens its Details, where
the field is), or the page that fixes it (the issue). Nothing here writes.

`tidy_up` gives at most 3 small "tidy-up" items for one person's own things on Home: tasks in
Doing for a long time, old draft results, decisions proposed long ago, datasets without a
location.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from pydantic import BaseModel
from sqlalchemy import String, cast, or_, select
from sqlalchemy.orm import Session

from cairn.db import utcnow
from cairn.entities import entity_url
from cairn.models.core import Agent, Link, Project
from cairn.models.data import Dataset, Pointer
from cairn.models.docs import Meeting
from cairn.models.log import Finding, Run, Step
from cairn.models.tasks import Decision, Task

# entity types that have rules (the API name of a result is "finding")
TYPES = ("finding", "run", "dataset", "decision", "meeting")
TYPE_ALIASES = {"result": "finding"}

LABELS: dict[str, str] = {
    "run": "run",
    "open_issue": "open issue on its data",
    "commit": "commit",
    "environment": "environment",
    "exit_code": "exit code",
    "license": "license",
    "location": "location",
    "alternatives": "alternatives",
    "action_items": "action items as tasks",
    "suspect": "may need a re-check",
}
HINTS: dict[str, str] = {
    "run": "Link the run (or runs) behind this result as evidence.",
    "open_issue": "The data behind this result has an open issue. Check the result again when "
    "it is fixed.",
    "commit": "Record the git commit the run used (cairn run does it for you).",
    "environment": "Record the environment: Python version, lock file or container.",
    "exit_code": "Record how the run ended (the exit code of its step).",
    "license": "Add the license, so people know how they may use the data.",
    "location": "Add where the files are (a data location and a path), or a source URL.",
    "alternatives": "Write the options you did not choose, and why.",
    "action_items": "Turn the action items into tasks (Extract tasks), so they are not lost.",
    "suspect": "Something this item rests on has a problem. Check it again.",
}
# the words of a suspect gap, by cause (graph Phase 2, cairn.suspect)
SUSPECT_LABELS: dict[str, str] = {
    "issue": "open issue upstream",
    "retracted": "rests on a retracted result",
    "superseded": "rests on a superseded decision",
    "deprecated": "rests on deprecated data",
    "changed": "data changed since it was used",
}
SUSPECT_TYPES = ("finding", "run", "decision")
# causes a page already says in its own words (open issues on results and runs)
SUSPECT_SKIP: dict[str, tuple[str, ...]] = {"finding": ("issue",), "run": ("issue",)}

# runs in these statuses are expected to have a trail
RUN_TRAIL_STATUSES = ("running", "done", "failed", "lost")
RUN_ENDED_STATUSES = ("done", "failed", "lost")
DECISION_OPEN = ("proposed", "accepted")
MEETING_DAYS = 90  # only recent meetings are checked for action items
PROJECT_LIMIT = 200  # items looked at per type in a project-wide check

# tidy-up on Home (P3): how old is "long"
STALE_DOING_DAYS = 14
OLD_DRAFT_DAYS = 14
LONG_PROPOSED_DAYS = 14
TIDY_LIMIT = 3


class Gap(BaseModel):
    key: str
    label: str
    hint: str
    fix: str  # app URL that fixes it
    kind: str = "missing"  # missing | warn (open_issue)
    count: int | None = None  # action items


class ItemHealth(BaseModel):
    ref: str  # "finding:<id>"
    type: str
    id: str
    title: str
    url: str
    gaps: list[Gap]


class ProjectHealth(BaseModel):
    total: int  # items with at least one gap
    counts: dict[str, int]  # gap key -> items
    items: list[ItemHealth]  # newest first, at most `limit`


class TidyItem(BaseModel):
    key: str  # stale_doing | old_draft | long_proposed | no_location
    ref: str
    title: str
    url: str
    line: str  # one short sentence


@dataclass
class _Ctx:
    """Facts loaded in bulk for a set of items (one query per fact, not per item)."""

    evidence_runs: set[str] = field(default_factory=set)
    commits: dict[str, bool] = field(default_factory=dict)
    run_exit: set[str] = field(default_factory=set)
    located: set[str] = field(default_factory=set)
    issues: dict[str, list[tuple[str, str, str]]] = field(default_factory=dict)  # id -> issues
    action_items: dict[str, int] = field(default_factory=dict)
    suspect: dict[str, Any] = field(default_factory=dict)  # "type:id" -> suspect.Suspect


# --------------------------------------------------------------------------- rules


def _fix(db: Session, project: Project, etype: str, row: Any, key: str) -> str:
    return f"{entity_url(db, project.slug, etype, row)}?fix={key}"


def _gap(db: Session, project: Project, etype: str, row: Any, key: str, **extra: Any) -> Gap:
    return Gap(
        key=key,
        label=LABELS[key],
        hint=HINTS[key],
        fix=extra.pop("fix", None) or _fix(db, project, etype, row, key),
        **extra,
    )


def _missing(value: Any) -> bool:
    return value in (None, "", {}, [])


def _run_has_commit(run: Run) -> bool:
    code = run.code or {}
    return isinstance(code, dict) and bool(code.get("commit"))


def gaps_of(db: Session, project: Project, etype: str, row: Any, ctx: _Ctx) -> list[Gap]:
    """The gaps of one item, from facts in `ctx` (see _load)."""
    out: list[Gap] = []
    if etype == "finding":
        if row.status == "retracted":
            return out
        if row.id not in ctx.evidence_runs:
            out.append(_gap(db, project, etype, row, "run"))
        for _iid, number, url in ctx.issues.get(row.id, [])[:1]:
            out.append(
                _gap(db, project, etype, row, "open_issue", kind="warn", fix=url).model_copy(
                    update={"label": f"open issue #{number} on its data"}
                )
            )
    elif etype == "run":
        if row.status in RUN_TRAIL_STATUSES:
            if not _run_has_commit(row):
                out.append(_gap(db, project, etype, row, "commit"))
            if _missing(row.environment):
                out.append(_gap(db, project, etype, row, "environment"))
        if row.status in RUN_ENDED_STATUSES and row.id not in ctx.run_exit:
            out.append(_gap(db, project, etype, row, "exit_code"))
    elif etype == "dataset":
        if row.status == "deprecated":
            return out
        if not (row.license or "").strip():
            out.append(_gap(db, project, etype, row, "license"))
        if row.id not in ctx.located and not (row.source_url or "").strip():
            out.append(_gap(db, project, etype, row, "location"))
    elif etype == "decision":
        if row.status in DECISION_OPEN and not (row.alternatives or "").strip():
            out.append(_gap(db, project, etype, row, "alternatives"))
    elif etype == "meeting":
        n = ctx.action_items.get(row.id, 0)
        if n:
            g = _gap(db, project, etype, row, "action_items", count=n)
            words = "action item is not a task yet" if n == 1 else "action items are not tasks yet"
            out.append(g.model_copy(update={"label": f"{n} {words}"}))
    hit = ctx.suspect.get(f"{etype}:{row.id}") if etype in SUSPECT_TYPES else None
    if hit is not None and hit.kind not in SUSPECT_SKIP.get(etype, ()):
        out.append(_suspect_gap(db, project, etype, row, hit))
    return out


def _suspect_gap(db: Session, project: Project, etype: str, row: Any, hit: Any) -> Gap:
    """The gap "rests on a retracted result" (hint: the full reason), linking to the cause."""
    from cairn.entities import get_entity

    ctype, _, cid = hit.cause.partition(":")
    cause = get_entity(db, project.id, ctype, cid) if cid else None
    fix = entity_url(db, project.slug, ctype, cause) if cause is not None else None
    g = _gap(db, project, etype, row, "suspect", kind="warn", fix=fix)
    return g.model_copy(
        update={
            "label": SUSPECT_LABELS.get(hit.kind, LABELS["suspect"]),
            "hint": f"Re-check: {hit.reason}.",
        }
    )


def _load(db: Session, project: Project, rows: dict[str, list[Any]]) -> _Ctx:
    """Bulk-load what the rules need for these items ({type: [rows]})."""
    ctx = _Ctx()
    pid = project.id
    findings = [r for r in rows.get("finding", []) if r.status != "retracted"]
    if findings:
        ids = [f.id for f in findings]
        ctx.evidence_runs = set(
            db.scalars(
                select(Link.src_id).where(
                    Link.project_id == pid,
                    Link.src_type == "finding",
                    Link.src_id.in_(ids),
                    Link.rel == "evidence",
                    Link.dst_type == "run",
                )
            )
        )
        ctx.issues = _open_issues(db, project, [("finding", i) for i in ids])
    runs = rows.get("run", [])
    if runs:
        ids = [r.id for r in runs]
        ctx.run_exit = set(
            db.scalars(
                select(Step.run_id).where(
                    Step.project_id == pid, Step.run_id.in_(ids), Step.exit_code.is_not(None)
                )
            )
        )
    datasets = rows.get("dataset", [])
    if datasets:
        ids = [d.id for d in datasets]
        ctx.located = set(
            db.scalars(
                select(Pointer.owner_id).where(
                    Pointer.project_id == pid,
                    Pointer.owner_type == "dataset",
                    Pointer.owner_id.in_(ids),
                )
            )
        )
    meetings = rows.get("meeting", [])
    if meetings:
        ctx.action_items = _open_action_items(db, project, meetings)
    if any(rows.get(t) for t in SUSPECT_TYPES):
        from cairn.entities import visible
        from cairn.suspect import suspect_map

        try:
            # a guest or share link: no reason names an item it cannot see
            ctx.suspect = suspect_map(db, project, lambda t, i: visible(db, project.id, t, i))
        except Exception:  # noqa: BLE001 - health is advisory; never fail a page for it
            ctx.suspect = {}
    return ctx


def _open_issues(
    db: Session, project: Project, refs: list[tuple[str, str]]
) -> dict[str, list[tuple[str, str, str]]]:
    """{entity id: [(issue id, number, issue url)]} for open issues on the data behind it."""
    from cairn.links import open_issue_impact
    from cairn.models.data import Issue

    try:
        impact = open_issue_impact(db, project.id, refs)
    except Exception:  # noqa: BLE001 - health is advisory; never fail a page for it
        return {}
    issue_ids = {iid for hits in impact.values() for iid, _d, _v in hits}
    if not issue_ids:
        return {}
    issues = {i.id: i for i in db.scalars(select(Issue).where(Issue.id.in_(list(issue_ids))))}
    out: dict[str, list[tuple[str, str, str]]] = {}
    for ref, hits in impact.items():
        for iid, _depth, _via in hits:
            issue = issues.get(iid)
            if issue is None:
                continue
            url = entity_url(db, project.slug, "issue", issue)
            out.setdefault(ref.id, []).append((iid, str(issue.number), url))
    return out


def _open_action_items(db: Session, project: Project, meetings: list[Meeting]) -> dict[str, int]:
    """Action items in the notes that are not ticked and have no task yet, per meeting."""
    from cairn.api.meetings import _parsed_items, task_key

    out: dict[str, int] = {}
    made: dict[str, set[str]] = {}
    for mid, title in db.execute(
        select(Task.source_meeting_id, Task.title).where(
            Task.project_id == project.id,
            Task.source_meeting_id.in_([m.id for m in meetings]),
        )
    ):
        made.setdefault(mid, set()).add(task_key(title))
    for m in meetings:
        if not ((m.notes or "").strip() or (m.raw or "").strip()):
            continue
        try:
            parsed, _members, _handles = _parsed_items(db, project, m)
        except Exception:  # noqa: BLE001 - a strange text must not break the check
            continue
        have = made.get(m.id, set())
        n = sum(
            1
            for it in parsed.items
            if it.type == "task" and not it.done and task_key(it.title) not in have
        )
        if n:
            out[m.id] = n
    return out


# --------------------------------------------------------------------------- public API


def normalize_type(etype: str) -> str:
    return TYPE_ALIASES.get(etype, etype)


def item_health(db: Session, project: Project, etype: str, row: Any) -> ItemHealth:
    """The gaps of one item (an empty list when nothing is missing or the type has no rules)."""
    from cairn.entities import entity_title

    etype = normalize_type(etype)
    gaps: list[Gap] = []
    if etype in TYPES:
        ctx = _load(db, project, {etype: [row]})
        gaps = gaps_of(db, project, etype, row, ctx)
    return ItemHealth(
        ref=f"{etype}:{row.id}",
        type=etype,
        id=row.id,
        title=entity_title(etype, row),
        url=entity_url(db, project.slug, etype, row),
        gaps=gaps,
    )


def _project_rows(db: Session, project: Project, now: datetime) -> dict[str, list[Any]]:
    pid = project.id
    rows: dict[str, list[Any]] = {}
    rows["finding"] = list(
        db.scalars(
            select(Finding)
            .where(Finding.project_id == pid, Finding.status != "retracted")
            .order_by(Finding.created_at.desc())
            .limit(PROJECT_LIMIT)
        )
    )
    rows["run"] = list(
        db.scalars(
            select(Run)
            .where(Run.project_id == pid, Run.status.in_(RUN_TRAIL_STATUSES))
            .order_by(Run.created_at.desc())
            .limit(PROJECT_LIMIT)
        )
    )
    rows["dataset"] = list(
        db.scalars(
            select(Dataset)
            .where(Dataset.project_id == pid, Dataset.status != "deprecated")
            .order_by(Dataset.created_at.desc())
            .limit(PROJECT_LIMIT)
        )
    )
    rows["decision"] = list(
        db.scalars(
            select(Decision)
            .where(Decision.project_id == pid, Decision.status.in_(DECISION_OPEN))
            .order_by(Decision.number.desc())
            .limit(PROJECT_LIMIT)
        )
    )
    since = (now - timedelta(days=MEETING_DAYS)).date()
    rows["meeting"] = list(
        db.scalars(
            select(Meeting)
            .where(Meeting.project_id == pid, Meeting.date >= since)
            .order_by(Meeting.date.desc())
            .limit(30)
        )
    )
    return rows


def project_health(
    db: Session, project: Project, *, limit: int = 50, visible: Any = None
) -> ProjectHealth:
    """Items of the project with gaps (newest first) and how many items have each gap.

    `visible(type, id) -> bool` filters what a guest may see."""
    from cairn.entities import entity_title

    now = utcnow()
    rows = _project_rows(db, project, now)
    if visible is not None:
        rows = {t: [r for r in rs if visible(t, r.id)] for t, rs in rows.items()}
    ctx = _load(db, project, rows)
    found: list[tuple[datetime, ItemHealth]] = []
    counts: dict[str, int] = {}
    for etype, rs in rows.items():
        for row in rs:
            gaps = gaps_of(db, project, etype, row, ctx)
            if not gaps:
                continue
            for g in gaps:
                counts[g.key] = counts.get(g.key, 0) + 1
            ts = row.created_at or now
            found.append(
                (
                    ts,
                    ItemHealth(
                        ref=f"{etype}:{row.id}",
                        type=etype,
                        id=row.id,
                        title=entity_title(etype, row),
                        url=entity_url(db, project.slug, etype, row),
                        gaps=gaps,
                    ),
                )
            )
    found.sort(key=lambda x: x[0], reverse=True)
    return ProjectHealth(total=len(found), counts=counts, items=[h for _, h in found[:limit]])


def count_missing(db: Session, project: Project) -> int:
    """How many items have at least one gap (for `briefing`)."""
    return project_health(db, project, limit=0).total


# --------------------------------------------------------------------------- tidy-up (Home)


def _mine(model: Any, user_id: str, agent_ids: Iterable[str]) -> Any:
    ids = list(agent_ids)
    conds = [model.created_by_user_id == user_id]
    if ids:
        conds.append(model.created_by_agent_id.in_(ids))
    return or_(*conds)


def tidy_up(
    db: Session, project: Project, user_id: str, now: datetime | None = None
) -> list[TidyItem]:
    """At most 3 small tidy-up items for one person's own things (and their agents')."""
    now = now or utcnow()
    pid = project.id
    agent_ids = list(db.scalars(select(Agent.id).where(Agent.owner_user_id == user_id)))
    out: list[TidyItem] = []

    def add(key: str, etype: str, row: Any, title: str, line: str) -> None:
        out.append(
            TidyItem(
                key=key,
                ref=f"{etype}:{row.id}",
                title=title,
                url=entity_url(db, project.slug, etype, row),
                line=line,
            )
        )

    # tasks in Doing that nobody touched for a long time (mine, or my agents')
    assignee = [Task.assignee_user_id == user_id]
    if agent_ids:
        assignee.append(Task.assignee_agent_id.in_(agent_ids))
    for t in db.scalars(
        select(Task)
        .where(
            Task.project_id == pid,
            Task.status == "doing",
            or_(*assignee),
            Task.updated_at < now - timedelta(days=STALE_DOING_DAYS),
        )
        .order_by(Task.updated_at)
        .limit(TIDY_LIMIT)
    ):
        days = (now - t.updated_at).days
        add(
            "stale_doing",
            "task",
            t,
            t.title,
            f"In Doing for {days} days: finish it or move it back.",
        )
    # old draft results
    for f in db.scalars(
        select(Finding)
        .where(
            Finding.project_id == pid,
            Finding.status == "draft",
            _mine(Finding, user_id, agent_ids),
            Finding.created_at < now - timedelta(days=OLD_DRAFT_DAYS),
        )
        .order_by(Finding.created_at)
        .limit(TIDY_LIMIT)
    ):
        days = (now - f.created_at).days
        add("old_draft", "finding", f, f.title, f"A draft for {days} days: share it or discard it.")
    # decisions proposed long ago
    for d in db.scalars(
        select(Decision)
        .where(
            Decision.project_id == pid,
            Decision.status == "proposed",
            _mine(Decision, user_id, agent_ids),
            Decision.created_at < now - timedelta(days=LONG_PROPOSED_DAYS),
        )
        .order_by(Decision.created_at)
        .limit(TIDY_LIMIT)
    ):
        days = (now - d.created_at).days
        add(
            "long_proposed",
            "decision",
            d,
            d.title,
            f"Proposed {days} days ago: accept or reject it.",
        )
    # my datasets with no location
    located = select(Pointer.owner_id).where(
        Pointer.project_id == pid, Pointer.owner_type == "dataset"
    )
    for ds in db.scalars(
        select(Dataset)
        .where(
            Dataset.project_id == pid,
            Dataset.status != "deprecated",
            _mine(Dataset, user_id, agent_ids),
            Dataset.id.not_in(located),
            or_(Dataset.source_url.is_(None), cast(Dataset.source_url, String) == ""),
        )
        .order_by(Dataset.created_at)
        .limit(TIDY_LIMIT)
    ):
        add("no_location", "dataset", ds, ds.name, "No location: add where the files are.")
    # one of each kind first, then the rest, at most 3
    first: list[TidyItem] = []
    rest: list[TidyItem] = []
    for i in out:
        (rest if any(f.key == i.key for f in first) else first).append(i)
    items = (first + rest)[:TIDY_LIMIT]
    for i in items:
        if i.key == "no_location":
            i.url = f"{i.url}?fix=location"
    return items


def visible_filter(db: Session, project: Project, actor: Any) -> Any:
    """`visible(type, id)` for a guest (None for full members)."""
    from cairn.permissions import visibility_for

    vis = visibility_for(db, project, actor)
    return None if vis.full else vis.allows


__all__ = [
    "Gap",
    "ItemHealth",
    "ProjectHealth",
    "TidyItem",
    "count_missing",
    "item_health",
    "project_health",
    "tidy_up",
]
