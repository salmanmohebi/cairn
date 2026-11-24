"""Lane 1 (pro: experiments): the chain data -> runs -> results, made trustworthy.

Services used by the REST routes (api/runs.py, api/steps.py), the MCP tools
(mcp_tools/pro_experiments.py), `briefing` and the CLI. They never commit and do not check
permissions (the callers do).

- Data pinned at use (M4): `pin_data(...)` records the version of each dataset and data file a
  run or step uses (`data_used`); `data_use_out(...)` says what changed since ("Data changed
  since this run").
- Lost runs (M3): a run that is "running" with no sign of life for LOST_AFTER_HOURS is "Lost?".
  It is computed, never written: the record stays as it was.
- Patch and output (M3): `clean_patch`, `clean_output` remove secrets and cap the size.
- Seeds (P8): runs that differ only by seed share a `seed_group`; `seed_groups(...)`.
- Baselines and deltas (M1): the baseline of a group is the run set in status.md
  (`models.groups.<group>.baseline`, the key Home uses), else a run with "baseline" in its name.
- Compare (M1): `compare(...)` (2-8 runs, seed groups fold into one column) and
  `compare_table(...)` (Markdown, LaTeX, CSV).
- Rerun (M3): `rerun_info(...)`: the shell lines and what the trail still misses.
- "Same run exists" (D3): `same_runs(...)`.
- Running now (DOING): `running_now(...)`; `briefing_runs(...)` for the agents' briefing.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import statistics
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from cairn import entities
from cairn.models.core import Link, Project
from cairn.models.data import Dataset, Pointer
from cairn.models.log import Run, Step
from cairn.schemas.core import ActorOut
from cairn.schemas.experiments import (
    DataChangedRun,
    DataUseOut,
    MetricDelta,
    MetricStat,
    NowItem,
    NowOut,
    RerunItem,
    RerunOut,
    SameRunOut,
    SeedSummary,
)

LOST_AFTER_HOURS = 48
HEARTBEAT_SECONDS = 10 * 60  # how often `cairn run` sends a sign of life
PATCH_MAX_BYTES = 1024 * 1024
OUTPUT_TAIL_LINES = 40
OUTPUT_LINE_CHARS = 500
OUTPUT_TAIL_MAX = 20_000
KILLED_REASON = "killed (time limit or preempted)"
MAX_COMPARE = 8
DATA_TYPES = ("dataset", "pointer")
SAME_RUN_STATUSES = ("done", "running", "failed")


def _aware(ts: datetime | None) -> datetime | None:
    if ts is None:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def _now() -> datetime:
    return datetime.now(UTC)


# =========================================================================== patch / output


def _mask(text: str) -> tuple[str, bool]:
    from cairn.agent_safety import mask_secrets

    return mask_secrets(text)


def clean_patch(text: str | None) -> tuple[str, str]:
    """(patch to store, note). Secrets are removed; a patch over PATCH_MAX_BYTES is not kept.
    The stored text has no trailing newline (the file and the download add one)."""
    if not text or not text.strip():
        return "", ""
    raw = text.rstrip("\n")
    size = len(raw.encode("utf-8", errors="replace"))
    if size > PATCH_MAX_BYTES:
        mb = size / (1024 * 1024)
        return (
            "",
            f"The uncommitted changes were {mb:.1f} MB, more than 1 MB, so they were not saved.",
        )
    masked, changed = _mask(raw)
    note = (
        "Secrets were removed from the uncommitted changes, so `git apply` may fail on those lines."
        if changed
        else ""
    )
    return masked, note


def clean_output(text: str | None) -> str:
    """The last OUTPUT_TAIL_LINES lines (each cut at OUTPUT_LINE_CHARS), secrets removed.
    Carriage returns (progress bars) keep only the last state of a line."""
    if not text:
        return ""
    lines = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if "\r" in line:
            parts = [p for p in line.split("\r") if p.strip()]
            line = parts[-1] if parts else ""
        lines.append(line[:OUTPUT_LINE_CHARS])
    while lines and not lines[-1].strip():
        lines.pop()
    tail = "\n".join(lines[-OUTPUT_TAIL_LINES:])
    tail = tail[-OUTPUT_TAIL_MAX:]
    return _mask(tail)[0]


# =========================================================================== lost runs


def last_seen(run: Run) -> datetime | None:
    times = [_aware(t) for t in (run.heartbeat_at, run.updated_at, run.started_at, run.created_at)]
    times = [t for t in times if t is not None]
    return max(times) if times else None


def is_lost(run: Run, now: datetime | None = None) -> bool:
    """A running run with no sign of life (update or heartbeat) for LOST_AFTER_HOURS."""
    if run.status != "running":
        return False
    seen = last_seen(run)
    return seen is not None and (now or _now()) - seen > timedelta(hours=LOST_AFTER_HOURS)


# =========================================================================== data pinned at use


def _pointer_fp(p: Pointer) -> dict[str, Any]:
    meta = p.meta or {}
    out: dict[str, Any] = {}
    if p.checksum:
        out["checksum"] = p.checksum
    if p.size_bytes is not None:
        out["size_bytes"] = int(p.size_bytes)
    if meta.get("mtime"):
        out["mtime"] = str(meta["mtime"])
    return out


def _files_fp(pointers: list[Pointer]) -> str | None:
    """One short fingerprint of a dataset's data files (None when nothing is known of them)."""
    parts = []
    for p in sorted(pointers, key=lambda x: x.id):
        fp = _pointer_fp(p)
        if fp:
            parts.append((p.id, fp))
    if not parts:
        return None
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:12]


class _DataIndex:
    """Datasets and pointers of the given refs, loaded in a few queries."""

    def __init__(self, db: Session, project_id: str, refs: Iterable[tuple[str, str]]):
        ds_ids = {i for t, i in refs if t == "dataset"}
        ptr_ids = {i for t, i in refs if t == "pointer"}
        self.datasets: dict[str, Dataset] = {}
        self.pointers: dict[str, Pointer] = {}
        self.ds_pointers: dict[str, list[Pointer]] = defaultdict(list)
        if ds_ids:
            for d in db.scalars(
                select(Dataset).where(Dataset.project_id == project_id, Dataset.id.in_(ds_ids))
            ):
                self.datasets[d.id] = d
            for p in db.scalars(
                select(Pointer).where(
                    Pointer.project_id == project_id,
                    Pointer.owner_type == "dataset",
                    Pointer.owner_id.in_(ds_ids),
                )
            ):
                self.ds_pointers[p.owner_id].append(p)
        if ptr_ids:
            for p in db.scalars(
                select(Pointer).where(Pointer.project_id == project_id, Pointer.id.in_(ptr_ids))
            ):
                self.pointers[p.id] = p

    def current(self, kind: str, key: str) -> dict[str, Any] | None:
        """The version facts of the data now (None when it is gone)."""
        if kind == "dataset":
            d = self.datasets.get(key)
            if d is None:
                return None
            out: dict[str, Any] = {}
            if d.version:
                out["version"] = d.version
            fp = _files_fp(self.ds_pointers.get(key, []))
            if fp:
                out["files"] = fp
            return out
        p = self.pointers.get(key)
        return _pointer_fp(p) if p is not None else None


def pin_data(
    db: Session,
    project_id: str,
    refs: Iterable[tuple[str, str]],
    existing: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """The `data_used` list for these input refs: a pin that exists is kept (the version at FIRST
    use), a new ref gets the version it has now, a ref that is not an input any more is dropped.
    Only datasets and data files (pointers) with something known (a version, a checksum, a size
    or a change time) are pinned."""
    wanted = [(t, i) for t, i in refs if t in DATA_TYPES]
    old = {(p.get("type"), p.get("id")): p for p in existing or [] if isinstance(p, dict)}
    idx = _DataIndex(db, project_id, [r for r in wanted if r not in old])
    now = _now().replace(microsecond=0).isoformat()
    out: list[dict[str, Any]] = []
    for ref in dict.fromkeys(wanted):
        if ref in old:
            out.append(old[ref])
            continue
        cur = idx.current(*ref)
        if cur:  # nothing known of the data (no version, no file facts): nothing to compare later
            out.append({"type": ref[0], "id": ref[1], **cur, "at": now})
    return out


def input_refs(db: Session, src_type: str, src_id: str) -> list[tuple[str, str]]:
    """The derived_from targets of a run or step (its inputs), oldest first."""
    return [
        (t, i)
        for t, i in db.execute(
            select(Link.dst_type, Link.dst_id)
            .where(Link.src_type == src_type, Link.src_id == src_id, Link.rel == "derived_from")
            .order_by(Link.created_at, Link.id)
        )
    ]


def pin_inputs(db: Session, project_id: str, owner: Run | Step) -> None:
    """Make `owner.data_used` match its inputs (derived_from links), keeping existing pins.
    Call it after the links of a new or edited run or step are set (also from MCP tools)."""
    kind = "run" if isinstance(owner, Run) else "step"
    pins = pin_data(db, project_id, input_refs(db, kind, owner.id), owner.data_used)
    if pins != (owner.data_used or []):
        owner.data_used = pins


def _label(kind: str, facts: dict[str, Any] | None) -> str | None:
    """Words for a version: "v3", a short checksum, the file time."""
    if not facts:
        return None
    if facts.get("version"):
        return str(facts["version"])
    if kind == "dataset":
        return None  # a dataset without a version: its files are compared, not shown
    if facts.get("checksum"):
        c = str(facts["checksum"])
        return c.split(":", 1)[-1][:12] if ":" in c else c[:12]
    if facts.get("mtime"):
        return f"changed {str(facts['mtime'])[:16].replace('T', ' ')}"
    if facts.get("size_bytes") is not None:
        return f"{facts['size_bytes']} bytes"
    return None


def _same_time(a: Any, b: Any) -> bool:
    """Two file times are the same (also "...Z" and "...+00:00")."""
    try:
        ta = datetime.fromisoformat(str(a).replace("Z", "+00:00"))
        tb = datetime.fromisoformat(str(b).replace("Z", "+00:00"))
    except ValueError:
        return str(a) == str(b)
    return _aware(ta) == _aware(tb)


def _diff(kind: str, pinned: dict[str, Any], now: dict[str, Any] | None) -> list[str]:
    if now is None:
        return ["it was removed"]
    notes: list[str] = []
    keys = ("version", "files") if kind == "dataset" else ("checksum", "size_bytes", "mtime")
    words = {
        "version": "version",
        "files": "the data files",
        "checksum": "checksum",
        "size_bytes": "size",
        "mtime": "modified time",
    }
    for k in keys:
        a, b = pinned.get(k), now.get(k)
        if a in (None, "") or b in (None, ""):
            continue
        if k == "mtime" and _same_time(a, b):
            continue
        if str(a) != str(b):
            if k == "version":
                notes.append(f"now {b}")
            else:
                notes.append(f"{words[k]} changed")
    return notes


def maybe_changed(db: Session, project_id: str, owners: list[Any]) -> list[Any]:
    """The owners (runs or steps, or anything with .id and .data_used) with at least one pinned
    data item that differs from the data now. A cheap first pass before data_use_out (no titles,
    no visibility): data_use_out on the result gives the same `changed` answers."""
    pins = [
        (o, pin)
        for o in owners
        for pin in (o.data_used or [])
        if isinstance(pin, dict) and pin.get("type") in DATA_TYPES
    ]
    if not pins:
        return []
    idx = _DataIndex(db, project_id, [(pin["type"], pin.get("id")) for _o, pin in pins])
    hit: dict[str, Any] = {}
    for o, pin in pins:
        if o.id not in hit and _diff(pin["type"], pin, idx.current(pin["type"], pin.get("id"))):
            hit[o.id] = o
    return list(hit.values())


def data_use_out(
    db: Session, project: Project, owners: list[Run | Step]
) -> dict[str, list[DataUseOut]]:
    """{owner id: [DataUseOut]}: the data each run or step used, the version then and now."""
    pins = [(o.id, p) for o in owners for p in (o.data_used or []) if isinstance(p, dict)]
    refs = [(p.get("type"), p.get("id")) for _o, p in pins if p.get("type") in DATA_TYPES]
    if not refs:
        return {}
    idx = _DataIndex(db, project.id, refs)
    info = entities.resolve_many(db, project, list(dict.fromkeys(refs)))
    out: dict[str, list[DataUseOut]] = defaultdict(list)
    for oid, pin in pins:
        ref = (pin.get("type"), pin.get("id"))
        if ref[0] not in DATA_TYPES:
            continue
        found = info.get(ref)
        if found is None and entities.exists(db, project.id, ref[0], ref[1]):
            continue  # hidden from this reader (a guest or a share link)
        now = idx.current(ref[0], ref[1])
        notes = _diff(ref[0], pin, now)
        d = found.as_dict() if found is not None else None
        at = pin.get("at")
        try:
            when = datetime.fromisoformat(at) if isinstance(at, str) else None
        except ValueError:
            when = None
        out[oid].append(
            DataUseOut(
                type=ref[0],
                id=ref[1],
                title=d["title"] if d else f"{ref[0]} (removed)",
                url=d["url"] if d else "",
                version=_label(ref[0], pin),
                now=_label(ref[0], now),
                changed=bool(notes),
                note="; ".join(notes),
                at=when,
            )
        )
    return dict(out)


def data_changed_items(db: Session, project: Project, limit: int = 200) -> list[DataChangedRun]:
    """Runs and steps whose data changed since they used it (newest first): `cairn check`
    prints them and `briefing` counts them."""
    runs = list(
        db.scalars(
            select(Run)
            .where(Run.project_id == project.id, Run.status != "discarded")
            .order_by(Run.created_at.desc())
        )
    )
    runs = [r for r in runs if r.data_used]
    uses = data_use_out(db, project, runs)
    out: list[DataChangedRun] = []
    for r in runs:
        changed = [u for u in uses.get(r.id, []) if u.changed]
        if changed and entities.visible(db, project.id, "run", r.id):
            out.append(
                DataChangedRun(
                    type="run",
                    id=r.id,
                    title=r.name,
                    url=entities.entity_url(db, project.slug, "run", r),
                    status=r.status,
                    changes=changed,
                )
            )
        if len(out) >= limit:
            break
    return out


# =========================================================================== seeds

_SEED_KEY = re.compile(r"^(?:(?:random|rng|torch|np|numpy|manual|global|data)_)?seeds?$", re.I)


def _is_seed_key(key: str) -> bool:
    last = key.rsplit(".", 1)[-1]
    return bool(_SEED_KEY.match(last)) or last.lower().endswith("_seed")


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


def run_seed(run: Run) -> Any:
    """The run's seed: the `seed` field, else a seed key in its config."""
    if run.seed not in (None, [], ""):
        return run.seed
    for k, v in flatten(run.config or {}).items():
        if _is_seed_key(k) and v not in (None, ""):
            return v
    return None


def seed_key(run: Run) -> str | None:
    """The same key for runs that differ only by seed: group, code commit and the config
    without seed keys. A run whose config is only a seed (or that has only a seed, as `cairn
    run --seed` or `SEED=1` records it) folds by group and commit. None when there is nothing
    to compare (no config and no seed, or no group)."""
    conf = {k: v for k, v in flatten(run.config or {}).items() if not _is_seed_key(k)}
    if not conf and (run_seed(run) is None or not run.group):
        return None
    commit = (run.code or {}).get("commit") if isinstance(run.code, dict) else None
    raw = json.dumps([run.group or "", commit or "", conf], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def num(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float) and math.isfinite(value):
        return float(value)
    if isinstance(value, dict):  # e.g. {"value": 0.3} or {"last": 0.3}
        for k in ("value", "last", "best", "final", "mean"):
            if k in value:
                return num(value[k])
    return None


def numeric_metrics(run: Run) -> dict[str, float]:
    out: dict[str, float] = {}
    for k, v in flatten(run.metrics or {}).items():
        n = num(v)
        if n is not None:
            out[k] = n
    for k, v in (run.metrics or {}).items():  # {"rmse": {"value": 0.3}} -> "rmse"
        if isinstance(v, dict) and (n := num(v)) is not None:
            out.setdefault(str(k), n)
    return out


def stat(values: list[float]) -> MetricStat:
    mean = statistics.fmean(values)
    std = statistics.stdev(values) if len(values) >= 2 else None
    return MetricStat(mean=mean, std=std, n=len(values))


def seed_groups(runs: list[Run]) -> dict[str, SeedSummary]:
    """{seed group key: summary} for groups of 2+ runs with different seeds."""
    by_key: dict[str, list[Run]] = defaultdict(list)
    for r in runs:
        if r.status in ("discarded", "planned"):
            continue
        k = seed_key(r)
        if k is not None and run_seed(r) is not None:
            by_key[k].append(r)
    out: dict[str, SeedSummary] = {}
    for k, rs in by_key.items():
        seeds = [run_seed(r) for r in rs]
        if len(rs) < 2 or len({json.dumps(s, default=str) for s in seeds}) < 2:
            continue
        rs = sorted(rs, key=lambda r: (_aware(r.created_at) or _now(), r.id))
        mets: dict[str, list[float]] = defaultdict(list)
        for r in rs:
            for m, v in numeric_metrics(r).items():
                mets[m].append(v)
        out[k] = SeedSummary(
            count=len(rs),
            seeds=[run_seed(r) for r in rs],
            run_ids=[r.id for r in rs],
            metrics={m: stat(vs) for m, vs in mets.items()},
        )
    return out


def project_seed_groups(
    db: Session, project: Project
) -> tuple[dict[str, str], dict[str, SeedSummary]]:
    """({run id: seed group}, {seed group: summary}) for all runs of the project."""
    runs = list(db.scalars(select(Run).where(Run.project_id == project.id)))
    groups = seed_groups(runs)
    member = {rid: k for k, s in groups.items() for rid in s.run_ids}
    return member, groups


def fmt_num(v: float | None, digits: int = 4) -> str:
    if v is None:
        return "-"
    if v == 0:
        return "0"
    if abs(v) >= 1000 or abs(v) < 0.001:
        return f"{v:.3g}"
    return f"{v:.{digits}g}"


def mean_pm(s: MetricStat) -> str:
    """ "0.78 ± 0.02 (3 seeds)"."""
    if s.std is None:
        return fmt_num(s.mean)
    return f"{fmt_num(s.mean)} ± {fmt_num(s.std, 2)} ({s.n} seeds)"


# =========================================================================== baselines, goals


def _status_models(project: Project) -> dict[str, Any]:
    try:
        from cairn.status import status_file

        fm, _b, _raw, problem = status_file(project)
    except Exception:  # noqa: BLE001 - a missing or broken status.md: no hand-set baselines
        return {}
    if problem:
        return {}
    models = fm.get("models")
    return models if isinstance(models, dict) else {}


def metric_goal(metric: str, models: dict[str, Any] | None = None, group: str = "") -> str:
    """min | max | zero: the goal of a metric (status.md `models.goal` for its metric, else the
    name: rmse -> min, acc -> max, bias -> zero), the same rule Home uses."""
    from cairn.status import goal_for

    models = models or {}
    explicit = None
    gconf = (
        (models.get("groups") or {}).get(group) if isinstance(models.get("groups"), dict) else None
    )
    if isinstance(gconf, dict) and gconf.get("goal") and gconf.get("metric") == metric:
        explicit = gconf.get("goal")
    elif models.get("goal") and models.get("metric") == metric:
        explicit = models.get("goal")
    return goal_for(metric, explicit)


def is_better(delta: float, goal: str, base: float | None = None) -> bool | None:
    if delta == 0:
        return None
    if goal == "max":
        return delta > 0
    if goal == "zero" and base is not None:
        return abs(base + delta) < abs(base)
    return delta < 0


def group_baselines(
    db: Session, project: Project, groups: Iterable[str], models: dict[str, Any] | None = None
) -> dict[str, str]:
    """{group: baseline run id}: the run set in status.md (`models.groups.<g>.baseline`), else
    the one run of the group with "baseline" in its name."""
    from cairn.status import resolve_ref

    models = _status_models(project) if models is None else models
    gconf = models.get("groups") if isinstance(models.get("groups"), dict) else {}
    out: dict[str, str] = {}
    want = {g for g in groups if g}
    for g in want:
        conf = gconf.get(g)
        if isinstance(conf, dict) and conf.get("baseline"):
            hit = resolve_ref(db, project, conf["baseline"])
            if hit is not None and hit[0] == "run":
                out[g] = hit[1]
    missing = want - set(out)
    if missing:
        named: dict[str, list[str]] = defaultdict(list)
        for rid, g, _name in db.execute(
            select(Run.id, Run.group, Run.name).where(
                Run.project_id == project.id,
                Run.group.in_(missing),
                Run.name.ilike("%baseline%"),
                Run.status != "discarded",
            )
        ):
            named[g].append(rid)
        for g, ids in named.items():
            if len(ids) == 1:
                out[g] = ids[0]
    return out


def deltas_for(run: Run, base: Run, models: dict[str, Any] | None = None) -> dict[str, MetricDelta]:
    mine, theirs = numeric_metrics(run), numeric_metrics(base)
    out: dict[str, MetricDelta] = {}
    for k, v in mine.items():
        if k not in theirs:
            continue
        d = v - theirs[k]
        goal = metric_goal(k, models, run.group or "")
        out[k] = MetricDelta(delta=d, better=is_better(d, goal, theirs[k]))
    return out


def decorate_runs(db: Session, project: Project, rows: list[Run], outs: list[Any]) -> None:
    """Fill the lane 1 fields of RunOut (in place): lost, patch size, data used and changed,
    seed group, baseline and deltas."""
    if not rows:
        return
    now = _now()
    uses = data_use_out(db, project, rows)
    member, groups = project_seed_groups(db, project)
    models = _status_models(project)
    bases = group_baselines(db, project, {r.group for r in rows}, models)
    base_rows = (
        {r.id: r for r in db.scalars(select(Run).where(Run.id.in_(set(bases.values()))))}
        if bases
        else {}
    )
    for r, o in zip(rows, outs, strict=True):
        o.lost = is_lost(r, now)
        o.patch_bytes = len((r.patch or "").encode("utf-8"))
        o.data_used = uses.get(r.id, [])
        o.data_changed = any(u.changed for u in o.data_used)
        if r.id in member:
            o.seed_group = member[r.id]
            o.seeds = groups[member[r.id]]
        bid = bases.get(r.group or "")
        if bid:
            o.baseline_id = bid
            o.is_baseline = bid == r.id
            base = base_rows.get(bid)
            if base is not None and bid != r.id:
                o.deltas = deltas_for(r, base, models)


def decorate_steps(db: Session, project: Project, rows: list[Step], outs: list[Any]) -> None:
    uses = data_use_out(db, project, rows)
    for r, o in zip(rows, outs, strict=True):
        o.data_used = uses.get(r.id, [])
        o.data_changed = any(u.changed for u in o.data_used)


# =========================================================================== compare

_MISSING = object()


def _same(values: list[Any]) -> bool:
    keys = [
        json.dumps(v, sort_keys=True, default=str) if v is not _MISSING else "\0" for v in values
    ]
    return len(set(keys)) <= 1


def _short(text: str, n: int = 12) -> str:
    return text[:n] if text else ""


def compare(
    db: Session,
    project: Project,
    runs: list[Run],
    *,
    baseline_id: str | None = None,
    fold_seeds: bool = True,
) -> dict[str, Any]:
    """The comparison of 2-8 runs: columns (a seed group folds into one), the reference column,
    and rows of metrics (best, deltas, spread), config, status, code, environment and data.
    Returns plain data for schemas.log.CompareOut (the caller adds `runs`)."""
    from cairn.schemas.log import CompareColumn, CompareRow

    models = _status_models(project)
    member: dict[str, str] = {}
    if fold_seeds:
        groups = seed_groups(runs)
        member = {rid: k for k, s in groups.items() for rid in s.run_ids}
    columns: list[list[Run]] = []
    by_key: dict[str, int] = {}
    for r in runs:
        k = member.get(r.id)
        if k is not None and k in by_key:
            columns[by_key[k]].append(r)
            continue
        if k is not None:
            by_key[k] = len(columns)
        columns.append([r])
    n = len(columns)

    def label(col: list[Run]) -> str:
        if len(col) == 1:
            return col[0].name
        names = [r.name for r in col]
        prefix = names[0]
        for name in names[1:]:
            while prefix and not name.startswith(prefix):
                prefix = prefix[:-1]
        prefix = re.sub(r"[-_ .]*(seed|s)?[-_ .]*$", "", prefix, flags=re.I) or col[0].name
        return f"{prefix} ({len(col)} seeds)"

    cols = [
        CompareColumn(
            label=label(c),
            run_ids=[r.id for r in c],
            url=entities.entity_url(db, project.slug, "run", c[0]),
            group=c[0].group or "",
            status=c[0].status if len({r.status for r in c}) == 1 else "mixed",
            seeds=len(c),
        )
        for c in columns
    ]
    # the reference column: ?baseline=, else the group baseline, else the first column
    source = "first"
    ref = 0
    if baseline_id:
        for i, c in enumerate(columns):
            if any(r.id == baseline_id for r in c):
                ref, source = i, "picked"
                break
    else:
        bases = group_baselines(db, project, {c[0].group for c in columns}, models)
        for i, c in enumerate(columns):
            if any(bases.get(r.group or "") == r.id for r in c):
                ref, source = i, "group"
                break

    # ---- metrics
    col_metrics: list[dict[str, list[float]]] = []
    for c in columns:
        m: dict[str, list[float]] = defaultdict(list)
        for r in c:
            for k, v in numeric_metrics(r).items():
                m[k].append(v)
        col_metrics.append(m)
    raw_metrics = [flatten(c[0].metrics or {}) for c in columns]
    metric_keys = sorted(set().union(*[set(m) for m in col_metrics]) | set().union(*raw_metrics))
    group = columns[0][0].group or ""
    metric_rows: list[CompareRow] = []
    for k in metric_keys:
        stats = [stat(m[k]) if m.get(k) else None for m in col_metrics]
        if all(s is None for s in stats):
            values = [rm.get(k) for rm in raw_metrics]  # text metrics: shown as they are
            metric_rows.append(
                CompareRow(key=k, values=values, differs=not _same(values), section="metrics")
            )
            continue
        goal = metric_goal(k, models, group)
        means = [s.mean if s else None for s in stats]
        best = None
        cands = [(v, i) for i, v in enumerate(means) if v is not None]
        if len(cands) >= 2:
            if goal == "max":
                best = max(cands)[1]
            elif goal == "zero":
                best = min(cands, key=lambda c: (abs(c[0]), c[1]))[1]
            else:
                best = min(cands)[1]
        base = means[ref]
        deltas = [
            None if v is None or base is None or i == ref else v - base for i, v in enumerate(means)
        ]
        better = [None if d is None else is_better(d, goal, base) for d in deltas]
        metric_rows.append(
            CompareRow(
                key=k,
                values=means,
                differs=not _same(means),
                best=best,
                lower_is_better=goal != "max",
                section="metrics",
                goal=goal,
                spread=[s.std if s else None for s in stats],
                deltas=deltas,
                better=better,
            )
        )

    # ---- config (of the first run of each column; seed keys go to the seed row)
    flats = [flatten(c[0].config or {}) for c in columns]
    config_rows: list[CompareRow] = []
    for k in sorted(set().union(*flats)):
        if len(columns) < len(runs) and _is_seed_key(k):
            continue
        values = [f.get(k, _MISSING) for f in flats]
        config_rows.append(
            CompareRow(
                key=k,
                values=[None if v is _MISSING else v for v in values],
                differs=not _same(values),
                section="config",
            )
        )
    config_rows.sort(key=lambda r: (not r.differs, r.key))

    # ---- status, seed, code, environment, data
    uses = data_use_out(db, project, runs)
    details: list[CompareRow] = []

    def add(section: str, key: str, values: list[Any]) -> None:
        if all(v in (None, "", [], {}) for v in values):
            return
        details.append(
            CompareRow(key=key, values=values, differs=not _same(values), section=section)
        )

    def one(c: list[Run], fn: Any) -> Any:
        vals = [fn(r) for r in c]
        return vals[0] if _same(vals) else "mixed"

    add("status", "status", [one(c, lambda r: r.status) for c in columns])
    add("status", "ended early", [one(c, lambda r: r.end_reason or None) for c in columns])
    add(
        "seed",
        "seed",
        [[run_seed(r) for r in c] if len(c) > 1 else run_seed(c[0]) for c in columns],
    )

    def code(r: Run, key: str) -> Any:
        v = (r.code or {}).get(key) if isinstance(r.code, dict) else None
        return _short(v) if key == "commit" and isinstance(v, str) else v

    for key in ("commit", "branch", "dirty"):
        add("code", key, [one(c, lambda r, k=key: code(r, k)) for c in columns])

    def env(r: Run, key: str) -> Any:
        e = r.environment if isinstance(r.environment, dict) else {}
        if key == "lockfile":
            lf = e.get("lockfile") if isinstance(e.get("lockfile"), dict) else {}
            return f"{lf.get('name', '')} {_short(str(lf.get('sha256') or ''), 8)}".strip() or None
        return e.get(key)

    for key in ("python", "lockfile", "container_image", "uenv", "cuda", "gpu"):
        add("environment", key, [one(c, lambda r, k=key: env(r, k)) for c in columns])
    data_titles: dict[tuple[str, str], str] = {}
    for c in columns:
        for u in uses.get(c[0].id, []):
            data_titles.setdefault((u.type, u.id), u.title)
    for (t, i), title in data_titles.items():
        vals = []
        for c in columns:
            u = next((x for x in uses.get(c[0].id, []) if (x.type, x.id) == (t, i)), None)
            vals.append(
                None
                if u is None
                else (u.version or "used") + (" (changed since)" if u.changed else "")
            )
        add("data", title, vals)
    return {
        "columns": cols,
        "baseline": ref if n else None,
        "baseline_source": source,
        "metrics": metric_rows,
        "config": config_rows,
        "details": details,
    }


def _cell(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return fmt_num(v)
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (dict, list)):
        return json.dumps(v, default=str)
    return str(v)


def compare_table(out: Any, fmt: str = "markdown", only_differences: bool = True) -> str:
    """A CompareOut as a Markdown, LaTeX (booktabs, best in bold) or CSV table."""
    cols = [c.label for c in out.columns]
    rows: list[tuple[str, list[str], int | None]] = []
    for r in out.metrics:
        cells = []
        for i, v in enumerate(r.values):
            s = _cell(v)
            spread = (r.spread or [None] * len(r.values))[i]
            if spread is not None:
                s = f"{s} ± {fmt_num(spread, 2)}"
            delta = (r.deltas or [None] * len(r.values))[i]
            if delta is not None and fmt != "csv":
                s = f"{s} ({'+' if delta > 0 else ''}{fmt_num(delta, 2)})"
            cells.append(s)
        rows.append((r.key, cells, r.best))
    for r in [*out.config, *out.details]:
        if only_differences and not r.differs:
            continue
        rows.append((r.key, [_cell(v) for v in r.values], None))
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(["", *cols])
        for key, cells, _b in rows:
            w.writerow([key, *cells])
        return buf.getvalue()
    if fmt == "latex":

        def esc(s: str) -> str:
            return re.sub(r"([&%$#_{}])", r"\\\1", s).replace("±", r"$\pm$")

        lines = [
            r"\begin{tabular}{l" + "r" * len(cols) + "}",
            r"\toprule",
            " & ".join(["", *[esc(c) for c in cols]]) + r" \\",
            r"\midrule",
        ]
        for key, cells, best in rows:
            cs = [
                (r"\textbf{" + esc(c) + "}") if best == i else esc(c) for i, c in enumerate(cells)
            ]
            lines.append(" & ".join([esc(key), *cs]) + r" \\")
        lines += [r"\bottomrule", r"\end{tabular}"]
        return "\n".join(lines) + "\n"

    def md(s: str) -> str:
        return s.replace("|", r"\|")

    lines = ["| " + " | ".join(["", *[md(c) for c in cols]]) + " |"]
    lines.append("|" + "---|" * (len(cols) + 1))
    for key, cells, best in rows:
        cs = [f"**{md(c)}**" if best == i else md(c) for i, c in enumerate(cells)]
        lines.append("| " + " | ".join([md(key), *cs]) + " |")
    return "\n".join(lines) + "\n"


# =========================================================================== rerun

LOCKFILE_SETUP = {
    "uv.lock": "uv sync --frozen",
    "pixi.lock": "pixi install --frozen",
    "environment.yml": "conda env create -f environment.yml",
    "environment.yaml": "conda env create -f environment.yaml",
    "poetry.lock": "poetry install --no-root",
}


def setup_line(name: str | None) -> str:
    if not name:
        return ""
    if name in LOCKFILE_SETUP:
        return LOCKFILE_SETUP[name]
    if re.match(r"^requirements.*\.txt$", name):
        return f"pip install -r {name}"
    return f"# install from {name}"


def command_step(steps: list[Step]) -> Step | None:
    """The step that holds the run's command: the newest train step with a command, else the
    newest step with one."""
    with_cmd = [s for s in steps if (s.command or "").strip()]
    if not with_cmd:
        return None
    train = [s for s in with_cmd if s.stage == "train"]
    pick = train or with_cmd
    return sorted(pick, key=lambda s: (_aware(s.started_at or s.created_at) or _now(), s.id))[-1]


def run_steps(db: Session, project: Project, run: Run) -> list[Step]:
    produced_by = select(Link.dst_id).where(
        Link.project_id == project.id,
        Link.src_type == "run",
        Link.src_id == run.id,
        Link.rel == "produced_by",
        Link.dst_type == "step",
    )
    return list(
        db.scalars(
            select(Step).where(
                Step.project_id == project.id,
                or_(Step.run_id == run.id, Step.id.in_(produced_by)),
            )
        )
    )


def _repo_dir(repo: str) -> str:
    return re.sub(r"\.git$", "", repo.rstrip("/")).rsplit("/", 1)[-1] or "repo"


def rerun_info(
    db: Session, project: Project, run: Run, *, insider: bool = True, base_url: str = ""
) -> RerunOut:
    """The shell lines that bring back the run's code, environment and command, and a checklist
    of what the trail misses. `insider` False (guests, share links): no folder, no output."""
    code = run.code if isinstance(run.code, dict) else {}
    env = run.environment if isinstance(run.environment, dict) else {}
    step = command_step(run_steps(db, project, run))
    repo, commit, branch = (
        code.get("repo") or "",
        code.get("commit") or "",
        code.get("branch") or "",
    )
    dirty = code.get("dirty")
    lock = env.get("lockfile") if isinstance(env.get("lockfile"), dict) else {}
    setup = setup_line(lock.get("name"))
    cwd = (step.cwd if step else "") if insider else ""
    command = step.command.strip() if step else ""
    has_patch = bool(run.patch)
    uses = data_use_out(db, project, [run]).get(run.id, [])
    lines = [f'# Rerun "{run.name}" (run:{run.id})']
    if repo:
        if re.match(r"^(https?://|git@|ssh://)", repo):
            lines += [f"git clone {repo}", f"cd {_repo_dir(repo)}"]
        else:
            lines.append(f"# in a clone of {repo}")
    if commit:
        lines.append(f"git checkout {commit}")
    else:
        when = (run.started_at or run.created_at).date().isoformat()
        lines.append(f"# commit not recorded: use the code as it was on {when}")
    if has_patch:
        lines.append(f"cairn rerun {run.id} --patch | git apply   # the uncommitted changes")
    elif dirty:
        lines.append("# the work tree had uncommitted changes that were not saved")
    if env.get("container_image"):
        lines.append(f"# container: {env['container_image']}")
    if env.get("uenv"):
        lines.append(f"uenv start {env['uenv']}")
    if setup:
        lines.append(setup)
    if cwd:
        lines.append(f"cd {cwd}")
    for u in uses:
        if u.changed:
            lines.append(f"# data: {u.title} was {u.version or 'used'}, now {u.now or 'changed'}")
    seed = run_seed(run)
    if seed is not None:
        lines.append(f"# seed: {seed}")
    lines.append(command or "# command not recorded: log the step that ran this run")
    env_pinned = bool(lock.get("sha256") or env.get("container_image") or env.get("uenv"))
    fill = f"Run `cairn run --run {run.id} -- <command>` in the repo to record it."
    checklist = [
        RerunItem(
            key="commit",
            label="Code version",
            ok=bool(commit),
            detail=commit[:12],
            fix=fill,
        ),
        RerunItem(
            key="clean",
            label="Uncommitted changes saved",
            ok=True if dirty is False or has_patch else (False if dirty else None),
            detail="clean work tree" if dirty is False else ("patch saved" if has_patch else ""),
            fix="Commit before the run, or run it with `cairn run` (it saves the diff).",
        ),
        RerunItem(
            key="environment",
            label="Environment",
            ok=env_pinned,
            detail=str(lock.get("name") or env.get("container_image") or env.get("uenv") or ""),
            fix="Keep a lock file (uv.lock, requirements.txt, environment.yml) or a container.",
        ),
        RerunItem(
            key="seed",
            label="Seed",
            ok=seed is not None,
            detail="" if seed is None else str(seed),
            fix="Set and record the random seed.",
        ),
        RerunItem(
            key="command",
            label="Command",
            ok=bool(command),
            detail=step.title if step else "",
            fix="Log the step that ran it with its command (`cairn run -- <command>`).",
        ),
        RerunItem(
            key="data",
            label="Same data",
            ok=None if not uses else not any(u.changed for u in uses),
            detail=", ".join(f"{u.title} {u.version or ''}".strip() for u in uses),
            fix="The data changed since this run: a rerun uses the new version.",
        ),
    ]
    return RerunOut(
        run_id=run.id,
        script="\n".join(lines),
        command=command,
        cwd=cwd,
        repo=repo,
        commit=commit,
        branch=branch,
        dirty=dirty,
        has_patch=has_patch,
        patch_bytes=len((run.patch or "").encode("utf-8")),
        patch_url=f"{base_url}/api/projects/{project.slug}/runs/{run.id}/patch"
        if has_patch
        else "",
        setup=setup,
        checklist=checklist,
        data=uses,
        output_tail=run.output_tail if insider else "",
        end_reason=run.end_reason or "",
    )


# =========================================================================== same run (D3)


def _norm_cmd(cmd: str | None) -> str:
    return " ".join((cmd or "").split())


def _ago(ts: datetime | None, now: datetime) -> str:
    if ts is None:
        return ""
    s = (now - ts).total_seconds()
    if s < 3600:
        return f"{max(1, int(s // 60))} min ago"
    if s < 86400:
        return f"{int(s // 3600)} h ago"
    d = int(s // 86400)
    return f"{d} day{'s' if d != 1 else ''} ago"


def headline_metric(
    run: Run, models: dict[str, Any] | None = None
) -> tuple[str | None, float | None]:
    nums = numeric_metrics(run)
    if not nums:
        return None, None
    chosen = (models or {}).get("metric")
    if chosen and chosen in nums:
        return chosen, nums[chosen]
    from cairn.status import pick_metric

    name = pick_metric([run]) or sorted(nums)[0]
    return (name, nums[name]) if name in nums else (sorted(nums)[0], nums[sorted(nums)[0]])


def same_runs(
    db: Session,
    project: Project,
    *,
    commit: str | None,
    command: str | None = None,
    config: dict[str, Any] | None = None,
    inputs: Iterable[tuple[str, str]] = (),
    dirty: bool | None = None,
    diff_sha256: str | None = None,
    exclude: Iterable[str] = (),
    limit: int = 3,
) -> list[SameRunOut]:
    """Earlier runs with the same code (commit and uncommitted diff), the same command or config,
    and the same data (the same inputs, and none of their data changed since). Newest first.
    Without a commit, or without a command and a config, nothing is "the same"."""
    if not commit or (not _norm_cmd(command) and not config):
        return []
    skip = set(exclude)
    want_inputs = {r for r in inputs if r[0] in (*DATA_TYPES, "run")}
    cands = [
        r
        for r in db.scalars(
            select(Run)
            .where(Run.project_id == project.id, Run.status.in_(SAME_RUN_STATUSES))
            .order_by(Run.created_at.desc())
        )
        if r.id not in skip and isinstance(r.code, dict) and r.code.get("commit") == commit
    ]
    if not cands:
        return []
    cmd = _norm_cmd(command)
    conf = json.dumps(config or {}, sort_keys=True, default=str)
    uses = data_use_out(db, project, cands)
    models = _status_models(project)
    now = _now()
    out: list[SameRunOut] = []
    for r in cands:
        r_dirty = r.code.get("dirty")
        if dirty is not None and r_dirty is not None and bool(dirty) != bool(r_dirty):
            continue
        if dirty and diff_sha256 and r.code.get("diff_sha256") not in (None, diff_sha256):
            continue
        same_cmd = bool(cmd) and any(_norm_cmd(s.command) == cmd for s in run_steps(db, project, r))
        same_conf = bool(config) and json.dumps(r.config or {}, sort_keys=True, default=str) == conf
        if not (same_cmd or same_conf):
            continue
        r_inputs = {x for x in input_refs(db, "run", r.id) if x[0] in (*DATA_TYPES, "run")}
        if r_inputs != want_inputs:
            continue
        if any(u.changed for u in uses.get(r.id, [])):
            continue  # the data changed since: a new run is not a repeat
        if not entities.visible(db, project.id, "run", r.id):
            continue
        metric, value = headline_metric(r, models)
        when = _aware(r.ended_at or r.started_at or r.created_at)
        bits = []
        if metric is not None:
            bits.append(f"{metric} {fmt_num(value)}")
        if r.status == "running":
            bits.append("running now")
        else:
            bits.append(f"{r.status} {_ago(when, now)}".strip())
        out.append(
            SameRunOut(
                id=r.id,
                name=r.name,
                url=entities.entity_url(db, project.slug, "run", r),
                status=r.status,
                created_at=r.created_at,
                started_at=r.started_at,
                by=ActorOut.model_validate(r.created_by),
                metric=metric,
                value=value,
                message=(
                    f'A run with the same code and data exists: run:{r.id} "{r.name}" '
                    f"({', '.join(bits)})."
                ),
            )
        )
        if len(out) >= limit:
            break
    return out


def same_runs_for(
    db: Session, project: Project, owner: Run | Step, command: str | None = None
) -> list[SameRunOut]:
    """same_runs() for a run or step that was just made (it is left out)."""
    if isinstance(owner, Run):
        code = owner.code if isinstance(owner.code, dict) else {}
        return same_runs(
            db,
            project,
            commit=code.get("commit"),
            command=command,
            config=owner.config or None,
            inputs=input_refs(db, "run", owner.id),
            dirty=code.get("dirty"),
            diff_sha256=code.get("diff_sha256"),
            exclude=[owner.id],
        )
    return same_runs(
        db,
        project,
        commit=owner.git_commit or None,
        command=owner.command,
        inputs=input_refs(db, "step", owner.id),
        dirty=(owner.env or {}).get("git_dirty") if isinstance(owner.env, dict) else None,
        exclude=[owner.run_id] if owner.run_id else [],
    )


# =========================================================================== running now


def running_now(db: Session, project: Project, limit: int = 50) -> NowOut:
    """Runs and steps with status "running": who runs them and for how long. Visible items only."""
    now = _now()
    items_r: list[NowItem] = []
    for r in db.scalars(
        select(Run)
        .where(Run.project_id == project.id, Run.status == "running")
        .order_by(Run.started_at.desc().nulls_last(), Run.created_at.desc())
        .limit(limit)
    ):
        if not entities.visible(db, project.id, "run", r.id):
            continue
        start = _aware(r.started_at or r.created_at)
        items_r.append(
            NowItem(
                type="run",
                id=r.id,
                title=r.name,
                url=entities.entity_url(db, project.slug, "run", r),
                status=r.status,
                group=r.group or "",
                started_at=r.started_at,
                running_for_s=(now - start).total_seconds() if start else None,
                last_seen=last_seen(r),
                lost=is_lost(r, now),
                by=ActorOut.model_validate(r.created_by),
            )
        )
    items_s: list[NowItem] = []
    lost_before = now - timedelta(hours=LOST_AFTER_HOURS)
    for s in db.scalars(
        select(Step)
        .where(Step.project_id == project.id, Step.status == "running")
        .order_by(Step.started_at.desc().nulls_last(), Step.created_at.desc())
        .limit(limit)
    ):
        if not entities.visible(db, project.id, "step", s.id):
            continue
        start = _aware(s.started_at or s.created_at)
        seen = max(t for t in (_aware(s.updated_at), start) if t is not None)
        items_s.append(
            NowItem(
                type="step",
                id=s.id,
                title=s.title,
                url=entities.entity_url(db, project.slug, "step", s),
                status=s.status,
                started_at=s.started_at,
                running_for_s=(now - start).total_seconds() if start else None,
                last_seen=seen,
                lost=seen < lost_before,
                by=ActorOut.model_validate(s.created_by),
                run_id=s.run_id,
            )
        )
    return NowOut(runs=items_r, steps=items_s, lost_after_hours=LOST_AFTER_HOURS)


def briefing_runs(db: Session, project: Project, actor: Any = None) -> dict[str, Any]:
    """The part of `briefing` about runs: what runs now (yours first), lost runs, and runs whose
    data changed since. Short, for an agent's context."""
    now_out = running_now(db, project, limit=20)

    def mine(item: NowItem) -> bool:
        if actor is None:
            return False
        uid = getattr(getattr(actor, "user", None), "id", None)
        aid = getattr(getattr(actor, "agent", None), "id", None)
        by = item.by
        return bool(
            (aid and by.agent and by.agent.id == aid) or (uid and by.user and by.user.id == uid)
        )

    def line(item: NowItem) -> dict[str, Any]:
        who = item.by.user.name if item.by.user else "someone"
        if item.by.agent:
            who = f"{item.by.agent.name} (for {who})"
        mins = int((item.running_for_s or 0) // 60)
        return {
            "ref": f"{item.type}:{item.id}",
            "title": item.title,
            "by": who,
            "running_for": f"{mins // 60} h {mins % 60} min" if mins >= 60 else f"{mins} min",
            "lost": item.lost,
            "yours": mine(item),
        }

    running = sorted(now_out.runs, key=lambda i: not mine(i))
    changed = data_changed_items(db, project, limit=5)
    return {
        "running_runs": [line(i) for i in running[:10]],
        "lost_runs": [f"run:{i.id}" for i in now_out.runs if i.lost],
        "data_changed_runs": [
            {
                "ref": f"run:{c.id}",
                "title": c.title,
                "changes": [f"{u.title}: {u.note}" for u in c.changes],
            }
            for c in changed
        ],
        "hint": (
            "Before you start a run, use compare_runs and the same_runs warning of register_run "
            "to avoid repeating work. get_rerun(run) gives the exact lines to run one again."
        ),
    }
