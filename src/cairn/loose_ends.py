"""Loose ends (graph design, Phase 2): gaps in the record that a person or an agent can close.

Eight fixed rules, no settings (principle: one computed signal, no configuration UI). Each row
has one cheap action and can be ignored.

| rule                 | what                                                             | after  | action        |
|----------------------|------------------------------------------------------------------|--------|---------------|
| agent_unchecked      | a result an agent made that nobody checked or was asked to check  | 7 days | open (Review) |
| result_no_evidence   | a result with no run, data, paper or result behind it            | 1 day  | link evidence |
| result_one_run       | a result that rests on one run, and that run has no other seeds  | 1 day  | open the run  |
| decision_no_evidence | an accepted decision with nothing linked as evidence             | 1 day  | link evidence |
| idea_untested        | an idea (new, discussing, planned) with no run or result         | 14 days| plan a run    |
| question_open        | an open question nobody marked as answered                       | 14 days| open          |
| run_orphan           | a finished run that no result, idea, doc or other run links to   | 7 days | open          |
| dataset_unused       | a dataset no run or step used                                     | 14 days| open          |

One row per item (the first rule in the table wins). Rows are sorted by the table order, then
oldest first. Evidence links that touch an idea or a question mean "tests", not "rests on", so
they are not evidence of a result here.

Ignore: "Ignore" hides one row (rule + item) for the whole team. It is kept in
`Project.settings["loose_ends_ignored"]` (a list of "rule type:id" strings): the smallest
storage that works, with no migration, and it is part of `project.md`, so it survives a rebuild
of the database from the project folder. Undo removes the entry again.

Nothing here commits; the API and MCP callers do.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from cairn.auth import Actor
from cairn.db import utcnow
from cairn.entities import entity_url
from cairn.models.core import Agent, Link, Project, User
from cairn.models.data import Dataset, Pointer
from cairn.models.ideas import Idea
from cairn.models.log import Finding, Run, Step
from cairn.models.talk import Thread
from cairn.models.tasks import Decision

RULES: tuple[str, ...] = (
    "agent_unchecked",
    "result_no_evidence",
    "result_one_run",
    "decision_no_evidence",
    "idea_untested",
    "question_open",
    "run_orphan",
    "dataset_unused",
)
# short words for each rule (event summaries, MCP text)
RULE_WORDS: dict[str, str] = {
    "agent_unchecked": "agent result not checked",
    "result_no_evidence": "result without evidence",
    "result_one_run": "result on one run",
    "decision_no_evidence": "decision without evidence",
    "idea_untested": "idea not tested",
    "question_open": "question not answered",
    "run_orphan": "run linked to nothing",
    "dataset_unused": "dataset not used",
}
RULE_PLURALS: dict[str, str] = {
    "agent_unchecked": "agent results not checked",
    "result_no_evidence": "results without evidence",
    "result_one_run": "results on one run",
    "decision_no_evidence": "decisions without evidence",
    "idea_untested": "ideas not tested",
    "question_open": "questions not answered",
    "run_orphan": "runs linked to nothing",
    "dataset_unused": "datasets not used",
}
AGE_DAYS: dict[str, int] = {
    "agent_unchecked": 7,
    "result_no_evidence": 1,
    "result_one_run": 1,
    "decision_no_evidence": 1,
    "idea_untested": 14,
    "question_open": 14,
    "run_orphan": 7,
    "dataset_unused": 14,
}
TEST_TYPES = ("idea", "thread")  # evidence to these means "tests"
IDEA_OPEN = ("raw", "discussing", "planned")
SETTING = "loose_ends_ignored"
MAX_IGNORED = 500  # oldest entries drop out first
PER_RULE = 50  # rows looked at per rule (oldest first)

Visible = Callable[[str, str], bool]


class Action(BaseModel):
    """The one cheap action of a row. `url` opens the place that fixes it; `api` (when set) is a
    write the web app can make directly (POST <project api><path> with `body`)."""

    kind: str  # link_evidence | plan_run | open
    label: str
    url: str = ""
    api: dict[str, Any] | None = None  # {"method": "POST", "path": "/ideas/3/test", "body": {...}}


class LooseEnd(BaseModel):
    rule: str
    ref: str  # "type:id" (the ids that links use)
    key: str  # the ref people and agents type: "idea:3", "dataset:station-snow-depth", "run:<id>"
    type: str
    title: str
    url: str
    why: str  # one plain line
    action: Action
    age_days: int


class LooseEndsOut(BaseModel):
    items: list[LooseEnd]
    total: int
    ignored: int  # rows hidden by Ignore


class IgnoreIn(BaseModel):
    rule: str
    ref: str
    undo: bool = False  # true = show the row again


class IgnoreOut(BaseModel):
    ok: bool
    ignored: int


# --------------------------------------------------------------------------- helpers


def _age(now: datetime, ts: datetime | None) -> int:
    if ts is None:
        return 0
    if ts.tzinfo is None:
        from datetime import UTC

        ts = ts.replace(tzinfo=UTC)
    return max(0, (now - ts).days)


def friendly_key(etype: str, row: Any) -> str:
    """The ref people type: numbers for numbered items, slugs for datasets, else the id."""
    number = getattr(row, "number", None)
    if number is not None:
        return f"{etype}:{number}"
    slug = getattr(row, "slug", None)
    if etype == "dataset" and slug:
        return f"dataset:{slug}"
    return f"{etype}:{row.id}"


def ignored_set(project: Project) -> set[str]:
    raw = (project.settings or {}).get(SETTING) or []
    return {str(x) for x in raw if isinstance(x, str)}


def _ignore_key(rule: str, ref: str) -> str:
    return f"{rule} {ref}"


def _days(n: int) -> str:
    return "1 day" if n == 1 else f"{n} days"


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


# --------------------------------------------------------------------------- rules


class _Rows:
    """Collects rows; the first rule that names an item wins."""

    def __init__(self, db: Session, project: Project, now: datetime):
        self.db, self.project, self.now = db, project, now
        self.items: dict[str, LooseEnd] = {}

    def add(self, rule: str, etype: str, row: Any, title: str, why: str, action: Action) -> None:
        ref = f"{etype}:{row.id}"
        if ref in self.items:
            return
        url = entity_url(self.db, self.project.slug, etype, row)
        if action.url.startswith("?"):
            action = action.model_copy(update={"url": url + action.url})
        elif not action.url:
            action = action.model_copy(update={"url": url})
        self.items[ref] = LooseEnd(
            rule=rule,
            ref=ref,
            key=friendly_key(etype, row),
            type=etype,
            title=title,
            url=url,
            why=why,
            action=action,
            age_days=_age(self.now, row.created_at),
        )


def _before(now: datetime, rule: str) -> datetime:
    return now - timedelta(days=AGE_DAYS[rule])


def _agent_names(db: Session, ids: set[str]) -> dict[str, str]:
    if not ids:
        return {}
    return dict(db.execute(select(Agent.id, Agent.name).where(Agent.id.in_(ids))).all())


def _user_names(db: Session, ids: set[str]) -> dict[str, str]:
    if not ids:
        return {}
    return dict(db.execute(select(User.id, User.name).where(User.id.in_(ids))).all())


def _evidence_of(db: Session, pid: str, ids: list[str]) -> dict[str, list[tuple[str, str]]]:
    """{finding id: [(type, id)]} of what each result rests on (tests of ideas left out)."""
    out: dict[str, list[tuple[str, str]]] = defaultdict(list)
    if not ids:
        return out
    for src, dt, di in db.execute(
        select(Link.src_id, Link.dst_type, Link.dst_id).where(
            Link.project_id == pid,
            Link.src_type == "finding",
            Link.src_id.in_(ids),
            Link.rel == "evidence",
            Link.dst_type.not_in(TEST_TYPES),
        )
    ):
        out[src].append((dt, di))
    return out


def _check_requested(db: Session, pid: str, ids: list[str]) -> set[str]:
    """Ids of the results with a check request (`finding.check_requested`)."""
    from cairn.models.core import Event

    if not ids:
        return set()
    return set(
        db.scalars(
            select(Event.entity_id).where(
                Event.project_id == pid,
                Event.entity_type == "finding",
                Event.kind == "finding.check_requested",
                Event.entity_id.in_(ids),
            )
        )
    )


def _rules_results(rows: _Rows) -> None:
    db, project, now = rows.db, rows.project, rows.now
    pid = project.id
    findings = list(
        db.scalars(
            select(Finding)
            .where(
                Finding.project_id == pid,
                Finding.status != "retracted",
                Finding.created_at < _before(now, "result_no_evidence"),
            )
            .order_by(Finding.created_at)
        )
    )
    if not findings:
        return
    evidence = _evidence_of(db, pid, [f.id for f in findings])

    # agent_unchecked
    agents = _agent_names(db, {f.created_by_agent_id for f in findings if f.created_by_agent_id})
    people = _user_names(db, {f.created_by_user_id for f in findings if f.created_by_user_id})
    limit = _before(now, "agent_unchecked")
    # a result someone was asked to check is in that person's inbox already: not a loose end
    asked = _check_requested(db, pid, [f.id for f in findings if f.created_by_agent_id])
    n = 0
    for f in findings:
        if n >= PER_RULE:
            break
        if f.id in asked:
            continue
        if f.created_by_agent_id and f.checked_at is None and f.created_at < limit:
            who = agents.get(f.created_by_agent_id, "an agent")
            person = people.get(f.created_by_user_id or "")
            if person:
                who = f"{who} (for {person.split()[0]})"
            rows.add(
                "agent_unchecked",
                "finding",
                f,
                f.title,
                f"Made by {who} {_days(_age(now, f.created_at))} ago; nobody checked it yet",
                Action(kind="open", label="Review"),
            )
            n += 1

    # result_no_evidence
    n = 0
    for f in findings:
        if n >= PER_RULE:
            break
        if not evidence.get(f.id):
            rows.add(
                "result_no_evidence",
                "finding",
                f,
                f.title,
                "No run, data, paper or result behind it yet",
                Action(kind="link_evidence", label="Link evidence", url="?fix=run"),
            )
            n += 1

    # result_one_run: exactly one piece of evidence, a run, and that run has no other seeds
    single: dict[str, str] = {}
    for f in findings:
        ev = evidence.get(f.id, [])
        if len(ev) == 1 and ev[0][0] == "run":
            single[f.id] = ev[0][1]
    if single:
        from cairn.experiments import project_seed_groups

        member, _groups = project_seed_groups(db, project)
        runs = {r.id: r for r in db.scalars(select(Run).where(Run.id.in_(set(single.values()))))}
        n = 0
        for f in findings:
            rid = single.get(f.id)
            run = runs.get(rid or "")
            if run is None or rid in member or n >= PER_RULE:
                continue
            rows.add(
                "result_one_run",
                "finding",
                f,
                f.title,
                f'Rests on one run ("{run.name}") and no repeat with another seed',
                Action(
                    kind="open",
                    label="Open run",
                    url=entity_url(db, project.slug, "run", run),
                ),
            )
            n += 1


def _rule_decisions(rows: _Rows) -> None:
    db, project, now = rows.db, rows.project, rows.now
    pid = project.id
    decisions = list(
        db.scalars(
            select(Decision)
            .where(
                Decision.project_id == pid,
                Decision.status == "accepted",
                Decision.created_at < _before(now, "decision_no_evidence"),
            )
            .order_by(Decision.created_at)
            .limit(PER_RULE * 2)
        )
    )
    if not decisions:
        return
    ids = [d.id for d in decisions]
    backed = set(
        db.scalars(
            select(Link.src_id).where(
                Link.project_id == pid,
                Link.src_type == "decision",
                Link.src_id.in_(ids),
                or_(
                    Link.rel == "evidence",
                    (Link.rel == "relates")
                    & Link.dst_type.in_(
                        ("finding", "run", "dataset", "pointer", "paper", "step", "thread")
                    ),
                ),
            )
        )
    ) | set(
        db.scalars(
            select(Link.dst_id).where(
                Link.project_id == pid,
                Link.dst_type == "decision",
                Link.dst_id.in_(ids),
                Link.rel == "evidence",
                Link.src_type == "finding",
            )
        )
    )
    for d in decisions:
        if d.id in backed:
            continue
        rows.add(
            "decision_no_evidence",
            "decision",
            d,
            d.title,
            "Accepted with no result, run or data linked as evidence",
            Action(kind="link_evidence", label="Link evidence", url="?fix=evidence"),
        )


def _rule_ideas(rows: _Rows) -> None:
    db, project, now = rows.db, rows.project, rows.now
    pid = project.id
    ideas = list(
        db.scalars(
            select(Idea)
            .where(
                Idea.project_id == pid,
                Idea.status.in_(IDEA_OPEN),
                Idea.created_at < _before(now, "idea_untested"),
            )
            .order_by(Idea.created_at)
            .limit(PER_RULE * 2)
        )
    )
    if not ideas:
        return
    ids = [i.id for i in ideas]
    tested = set(
        db.scalars(
            select(Link.src_id).where(
                Link.project_id == pid,
                Link.src_type == "idea",
                Link.src_id.in_(ids),
                Link.dst_type.in_(("run", "finding")),
            )
        )
    ) | set(
        db.scalars(
            select(Link.dst_id).where(
                Link.project_id == pid,
                Link.dst_type == "idea",
                Link.dst_id.in_(ids),
                Link.src_type.in_(("run", "finding")),
            )
        )
    )
    for i in ideas:
        if i.id in tested:
            continue
        days = _age(now, i.created_at)
        rows.add(
            "idea_untested",
            "idea",
            i,
            i.title,
            f"No run or result after {_days(days)}",
            Action(
                kind="plan_run",
                label="Plan a run",
                api={"method": "POST", "path": f"/ideas/{i.number}/test", "body": {"kind": "run"}},
            ),
        )


def _rule_questions(rows: _Rows) -> None:
    db, project, now = rows.db, rows.project, rows.now
    for t in db.scalars(
        select(Thread)
        .where(
            Thread.project_id == project.id,
            Thread.category == "question",
            Thread.status == "open",
            Thread.created_at < _before(now, "question_open"),
        )
        .order_by(Thread.created_at)
        .limit(PER_RULE)
    ):
        rows.add(
            "question_open",
            "thread",
            t,
            t.title,
            f"Open for {_days(_age(now, t.created_at))}, no answer marked",
            Action(kind="open", label="Answer"),
        )


def _rule_runs(rows: _Rows) -> None:
    db, project, now = rows.db, rows.project, rows.now
    pid = project.id
    runs = list(
        db.scalars(
            select(Run)
            .where(
                Run.project_id == pid,
                Run.status == "done",
                Run.created_at < _before(now, "run_orphan"),
            )
            .order_by(Run.created_at)
            .limit(PER_RULE * 4)
        )
    )
    if not runs:
        return
    ids = [r.id for r in runs]
    # anything that is not the run's own trail: its steps, and its inputs (derived_from,
    # produced_by going out) do not say why the run matters
    linked = set(
        db.scalars(
            select(Link.dst_id).where(
                Link.project_id == pid,
                Link.dst_type == "run",
                Link.dst_id.in_(ids),
                Link.src_type != "step",
            )
        )
    ) | set(
        db.scalars(
            select(Link.src_id).where(
                Link.project_id == pid,
                Link.src_type == "run",
                Link.src_id.in_(ids),
                Link.rel.not_in(("derived_from", "produced_by")),
                Link.dst_type != "step",
            )
        )
    )
    n = 0
    for r in runs:
        if r.id in linked or n >= PER_RULE:
            continue
        rows.add(
            "run_orphan",
            "run",
            r,
            r.name,
            f"Done {_days(_age(now, r.created_at))} ago; no result or idea links to it",
            Action(kind="open", label="Open"),
        )
        n += 1


def _rule_datasets(rows: _Rows) -> None:
    db, project, now = rows.db, rows.project, rows.now
    pid = project.id
    datasets = list(
        db.scalars(
            select(Dataset)
            .where(
                Dataset.project_id == pid,
                Dataset.status != "deprecated",
                Dataset.role != "output",
                Dataset.created_at < _before(now, "dataset_unused"),
            )
            .order_by(Dataset.created_at)
            .limit(PER_RULE * 2)
        )
    )
    if not datasets:
        return
    ids = [d.id for d in datasets]
    pointer_owner = dict(
        db.execute(
            select(Pointer.id, Pointer.owner_id).where(
                Pointer.project_id == pid,
                Pointer.owner_type == "dataset",
                Pointer.owner_id.in_(ids),
            )
        ).all()
    )
    used: set[str] = set()
    for dt, di in db.execute(
        select(Link.dst_type, Link.dst_id).where(
            Link.project_id == pid,
            or_(
                (Link.dst_type == "dataset") & Link.dst_id.in_(ids),
                (Link.dst_type == "pointer") & Link.dst_id.in_(list(pointer_owner) or [""]),
            ),
            or_(
                (Link.rel == "derived_from") & Link.src_type.in_(("run", "step", "dataset")),
                (Link.rel == "evidence") & (Link.src_type == "finding"),
            ),
        )
    ):
        used.add(di if dt == "dataset" else pointer_owner.get(di, ""))
    # a step or run that pinned the data counts too (it used it, even if the link is gone)
    for owner in (Run, Step):
        for (pins,) in db.execute(
            select(owner.data_used).where(owner.project_id == pid, owner.data_used.is_not(None))
        ):
            for p in pins or []:
                if isinstance(p, dict) and p.get("type") == "dataset":
                    used.add(str(p.get("id")))
                elif isinstance(p, dict) and p.get("type") == "pointer":
                    used.add(pointer_owner.get(str(p.get("id")), ""))
    for d in datasets:
        if d.id in used:
            continue
        rows.add(
            "dataset_unused",
            "dataset",
            d,
            d.name,
            f"No run or step used it in {_days(_age(now, d.created_at))}",
            Action(kind="open", label="Open"),
        )


RULE_FNS = (
    _rules_results,
    _rule_decisions,
    _rule_ideas,
    _rule_questions,
    _rule_runs,
    _rule_datasets,
)


# --------------------------------------------------------------------------- public API


def loose_ends(
    db: Session,
    project: Project,
    visible: Visible | None = None,
    now: datetime | None = None,
    include_ignored: bool = False,
) -> LooseEndsOut:
    """Every loose end of the project (rule order, then oldest first)."""
    now = now or utcnow()
    rows = _Rows(db, project, now)
    for fn in RULE_FNS:
        fn(rows)
    ignored = ignored_set(project)
    order = {r: i for i, r in enumerate(RULES)}
    items = sorted(rows.items.values(), key=lambda x: (order[x.rule], -x.age_days, x.title))
    if visible is not None:
        items = [i for i in items if visible(i.type, i.ref.partition(":")[2])]
    hidden = 0
    if not include_ignored:
        kept = [i for i in items if _ignore_key(i.rule, i.ref) not in ignored]
        hidden = len(items) - len(kept)
        items = kept
    return LooseEndsOut(items=items, total=len(items), ignored=hidden)


def count(db: Session, project: Project, visible: Visible | None = None) -> int:
    return loose_ends(db, project, visible).total


def set_ignored(
    db: Session, project: Project, actor: Actor, rule: str, ref: str, undo: bool = False
) -> int:
    """Ignore one row (or show it again with undo=True). Records an event; does not commit.
    Returns how many rows are ignored now. Raises ValueError for a bad rule or ref."""
    from cairn.entities import entity_title, get_entity, type_word
    from cairn.events import record_event

    if rule not in RULES:
        raise ValueError(f"Unknown rule {rule!r}. Use one of: {', '.join(RULES)}.")
    etype, _, key = (ref or "").partition(":")
    etype = {"result": "finding", "question": "thread"}.get(etype.strip(), etype.strip())
    row = get_entity(db, project.id, etype, key.strip()) if key.strip() else None
    if row is None:
        raise ValueError('Use ref="type:id" of an item in this project, e.g. "idea:3".')
    full = f"{etype}:{row.id}"
    entry = _ignore_key(rule, full)
    settings = dict(project.settings or {})
    current = [x for x in (settings.get(SETTING) or []) if isinstance(x, str)]
    if undo:
        if entry not in current:
            return len(current)
        current = [x for x in current if x != entry]
    else:
        if entry in current:
            return len(current)
        current = (current + [entry])[-MAX_IGNORED:]
    if current:
        settings[SETTING] = current
    else:
        settings.pop(SETTING, None)
    project.settings = settings  # a new dict, so the JSON column is saved
    db.flush()
    title = entity_title(etype, row)
    verb = "Showed again" if undo else "Ignored"
    record_event(
        db,
        project.id,
        actor,
        "project.loose_end_unignored" if undo else "project.loose_end_ignored",
        "project",
        project.id,
        f'{verb} a loose end ({RULE_WORDS[rule]}): {type_word(etype)} "{title[:60]}"',
        {"rule": rule, "ref": full},
    )
    return len(current)


def briefing_line(db: Session, project: Project, actor: Any = None) -> str | None:
    """One line for an agent's briefing, or None when there are no loose ends."""
    from cairn.record_health import visible_filter

    vis = visible_filter(db, project, actor) if actor is not None else None
    out = loose_ends(db, project, vis)
    if not out.total:
        return None
    by: dict[str, int] = defaultdict(int)
    for i in out.items:
        by[i.rule] += 1
    top = ", ".join(
        f"{n} {RULE_WORDS[r] if n == 1 else RULE_PLURALS[r]}"
        for r, n in sorted(by.items(), key=lambda kv: RULES.index(kv[0]))[:3]
    )
    return (
        f"{out.total} {_plural(out.total, 'loose end', 'loose ends')} you could take ({top}). "
        "Call gaps(project) for the list."
    )


def as_text(out: LooseEndsOut, limit: int = 20) -> str:
    """The list as short text lines with refs, for agents (MCP gaps)."""
    if not out.items:
        return "No loose ends. Every result has evidence, every idea is being tested."
    lines = [
        f"{out.total} {_plural(out.total, 'loose end', 'loose ends')} (oldest first per rule):"
    ]
    for i in out.items[:limit]:
        nxt = {
            "link_evidence": "link evidence",
            "plan_run": "plan a run",
            "open": "look at it",
        }.get(i.action.kind, i.action.label.lower())
        lines.append(f'- {i.key} "{i.title[:70]}": {i.why} [{i.rule}; next: {nxt}]')
    if out.total > limit:
        lines.append(f"... and {out.total - limit} more.")
    return "\n".join(lines)
