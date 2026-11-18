"""Module B (log): steps router. Prefix: /api/projects/{slug}/steps.

A step says what was done, why and how. Inputs and outputs are links:
  step  -derived_from->  input     (the step used the input)
  output -produced_by->  step      (the step produced the output)

Routes:
  GET    ""                 list (?stage=&status=&run_id=&actor=&actor_kind=&source=&since=&until=&q=)
  POST   ""                 log a step (default status "done")
  POST   "/start"           start a step now (status "running")
  GET    "/{step_id}"
  PATCH  "/{step_id}"       edit; `inputs`/`outputs` replace the link sets when given
  POST   "/{step_id}/finish"  finish a running step (status, exit code, outputs)
  DELETE "/{step_id}"

This file also holds small helpers shared by the other log routers (refs, link sets, outputs).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from cairn import entities, search
from cairn.auth import Actor
from cairn.db import PageParams, page_params, utcnow
from cairn.events import record_event
from cairn.links import (
    LinkError,
    Ref,
    add_link,
    issue_impact,
    open_issue_impact,
    remove_link,
    remove_links_of,
)
from cairn.models.core import Event, Link, Project
from cairn.models.log import Run, Step
from cairn.permissions import ProjectContext, project_dep
from cairn.schemas.core import EntityInfoOut, IssueHit, Page
from cairn.schemas.log import (
    RefIn,
    StepFinishIn,
    StepIn,
    StepOut,
    StepPatch,
    StepStartIn,
)
from cairn.wikilinks import sync_mentions_safe

router = APIRouter(tags=["log"])


# --------------------------------------------------------------------------- shared helpers


def split_csv(value: str | None) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


def parse_dt(value: str | None, name: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as e:
        raise HTTPException(422, f"Bad {name}: use an ISO date or datetime") from e


def duration_s(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    return max(0.0, (end - start).total_seconds())


def resolve_refs(db: Session, project: Project, refs: Iterable[RefIn], what: str) -> list[Ref]:
    """Turn request refs (id, number, slug or title) into real (type, id) refs of this project."""
    out: list[Ref] = []
    for ref in refs:
        row = entities.get_entity(db, project.id, ref.type, ref.id)
        if row is None:
            raise HTTPException(422, f"{what} {ref.type}:{ref.id} was not found in this project")
        r = Ref(ref.type, row.id)
        if r not in out:
            out.append(r)
    return out


def set_links(
    db: Session,
    project: Project,
    actor: Actor,
    links: list[tuple[Ref, str, Ref]],
    keep: list[Link] | None = None,
) -> tuple[list[Link], list[Link]]:
    """Make the current link set equal to `links`.

    `keep` is the existing set (links that are not wanted any more are removed).
    No events are recorded here: the caller records one event that describes the change.
    Returns (added, removed).
    """
    want = {(s, rel, d) for s, rel, d in links}
    removed: list[Link] = []
    have: set[tuple[Ref, str, Ref]] = set()
    for link in keep or []:
        key = (Ref(link.src_type, link.src_id), link.rel, Ref(link.dst_type, link.dst_id))
        if key in want:
            have.add(key)
        else:
            removed.append(link)
            remove_link(db, project.id, actor, link, record=False)
    added: list[Link] = []
    for s, rel, d in links:
        if (s, rel, d) in have:
            continue
        try:
            added.append(add_link(db, project.id, actor, s, rel, d, record=False))
        except LinkError as e:
            raise HTTPException(422, str(e)) from e
        have.add((s, rel, d))
    return added, removed


def infos(
    db: Session, project: Project, refs: Iterable[tuple[str, str]]
) -> dict[tuple[str, str], EntityInfoOut]:
    found = entities.resolve_many(db, project, list(refs))
    return {k: EntityInfoOut(**v.as_dict()) for k, v in found.items()}


def ref_strings(refs: Iterable[Ref]) -> list[str]:
    return [str(r) for r in refs]


def guess_source(actor: Actor) -> str:
    if actor.agent is not None:
        return "mcp"
    if actor.token is not None:
        return "cli"
    return "web"


def get_run(db: Session, project: Project, key: str | None) -> Run | None:
    if not key:
        return None
    run = db.scalar(select(Run).where(Run.project_id == project.id, Run.id == key))
    if run is None:
        raise HTTPException(422, f"Run {key} was not found in this project")
    return run


# --------------------------------------------------------------------------- step output


def _step_links(db: Session, step_ids: list[str]) -> tuple[list[Link], list[Link]]:
    if not step_ids:
        return [], []
    ins = list(
        db.scalars(
            select(Link)
            .where(Link.src_type == "step", Link.src_id.in_(step_ids), Link.rel == "derived_from")
            .order_by(Link.created_at)
        )
    )
    outs = list(
        db.scalars(
            select(Link)
            .where(Link.dst_type == "step", Link.dst_id.in_(step_ids), Link.rel == "produced_by")
            .order_by(Link.created_at)
        )
    )
    return ins, outs


IssueImpact = dict[Ref, list[tuple[str, int, Ref]]]


def known_issues(
    db: Session,
    project: Project,
    refs: Iterable[Ref | tuple[str, str]],
    impact_map: IssueImpact | None = None,
) -> dict[Ref, list[IssueHit]]:
    """Unresolved issues (open/confirmed) that may affect each entity: directly, through its
    inputs and upstream data, or (for a result) through its evidence. Nearest first."""
    if impact_map is None:
        impact_map = open_issue_impact(db, project.id)
    wanted = {Ref(*r): impact_map[Ref(*r)] for r in refs if Ref(*r) in impact_map}
    if not wanted:
        return {}
    keys: list[tuple[str, str]] = []
    for hits in wanted.values():
        for issue_id, _depth, via in hits:
            keys += [("issue", issue_id), (via.type, via.id)]
    info = infos(db, project, keys)
    out: dict[Ref, list[IssueHit]] = {}
    for ref, hits in wanted.items():
        seen: set[str] = set()
        found: list[IssueHit] = []
        for issue_id, depth, via in sorted(hits, key=lambda h: h[1]):
            issue, via_info = info.get(("issue", issue_id)), info.get((via.type, via.id))
            if issue is None or via_info is None or issue_id in seen:
                continue
            seen.add(issue_id)
            found.append(IssueHit(issue=issue, via=via_info, depth=depth))
        out[ref] = found
    return out


# Work that is made from data or code at one point in time: when it was made before an issue that
# affects it was fixed, it was made with the bug.
MADE_AT_TYPES = ("run", "step", "finding")


def issue_fixed_times(
    db: Session, project_id: str, issue_ids: Iterable[str]
) -> dict[str, datetime]:
    """When each (now fixed) issue was last marked fixed, from the event log. Falls back to the
    issue's updated_at when no event says so (e.g. an issue reported as already fixed)."""
    from cairn.models.data import Issue

    ids = list(set(issue_ids))
    if not ids:
        return {}
    out: dict[str, datetime] = {}
    events = db.scalars(
        select(Event)
        .where(
            Event.project_id == project_id,
            Event.entity_type == "issue",
            Event.entity_id.in_(ids),
            Event.kind.in_(("issue.resolved", "issue.status_changed", "issue.updated")),
        )
        .order_by(Event.seq)
    )
    for ev in events:
        payload = ev.payload or {}
        change = payload.get("status")  # REST: {"status": {"from", "to"}}
        changes = payload.get("changes")
        if not isinstance(change, dict) and isinstance(changes, dict):
            change = changes.get("status")  # MCP: {"changes": {"status": {"from", "to"}}}
        if isinstance(change, dict) and change.get("to") == "fixed":
            out[ev.entity_id] = ev.ts
    for issue_id, updated_at in db.execute(
        select(Issue.id, Issue.updated_at).where(Issue.id.in_([i for i in ids if i not in out]))
    ):
        out[issue_id] = updated_at
    return out


def _made_at(db: Session, refs: list[Ref]) -> dict[Ref, datetime]:
    """When the work behind each ref was done: started_at for runs and steps (an imported run
    may be recorded later than it ran), else created_at."""
    from cairn.models.log import Finding

    out: dict[Ref, datetime] = {}
    by_type: dict[str, list[str]] = defaultdict(list)
    for r in refs:
        by_type[r.type].append(r.id)
    for t, model in (("run", Run), ("step", Step)):
        if by_type.get(t):
            for rid, started, created in db.execute(
                select(model.id, model.started_at, model.created_at).where(model.id.in_(by_type[t]))
            ):
                out[Ref(t, rid)] = started or created
    if by_type.get("finding"):
        for rid, created in db.execute(
            select(Finding.id, Finding.created_at).where(Finding.id.in_(by_type["finding"]))
        ):
            out[Ref("finding", rid)] = created
    return out


def _aware(ts: datetime) -> datetime:
    from datetime import UTC

    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def fixed_issues(
    db: Session, project: Project, refs: Iterable[Ref | tuple[str, str]]
) -> dict[Ref, list[IssueHit]]:
    """Fixed issues that affected each run, step or result when it was made: it was made
    (directly or from upstream data or evidence) before the issue was fixed, so it was computed
    with the bug and may need a re-run. The steps and runs that fix the issue are left out.
    Each hit has `fixed_at`. Nearest first."""
    from cairn.models.data import Issue

    wanted_refs = [Ref(*r) for r in refs if r[0] in MADE_AT_TYPES]
    if not wanted_refs:
        return {}
    made = _made_at(db, wanted_refs)
    if not made:
        return {}
    fixed_ids = list(
        db.scalars(select(Issue.id).where(Issue.project_id == project.id, Issue.status == "fixed"))
    )
    fixed_at = issue_fixed_times(db, project.id, fixed_ids)
    # only issues fixed after the oldest of these entities can matter
    oldest = min(_aware(t) for t in made.values())
    relevant = [i for i, t in fixed_at.items() if _aware(t) > oldest]
    if not relevant:
        return {}
    impact_map = issue_impact(db, project.id, ("fixed",), relevant)
    fixers: dict[str, set[Ref]] = defaultdict(set)
    for link in db.scalars(
        select(Link).where(
            Link.project_id == project.id,
            Link.rel == "fixes",
            Link.dst_type == "issue",
            Link.dst_id.in_(relevant),
        )
    ):
        fixers[link.dst_id].add(Ref(link.src_type, link.src_id))
    wanted: dict[Ref, list[tuple[str, int, Ref]]] = {}
    for ref in wanted_refs:
        when = made.get(ref)
        if when is None or ref not in impact_map:
            continue
        hits = [
            h
            for h in impact_map[ref]
            if _aware(when) < _aware(fixed_at[h[0]]) and ref not in fixers[h[0]]
        ]
        if hits:
            wanted[ref] = hits
    if not wanted:
        return {}
    found = known_issues(db, project, list(wanted), wanted)
    for hits in found.values():
        for h in hits:
            if h.issue.id in fixed_at:
                h.fixed_at = _aware(fixed_at[h.issue.id])
    return found


def steps_out(db: Session, project: Project, rows: list[Step]) -> list[StepOut]:
    """StepOut for many steps, with inputs/outputs/run resolved in a few queries."""
    ins, outs = _step_links(db, [r.id for r in rows])
    refs: list[tuple[str, str]] = [(link.dst_type, link.dst_id) for link in ins]
    refs += [(link.src_type, link.src_id) for link in outs]
    refs += [("run", r.run_id) for r in rows if r.run_id]
    info = infos(db, project, refs)
    issues = known_issues(db, project, [Ref("step", r.id) for r in rows])
    old_issues = fixed_issues(db, project, [Ref("step", r.id) for r in rows])
    by_in: dict[str, list[EntityInfoOut]] = defaultdict(list)
    by_out: dict[str, list[EntityInfoOut]] = defaultdict(list)
    for link in ins:
        if (i := info.get((link.dst_type, link.dst_id))) is not None:
            by_in[link.src_id].append(i)
    for link in outs:
        if (i := info.get((link.src_type, link.src_id))) is not None:
            by_out[link.dst_id].append(i)
    result = []
    for r in rows:
        out = StepOut.model_validate(r)
        out.duration_s = duration_s(r.started_at, r.ended_at)
        out.inputs = by_in.get(r.id, [])
        out.outputs = by_out.get(r.id, [])
        out.run = info.get(("run", r.run_id)) if r.run_id else None
        out.open_issues = issues.get(Ref("step", r.id), [])
        out.fixed_issues = old_issues.get(Ref("step", r.id), [])
        result.append(out)
    return result


def step_out(db: Session, project: Project, row: Step) -> StepOut:
    return steps_out(db, project, [row])[0]


def _index(db: Session, step: Step) -> None:
    body = "\n".join(x for x in (step.why, step.how, step.command, step.git_repo) if x)
    search.index_entity(db, step.project_id, "step", step.id, step.title, body)


def _get_step(db: Session, project: Project, step_id: str) -> Step:
    step = db.scalar(select(Step).where(Step.project_id == project.id, Step.id == step_id))
    if step is None:
        raise HTTPException(404, "Step not found")
    return step


def _io_links(step: Step, inputs: list[Ref], outputs: list[Ref]) -> list[tuple[Ref, str, Ref]]:
    me = Ref("step", step.id)
    return [(me, "derived_from", r) for r in inputs] + [(r, "produced_by", me) for r in outputs]


def _check_io(inputs: list[Ref], outputs: list[Ref]) -> None:
    if any(r.type == "step" for r in outputs):
        raise HTTPException(422, "A step cannot be the output of another step")


# --------------------------------------------------------------------------- routes


@router.get("", response_model=Page[StepOut])
def list_steps(
    stage: str | None = Query(None, description="comma-separated stages"),
    status: str | None = Query(None, description="comma-separated statuses"),
    run_id: str | None = None,
    source: str | None = None,
    actor_id: str | None = Query(None, alias="actor", description="user id or agent id"),
    actor_kind: str | None = Query(None, pattern="^(user|agent)$"),
    since: str | None = None,
    until: str | None = None,
    order: str = Query("desc", pattern="^(asc|desc)$"),
    page: PageParams = Depends(page_params),
    ctx: ProjectContext = Depends(project_dep("viewer", "steps")),
) -> Page[StepOut]:
    db, project = ctx.db, ctx.project
    when = func.coalesce(Step.started_at, Step.created_at)
    stmt = select(Step).where(Step.project_id == project.id)
    if stages := split_csv(stage):
        stmt = stmt.where(Step.stage.in_(stages))
    if statuses := split_csv(status):
        stmt = stmt.where(Step.status.in_(statuses))
    if run_id:
        stmt = stmt.where(Step.run_id == run_id)
    if source:
        stmt = stmt.where(Step.source == source)
    if actor_id:
        stmt = stmt.where(
            or_(Step.created_by_user_id == actor_id, Step.created_by_agent_id == actor_id)
        )
    if actor_kind == "agent":
        stmt = stmt.where(Step.created_by_agent_id.is_not(None))
    elif actor_kind == "user":
        stmt = stmt.where(Step.created_by_agent_id.is_(None))
    if (dt := parse_dt(since, "since")) is not None:
        stmt = stmt.where(
            or_(Step.started_at >= dt, and_(Step.started_at.is_(None), Step.created_at >= dt))
        )
    if (dt := parse_dt(until, "until")) is not None:
        stmt = stmt.where(
            or_(Step.started_at < dt, and_(Step.started_at.is_(None), Step.created_at < dt))
        )
    if page.q:
        like = f"%{page.q.strip()}%"
        stmt = stmt.where(
            or_(
                Step.title.ilike(like),
                Step.why.ilike(like),
                Step.how.ilike(like),
                Step.command.ilike(like),
            )
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    stmt = stmt.order_by(when.desc() if order == "desc" else when.asc(), Step.id)
    rows = list(db.scalars(stmt.limit(page.limit).offset(page.offset)))
    return Page(items=steps_out(db, project, rows), total=total)


def _create_step(
    ctx: ProjectContext, body: StepIn | StepStartIn, *, status: str, kind: str, verb: str
) -> StepOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    inputs = resolve_refs(db, project, body.inputs, "Input")
    outputs = resolve_refs(db, project, body.outputs, "Output")
    _check_io(inputs, outputs)
    run = get_run(db, project, body.run_id)
    fields = body.model_dump(exclude={"inputs", "outputs", "source", "status"})
    step = Step(
        project_id=project.id,
        status=status,
        source=body.source or guess_source(actor),
        **{k: v for k, v in fields.items() if k != "run_id"},
        run_id=run.id if run else None,
        **actor.creator_fields(),
    )
    if status == "running" and step.started_at is None:
        step.started_at = utcnow()
    if status in ("done", "failed") and step.started_at is None and step.ended_at is not None:
        step.started_at = step.ended_at
    db.add(step)
    db.flush()
    set_links(db, project, actor, _io_links(step, inputs, outputs))
    mentions = sync_mentions_safe(db, project.id, actor, ("step", step.id), step.why, step.how)
    record_event(
        db,
        project.id,
        actor,
        kind,
        "step",
        step.id,
        f'{verb} step "{step.title}"',
        {
            "stage": step.stage,
            "status": step.status,
            "title": step.title,
            "why": step.why,
            "how": step.how,
            "command": step.command,
            "git_commit": step.git_commit,
            "run_id": step.run_id,
            "source": step.source,
            "inputs": ref_strings(inputs),
            "outputs": ref_strings(outputs),
            **mentions,
        },
    )
    _index(db, step)
    db.commit()
    return step_out(db, project, step)


@router.post("", response_model=StepOut, status_code=201)
def log_step(
    body: StepIn, ctx: ProjectContext = Depends(project_dep("editor", "steps"))
) -> StepOut:
    return _create_step(ctx, body, status=body.status, kind="step.logged", verb="Logged")


@router.post("/start", response_model=StepOut, status_code=201)
def start_step(
    body: StepStartIn, ctx: ProjectContext = Depends(project_dep("editor", "steps"))
) -> StepOut:
    return _create_step(ctx, body, status="running", kind="step.started", verb="Started")


@router.get("/{step_id}", response_model=StepOut)
def get_step(
    step_id: str, ctx: ProjectContext = Depends(project_dep("viewer", "steps"))
) -> StepOut:
    return step_out(ctx.db, ctx.project, _get_step(ctx.db, ctx.project, step_id))


def _current_io(db: Session, step: Step) -> tuple[list[Link], list[Link]]:
    return _step_links(db, [step.id])


@router.patch("/{step_id}", response_model=StepOut)
def update_step(
    step_id: str, body: StepPatch, ctx: ProjectContext = Depends(project_dep("editor", "steps"))
) -> StepOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    step = _get_step(db, project, step_id)
    data = body.model_dump(exclude_unset=True, exclude={"inputs", "outputs"})
    if "run_id" in data:
        run = get_run(db, project, data["run_id"])
        data["run_id"] = run.id if run else None
    for f in (
        "title",
        "stage",
        "status",
        "env",
        "why",
        "how",
        "command",
        "cwd",
        "git_repo",
        "git_commit",
    ):
        if f in data and data[f] is None:
            data.pop(f)  # null means "no change" for required columns
    changed = {k: v for k, v in data.items() if getattr(step, k) != v}
    for k, v in changed.items():
        setattr(step, k, v)
    payload: dict[str, Any] = {"stage": step.stage, "changed": sorted(changed)}
    if body.inputs is not None or body.outputs is not None:
        cur_in, cur_out = _current_io(db, step)
        inputs = (
            resolve_refs(db, project, body.inputs, "Input")
            if body.inputs is not None
            else [Ref(link.dst_type, link.dst_id) for link in cur_in]
        )
        outputs = (
            resolve_refs(db, project, body.outputs, "Output")
            if body.outputs is not None
            else [Ref(link.src_type, link.src_id) for link in cur_out]
        )
        _check_io(inputs, outputs)
        added, removed = set_links(
            db, project, actor, _io_links(step, inputs, outputs), keep=cur_in + cur_out
        )
        if added or removed:
            payload["inputs"] = ref_strings(inputs)
            payload["outputs"] = ref_strings(outputs)
            payload["changed"] = sorted({*changed, "links"})
    if not payload["changed"]:
        return step_out(db, project, step)
    if "status" in changed:
        payload["status"] = step.status
    if "why" in changed or "how" in changed:
        payload.update({k: getattr(step, k) for k in ("why", "how") if k in changed})
        payload.update(
            sync_mentions_safe(db, project.id, actor, ("step", step.id), step.why, step.how)
        )
    step.updated_at = utcnow()
    record_event(
        db,
        project.id,
        actor,
        "step.updated",
        "step",
        step.id,
        f'Updated step "{step.title}"',
        payload,
    )
    _index(db, step)
    db.commit()
    return step_out(db, project, step)


@router.post("/{step_id}/finish", response_model=StepOut)
def finish_step(
    step_id: str, body: StepFinishIn, ctx: ProjectContext = Depends(project_dep("editor", "steps"))
) -> StepOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    step = _get_step(db, project, step_id)
    status = body.status or ("failed" if body.exit_code not in (None, 0) else "done")
    if status in ("planned", "running"):
        raise HTTPException(422, "Finish a step with status done, failed or abandoned")
    outputs = resolve_refs(db, project, body.outputs, "Output")
    _check_io([], outputs)
    step.status = status
    step.exit_code = body.exit_code if body.exit_code is not None else step.exit_code
    step.ended_at = body.ended_at or utcnow()
    if step.started_at is None:
        step.started_at = step.ended_at
    mentions: dict[str, Any] = {}
    if body.how is not None and body.how != step.how:
        step.how = body.how
        mentions = {"how": step.how}
        mentions.update(
            sync_mentions_safe(db, project.id, actor, ("step", step.id), step.why, step.how)
        )
    me = Ref("step", step.id)
    for r in outputs:
        try:
            add_link(db, project.id, actor, r, "produced_by", me, record=False)
        except LinkError as e:
            raise HTTPException(422, str(e)) from e
    step.updated_at = utcnow()
    verb = {"done": "Finished", "failed": "Failed", "abandoned": "Abandoned"}[status]
    record_event(
        db,
        project.id,
        actor,
        "step.finished",
        "step",
        step.id,
        f'{verb} step "{step.title}"',
        {
            "stage": step.stage,
            "status": status,
            "exit_code": step.exit_code,
            "duration_s": duration_s(step.started_at, step.ended_at),
            "outputs": ref_strings(outputs),
            **mentions,
        },
    )
    _index(db, step)
    db.commit()
    return step_out(db, project, step)


@router.delete("/{step_id}", status_code=204)
def delete_step(
    step_id: str, ctx: ProjectContext = Depends(project_dep("editor", "steps"))
) -> None:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    step = _get_step(db, project, step_id)
    record_event(
        db,
        project.id,
        actor,
        "step.deleted",
        "step",
        step.id,
        f'Deleted step "{step.title}"',
        {"stage": step.stage, "title": step.title},
    )
    remove_links_of(db, ("step", step.id))
    search.remove_entity(db, "step", step.id)
    db.delete(step)
    db.commit()
