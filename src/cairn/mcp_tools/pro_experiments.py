"""MCP tools of lane 1 (pro: experiments): compare runs and rerun one.

Tools: compare_runs, get_rerun, runs_now (read only), and from the night build (lane B):
find_runs (read: the run query of GET /runs?where=), get_upload_url (log: a one-time URL to send
a file with `curl -T`) and report_reproduction (log: does a rerun reproduce a run?). The services
are in cairn/experiments.py and cairn/api/runs.py (the same as the REST routes).
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import select

from cairn import entities
from cairn import experiments as xp
from cairn.mcp_tools import Actor, Session, ToolFailed, absolute_url, iso, project_for, tool
from cairn.models.log import Run
from cairn.redact import needs_redaction

SECTION = "runs"
# write tools a "log" token may use: they add files and verdicts, never change others' items
LOG_TOOLS = frozenset({"get_upload_url", "report_reproduction"})
FIND_MAX_ROWS = 100
FIND_MAX_CHARS = 4000


def _token_log_only(actor: Actor) -> bool:
    """The actor's token is a "log" token. The MCP wrapper adds "write" to the actor's scopes
    for the log tools, so `actor.log_only` is False inside them: read the token's own scopes."""
    scopes = set(actor.token.scopes or []) if actor.token is not None else set(actor.scopes)
    return "log" in scopes and "write" not in scopes


def _run(db: Session, project: Any, key: str) -> Run:
    """A run by id, "run:<id>" or its exact name (when only one run has it)."""
    k = str(key or "").strip()
    if k.startswith("run:"):
        k = k[4:].strip()
    row = entities.get_entity(db, project.id, "run", k) if k else None
    if row is None and k:
        rows = list(
            db.scalars(select(Run).where(Run.project_id == project.id, Run.name == k).limit(2))
        )
        row = rows[0] if len(rows) == 1 else None
    if row is None:
        raise ToolFailed(
            f"No run {key!r} in project {project.slug}. Use search(types=['run']) to find its id."
        )
    return row


@tool(write=False, title="Compare runs")
def compare_runs(
    db: Session,
    actor: Actor,
    project: str,
    runs: list[str],
    baseline: str | None = None,
    fold_seeds: bool = True,
    only_differences: bool = True,
) -> dict[str, Any]:
    """Compare 2 to 8 runs side by side: metrics (best marked, the change against the baseline),
    config, status, code, environment and data versions. Runs that differ only by seed fold into
    one column ("0.78 ± 0.02 (3 seeds)"). Use it before you start a new run, to see what was
    already tried.

    Args:
        project: the project slug.
        runs: 2 to 8 run refs ("run:<id>", the id, or an exact run name).
        baseline: the reference run (default: the group's baseline, else the first run).
        fold_seeds: fold runs that differ only by seed into one column (default true).
        only_differences: the table shows only config rows that differ (default true).
    Returns the table as Markdown plus the columns, the reference column and the best values.
    """
    from cairn.api.runs import compare_out

    p = project_for(db, actor, project, "viewer", section=SECTION)
    if not isinstance(runs, list) or not 2 <= len(runs) <= xp.MAX_COMPARE:
        raise ToolFailed(f"Give 2 to {xp.MAX_COMPARE} runs to compare.")
    ids = [_run(db, p, r).id for r in runs]
    base = _run(db, p, baseline).id if baseline else None
    try:
        out = compare_out(db, p, ids, baseline=base, fold_seeds=fold_seeds)
    except HTTPException as e:
        raise ToolFailed(str(e.detail)) from None
    ref = out.baseline
    best: dict[str, str] = {}
    for row in out.metrics:
        if row.best is not None:
            best[row.key] = out.columns[row.best].label
    return {
        "columns": [
            {
                "label": c.label,
                "runs": [f"run:{rid}" for rid in c.run_ids],
                "status": c.status,
                "seeds": c.seeds,
                "url": absolute_url(c.url),
            }
            for c in out.columns
        ],
        "reference": out.columns[ref].label if ref is not None else None,
        "reference_is": {
            "group": "the group's baseline",
            "picked": "the baseline you gave",
            "first": "the first run (the group has no baseline)",
        }.get(out.baseline_source, out.baseline_source),
        "best": best,
        "table": xp.compare_table(out, "markdown", only_differences=only_differences),
    }


@tool(write=False, title="How to rerun runs")
def get_rerun(
    db: Session,
    actor: Actor,
    project: str,
    run: str | None = None,
    affected_by: str | None = None,
    group: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    """How to run runs again.

    With `run`: the exact shell lines for that run (git checkout, the saved uncommitted
    changes, the environment set-up, the folder and the command), what the record misses, the
    data versions it used, the end of its output, why it ended early, and the reproduction
    verdicts recorded on it.

    With `affected_by` ("issue:<n>" or "dataset:<key>") and/or `group` / `status` ("failed"):
    the rerun plan: the runs to redo (for a fixed issue only the runs made before the fix),
    one `cairn run --redo-of <id> ...` line each, commands_txt and a Slurm array snippet.

    Args:
        project: the project slug.
        run: one run ("run:<id>", the id, or its exact name).
        affected_by: issue:<number> or dataset:<key>: the runs this problem touched.
        group: comma-separated run groups.
        status: comma-separated statuses, e.g. "failed".
    """
    from cairn.api.runs import reproductions_out
    from cairn.config import public_base_url

    p = project_for(db, actor, project, "viewer", section=SECTION)
    insider = not needs_redaction(actor, db=db, project=p)
    if not run:
        if not (affected_by or group or status):
            raise ToolFailed("Give run, or affected_by / group / status for a rerun plan.")
        try:
            plan = xp.rerun_plan(
                db, p, affected_by=affected_by, group=group, status=status, insider=insider
            )
        except ValueError as e:
            raise ToolFailed(str(e)) from None
        return {
            "runs": [
                {
                    "run": f"run:{r['id']}",
                    "name": r["name"],
                    "group": r["group"],
                    "status": r["status"],
                    "command_line": r["command_line"],
                }
                for r in plan["runs"][:200]
            ],
            "total": plan["total"],
            "runnable": plan["runnable"],
            "skipped": plan["skipped"][:50],
            "commands_txt": plan["commands_txt"][:20_000],
            "sbatch_snippet": plan["sbatch_snippet"],
            "hint": (
                "Save commands_txt as commands.txt and submit the sbatch snippet, or run the "
                "lines. Each run is linked as a redo, so results show 'newer run available'."
            ),
        }
    row = _run(db, p, run)
    info = xp.rerun_info(db, p, row, insider=insider, base_url=public_base_url())
    verdicts = reproductions_out(db, p, row.id)
    return {
        "run": f"run:{row.id}",
        "title": row.name,
        "status": row.status,
        "url": absolute_url(entities.entity_url(db, p.slug, "run", row)),
        "script": info.script,
        "missing": [{"what": i.label, "fix": i.fix} for i in info.checklist if i.ok is False],
        "has_patch": info.has_patch,
        "patch": "Get it with: cairn rerun " + row.id + " --patch | git apply"
        if info.has_patch
        else None,
        "data_used": [
            {
                "data": f"{u.type}:{u.id}",
                "title": u.title,
                "version": u.version,
                "now": u.now,
                "changed": u.changed,
                "note": u.note,
            }
            for u in info.data
        ],
        "end_reason": info.end_reason or None,
        "output_tail": info.output_tail or None,
        "lost": xp.is_lost(row),
        "rerun_of": f"run:{row.rerun_of_id}" if row.rerun_of_id else None,
        "rerun_kind": row.rerun_kind,
        "verdicts": [
            {"new_run": f"run:{v.new_run_id}", "verdict": v.verdict, "text": v.text}
            for v in verdicts[:10]
        ],
    }


@tool(write=False, title="What runs now")
def runs_now(db: Session, actor: Actor, project: str) -> dict[str, Any]:
    """What runs now in the project: runs and steps with status running, who runs them (a person
    or an agent for a person), for how long, and "lost" when there was no sign of life for 48
    hours. Check it before you start the same work.

    Args:
        project: the project slug.
    """
    p = project_for(db, actor, project, "viewer", section=SECTION)
    now = xp.running_now(db, p)

    def item(i: Any) -> dict[str, Any]:
        who = i.by.user.name if i.by.user else "someone"
        if i.by.agent:
            who = f"{i.by.agent.name} (for {who})"
        return {
            "ref": f"{i.type}:{i.id}",
            "title": i.title,
            "by": who,
            "started_at": iso(i.started_at) if i.started_at else None,
            "running_for_min": int((i.running_for_s or 0) // 60),
            "lost": i.lost,
            "url": absolute_url(i.url),
        }

    return {
        "runs": [item(i) for i in now.runs],
        "steps": [item(i) for i in now.steps],
        "lost_after_hours": now.lost_after_hours,
    }


@tool(write=False, title="Find runs")
def find_runs(
    db: Session,
    actor: Actor,
    project: str,
    where: str = "",
    group: str | None = None,
    status: str | None = None,
    sort: str = "new",
    limit: int = 50,
    columns: list[str] | None = None,
) -> dict[str, Any]:
    """Find runs with a small query, for example the sweep you launched. Terms are joined by AND:
    `lr<0.01 val_rmse<0.2` (a metric, else a config key), `config.model=unet`, `metric.acc>=0.9`,
    `group=unet status=failed seed=3 commit=1a2b branch=main host~daint`, `name~baseline`,
    `data:snow-daily` (or `data:snow-daily@v3`), `by:lena`, `agent:claude-code`,
    `trust:checked|unchecked|needs-check`, `since:7d`, `until:2026-11-20`. Free words match the
    name, group or intent. The same query works in `cairn runs --where` and the web runs box.

    Args:
        project: the project slug.
        where: the query text ("" = all runs).
        group: only this group (comma-separated groups).
        status: only these statuses (comma-separated), e.g. "failed".
        sort: new | old | metric:<m> (best first by the metric's goal) | -metric:<m>.
        limit: rows to return (1-100).
        columns: config keys to show in each row (default: the keys that vary).
    Returns compact rows {id, name, group, status, seed, config (varying keys), metrics (first 6)},
    `total`, `varying_config`, and a hint. Use compare_runs on up to 8 ids for details.
    """
    from sqlalchemy import select as sql_select

    p = project_for(db, actor, project, "viewer", section=SECTION)
    try:
        q = xp.parse_run_query(where)
    except xp.QueryError as e:
        raise ToolFailed(str(e)) from None
    stmt = sql_select(Run).where(Run.project_id == p.id)
    groups = [g.strip() for g in (group or "").split(",") if g.strip()]
    if groups:
        stmt = stmt.where(Run.group.in_(["" if g == "-" else g for g in groups]))
    statuses = [x.strip() for x in (status or "").split(",") if x.strip()]
    if statuses:
        stmt = stmt.where(Run.status.in_(statuses))
    sort = (sort or "new").strip()
    if sort not in ("new", "old", "name") and not sort.lstrip("-").startswith("metric:"):
        raise ToolFailed('sort must be new, old, name, "metric:<name>" or "-metric:<name>".')
    rows, truncated = xp.query_runs(db, p, q, stmt)
    rows = [r for r in rows if entities.visible(db, p.id, "run", r.id)]
    rows = xp.sort_runs(p, rows, sort)
    varying = xp.varying_keys(rows)
    keys = [str(c) for c in columns] if columns else varying
    n = max(1, min(int(limit or 50), FIND_MAX_ROWS))
    out_rows: list[dict[str, Any]] = []
    size = 0
    for r in rows[:n]:
        item = xp.run_row(r, keys)
        size += len(str(item))
        if out_rows and size > FIND_MAX_CHARS:
            break
        out_rows.append(item)
    hint = "Use compare_runs on up to 8 ids for metric deltas, seeds and the differences."
    if len(out_rows) < len(rows):
        hint = f"Showing {len(out_rows)} of {len(rows)}: narrow the query or use a sort. " + hint
    return {
        "runs": out_rows,
        "total": len(rows),
        "varying_config": varying[:20],
        "truncated": truncated,
        "hint": hint,
    }


@tool(write=True, title="Get a file upload URL")
def get_upload_url(
    db: Session, actor: Actor, project: str, target_ref: str, filename: str, caption: str = ""
) -> dict[str, Any]:
    """A one-time upload URL for one file (15 minutes, one PUT, the server's size cap), so you
    send a figure or a small table without base64: `curl -T fig.png '<url>'`. Allowed: png, jpg,
    gif, webp, svg, pdf, csv, tsv, json, txt, log, md, yaml, ipynb, parquet, html, jsonl.gz.

    Args:
        project: the project slug.
        target_ref: where the file goes: "run:<id>" (a run file), "result:<id>", "step:<id>", ...
        filename: the file name, e.g. "loss.png" (its extension decides the type).
        caption: optional; for a run, the file's path relative to the run ("out/loss.png").
    """
    from cairn import attachments as atts
    from cairn.enums import ENTITY_TYPES
    from cairn.permissions import section_for_entity

    t, _, key = str(target_ref or "").partition(":")
    t = "finding" if t.strip() == "result" else t.strip()
    if t not in ENTITY_TYPES or not key.strip():
        raise ToolFailed('target_ref must be "type:id", for example "run:01J...".')
    p = project_for(db, actor, project, "editor", section=section_for_entity(t))
    row = entities.get_entity(db, p.id, t, key.strip())
    if row is None:
        raise ToolFailed(f"No {t} {key.strip()!r} in project {p.slug}.")
    if t == "run" and _token_log_only(actor) and row.created_by_user_id != actor.user_id:
        # a "log" token adds files to its person's runs only (a file with the name of another
        # person's run file would replace the figure their docs embed)
        raise ToolFailed("This token can only add files to its own person's runs.")
    name = atts.safe_filename(filename)
    ext = atts.file_ext(name)
    if ext not in atts.ALLOWED and ext not in atts.DOWNLOAD_ONLY:
        raise ToolFailed(f"This file type is not allowed. Use {atts.TYPE_WORDS}.")
    token, att_id, exp = atts.sign_upload(
        project_id=p.id,
        target_type=t,
        target_id=row.id,
        filename=name,
        user_id=actor.user_id,
        agent_id=actor.agent_id,
        produced_by_run_id=row.id if t == "run" else None,
        caption=caption or (name if t == "run" else ""),
        token_id=actor.token.id if actor.token is not None else None,
    )
    from datetime import UTC, datetime

    url = absolute_url(f"/api/uploads/{token}")
    return {
        "url": url,
        "method": "PUT",
        "curl": f"curl -sS -T {name} '{url}'",
        "expires_at": datetime.fromtimestamp(exp, UTC).isoformat(timespec="seconds"),
        "max_bytes": atts.max_bytes(),
        "attachment_id": att_id,
        "hint": "The URL works once. The answer of the PUT has the file's id and sha256.",
    }


@tool(write=True, title="Report a reproduction")
def report_reproduction(
    db: Session, actor: Actor, project: str, run: str, new_run: str
) -> dict[str, Any]:
    """Record whether `new_run` reproduces `run`. The verdict compares the metrics both runs have,
    with a tolerance of 1 % of the value or 2 standard deviations of the run's seed group:
    "reproduced", "differs: rmse 0.81 vs 0.86" or "could not run" (the new run failed). A
    result that rests on a run that did not reproduce says "Needs a new check: did not
    reproduce"; a match by another person shows "reproduced by ..." on its chip.

    Args:
        project: the project slug.
        run: the original run ("run:<id>", the id or its exact name).
        new_run: the rerun.
    """
    from cairn.api.runs import _sync_rerun_link, record_reproduction

    p = project_for(db, actor, project, "editor", section=SECTION)
    orig = _run(db, p, run)
    new = _run(db, p, new_run)
    if orig.id == new.id:
        raise ToolFailed("A run cannot reproduce itself: give the rerun as new_run.")
    own = new.created_by_user_id == actor.user_id and new.created_by_agent_id == actor.agent_id
    # run_tool gives a "log" token the write scope for log tools: ask the token itself
    full = actor.can_write and (actor.token is None or "write" in (actor.token.scopes or []))
    if new.rerun_of_id is None and (full or own):  # a log token: only its own runs
        new.rerun_of_id, new.rerun_kind = orig.id, "reproduce"
        _sync_rerun_link(db, p, actor, new)
    try:
        v = record_reproduction(db, p, actor, orig, new)
    except HTTPException as e:
        raise ToolFailed(str(e.detail)) from None
    return {
        "run": f"run:{orig.id}",
        "new_run": f"run:{new.id}",
        "verdict": v.verdict,
        "text": v.text,
        "details": v.details[:10],
        "url": absolute_url(entities.entity_url(db, p.slug, "run", orig)),
    }


def register(mcp: Any) -> None:
    """Extra MCP resources or prompts of this module (tools need nothing here)."""
    return None
