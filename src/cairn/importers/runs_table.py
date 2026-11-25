"""Import past runs from a spreadsheet: CSV or TSV (`cairn import runs runs.csv`).

Many teams keep their runs in a spreadsheet before they use Cairn. One row is one run.

Header mapping (case does not matter):
- `id`: a Cairn run id (from `cairn runs export`): that run is updated, never doubled
- `name` | `run` | `title` | `Run name` | `run-name` -> name;  `group` | `sweep` -> group;  `status` (done when empty)
- `date` | `created` | `started` | `started_at` -> when it ran;  `seed`;  `commit`
- `notes` | `why` | `intent` -> intent (why the run exists)
- `config.<k>` | `param_<k>` | `params.<k>` -> config;  `metric.<k>` | `metrics.<k>` -> metrics
- `wandb` | `W&B` | `url` | `link` | `tracker` | `tracker_url` | `mlflow` ... -> tracker_url
  (case, spaces and signs do not matter: "W&B", "W & B link", "wandb_url"); with no such column,
  a text column whose cells are all web links is taken as the tracker link
- other columns: numbers -> metrics, except names of usual settings (lr, batch_size, epochs,
  dropout, layers, ... and *_size / *_rate / *_dim) -> config; text -> config (with a warning).
  A placeholder (NaN, n/a, NA, -, none, null) in a number column means "no value" for that row;
  a column with only placeholders (NaN, n/a, -, ...) is skipped (with a warning).
- `seed_group`, `seeds` and `metric.<k>.mean|std` (from `cairn runs export --fold`) are skipped.

A dry run (`preview` option, set by `?dry_run=true`) also lists the first 5 rows as they will be
saved, after the column mapping and before the warnings.

Matching (re-import is safe): the `id` column; else a run made by this import before (the
`client_key` is a hash of the file name and the row key); else the run with the same group, name
and seed. New runs get source "import" and status "done" unless the row says otherwise.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn.auth import Actor
from cairn.experiments import flatten, numeric_metrics, run_seed
from cairn.importers.common import (
    ImportFormatError,
    ImportResult,
    index,
    parse_datetime,
    record,
    short,
)
from cairn.models.core import Project
from cairn.models.log import Run

NAME = "runs"
MAX_ROWS = 5000
MAX_COLUMNS = 300

NAME_COLS = ("name", "run", "title", "run_name")
# the same with case, spaces and signs removed ("Run name", "run-name", "Run Name" -> "runname")
NAME_KEYS = {"name", "run", "title", "runname", "runtitle"}
# cells that mean "no value" in a number column (a crashed run): skipped, not text
MISSING = {"nan", "n/a", "na", "-", "--", "—", "none", "null", "?"}
GROUP_COLS = ("group", "sweep")
STATUS_COLS = ("status", "state")
DATE_COLS = ("date", "created", "started", "started_at", "created_at")
SEED_COLS = ("seed",)
COMMIT_COLS = ("commit", "git_commit")
INTENT_COLS = ("notes", "why", "intent", "note")
TRACKER_COLS = ("wandb", "url", "tracker", "tracker_url", "wandb_url")
# the same names with case, spaces and signs removed ("W&B" -> "wb", "W&B link" -> "wblink")
TRACKER_KEYS = {
    "wandb", "wb", "weightsbiases", "weightsandbiases", "url", "link", "weblink", "tracker",
    "trackerurl", "trackerlink", "wandburl", "wandblink", "wandbrun", "wburl", "wblink", "wbrun",
    "runurl", "runlink", "mlflow", "mlflowurl", "mlflowlink", "mlflowrun", "tensorboard",
    "tensorboardurl", "neptune", "neptuneurl", "cometurl", "clearmlurl",
}  # fmt: skip
PREVIEW_ROWS = 5
ID_COLS = ("id",)
SKIP_COLS = ("seed_group", "seeds", "duration", "duration_s")
STATUS_WORDS = {
    "done": "done",
    "finished": "done",
    "completed": "done",
    "complete": "done",
    "success": "done",
    "ok": "done",
    "failed": "failed",
    "fail": "failed",
    "crashed": "failed",
    "error": "failed",
    "killed": "failed",
    "running": "running",
    "planned": "planned",
    "queued": "planned",
    "discarded": "discarded",
}


def _value(text: str) -> Any:
    """A cell as a number, a boolean, JSON (lists, objects) or text."""
    v = text.strip()
    low = v.lower()
    if low in ("true", "false"):
        return low == "true"
    try:
        if v.lstrip("+-").isdigit():
            return int(v)
        f = float(v)
        if math.isfinite(f):
            return f
    except ValueError:
        pass
    if v[:1] in "[{":
        try:
            return json.loads(v)
        except ValueError:
            pass
    return v


def _unquote(cell: str) -> str:
    """A cell without the apostrophe the export puts before text a spreadsheet would run as a
    formula ("'=x" -> "=x", see experiments.csv_safe)."""
    if cell.startswith("'") and cell[1:2] in ("=", "+", "-", "@", "\t", "\r"):
        return cell[1:]
    return cell


def _number(text: str) -> float | None:
    try:
        f = float(text.strip())
    except ValueError:
        return None
    return f if math.isfinite(f) else None


def _read_table(text: str) -> tuple[list[str], list[list[str]]]:
    if not text or not text.strip():
        raise ImportFormatError("The file is empty.")
    sample = text.lstrip("﻿")
    first = sample.splitlines()[0] if sample.splitlines() else ""
    delim = "\t" if first.count("\t") > first.count(",") else ","
    if first.count(";") > max(first.count(","), first.count("\t")):
        delim = ";"
    rows = list(csv.reader(io.StringIO(sample), delimiter=delim))
    rows = [r for r in rows if any(c.strip() for c in r)]
    if len(rows) < 2:
        raise ImportFormatError("The table needs a header row and at least one run.")
    head = [h.strip() for h in rows[0]]
    if len(head) > MAX_COLUMNS:
        raise ImportFormatError(f"Too many columns ({len(head)}, at most {MAX_COLUMNS}).")
    if not any(_is_name(h) or h.lower() in ID_COLS for h in head):
        raise ImportFormatError(
            "The table needs a column for the run name (name, run or title) or a Cairn id."
        )
    return head, rows[1:]


def _squash(name: str) -> str:
    """'W&B link' -> 'wblink': a header name without case, spaces and signs."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _is_name(header: str) -> bool:
    """The run name column: name, run, title, run_name, "Run name", "run-name", ..."""
    return header.lower() in NAME_COLS or _squash(header) in NAME_KEYS


def _missing(cell: str) -> bool:
    """A placeholder for "no value" (NaN, n/a, NA, -, ...)."""
    return cell.strip().lower() in MISSING


def _only_placeholders(cells: list[str]) -> bool:
    """Every filled cell is a placeholder (NaN, n/a, -, ...) and at least one is not "none" or
    "null": those two alone can be a real setting (scheduler = none), so they stay text."""
    lows = [c.strip().lower() for c in cells]
    return (
        bool(lows)
        and all(c in MISSING for c in lows)
        and any(c not in ("none", "null") for c in lows)
    )


def _is_link(cell: str) -> bool:
    return cell.startswith(("http://", "https://")) and " " not in cell


def _links_only(rows: list[list[str]], i: int) -> bool:
    """Column `i` has at least one cell and every filled cell is a web link."""
    cells = [r[i].strip() for r in rows if i < len(r) and r[i].strip()]
    return bool(cells) and all(_is_link(c) for c in cells)


def _plan(head: list[str], rows: list[list[str]]) -> dict[int, tuple[str, str]]:
    """{column index: (target, key)}: target is field | config | config_text | metric | skip |
    empty (only placeholders: skipped with a warning)."""
    out = _plan_columns(head, rows)
    if not any(v == ("field", "tracker_url") for v in out.values()):
        # no tracker column by name: the first text column of web links only is the link
        for i, (target, _key) in sorted(out.items()):
            if target == "config_text" and _links_only(rows, i):
                out[i] = ("field", "tracker_url")
                break
    return out


def _plan_columns(head: list[str], rows: list[list[str]]) -> dict[int, tuple[str, str]]:
    out: dict[int, tuple[str, str]] = {}
    for i, h in enumerate(head):
        low = h.lower()
        if not h:
            out[i] = ("skip", "")
        elif low in ID_COLS:
            out[i] = ("field", "id")
        elif _is_name(h):
            out[i] = ("field", "name")
        elif low in GROUP_COLS:
            out[i] = ("field", "group")
        elif low in STATUS_COLS:
            out[i] = ("field", "status")
        elif low in DATE_COLS:
            out[i] = ("field", "started_at")
        elif low in SEED_COLS:
            out[i] = ("field", "seed")
        elif low in COMMIT_COLS:
            out[i] = ("field", "commit")
        elif low in INTENT_COLS:
            out[i] = ("field", "intent")
        elif low in TRACKER_COLS or (_squash(h) in TRACKER_KEYS and _links_only(rows, i)):
            out[i] = ("field", "tracker_url")
        elif low in SKIP_COLS or (
            low.startswith(("metric.", "metrics.")) and low.endswith((".mean", ".std"))
        ):
            out[i] = ("skip", "")
        elif low.startswith(("config.", "params.")):
            out[i] = ("config", h.split(".", 1)[1])
        elif low.startswith("param_"):
            out[i] = ("config", h[len("param_") :])
        elif low.startswith(("metric.", "metrics.")):
            out[i] = ("metric", h.split(".", 1)[1])
        else:
            cells = [r[i].strip() for r in rows if i < len(r) and r[i].strip()]
            if _only_placeholders(cells):
                # every run has "no value" here (test_rmse never computed): nothing to keep
                out[i] = ("empty", h)
                continue
            # a placeholder (NaN, n/a, -) in some rows does not make a number column text
            nums = [c for c in cells if not _missing(c)]
            numeric = bool(nums) and all(_number(c) is not None for c in nums)
            if numeric and _looks_like_setting(low):
                out[i] = ("config", h)
            else:
                out[i] = ("metric", h) if numeric else ("config_text", h)
    return out


# number columns that are settings, not results (a learning rate is not a metric)
SETTING_NAMES = {
    "lr", "learning_rate", "learningrate", "batch", "batch_size", "bs", "epochs", "epoch",
    "max_epochs", "steps", "max_steps", "dropout", "wd", "weight_decay", "momentum", "layers",
    "n_layers", "num_layers", "depth", "width", "hidden", "hidden_size", "hidden_dim", "heads",
    "n_heads", "num_heads", "warmup", "warmup_steps", "patience", "k", "folds", "fold",
    "workers", "num_workers", "gpus", "nodes", "beta", "beta1", "beta2", "eps", "alpha",
    "gamma", "temperature", "kernel_size", "stride", "window", "horizon", "lag", "resolution",
}  # fmt: skip


def _looks_like_setting(name: str) -> bool:
    n = name.strip().lower().replace("-", "_").replace(" ", "_")
    return n in SETTING_NAMES or n.endswith(("_lr", "_size", "_rate", "_dim", "_layers"))


def _set_path(conf: dict[str, Any], key: str, value: Any) -> None:
    """Set `a.b` inside nested dicts when the run's config is nested that way; else a flat key."""
    parts = key.split(".")
    node: Any = conf
    for p in parts[:-1]:
        node = node.get(p) if isinstance(node, dict) else None
        if not isinstance(node, dict):
            conf[key] = value
            return
    node[parts[-1]] = value


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-12)
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


def import_runs_table(
    db: Session,
    project: Project,
    actor: Actor | None,
    text: Any,
    options: dict[str, Any] | None = None,
) -> ImportResult:
    """Import a CSV / TSV table of runs. Does not commit."""
    opts = options or {}
    if isinstance(text, bytes):
        try:
            text = text.decode("utf-8")
        except UnicodeDecodeError as e:
            raise ImportFormatError("The file is not UTF-8 text (save it as CSV).") from e
    head, rows = _read_table(str(text))
    result = ImportResult(kind=NAME)
    plan = _plan(head, rows)
    words = []
    for i, h in enumerate(head):
        target, key = plan[i]
        if target == "field":
            words.append(f"{h} -> {key}")
        elif target in ("config", "config_text"):
            words.append(f"{h} -> config.{key}")
        elif target == "metric":
            words.append(f"{h} -> metric {key}")
        elif target == "empty":
            words.append(f"{h} -> skipped (no values)")
    result.warn("Columns: " + "; ".join(words)[:1500])
    if opts.get("preview"):
        for n, row in enumerate(rows[:PREVIEW_ROWS], start=2):
            result.warn(_preview_line(head, plan, row, n))
        if len(rows) > PREVIEW_ROWS:
            result.warn(f"... and {len(rows) - PREVIEW_ROWS} more rows.")
    for i, (target, key) in plan.items():
        if target == "config_text":
            result.warn(f'Column "{head[i]}" has text, so it is kept as a setting (config.{key}).')
        elif target == "empty":
            result.warn(f'Column "{head[i]}" has no values (only NaN, n/a, -), so it is skipped.')
    if len(rows) > MAX_ROWS:
        result.warn(f"Only the first {MAX_ROWS} rows are imported.")
    filename = str(opts.get("filename") or opts.get("file") or "")
    seen_keys: set[str] = set()
    for n, row in enumerate(rows[:MAX_ROWS], start=2):
        try:
            _import_row(db, project, actor, head, plan, row, n, filename, seen_keys, result)
        except ImportFormatError as e:
            result.warn(f"Row {n}: {e}")
    return result


def _preview_line(head: list[str], plan: dict[int, tuple[str, str]], row: list[str], n: int) -> str:
    """'Row 2: name=unet-s1, group=unet, seed=1; config lr=0.001; metrics val_rmse=0.81;
    tracker https://...' (a dry run shows the first rows like this)."""
    fields: list[str] = []
    config: list[str] = []
    metrics: list[str] = []
    tracker = ""
    for i, cell in enumerate(row[: len(head)]):
        cell = cell.strip()
        if not cell:
            continue
        target, key = plan.get(i, ("skip", ""))
        if target == "field" and key == "tracker_url":
            tracker = cell
        elif target == "field":
            fields.append(f"{key}={short(cell, 60)}")
        elif target in ("config", "config_text"):
            config.append(f"{key}={short(cell, 40)}")
        elif target == "metric":
            metrics.append(f"{key}={short(cell, 30)}")
    parts = [", ".join(fields) or "(no name)"]
    if config:
        parts.append("config " + ", ".join(config))
    if metrics:
        parts.append("metrics " + ", ".join(metrics))
    if tracker:
        parts.append("tracker " + short(tracker, 120))
    return short(f"Row {n}: " + "; ".join(parts), 600)


def _import_row(
    db: Session,
    project: Project,
    actor: Actor | None,
    head: list[str],
    plan: dict[int, tuple[str, str]],
    row: list[str],
    n: int,
    filename: str,
    seen_keys: set[str],
    result: ImportResult,
) -> None:
    fields: dict[str, Any] = {}
    config: dict[str, Any] = {}
    raw_config: dict[str, str] = {}  # the cells as text (for settings that are text now)
    metrics: dict[str, Any] = {}
    for i, cell in enumerate(row[: len(head)]):
        cell = cell.strip()
        if not cell:
            continue
        target, key = plan.get(i, ("skip", ""))
        if target in ("metric", "config") and _missing(cell):
            continue  # "no value" in a number column (a crashed run)
        if target == "field":
            fields[key] = cell
        elif target in ("config", "config_text"):
            config[key] = _value(cell)
            raw_config[key] = cell
        elif target == "metric":
            num = _number(cell)
            if num is None:
                result.warn(f'Row {n}: "{head[i]}" = {cell!r} is not a number; skipped.')
                continue
            metrics[key] = (
                int(num)
                if num.is_integer() and "." not in cell and "e" not in cell.lower()
                else num
            )
    name = short(fields.get("name", ""), 300)
    group = short(fields.get("group", ""), 200)
    seed: Any = None
    if fields.get("seed"):
        seed = _value(fields["seed"])
        if not isinstance(seed, int) or isinstance(seed, bool):
            result.warn(f"Row {n}: seed {fields['seed']!r} is not a whole number; kept in config.")
            config.setdefault("seed", seed)
            seed = None
    status = "done"
    if fields.get("status"):
        status = STATUS_WORDS.get(fields["status"].strip().lower(), "")
        if not status:
            result.warn(f"Row {n}: status {fields['status']!r} is unknown; using done.")
            status = "done"
    started = parse_datetime(fields.get("started_at")) if fields.get("started_at") else None
    if fields.get("started_at") and started is None:
        result.warn(f"Row {n}: date {fields['started_at']!r} is not a date (YYYY-MM-DD); skipped.")
    tracker = fields.get("tracker_url", "")
    if tracker and not tracker.startswith(("http://", "https://")):
        result.warn(f"Row {n}: {tracker!r} is not a web link; tracker link skipped.")
        tracker = ""

    run: Run | None = None
    if fields.get("id"):
        run = db.scalar(
            select(Run).where(Run.project_id == project.id, Run.id == fields["id"].strip())
        )
        if run is None:
            result.warn(f"Row {n}: no run with id {fields['id']!r} here; matched by name instead.")
        name = name or (run.name if run else "")
    if not name and run is None:
        raise ImportFormatError("no run name; skipped.")
    row_key = json.dumps([group, name, seed], default=str)
    if run is None and row_key in seen_keys:
        result.warn(f'Row {n}: run "{name}" (group {group or "-"}, seed {seed}) is listed twice.')
    seen_keys.add(row_key)
    client_key = "import:" + hashlib.sha1((filename + "\0" + row_key).encode()).hexdigest()[:32]
    if run is None:
        run = db.scalar(
            select(Run).where(Run.project_id == project.id, Run.client_key == client_key)
        )
    if run is None:
        for cand in db.scalars(
            select(Run).where(Run.project_id == project.id, Run.name == name, Run.group == group)
        ):
            if json.dumps(run_seed(cand), default=str) == json.dumps(seed, default=str) or (
                seed is None
            ):
                run = cand
                break
    if run is None:
        run = Run(
            project_id=project.id,
            name=name,
            group=group,
            intent=fields.get("intent", ""),
            config=_nest(config),
            metrics=metrics,
            status=status,
            seed=seed,
            started_at=started,
            ended_at=started if status in ("done", "failed") else None,
            tracker_url=tracker,
            compare_to=[],
            model_summary="",
            code={"commit": fields["commit"]} if fields.get("commit") else None,
            source="import",
            client_key=client_key,
            **(actor.creator_fields() if actor else {}),
        )
        db.add(run)
        db.flush()
        record(
            db,
            project,
            actor,
            NAME,
            "run.registered",
            "run",
            run.id,
            f'Imported run "{run.name}" from a table',
            {"name": run.name, "group": run.group, "status": run.status, "row": n},
            stage="train",
        )
        index(db, "run", run, run.name, run.group, run.intent)
        result.add(db, project, "run", run, "created")
        return
    changed: list[str] = []
    if group != (run.group or "") and "group" in fields:
        run.group = group
        changed.append("group")
    if fields.get("status") and status != run.status:
        run.status = status
        changed.append("status")
    if fields.get("intent") and fields["intent"] != (run.intent or ""):
        run.intent = fields["intent"]
        changed.append("intent")
    if tracker and tracker != (run.tracker_url or ""):
        run.tracker_url = tracker
        changed.append("tracker_url")
    if seed is not None and run_seed(run) != seed:
        run.seed = seed
        changed.append("seed")
    if started is not None and not _same_dt(run.started_at or run.created_at, started):
        run.started_at = started
        changed.append("started_at")
    cur_c = flatten(run.config or {})
    new_c: dict[str, Any] = {}
    for k, v in config.items():
        if k in cur_c and isinstance(cur_c[k], str):
            # a setting that is text stays text: "1.10", "0" or "null" in the export are not
            # read back as numbers or JSON, so export -> import changes nothing
            text = _unquote(raw_config.get(k, ""))
            if text != cur_c[k]:
                new_c[k] = text
        elif k not in cur_c or not _same(cur_c[k], v):
            new_c[k] = v
    if new_c:
        conf = json.loads(json.dumps(run.config or {}, default=str))
        for k, v in new_c.items():
            _set_path(conf, k, v)
        run.config = conf
        changed.append("config")
    cur_m = numeric_metrics(run)
    new_m = {k: v for k, v in metrics.items() if k not in cur_m or not _same(cur_m[k], v)}
    if new_m:
        run.metrics = {**(run.metrics or {}), **new_m}
        changed.append("metrics")
    if fields.get("commit"):
        code = dict(run.code or {})
        if code.get("commit") != fields["commit"]:
            code["commit"] = fields["commit"]
            run.code = code
            changed.append("code")
    if changed:
        db.flush()
        record(
            db,
            project,
            actor,
            NAME,
            "run.updated",
            "run",
            run.id,
            f'Updated run "{run.name}" from a table',
            {"fields": changed, "row": n},
            stage="train",
        )
        index(db, "run", run, run.name, run.group, run.intent)
    result.add(db, project, "run", run, "updated" if changed else "skipped")


def _same_dt(a: Any, b: Any) -> bool:
    from cairn.importers.common import same_dt

    return same_dt(a, b)


def _nest(config: dict[str, Any]) -> dict[str, Any]:
    """Dotted keys from a table stay flat (`model.lr`): a table has no nesting to restore."""
    return dict(config)
