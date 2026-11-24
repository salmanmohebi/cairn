"""MCP tools of lane 1 (pro: experiments): compare runs and rerun one.

Tools: compare_runs, get_rerun, runs_now. All read only. The services are in cairn/experiments.py
(the same as the REST routes GET /runs/compare, /runs/{id}/rerun and /runs/now).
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


@tool(write=False, title="How to rerun a run")
def get_rerun(db: Session, actor: Actor, project: str, run: str) -> dict[str, Any]:
    """How to run a run again: the exact shell lines (git checkout, the saved uncommitted changes,
    the environment set-up, the folder and the command), what the record misses, the data
    versions it used (and whether they changed since), the end of its output and why it ended
    early (for example "killed (time limit or preempted)").

    Args:
        project: the project slug.
        run: the run ("run:<id>", the id, or its exact name).
    """
    from cairn.config import public_base_url

    p = project_for(db, actor, project, "viewer", section=SECTION)
    row = _run(db, p, run)
    insider = not needs_redaction(actor, db=db, project=p)
    info = xp.rerun_info(db, p, row, insider=insider, base_url=public_base_url())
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


def register(mcp: Any) -> None:
    """Extra MCP resources or prompts of this module (tools need nothing here)."""
    return None
