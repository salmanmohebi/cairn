"""Module B (log): runs router. Prefix: /api/projects/{slug}/runs.

A run is one training or evaluation run: why it exists (intent), its config, metrics and lineage.

Routes:
  GET    ""                 list (?group=&status=&q=&sort=new|old|name|metric:<name>)
  GET    "/groups"          [{group, count}]
  GET    "/compare?ids=a,b,c"  2-8 runs side by side (?baseline=&fold_seeds=&format=md|latex|csv)
  GET    "/now"             what runs now: runs and steps with status running (who, how long)
  GET    "/same?commit=&command=&config=&inputs="  earlier runs with the same code and data
  GET    "/data-changed"    runs whose data changed since they used it
  POST   ""                 register a run (`inputs` -> derived_from links, data versions pinned)
  GET    "/{run_id}"        run + inputs, upstream, steps, results, issues that affect it
  GET    "/{run_id}/rerun"  how to run it again: shell lines and what is missing
  GET    "/{run_id}/patch"  the uncommitted changes `cairn run` saved (text/x-diff)
  POST   "/{run_id}/baseline"  set (or clear) it as the baseline of its group (status.md)
  PATCH  "/{run_id}"        (also `heartbeat: true`: a sign of life of a running run)
  POST   "/{run_id}/metrics"  merge metrics
  DELETE "/{run_id}"

Lane 1 (pro: experiments) services live in cairn/experiments.py.
"""

from __future__ import annotations

import json
import re
from collections import deque
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from cairn import entities, search
from cairn import experiments as xp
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
from cairn.redact import needs_redaction, redact_for
from cairn.schemas.core import Page
from cairn.schemas.experiments import (
    BaselineIn,
    DataChangedOut,
    NowOut,
    RerunOut,
    SameRunOut,
)
from cairn.schemas.log import (
    CompareOut,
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
    """RunOut for a list, with the unresolved issues that may affect each run, and the lane 1
    fields (lost, data used and changed, seed group, baseline and deltas)."""
    issues = known_issues(db, project, [Ref("run", r.id) for r in rows])
    old_issues = fixed_issues(db, project, [Ref("run", r.id) for r in rows])
    out = []
    for r in rows:
        o = run_out(r)
        o.open_issues = issues.get(Ref("run", r.id), [])
        o.fixed_issues = old_issues.get(Ref("run", r.id), [])
        out.append(o)
    xp.decorate_runs(db, project, rows, out)
    from cairn import trust

    chips = trust.run_trust_states(db, project, rows)
    for r, o in zip(rows, out, strict=True):
        o.trust = chips.get(r.id)
    return out


def _outsider(ctx: ProjectContext) -> bool:
    """People outside the team (guests, share links, public readers) see no output or patch."""
    return needs_redaction(ctx.actor, role=ctx.role)


def _clean_run_text(data: dict[str, Any]) -> list[str]:
    """Remove secrets from patch and output_tail in a create / patch body (in place); returns
    notes for the answer (a patch over 1 MB is not kept)."""
    notes: list[str] = []
    if data.get("patch") is not None:
        data["patch"], note = xp.clean_patch(data["patch"])
        if note:
            notes.append(note)
    if data.get("output_tail") is not None:
        data["output_tail"] = xp.clean_output(data["output_tail"])
    if data.get("end_reason") is not None:
        data["end_reason"] = " ".join(str(data["end_reason"]).split())[:300]
    return notes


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
        goal = xp.metric_goal(key, xp._status_models(project))

        def sort_key(r: Run) -> tuple[int, float]:
            v = xp.numeric_metrics(r).get(key)
            if v is None:
                return (1, 0.0)
            return (0, -v if goal == "max" else abs(v) if goal == "zero" else v)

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
    return xp.flatten(value, prefix)


def _num(value: Any) -> float | None:
    return xp.num(value)


def compare_out(
    db: Session,
    project: Project,
    run_ids: list[str],
    *,
    baseline: str | None = None,
    fold_seeds: bool = True,
) -> CompareOut:
    """2-8 runs side by side (also used by the MCP tool compare_runs). No redaction here."""
    run_ids = list(dict.fromkeys(run_ids))
    if not 2 <= len(run_ids) <= xp.MAX_COMPARE:
        raise HTTPException(422, f"Pick 2 to {xp.MAX_COMPARE} runs to compare")
    runs = [_get_run(db, project, rid) for rid in run_ids]
    if baseline and baseline not in run_ids:
        raise HTTPException(422, "The baseline must be one of the compared runs")
    data = xp.compare(db, project, runs, baseline_id=baseline, fold_seeds=fold_seeds)
    return CompareOut(runs=runs_out(db, project, runs), **data)


@router.get("/compare", response_model=CompareOut)
def compare_runs(
    ids: str = Query(..., description="2 to 8 run ids, comma-separated"),
    baseline: str | None = Query(None, description="the reference run (default: group baseline)"),
    fold_seeds: bool = Query(True, description="runs that differ only by seed: one column"),
    format: str | None = Query(
        None, pattern="^(json|markdown|md|latex|csv)$", description="a table as text"
    ),
    all_rows: bool = Query(False, description="text formats: also the rows that are the same"),
    ctx: ProjectContext = Depends(project_dep("viewer", "runs")),
) -> Any:
    out = compare_out(ctx.db, ctx.project, split_csv(ids), baseline=baseline, fold_seeds=fold_seeds)
    out.runs = redact_for(ctx.actor, out.runs, "run", role=ctx.role)
    if format and format != "json":
        fmt = "markdown" if format == "md" else format
        media = {"csv": "text/csv", "latex": "text/x-tex"}.get(fmt, "text/markdown")
        text = xp.compare_table(out, fmt, only_differences=not all_rows)
        return PlainTextResponse(text, media_type=f"{media}; charset=utf-8")
    return out


# --------------------------------------------------------------------------- now, same, changed


@router.get("/now", response_model=NowOut)
def runs_now(ctx: ProjectContext = Depends(project_dep("viewer", "runs"))) -> NowOut:
    """What runs now (DOING): runs and steps with status running, who runs them (person or
    agent) and for how long; `lost` after 48 hours without a sign of life."""
    return xp.running_now(ctx.db, ctx.project)


@router.get("/same", response_model=list[SameRunOut])
def same_runs(
    commit: str = Query(..., min_length=4, max_length=64),
    command: str = Query("", max_length=20_000),
    config: str = Query("", max_length=100_000, description="the run config as a JSON object"),
    inputs: str = Query("", description="comma-separated refs, e.g. dataset:era5"),
    dirty: bool | None = None,
    diff_sha256: str | None = Query(None, max_length=64),
    ctx: ProjectContext = Depends(project_dep("viewer", "runs")),
) -> list[SameRunOut]:
    """Earlier runs with the same code (commit and diff), command or config, and data. `cairn
    run` asks this before it starts a run ("A run with the same code and data exists")."""
    from cairn.schemas.log import RefIn

    conf: dict[str, Any] | None = None
    if config.strip():
        try:
            conf = json.loads(config)
        except ValueError as e:
            raise HTTPException(422, "config must be a JSON object") from e
        if not isinstance(conf, dict):
            raise HTTPException(422, "config must be a JSON object")
    refs: list[Ref] = []
    for raw in split_csv(inputs):
        try:
            ref = RefIn.model_validate(raw)
        except ValueError as e:
            raise HTTPException(422, f"Bad input {raw!r}: use type:key") from e
        row = entities.get_entity(ctx.db, ctx.project.id, ref.type, ref.id)
        if row is None:
            return []  # an input Cairn does not know: no earlier run used it
        refs.append(Ref(ref.type, row.id))
    return xp.same_runs(
        ctx.db,
        ctx.project,
        commit=commit,
        command=command,
        config=conf,
        inputs=[(r.type, r.id) for r in refs],
        dirty=dirty,
        diff_sha256=diff_sha256,
    )


@router.get("/data-changed", response_model=DataChangedOut)
def data_changed(ctx: ProjectContext = Depends(project_dep("viewer", "runs"))) -> DataChangedOut:
    """Runs built on data that changed since they used it ("Data changed since this run")."""
    items = xp.data_changed_items(ctx.db, ctx.project)
    return DataChangedOut(items=items, total=len(items))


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
    detail.output_tail = run.output_tail or ""
    xp.decorate_runs(db, project, [run], [detail])
    from cairn import trust

    # the one trust chip (the list has it too) and "same as run X" (code, command and data)
    detail.trust = trust.run_trust_states(db, project, [run]).get(run.id)
    command = next((s.command for s in steps if s.command), None)
    try:
        with db.begin_nested():
            detail.same_runs = xp.same_runs_for(db, project, run, command=command)
    except Exception:  # noqa: BLE001 - a hint, never a reason to fail the page
        detail.same_runs = []
    return detail


def _for_reader(ctx: ProjectContext, out: RunDetailOut) -> RunDetailOut:
    out = redact_for(ctx.actor, out, "run", role=ctx.role)
    if _outsider(ctx):
        out.output_tail = ""
    return out


@router.get("/{run_id}", response_model=RunDetailOut)
def get_run(
    run_id: str, ctx: ProjectContext = Depends(project_dep("viewer", "runs"))
) -> RunDetailOut:
    out = run_detail(ctx.db, ctx.project, _get_run(ctx.db, ctx.project, run_id))
    return _for_reader(ctx, out)


@router.get("/{run_id}/rerun", response_model=RerunOut)
def get_rerun(
    run_id: str, ctx: ProjectContext = Depends(project_dep("viewer", "runs"))
) -> RerunOut:
    """How to run it again: the shell lines (checkout, apply the saved changes, set up the
    environment, the folder and the command) and what the trail still misses."""
    from cairn.config import public_base_url

    run = _get_run(ctx.db, ctx.project, run_id)
    return xp.rerun_info(
        ctx.db, ctx.project, run, insider=not _outsider(ctx), base_url=public_base_url()
    )


@router.get("/{run_id}/patch")
def get_patch(
    run_id: str, ctx: ProjectContext = Depends(project_dep("viewer", "runs"))
) -> Response:
    """The uncommitted changes `cairn run` saved, for `git apply` (members only)."""
    run = _get_run(ctx.db, ctx.project, run_id)
    if _outsider(ctx) or not run.patch:
        raise HTTPException(404, "This run has no saved changes")
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", run.name).strip("-")[:60] or "run"
    return Response(
        run.patch + "\n",
        media_type="text/x-diff; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}.patch"'},
    )


@router.post("/{run_id}/baseline", response_model=RunDetailOut)
def set_baseline(
    run_id: str,
    body: BaselineIn | None = None,
    ctx: ProjectContext = Depends(project_dep("editor", "runs")),
) -> RunDetailOut:
    """Set this run as the baseline of its group (or clear the group's baseline with
    {"clear": true}). Kept in status.md as `models.groups.<group>.baseline`, the key Home
    reads; one event and one git commit (the Files path)."""
    from cairn.status import ConfigIn, set_config

    db, project = ctx.db, ctx.project
    run = _get_run(db, project, run_id)
    if not run.group:
        raise HTTPException(422, "Give the run a group first: a baseline is per group")
    clear = bool(body and body.clear)
    set_config(
        db, project, ctx.actor, ConfigIn(group=run.group, baseline="" if clear else f"run:{run.id}")
    )
    db.commit()
    return _for_reader(ctx, run_detail(db, project, _get_run(db, project, run_id)))


# --------------------------------------------------------------------------- writes


@router.post("", response_model=RunDetailOut, status_code=201)
def create_run(
    body: RunIn, ctx: ProjectContext = Depends(project_dep("editor", "runs"))
) -> RunDetailOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    if (old := existing_by_client_key(db, Run, project, actor, body.client_key)) is not None:
        return _for_reader(ctx, run_detail(db, project, old))
    inputs = resolve_refs(db, project, body.inputs, "Input")
    fields = body.model_dump(exclude={"inputs", "compare_to"})
    notes = _clean_run_text(fields)
    run = Run(
        project_id=project.id,
        **fields,
        compare_to=_check_compare_to(db, project, body.compare_to, None),
        **actor.creator_fields(),
    )
    if run.status == "running" and run.started_at is None:
        run.started_at = utcnow()
    db.add(run)
    db.flush()
    me = Ref("run", run.id)
    set_links(db, project, actor, [(me, "derived_from", r) for r in inputs])
    # lane 1 (pro M4): the version of each dataset and data file the run uses now
    run.data_used = xp.pin_data(db, project.id, [(r.type, r.id) for r in inputs])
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
            **({"notes": notes} if notes else {}),
            **mentions,
        },
    )
    _index(db, run)
    same = xp.same_runs_for(db, project, run)
    db.commit()
    out = run_detail(db, project, run)
    out.same_runs = same
    return _for_reader(ctx, out)


@router.patch("/{run_id}", response_model=RunDetailOut)
def update_run(
    run_id: str, body: RunPatch, ctx: ProjectContext = Depends(project_dep("editor", "runs"))
) -> RunDetailOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    run = _get_run(db, project, run_id)
    data = body.model_dump(exclude_unset=True, exclude={"inputs", "heartbeat"})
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
        "patch",
        "output_tail",
        "end_reason",
    ):
        if f in data and data[f] is None:
            data.pop(f)
    _clean_run_text(data)
    if body.heartbeat:
        # a sign of life only: no event, nothing in the file (heartbeat_at stays in the DB)
        run.heartbeat_at = utcnow()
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
            run.data_used = xp.pin_data(
                db, project.id, [(r.type, r.id) for r in inputs], run.data_used
            )
    if not changed and not links_changed:
        if body.heartbeat:
            db.commit()
        return _for_reader(ctx, run_detail(db, project, run))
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
    if "end_reason" in changed and run.end_reason:
        payload["end_reason"] = run.end_reason
    if "intent" in changed:
        payload["intent"] = run.intent
        payload.update(sync_mentions_safe(db, project.id, actor, ("run", run.id), run.intent))
    why = f": {run.end_reason}" if run.end_reason and "status" in changed else ""
    record_event(
        db, project.id, actor, kind, "run", run.id, f'{verb} run "{run.name}"{why}', payload
    )
    _index(db, run)
    db.commit()
    return _for_reader(ctx, run_detail(db, project, run))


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
    return _for_reader(ctx, run_detail(db, project, run))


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
