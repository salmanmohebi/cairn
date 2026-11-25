"""Module B (log): runs router. Prefix: /api/projects/{slug}/runs.

A run is one training or evaluation run: why it exists (intent), its config, metrics and lineage.

Routes:
  GET    ""                 list (?group=&status=&q=&sort=new|old|name|metric:<name>)
  GET    "/groups"          [{group, count}]
  GET    "/compare?ids=a,b,c"  2-8 runs side by side (?baseline=&fold_seeds=&format=md|latex|csv)
  GET    "/now"             what runs now: runs and steps with status running (who, how long)
  GET    "/same?commit=&command=&config=&inputs="  earlier runs with the same code and data
  GET    "/data-changed"    runs whose data changed since they used it
  GET    "/rerun-plan?affected_by=issue:7|dataset:x&group=&status="  runs to redo, one line each
  GET    "/reruns-of-evidence?finding=<id>"  newer redos and verdicts for a result's evidence
  POST   ""                 register a run (`inputs` -> derived_from links, data versions pinned)
  GET    "/{run_id}"        run + inputs, upstream, steps, results, issues that affect it
  GET    "/{run_id}/rerun"  how to run it again: shell lines and what is missing
  GET    "/{run_id}/patch"  the uncommitted changes `cairn run` saved (text/x-diff)
  POST   "/{run_id}/baseline"  set (or clear) it as the baseline of its group (status.md)
  PATCH  "/{run_id}"        (also `heartbeat: true`: a sign of life of a running run)
  POST   "/{run_id}/metrics"  merge metrics
  POST   "/{run_id}/attachments"  multipart file + caption (the relative path): a run file
  GET    "/{run_id}/files"  the run's files (name, size, sha256, download URL)
  POST   "/{run_id}/reproductions"  {new_run}: record whether new_run reproduces this run
  DELETE "/{run_id}"

Night build (lane B): GET "" also takes `where=` (the run query of experiments.parse_run_query),
`columns=varying` (adds `varying_config`) and `format=csv` (`fold=1` adds seed-group mean/std).
POST and PATCH take `source`, past `ended_at` / `heartbeat_at`, `rerun_of` and `rerun_kind`.

Lane 1 (pro: experiments) services live in cairn/experiments.py.
"""

from __future__ import annotations

import json
import re
from collections import deque
from typing import Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
)
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field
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
from cairn.auth import current_actor
from cairn.db import PageParams, get_db, page_params, utcnow
from cairn.events import record_event
from cairn.links import Ref, remove_links_of
from cairn.models.core import Attachment, Link, Project
from cairn.models.log import Run, Step
from cairn.permissions import ProjectContext, project_dep
from cairn.redact import needs_redaction, redact_for
from cairn.schemas.experiments import (
    BaselineIn,
    DataChangedOut,
    NowOut,
    RerunOut,
    SameRunOut,
)
from cairn.schemas.log import (
    CompareOut,
    EvidenceRerunsOut,
    GroupCount,
    IssueHit,
    MetricsIn,
    NewerRunOut,
    ReproductionOut,
    RerunLinkOut,
    RerunPlanOut,
    RunDetailOut,
    RunFileOut,
    RunIn,
    RunListOut,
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


def run_duration(row: Run) -> tuple[float | None, float | None]:
    """(duration_s, elapsed_s) of an ended run. elapsed = end - first start. A requeued Slurm
    job (compute.attempts > 1) started long before its last attempt (queue waits, the killed
    attempts): its duration is the compute time of the last attempt (compute.wall_s)."""
    elapsed = duration_s(row.started_at, row.ended_at)
    compute = row.compute if isinstance(row.compute, dict) else {}
    wall, attempts = compute.get("wall_s"), compute.get("attempts")
    if (
        elapsed is not None
        and isinstance(wall, int | float)
        and not isinstance(wall, bool)
        and isinstance(attempts, int)
        and attempts > 1
    ):
        return max(0.0, float(wall)), elapsed
    return elapsed, elapsed


def run_out(row: Run) -> RunOut:
    out = RunOut.model_validate(row)
    out.duration_s, out.elapsed_s = run_duration(row)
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


@router.get("", response_model=RunListOut)
def list_runs(
    group: str | None = Query(None, description="comma-separated groups; '-' = no group"),
    status: str | None = Query(None, description="comma-separated statuses"),
    since: str | None = None,
    until: str | None = None,
    sort: str = Query("new", description="new | old | name | metric:<name> | -metric:<name>"),
    where: str | None = Query(
        None, max_length=2000, description='a run query, e.g. "lr<0.01 val_rmse<0.2 data:era5"'
    ),
    columns: str | None = Query(None, description="varying: add the config keys that differ"),
    format: str | None = Query(None, pattern="^(json|csv)$"),
    fold: bool = Query(False, description="format=csv: add mean/std per seed group"),
    page: PageParams = Depends(page_params),
    ctx: ProjectContext = Depends(project_dep("viewer", "runs")),
    *,
    response: Response,
) -> Any:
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
    sorts = ("new", "old", "name")
    if sort not in sorts and not sort.lstrip("-").startswith("metric:"):
        raise HTTPException(422, "sort must be new, old, name or metric:<name>")
    want_varying = (columns or "").strip().lower() == "varying"
    if where or format == "csv" or want_varying or sort.startswith("-"):
        # night build (item 4): the run query, CSV and varying settings (Python, capped)
        try:
            q = xp.parse_run_query(where)
        except xp.QueryError as e:
            raise HTTPException(400, str(e)) from None
        rows, truncated = xp.query_runs(db, project, q, stmt)
        # more rows than the safety cap of query_runs: say so (the list is not complete)
        extra_headers = {"X-Cairn-Truncated": "1"} if truncated else {}
        response.headers.update(extra_headers)
        rows = xp.sort_runs(project, rows, sort)
        if format == "csv":
            from cairn.config import public_base_url

            if needs_redaction(ctx.actor, role=ctx.role):
                rows = [r for r in rows if entities.visible(db, project.id, "run", r.id)]
            text = xp.runs_csv(db, project, rows, fold=fold, base_url=public_base_url())
            return Response(
                text,
                media_type="text/csv; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="{project.slug}-runs.csv"',
                    **extra_headers,
                },
            )
        sliced = rows[page.offset : page.offset + page.limit]
        items = runs_out(db, project, sliced)
        return RunListOut(
            items=redact_for(ctx.actor, items, "run", role=ctx.role),
            total=len(rows),
            varying_config=xp.varying_keys(rows) if want_varying else [],
        )
    if sort.startswith("metric:"):
        # Metrics are JSON; sort in Python (fine for the size of a project's run list).
        rows = xp.sort_runs(project, list(db.scalars(stmt)), sort)
        sliced = rows[page.offset : page.offset + page.limit]
        items = runs_out(db, project, sliced)
        return RunListOut(items=redact_for(ctx.actor, items, "run", role=ctx.role), total=len(rows))
    order = {
        "new": (Run.created_at.desc(), Run.id.desc()),
        "old": (Run.created_at.asc(), Run.id.asc()),
        "name": (Run.name.asc(), Run.id.asc()),
    }[sort]
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(db.scalars(stmt.order_by(*order).limit(page.limit).offset(page.offset)))
    items = runs_out(db, project, rows)
    return RunListOut(items=redact_for(ctx.actor, items, "run", role=ctx.role), total=total)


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
    seed: str | None = Query(None, max_length=200, description="the run's seed (a number)"),
    ctx: ProjectContext = Depends(project_dep("viewer", "runs")),
) -> list[SameRunOut]:
    """Earlier runs with the same code (commit and diff), command or config, data and seed.
    `cairn run` asks this before it starts a run ("A run with the same code and data exists").
    With `seed`, a run with another seed is a new repeat, not the same run."""
    from cairn.schemas.log import RefIn

    seed_value: Any = None
    if seed not in (None, ""):
        try:
            seed_value = json.loads(seed)
        except ValueError:
            seed_value = seed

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
        seed=seed_value,
    )


@router.get("/data-changed", response_model=DataChangedOut)
def data_changed(ctx: ProjectContext = Depends(project_dep("viewer", "runs"))) -> DataChangedOut:
    """Runs built on data that changed since they used it ("Data changed since this run")."""
    items = xp.data_changed_items(ctx.db, ctx.project)
    return DataChangedOut(items=items, total=len(items))


@router.get("/rerun-plan", response_model=RerunPlanOut)
def rerun_plan(
    affected_by: str | None = Query(None, max_length=300, description="issue:<n> | dataset:<key>"),
    group: str | None = Query(None, description="comma-separated groups"),
    status: str | None = Query(None, description="comma-separated statuses, e.g. failed"),
    format: str | None = Query(None, pattern="^(json|txt|sbatch)$"),
    ctx: ProjectContext = Depends(project_dep("viewer", "runs")),
) -> Any:
    """The runs to run again after a fix (or the failed runs of a sweep), one `cairn run
    --redo-of <id> ...` line each, as commands.txt and a Slurm array snippet. A fixed issue
    lists only the runs made before the fix (runs started after it are skipped)."""
    try:
        plan = xp.rerun_plan(
            ctx.db,
            ctx.project,
            affected_by=affected_by,
            group=group,
            status=status,
            insider=not _outsider(ctx),
        )
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    if format == "txt":
        return PlainTextResponse(plan["commands_txt"], media_type="text/plain; charset=utf-8")
    if format == "sbatch":
        return PlainTextResponse(plan["sbatch_snippet"] + "\n", media_type="text/plain")
    return RerunPlanOut(**plan)


@router.get("/reruns-of-evidence", response_model=EvidenceRerunsOut)
def reruns_of_evidence(
    finding: str = Query(
        ..., min_length=1, max_length=300, description="the result (id or number)"
    ),
    ctx: ProjectContext = Depends(project_dep("viewer", "runs")),
) -> EvidenceRerunsOut:
    """For a result's evidence runs: newer redos ("newer run available"), reproduction
    verdicts, and the evidence list with each run replaced by its newest redo (what "Use the
    new runs" sends to PATCH /findings/{id})."""
    db, project = ctx.db, ctx.project
    row = entities.get_entity(db, project.id, "finding", finding.removeprefix("result:"))
    if row is None:
        raise HTTPException(404, "Result not found")
    return evidence_reruns(db, project, row.id)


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
    # night build (items 8, 9): files, the run it reruns, the runs that rerun it, verdicts
    detail.files = run_files(db, project, run)
    if run.rerun_of_id:
        detail.rerun_of = infos(db, project, [("run", run.rerun_of_id)]).get(
            ("run", run.rerun_of_id)
        )
    verdicts = reproductions_out(db, project, run.id)
    by_new = {v.new_run_id: v for v in verdicts}
    others = xp.redos_of(db, [run.id]).get(run.id, [])
    o_info = infos(db, project, [("run", r.id) for r in others])
    detail.reruns = [
        RerunLinkOut(run=i, kind=r.rerun_kind or "redo", status=r.status, verdict=by_new.get(r.id))
        for r in others
        if (i := o_info.get(("run", r.id))) is not None
    ]
    detail.reproductions = verdicts
    return detail


# --------------------------------------------------------------------------- files, reruns


def _file_out(project: Project, a: Attachment) -> RunFileOut:
    from cairn.attachments import INLINE_TYPES

    return RunFileOut(
        id=a.id,
        name=(a.caption or "").strip() or a.filename,
        filename=a.filename,
        content_type=a.content_type,
        size=int(a.size_bytes),
        sha256=a.sha256,
        caption=a.caption or "",
        url=f"/api/projects/{project.slug}/attachments/{a.id}/download",
        preview=a.content_type in INLINE_TYPES and a.content_type.startswith("image/"),
        produced_by_run_id=a.produced_by_run_id,
    )


def run_files(db: Session, project: Project, run: Run) -> list[RunFileOut]:
    """The files of a run: its attachments and the files it produced (newest first)."""
    rows = db.scalars(
        select(Attachment)
        .where(
            Attachment.project_id == project.id,
            or_(
                (Attachment.target_type == "run") & (Attachment.target_id == run.id),
                Attachment.produced_by_run_id == run.id,
            ),
        )
        .order_by(Attachment.created_at.desc(), Attachment.id.desc())
    )
    return [_file_out(project, a) for a in rows]


def resolve_run_file(db: Session, project: Project, run_id: str, name: str) -> Attachment | None:
    """Contract for live embeds `![[run:ID#file:fig.png]]` (lane C calls it): the attachment
    named `name` of the run (its relative path or file name), or None."""
    return xp.resolve_run_file(db, project, run_id, name)


def reproductions_out(db: Session, project: Project, run_id: str) -> list[ReproductionOut]:
    """The reproduction verdicts recorded on a run, newest first (one per new run)."""
    from cairn.schemas.core import ActorOut

    items = xp.reproductions_of(db, project, run_id)
    info = infos(db, project, [("run", str(i.get("new_run"))) for i in items])
    out: list[ReproductionOut] = []
    for i in items:
        ev = i["event"]
        nid = str(i.get("new_run"))
        out.append(
            ReproductionOut(
                original_id=run_id,
                new_run_id=nid,
                new_run=info.get(("run", nid)),
                kind=str(i.get("kind") or "reproduce"),
                verdict=str(i.get("verdict") or ""),
                text=str(i.get("text") or ""),
                details=list(i.get("details") or [])[:20],
                by=ActorOut.model_validate(ev.actor),
                at=ev.ts,
            )
        )
    return out


def record_reproduction(
    db: Session, project: Project, actor: Any, orig: Run, new: Run
) -> ReproductionOut:
    """Compare `new` with `orig` (reproduction_verdict), record `run.reproduced` on the
    original run (its person gets a bell item) and return the verdict. No commit."""
    if orig.id == new.id:
        raise HTTPException(422, "A run cannot reproduce itself")
    std = xp.seed_std_of(db, project, orig, exclude=[new.id])  # not the new run itself
    v = xp.reproduction_verdict(orig, new, seed_std=std)
    kind = new.rerun_kind if new.rerun_of_id == orig.id and new.rerun_kind else "reproduce"
    word = {
        "reproduced": "was reproduced by",
        "differs": "did not reproduce in",
        "could_not_run": "could not be rerun in",
    }.get(v["verdict"], "was compared with")
    record_event(
        db,
        project.id,
        actor,
        "run.reproduced",
        "run",
        orig.id,
        f'Run "{orig.name}" {word} run "{new.name}"'
        + (f" ({v['text']})" if v["verdict"] == "differs" else ""),
        {
            "stage": RUN_STAGE,
            "new_run": new.id,
            "kind": kind,
            "verdict": v["verdict"],
            "text": v["text"],
            "details": v["details"][:20],
        },
    )
    return reproductions_out(db, project, orig.id)[0]


def evidence_reruns(db: Session, project: Project, finding_id: str) -> EvidenceRerunsOut:
    """Newer redos and verdicts for the evidence runs of one result (see the route)."""
    from cairn import trust

    refs = trust.evidence_refs(db, [finding_id]).get(finding_id, [])
    run_ids = [i for t, i in refs if t == "run"]
    if not run_ids:
        return EvidenceRerunsOut(evidence_after_swap=[f"{t}:{i}" for t, i in refs])
    runs = {r.id: r for r in db.scalars(select(Run).where(Run.id.in_(run_ids)))}
    redos = xp.newest_done_redos(db, run_ids)
    in_evidence = set(run_ids)
    info = infos(
        db, project, [("run", i) for i in run_ids] + [("run", r.id) for r in redos.values()]
    )
    models = xp._status_models(project)
    newer: list[NewerRunOut] = []
    swap: dict[str, str] = {}
    for rid in run_ids:
        redo = redos.get(rid)
        if redo is None or redo.id in in_evidence or rid not in runs:
            continue
        a, b = info.get(("run", rid)), info.get(("run", redo.id))
        if a is None or b is None:
            continue
        text, metric, before, after = xp.newer_run_text(project, runs[rid], redo, models)
        newer.append(
            NewerRunOut(run=a, newer=b, text=text, metric=metric, before=before, after=after)
        )
        swap[rid] = redo.id
    verdicts = [v for rid in run_ids for v in reproductions_out(db, project, rid)]
    after: list[str] = []
    for t, i in refs:
        ref = f"run:{swap[i]}" if t == "run" and i in swap else f"{t}:{i}"
        if ref not in after:
            after.append(ref)
    return EvidenceRerunsOut(newer=newer, reproductions=verdicts, evidence_after_swap=after)


def _resolve_rerun_of(db: Session, project: Project, key: str | None, me: str | None) -> str | None:
    k = (key or "").strip()
    if not k:
        return None
    k = k.removeprefix("run:").strip()
    row = entities.get_entity(db, project.id, "run", k)
    if row is None:
        raise HTTPException(422, f"rerun_of: run {key} was not found in this project")
    if me is not None and row.id == me:
        raise HTTPException(422, "rerun_of: a run cannot rerun itself")
    return row.id


def _sync_rerun_link(db: Session, project: Project, actor: Any, run: Run) -> None:
    """Keep the one `reruns` link of a run equal to its rerun_of_id (for Connections)."""
    from cairn.links import add_link

    for link in db.scalars(
        select(Link).where(Link.src_type == "run", Link.src_id == run.id, Link.rel == "reruns")
    ):
        if link.dst_id != run.rerun_of_id:
            db.delete(link)
    if run.rerun_of_id:
        link = add_link(
            db, project.id, actor, ("run", run.id), "reruns", ("run", run.rerun_of_id), record=False
        )
        link.note = run.rerun_kind or "redo"
    db.flush()


def _wandb_url(url: str | None) -> bool:
    from cairn.wandb_client import parse_run_url

    return bool(url) and parse_run_url(url or "") is not None


def fetch_wandb_later(run_id: str, user_id: str | None, agent_id: str | None = None) -> None:
    """Background task (item 3g): pull W&B summary metrics and config into a run whose
    tracker_url was just set, with the stored W&B key of the person who set it (`user_id`: the
    acting person, or the owner of the acting agent). Never another person's key: an editor
    who points someone else's run at a W&B URL only uses their own key, as the manual "Fetch
    from W&B" does. Cairn's own values win on key clashes. Quiet on any failure."""
    import logging

    from cairn.api.wandb import stored_key
    from cairn.db import session_scope
    from cairn.models.core import Agent, User
    from cairn.wandb_client import WandbClient, WandbError, parse_run_url

    log = logging.getLogger(__name__)
    try:
        with session_scope() as db:
            run = db.get(Run, run_id)
            if run is None or not run.tracker_url:
                return
            parsed = parse_run_url(run.tracker_url)
            uid = user_id
            key = stored_key(db, db.get(User, uid)) if uid else None
            if parsed is None or key is None:
                return
        with WandbClient(key) as client:  # network: no database session open
            wr = client.get_run(*parsed)
        with session_scope(write=True) as db:
            run = db.get(Run, run_id)
            if run is None:
                return
            metrics = dict(run.metrics or {})
            config = dict(run.config or {})
            new_m = {k: v for k, v in (wr.summary or {}).items() if k not in metrics}
            new_c = {k: v for k, v in (wr.config or {}).items() if k not in config}
            if not new_m and not new_c:
                return
            run.metrics = {**metrics, **new_m}
            run.config = {**config, **new_c}
            from cairn.auth import Actor

            user = db.get(User, uid) if uid else None
            agent = db.get(Agent, agent_id) if agent_id else None
            record_event(
                db,
                run.project_id,
                Actor(user=user, agent=agent),
                "run.wandb_fetched",
                "run",
                run.id,
                f'Fetched run "{run.name}" from W&B ({len(new_m)} metrics, {len(new_c)} config '
                "values)",
                {
                    "stage": RUN_STAGE,
                    "source": "wandb",
                    "wandb_url": run.tracker_url,
                    "metrics_changed": sorted(new_m)[:50],
                    "config_changed": sorted(new_c)[:50],
                    "metrics": {k: new_m[k] for k in sorted(new_m)[:50]},
                },
            )
            _index(db, run)
    except WandbError as e:
        log.info("W&B fetch for run %s failed: %s", run_id, e)
    except Exception:  # noqa: BLE001 - a background nicety must never crash anything
        log.exception("W&B fetch for run %s failed", run_id)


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
    body: RunIn,
    background: BackgroundTasks,
    response: Response,
    ctx: ProjectContext = Depends(project_dep("editor", "runs")),
) -> RunDetailOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    if (old := existing_by_client_key(db, Run, project, actor, body.client_key)) is not None:
        response.headers["X-Cairn-Duplicate"] = "true"
        dup = _for_reader(ctx, run_detail(db, project, old))
        dup.duplicate = True
        return dup
    inputs = resolve_refs(db, project, body.inputs, "Input")
    fields = body.model_dump(exclude={"inputs", "compare_to", "rerun_of", "source"})
    notes = _clean_run_text(fields)
    rerun_of = _resolve_rerun_of(db, project, body.rerun_of, None)
    if rerun_of is None:
        fields["rerun_kind"] = None
    elif not fields.get("rerun_kind"):
        fields["rerun_kind"] = "redo"
    run = Run(
        project_id=project.id,
        **fields,
        source=body.source or "",
        rerun_of_id=rerun_of,
        compare_to=_check_compare_to(db, project, body.compare_to, None),
        **actor.creator_fields(),
    )
    if run.status == "running" and run.started_at is None:
        run.started_at = utcnow()
    if run.heartbeat_at is not None and run.source != "sync":
        # a live create that sends heartbeats (`cairn run`): its first sign of life is now, by
        # the server's clock (a run sent later from the outbox keeps its real time)
        run.heartbeat_at = utcnow()
    db.add(run)
    db.flush()
    me = Ref("run", run.id)
    set_links(db, project, actor, [(me, "derived_from", r) for r in inputs])
    if run.rerun_of_id:
        _sync_rerun_link(db, project, actor, run)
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
            **({"source": run.source} if run.source else {}),
            **(
                {"rerun_of": f"run:{run.rerun_of_id}", "rerun_kind": run.rerun_kind}
                if run.rerun_of_id
                else {}
            ),
            **mentions,
        },
    )
    _index(db, run)
    same = xp.same_runs_for(db, project, run)
    _after_finish(db, project, actor, run, None)
    db.commit()
    if _wandb_url(run.tracker_url) and run.source == "sync":
        # the outbox sends the link with the run; the creator's own key
        background.add_task(fetch_wandb_later, run.id, actor.user_id, actor.agent_id)
    out = run_detail(db, project, run)
    out.same_runs = same
    return _for_reader(ctx, out)


def _after_finish(
    db: Session, project: Project, actor: Any, run: Run, old_status: str | None
) -> None:
    """A run that reproduces another one and just ended: record the verdict on the original."""
    if run.rerun_kind != "reproduce" or not run.rerun_of_id:
        return
    if run.status not in ("done", "failed") or old_status == run.status:
        return
    orig = db.scalar(select(Run).where(Run.project_id == project.id, Run.id == run.rerun_of_id))
    if orig is not None:
        record_reproduction(db, project, actor, orig, run)


def _recheck_reproduction(db: Session, project: Project, actor: Any, run: Run) -> None:
    """Metrics of an ended reproduce run arrived after its status (the CLI PATCHes the status,
    then POSTs the metrics): compute the verdict again and record it when it changed, so the
    newest `run.reproduced` event uses the real numbers. No commit."""
    if run.rerun_kind != "reproduce" or not run.rerun_of_id:
        return
    if run.status not in ("done", "failed"):
        return
    orig = db.scalar(select(Run).where(Run.project_id == project.id, Run.id == run.rerun_of_id))
    if orig is None or orig.id == run.id:
        return
    std = xp.seed_std_of(db, project, orig, exclude=[run.id])  # not the new run itself
    v = xp.reproduction_verdict(orig, run, seed_std=std)
    for item in xp.reproductions_of(db, project, orig.id):
        if str(item.get("new_run")) == run.id:
            if item.get("verdict") == v["verdict"] and item.get("text") == v["text"]:
                return  # same verdict already recorded
            break
    record_reproduction(db, project, actor, orig, run)


@router.patch("/{run_id}", response_model=RunDetailOut)
def update_run(
    run_id: str,
    body: RunPatch,
    background: BackgroundTasks,
    ctx: ProjectContext = Depends(project_dep("editor", "runs")),
) -> RunDetailOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    run = _get_run(db, project, run_id)
    old_tracker = run.tracker_url
    data = body.model_dump(
        exclude_unset=True, exclude={"inputs", "heartbeat", "heartbeat_at", "rerun_of"}
    )
    if body.heartbeat_at is not None and (
        run.heartbeat_at is None or xp._aware(body.heartbeat_at) > xp._aware(run.heartbeat_at)
    ):
        run.heartbeat_at = body.heartbeat_at  # a sign of life sent later (no event, no file)
    if "rerun_of" in body.model_fields_set:
        data["rerun_of_id"] = _resolve_rerun_of(db, project, body.rerun_of, run.id)
        if data["rerun_of_id"] is None:
            data["rerun_kind"] = None
        elif not data.get("rerun_kind") and not run.rerun_kind:
            data["rerun_kind"] = "redo"
    if data.get("source") is None:
        data.pop("source", None)
    if "rerun_kind" in data and data["rerun_kind"] is None and "rerun_of_id" not in data:
        data.pop("rerun_kind")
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
        if body.heartbeat or body.heartbeat_at is not None:
            db.commit()
        return _for_reader(ctx, run_detail(db, project, run))
    if "rerun_of_id" in changed or "rerun_kind" in changed:
        _sync_rerun_link(db, project, actor, run)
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
    if "rerun_of_id" in changed or "rerun_kind" in changed:
        payload["rerun_of"] = f"run:{run.rerun_of_id}" if run.rerun_of_id else None
        payload["rerun_kind"] = run.rerun_kind
    why = f": {run.end_reason}" if run.end_reason and "status" in changed else ""
    record_event(
        db, project.id, actor, kind, "run", run.id, f'{verb} run "{run.name}"{why}', payload
    )
    _index(db, run)
    _after_finish(db, project, actor, run, old_status)
    if "metrics" in changed and "status" not in changed:
        _recheck_reproduction(db, project, actor, run)
    db.commit()
    if "tracker_url" in changed and _wandb_url(run.tracker_url) and run.tracker_url != old_tracker:
        # the key of whoever set the URL, never the run creator's (no confused deputy)
        background.add_task(fetch_wandb_later, run.id, actor.user_id, actor.agent_id)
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
    _recheck_reproduction(db, project, actor, run)
    db.commit()
    return _for_reader(ctx, run_detail(db, project, run))


@router.post("/{run_id}/attachments", status_code=201)
async def upload_run_file(
    slug: str,
    run_id: str,
    file: UploadFile = File(...),
    caption: str = Form("", max_length=500, description="the file's path relative to the run"),
    actor: Any = Depends(current_actor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Keep a file the run made (a figure, a small table, a log): attached to the run, with
    its sha256; `caption` is its relative path ("out/fig.png"). The same bytes under the same
    name are not stored twice (a retried upload answers the first one, `duplicate: true`).
    A "log" token may add files to its own person's runs."""
    import hashlib
    from contextlib import nullcontext

    from cairn import attachments as att_service
    from cairn.permissions import allow_log_writes, require_project_role

    project = require_project_role(db, slug, actor, "viewer", section="runs")
    run = _get_run(db, project, run_id)
    # the same rule as POST /attachments and MCP get_upload_url: a "log" token adds files to
    # the runs of its own person (made by the person, by the CLI or by any of their agents)
    own = actor.user_id is not None and run.created_by_user_id == actor.user_id
    if actor.log_only and not own:
        raise HTTPException(403, "This token can only add files to its own person's runs.")
    with allow_log_writes() if own else nullcontext():
        project = require_project_role(db, slug, actor, "editor", section="runs")
    run = _get_run(db, project, run_id)
    data = await file.read(att_service.max_bytes() + 1)
    name = (caption or "").strip() or (file.filename or "file")
    sha = hashlib.sha256(data).hexdigest()
    old = db.scalar(
        select(Attachment).where(
            Attachment.project_id == project.id,
            Attachment.target_type == "run",
            Attachment.target_id == run.id,
            Attachment.sha256 == sha,
            Attachment.caption == name,
        )
    )
    if old is not None:
        return {**_upload_answer(project, old), "duplicate": True}
    try:
        a = att_service.save_attachment(
            db,
            project.id,
            actor,
            "run",
            run.id,
            file.filename or name.rsplit("/", 1)[-1],
            data,
            name,
            produced_by_run_id=run.id,
        )
    except att_service.AttachmentError as e:
        raise HTTPException(e.status, str(e)) from e
    record_event(
        db,
        project.id,
        actor,
        "attachment.added",
        "attachment",
        a.id,
        f'Saved file "{name}" of run "{run.name}"',
        {
            "stage": RUN_STAGE,
            "target_type": "run",
            "target_id": run.id,
            "filename": a.filename,
            "caption": name,
            "size_bytes": a.size_bytes,
            "sha256": a.sha256,
        },
    )
    search.index_entity(db, project.id, "attachment", a.id, name, a.filename)
    db.commit()
    return _upload_answer(project, a)


def _upload_answer(project: Project, a: Attachment) -> dict[str, Any]:
    return {
        "id": a.id,
        "name": (a.caption or "").strip() or a.filename,
        "filename": a.filename,
        "sha256": a.sha256,
        "size": int(a.size_bytes),
        "content_type": a.content_type,
        "url": f"/api/projects/{project.slug}/attachments/{a.id}/download",
    }


@router.get("/{run_id}/files", response_model=list[RunFileOut])
def list_run_files(
    run_id: str, ctx: ProjectContext = Depends(project_dep("viewer", "runs"))
) -> list[RunFileOut]:
    """The run's files (its attachments and the files it produced), newest first."""
    return run_files(ctx.db, ctx.project, _get_run(ctx.db, ctx.project, run_id))


class ReproductionIn(BaseModel):
    new_run: str = Field(min_length=1, max_length=300, description="the rerun: run:<id> or id")


@router.post("/{run_id}/reproductions", response_model=ReproductionOut, status_code=201)
def report_reproduction(
    run_id: str,
    body: ReproductionIn,
    ctx: ProjectContext = Depends(project_dep("viewer", "runs")),
) -> ReproductionOut:
    """Record whether `new_run` reproduces this run (the verdict uses the shared metrics with a
    tolerance of 1 % or 2 standard deviations of the seed group). A "log" token may report.
    The original run's person gets a bell item."""
    from cairn.permissions import allow_log_writes, require_project_role

    db, project, actor = ctx.db, ctx.project, ctx.actor
    with allow_log_writes():
        require_project_role(db, project.slug, actor, "editor", section="runs")
    orig = _get_run(db, project, run_id)
    new = _get_run(db, project, body.new_run.removeprefix("run:").strip())
    own = new.created_by_user_id == actor.user_id and new.created_by_agent_id == actor.agent_id
    if new.rerun_of_id is None and (actor.can_write or own):  # a log token: only its own runs
        new.rerun_of_id, new.rerun_kind = orig.id, "reproduce"
        _sync_rerun_link(db, project, actor, new)
    out = record_reproduction(db, project, actor, orig, new)
    db.commit()
    return out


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
        if other.rerun_of_id == run.id:
            other.rerun_of_id = None
            other.rerun_kind = None
    remove_links_of(db, ("run", run.id))
    search.remove_entity(db, "run", run.id)
    db.delete(run)
    db.commit()
