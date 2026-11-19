"""Module B (log): runs router. Prefix: /api/projects/{slug}/runs.

A run is one training or evaluation run: why it exists (intent), its config, metrics and lineage.

Routes:
  GET    ""                 list (?group=&status=&q=&sort=new|old|name|metric:<name>)
  GET    "/groups"          [{group, count}]
  GET    "/compare?ids=a,b,c"  config diff + metrics of 2 or 3 runs
  POST   ""                 register a run (`inputs` -> derived_from links)
  GET    "/{run_id}"        run + inputs, upstream, steps, results, issues that affect it
  PATCH  "/{run_id}"
  POST   "/{run_id}/metrics"  merge metrics
  DELETE "/{run_id}"
"""

from __future__ import annotations

import json
import math
from collections import deque
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from cairn import entities, search
from cairn.api.steps import (
    duration_s,
    existing_by_client_key,
    fixed_issues,
    infos,
    known_issues,
    parse_dt,
    ref_strings,
    resolve_refs,
    set_links,
    split_csv,
    steps_out,
)
from cairn.db import PageParams, page_params, utcnow
from cairn.events import record_event
from cairn.links import Ref, remove_links_of
from cairn.models.core import Link, Project
from cairn.models.log import Run, Step
from cairn.permissions import ProjectContext, project_dep
from cairn.redact import redact_for
from cairn.schemas.core import Page
from cairn.schemas.log import (
    CompareOut,
    CompareRow,
    GroupCount,
    IssueHit,
    MetricsIn,
    RunDetailOut,
    RunIn,
    RunOut,
    RunPatch,
)
from cairn.wikilinks import sync_mentions_safe

router = APIRouter(tags=["log"])

RUN_STAGE = "train"  # runs have no stage column; their events go in the "train" lane
MAX_UPSTREAM = 500
_LOWER_IS_BETTER = (
    "loss",
    "error",
    "err",
    "rmse",
    "mse",
    "mae",
    "mape",
    "crps",
    "bias",
    "perplexity",
    "ppl",
    "time",
    "latency",
    "wer",
    "cer",
    "fid",
)


def lower_is_better(metric: str) -> bool:
    name = metric.lower()
    return any(tok in name for tok in _LOWER_IS_BETTER)


def run_out(row: Run) -> RunOut:
    out = RunOut.model_validate(row)
    out.duration_s = duration_s(row.started_at, row.ended_at)
    return out


def runs_out(db: Session, project: Project, rows: list[Run]) -> list[RunOut]:
    """RunOut for a list, with the unresolved issues that may affect each run."""
    issues = known_issues(db, project, [Ref("run", r.id) for r in rows])
    old_issues = fixed_issues(db, project, [Ref("run", r.id) for r in rows])
    out = []
    for r in rows:
        o = run_out(r)
        o.open_issues = issues.get(Ref("run", r.id), [])
        o.fixed_issues = old_issues.get(Ref("run", r.id), [])
        out.append(o)
    return out


def _index(db: Session, run: Run) -> None:
    body = "\n".join(x for x in (run.group, run.intent, run.model_summary) if x)
    search.index_entity(db, run.project_id, "run", run.id, run.name, body)


def _get_run(db: Session, project: Project, run_id: str) -> Run:
    run = db.scalar(select(Run).where(Run.project_id == project.id, Run.id == run_id))
    if run is None:
        raise HTTPException(404, "Run not found")
    return run


def _check_compare_to(db: Session, project: Project, ids: list[str], me: str | None) -> list[str]:
    out: list[str] = []
    for rid in ids:
        if rid == me or rid in out:
            continue
        if db.scalar(select(Run.id).where(Run.project_id == project.id, Run.id == rid)) is None:
            raise HTTPException(422, f"Run {rid} (compare_to) was not found in this project")
        out.append(rid)
    return out


def _input_links(db: Session, run: Run) -> list[Link]:
    return list(
        db.scalars(
            select(Link)
            .where(Link.src_type == "run", Link.src_id == run.id, Link.rel == "derived_from")
            .order_by(Link.created_at)
        )
    )


# --------------------------------------------------------------------------- list


@router.get("", response_model=Page[RunOut])
def list_runs(
    group: str | None = Query(None, description="comma-separated groups; '-' = no group"),
    status: str | None = Query(None, description="comma-separated statuses"),
    since: str | None = None,
    until: str | None = None,
    sort: str = Query("new", description="new | old | name | metric:<name>"),
    page: PageParams = Depends(page_params),
    ctx: ProjectContext = Depends(project_dep("viewer", "runs")),
) -> Page[RunOut]:
    db, project = ctx.db, ctx.project
    stmt = select(Run).where(Run.project_id == project.id)
    if groups := split_csv(group):
        stmt = stmt.where(Run.group.in_(["" if g == "-" else g for g in groups]))
    if statuses := split_csv(status):
        stmt = stmt.where(Run.status.in_(statuses))
    if (dt := parse_dt(since, "since")) is not None:
        stmt = stmt.where(Run.created_at >= dt)
    if (dt := parse_dt(until, "until")) is not None:
        stmt = stmt.where(Run.created_at < dt)
    if page.q:
        like = f"%{page.q.strip()}%"
        stmt = stmt.where(
            or_(
                Run.name.ilike(like),
                Run.group.ilike(like),
                Run.intent.ilike(like),
                Run.model_summary.ilike(like),
            )
        )
    if sort.startswith("metric:"):
        # Metrics are JSON; sort in Python (fine for the size of a project's run list).
        key = sort.split(":", 1)[1]
        rows = list(db.scalars(stmt))
        low = lower_is_better(key)

        def sort_key(r: Run) -> tuple[int, float]:
            v = _num((r.metrics or {}).get(key))
            if v is None:
                return (1, 0.0)
            return (0, v if low else -v)

        rows.sort(key=sort_key)
        sliced = rows[page.offset : page.offset + page.limit]
        items = runs_out(db, project, sliced)
        return Page(items=redact_for(ctx.actor, items, "run", role=ctx.role), total=len(rows))
    order = {
        "new": (Run.created_at.desc(), Run.id.desc()),
        "old": (Run.created_at.asc(), Run.id.asc()),
        "name": (Run.name.asc(), Run.id.asc()),
    }.get(sort)
    if order is None:
        raise HTTPException(422, "sort must be new, old, name or metric:<name>")
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(db.scalars(stmt.order_by(*order).limit(page.limit).offset(page.offset)))
    items = runs_out(db, project, rows)
    return Page(items=redact_for(ctx.actor, items, "run", role=ctx.role), total=total)


@router.get("/groups", response_model=list[GroupCount])
def list_groups(ctx: ProjectContext = Depends(project_dep("viewer", "runs"))) -> list[GroupCount]:
    rows = ctx.db.execute(
        select(Run.group, func.count())
        .where(Run.project_id == ctx.project.id)
        .group_by(Run.group)
        .order_by(Run.group)
    ).all()
    return [GroupCount(group=g or "", count=n) for g, n in rows]


# --------------------------------------------------------------------------- compare


def flatten(value: Any, prefix: str = "") -> dict[str, Any]:
    """{"a": {"b": 1}} -> {"a.b": 1}. Lists stay as values."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, dict) and v:
                out.update(flatten(v, key))
            else:
                out[key] = v
        return out
    return {prefix: value} if prefix else {}


def _num(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float) and math.isfinite(value):
        return float(value)
    if isinstance(value, dict):  # e.g. {"value": 0.3} or {"last": 0.3}
        for k in ("value", "last", "best", "final", "mean"):
            if k in value:
                return _num(value[k])
    return None


_MISSING = object()


def _same(values: list[Any]) -> bool:
    keys = [
        json.dumps(v, sort_keys=True, default=str) if v is not _MISSING else "\0" for v in values
    ]
    return len(set(keys)) <= 1


@router.get("/compare", response_model=CompareOut)
def compare_runs(
    ids: str = Query(..., description="2 or 3 run ids, comma-separated"),
    ctx: ProjectContext = Depends(project_dep("viewer", "runs")),
) -> CompareOut:
    db, project = ctx.db, ctx.project
    run_ids = list(dict.fromkeys(split_csv(ids)))
    if not 2 <= len(run_ids) <= 3:
        raise HTTPException(422, "Pick 2 or 3 runs to compare")
    runs = [_get_run(db, project, rid) for rid in run_ids]
    flats = [flatten(r.config or {}) for r in runs]
    keys = sorted(set().union(*flats))
    config_rows = []
    for k in keys:
        values = [f.get(k, _MISSING) for f in flats]
        config_rows.append(
            CompareRow(
                key=k,
                values=[None if v is _MISSING else v for v in values],
                differs=not _same(values),
            )
        )
    # differing keys first, then the rest; both alphabetical
    config_rows.sort(key=lambda r: (not r.differs, r.key))
    mflats = [flatten(r.metrics or {}) for r in runs]
    metric_rows = []
    for k in sorted(set().union(*mflats)):
        values = [m.get(k, _MISSING) for m in mflats]
        nums = [_num(v) if v is not _MISSING else None for v in values]
        low = lower_is_better(k)
        best = None
        candidates = [(n, i) for i, n in enumerate(nums) if n is not None]
        if len(candidates) >= 2:
            best = (min(candidates) if low else max(candidates))[1]
        metric_rows.append(
            CompareRow(
                key=k,
                values=[None if v is _MISSING else v for v in values],
                differs=not _same(values),
                best=best,
                lower_is_better=low,
            )
        )
    outs = redact_for(ctx.actor, [run_out(r) for r in runs], "run", role=ctx.role)
    return CompareOut(runs=outs, config=config_rows, metrics=metric_rows)


# --------------------------------------------------------------------------- detail


def upstream_of(db: Session, start: Ref, limit: int = MAX_UPSTREAM) -> list[tuple[Ref, int]]:
    """Everything `start` was made from: follow outgoing derived_from / produced_by links.

    (run -derived_from-> dataset; dataset -produced_by-> step; step -derived_from-> input ...)
    Returns [(ref, depth)] without the start entity, nearest first.
    """
    seen = {start}
    out: list[tuple[Ref, int]] = []
    queue: deque[tuple[Ref, int]] = deque([(start, 0)])
    while queue and len(out) < limit:
        node, depth = queue.popleft()
        for link in db.scalars(
            select(Link).where(
                Link.src_type == node.type,
                Link.src_id == node.id,
                Link.rel.in_(("derived_from", "produced_by")),
            )
        ):
            r = Ref(link.dst_type, link.dst_id)
            if r in seen:
                continue
            seen.add(r)
            out.append((r, depth + 1))
            queue.append((r, depth + 1))
    return out


def issues_affecting(
    db: Session, project: Project, ref: Ref, upstream: list[tuple[Ref, int]]
) -> list[IssueHit]:
    """Issues whose `affects` targets are this entity or anything upstream of it."""
    depth_of: dict[Ref, int] = {ref: 0, **{r: d for r, d in upstream}}
    targets = list(depth_of)
    hits: list[tuple[Link, int]] = []
    for i in range(0, len(targets), 200):
        chunk = targets[i : i + 200]
        conds = [(Link.dst_type == r.type) & (Link.dst_id == r.id) for r in chunk]
        for link in db.scalars(
            select(Link).where(
                Link.project_id == project.id,
                Link.rel == "affects",
                Link.src_type == "issue",
                or_(*conds),
            )
        ):
            hits.append((link, depth_of[Ref(link.dst_type, link.dst_id)]))
    info = infos(
        db,
        project,
        [(link.src_type, link.src_id) for link, _ in hits]
        + [(link.dst_type, link.dst_id) for link, _ in hits],
    )
    out: list[IssueHit] = []
    seen: set[str] = set()
    for link, depth in sorted(hits, key=lambda h: h[1]):
        issue = info.get(("issue", link.src_id))
        via = info.get((link.dst_type, link.dst_id))
        if issue is None or via is None or link.src_id in seen:
            continue
        seen.add(link.src_id)
        out.append(IssueHit(issue=issue, via=via, depth=depth))
    return out


def run_detail(db: Session, project: Project, run: Run) -> RunDetailOut:
    base = run_out(run)
    me = Ref("run", run.id)
    in_links = _input_links(db, run)
    upstream = upstream_of(db, me)
    result_links = list(
        db.scalars(
            select(Link).where(
                Link.dst_type == "run",
                Link.dst_id == run.id,
                Link.rel == "evidence",
                Link.src_type == "finding",
            )
        )
    )
    refs = [(link.dst_type, link.dst_id) for link in in_links]
    refs += [tuple(r) for r, _ in upstream]
    refs += [(link.src_type, link.src_id) for link in result_links]
    refs += [("run", rid) for rid in run.compare_to or []]
    info = infos(db, project, refs)
    # the steps of this run: step.run set, or a step that lists the run as an output
    # (run -produced_by-> step, e.g. log_step(outputs=["run:<id>"]))
    produced_by = select(Link.dst_id).where(
        Link.project_id == project.id,
        Link.src_type == "run",
        Link.src_id == run.id,
        Link.rel == "produced_by",
        Link.dst_type == "step",
    )
    steps = list(
        db.scalars(
            select(Step)
            .where(
                Step.project_id == project.id,
                or_(Step.run_id == run.id, Step.id.in_(produced_by)),
            )
            .order_by(func.coalesce(Step.started_at, Step.created_at))
        )
    )
    detail = RunDetailOut(**base.model_dump())
    detail.inputs = [i for link in in_links if (i := info.get((link.dst_type, link.dst_id)))]
    detail.upstream = [i for r, _ in upstream if (i := info.get(tuple(r)))]
    detail.results = [i for link in result_links if (i := info.get((link.src_type, link.src_id)))]
    detail.compare_runs = [i for rid in run.compare_to or [] if (i := info.get(("run", rid)))]
    detail.steps = steps_out(
        db, project, [s for s in steps if entities.visible(db, project.id, "step", s.id)]
    )
    detail.issues = issues_affecting(db, project, me, upstream)
    detail.open_issues = known_issues(db, project, [me]).get(me, [])
    detail.fixed_issues = fixed_issues(db, project, [me]).get(me, [])
    return detail


@router.get("/{run_id}", response_model=RunDetailOut)
def get_run(
    run_id: str, ctx: ProjectContext = Depends(project_dep("viewer", "runs"))
) -> RunDetailOut:
    out = run_detail(ctx.db, ctx.project, _get_run(ctx.db, ctx.project, run_id))
    return redact_for(ctx.actor, out, "run", role=ctx.role)


# --------------------------------------------------------------------------- writes


@router.post("", response_model=RunDetailOut, status_code=201)
def create_run(
    body: RunIn, ctx: ProjectContext = Depends(project_dep("editor", "runs"))
) -> RunDetailOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    if (old := existing_by_client_key(db, Run, project, actor, body.client_key)) is not None:
        return run_detail(db, project, old)
    inputs = resolve_refs(db, project, body.inputs, "Input")
    run = Run(
        project_id=project.id,
        **body.model_dump(exclude={"inputs", "compare_to"}),
        compare_to=_check_compare_to(db, project, body.compare_to, None),
        **actor.creator_fields(),
    )
    if run.status == "running" and run.started_at is None:
        run.started_at = utcnow()
    db.add(run)
    db.flush()
    me = Ref("run", run.id)
    set_links(db, project, actor, [(me, "derived_from", r) for r in inputs])
    mentions = sync_mentions_safe(db, project.id, actor, me, run.intent)
    record_event(
        db,
        project.id,
        actor,
        "run.registered",
        "run",
        run.id,
        f'Registered run "{run.name}"',
        {
            "stage": RUN_STAGE,
            "name": run.name,
            "group": run.group,
            "status": run.status,
            "intent": run.intent,
            "inputs": ref_strings(inputs),
            **mentions,
        },
    )
    _index(db, run)
    db.commit()
    return run_detail(db, project, run)


@router.patch("/{run_id}", response_model=RunDetailOut)
def update_run(
    run_id: str, body: RunPatch, ctx: ProjectContext = Depends(project_dep("editor", "runs"))
) -> RunDetailOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    run = _get_run(db, project, run_id)
    data = body.model_dump(exclude_unset=True, exclude={"inputs"})
    for f in (
        "name",
        "group",
        "intent",
        "config",
        "model_summary",
        "status",
        "metrics",
        "compare_to",
        "tracker_url",
    ):
        if f in data and data[f] is None:
            data.pop(f)
    if "compare_to" in data:
        data["compare_to"] = _check_compare_to(db, project, data["compare_to"], run.id)
    old_status = run.status
    changed = {k: v for k, v in data.items() if getattr(run, k) != v}
    for k, v in changed.items():
        setattr(run, k, v)
    links_changed = False
    payload: dict[str, Any] = {"stage": RUN_STAGE}
    if body.inputs is not None:
        inputs = resolve_refs(db, project, body.inputs, "Input")
        me = Ref("run", run.id)
        added, removed = set_links(
            db,
            project,
            actor,
            [(me, "derived_from", r) for r in inputs],
            keep=_input_links(db, run),
        )
        if added or removed:
            links_changed = True
            payload["inputs"] = ref_strings(inputs)
    if not changed and not links_changed:
        return run_detail(db, project, run)
    if run.status == "running" and run.started_at is None:
        run.started_at = utcnow()
    if run.status in ("done", "failed") and old_status != run.status and run.ended_at is None:
        run.ended_at = utcnow()
    run.updated_at = utcnow()
    payload["changed"] = sorted({*changed, *(["links"] if links_changed else [])})
    if "status" in changed:
        payload["status"] = run.status
        payload["from"] = old_status
    if run.status in ("done", "failed") and "status" in changed:
        kind, verb = "run.finished", ("Finished" if run.status == "done" else "Failed")
    elif "status" in changed and run.status == "running":
        kind, verb = "run.started", "Started"
    else:
        kind, verb = "run.updated", "Updated"
    if "metrics" in changed:
        payload["metrics"] = run.metrics
    if "intent" in changed:
        payload["intent"] = run.intent
        payload.update(sync_mentions_safe(db, project.id, actor, ("run", run.id), run.intent))
    record_event(db, project.id, actor, kind, "run", run.id, f'{verb} run "{run.name}"', payload)
    _index(db, run)
    db.commit()
    return run_detail(db, project, run)


@router.post("/{run_id}/metrics", response_model=RunDetailOut)
def log_metrics(
    run_id: str, body: MetricsIn, ctx: ProjectContext = Depends(project_dep("editor", "runs"))
) -> RunDetailOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    run = _get_run(db, project, run_id)
    if not body.metrics:
        raise HTTPException(422, "Give at least one metric")
    run.metrics = {**(run.metrics or {}), **body.metrics}
    run.updated_at = utcnow()
    record_event(
        db,
        project.id,
        actor,
        "run.metrics_logged",
        "run",
        run.id,
        f'Logged {len(body.metrics)} metric(s) for run "{run.name}"',
        {"stage": RUN_STAGE, "metrics": body.metrics},
    )
    db.commit()
    return run_detail(db, project, run)


@router.delete("/{run_id}", status_code=204)
def delete_run(run_id: str, ctx: ProjectContext = Depends(project_dep("editor", "runs"))) -> None:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    run = _get_run(db, project, run_id)
    record_event(
        db,
        project.id,
        actor,
        "run.deleted",
        "run",
        run.id,
        f'Deleted run "{run.name}"',
        {"stage": RUN_STAGE, "name": run.name, "group": run.group},
    )
    for step in db.scalars(select(Step).where(Step.run_id == run.id)):
        step.run_id = None
    for other in db.scalars(select(Run).where(Run.project_id == project.id, Run.id != run.id)):
        if run.id in (other.compare_to or []):
            other.compare_to = [r for r in other.compare_to if r != run.id]
    remove_links_of(db, ("run", run.id))
    search.remove_entity(db, "run", run.id)
    db.delete(run)
    db.commit()
