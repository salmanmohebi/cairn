"""Import Hydra run folders as runs (`cairn import hydra <runs-dir>`).

Two parts, so that the server never needs to see your disk:
1. `collect(runs_dir)` finds every folder with `.hydra/config.yaml` (also inside `multirun/`),
   reads `config.yaml`, `overrides.yaml`, the job name from `hydra.yaml`, and an optional
   `metrics.json` (flat numbers) next to `.hydra`. It returns a JSON bundle ("cairn-hydra").
2. `import_hydra(db, project, actor, bundle_text, options)` creates or updates one run per folder
   and a `dir` pointer to the folder.

Options:
- location: name of a project location; folders under its root are stored relative to it.

Matching (re-import is safe): a run with the same name (the folder path relative to runs-dir), or a
run that already has a pointer to the same folder. On re-import, config, metrics and group are
updated; a name or intent you edited in Cairn is kept.
"""

from __future__ import annotations

import json
import math
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn.auth import Actor
from cairn.importers.common import (
    ImportFormatError,
    ImportResult,
    apply_fields,
    index,
    parse_datetime,
    record,
    safe_load_yaml,
    short,
)
from cairn.models.core import Project
from cairn.models.data import Location, Pointer
from cairn.models.log import Run

NAME = "hydra"
FORMAT = "cairn-hydra"
MAX_RUNS = 2000
MAX_DEPTH = 6
MAX_YAML_BYTES = 2 * 1024 * 1024
SKIP_DIRS = {".git", "__pycache__", "wandb", "checkpoints", "ckpt", "node_modules", "mlruns"}
METRIC_FILES = ("metrics.json", "results.json")


# --------------------------------------------------------------------------- collect (local)


def _read_yaml(path: Path) -> Any:
    if not path.is_file() or path.stat().st_size > MAX_YAML_BYTES:
        return None
    try:
        return safe_load_yaml(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, ImportFormatError, UnicodeDecodeError, OSError):
        return None


def _read_metrics(run_dir: Path) -> dict[str, float]:
    for name in METRIC_FILES:
        p = run_dir / name
        if p.is_file() and p.stat().st_size < 1024 * 1024:
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError, OSError):
                continue
            if isinstance(data, dict):
                out = {
                    str(k)[:100]: v
                    for k, v in data.items()
                    if isinstance(v, int | float)
                    and not isinstance(v, bool)
                    and math.isfinite(v)  # NaN would be stored as null and change every time
                }
                return dict(list(out.items())[:200])
    return {}


def _started_at(rel: str, cfg_path: Path) -> str:
    m = re.search(r"(\d{4}-\d{2}-\d{2})[/_ T](\d{2})[-:](\d{2})[-:](\d{2})", rel)
    if m:
        return f"{m.group(1)}T{m.group(2)}:{m.group(3)}:{m.group(4)}"
    try:
        return datetime.fromtimestamp(cfg_path.stat().st_mtime, UTC).isoformat()
    except OSError:
        return ""


def _jsonable(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_jsonable(v) for v in value]
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    return str(value)


def find_run_dirs(root: Path) -> list[Path]:
    found: list[Path] = []
    base_depth = len(root.parts)
    for dirpath, dirnames, _files in os.walk(root):
        here = Path(dirpath)
        if (here / ".hydra" / "config.yaml").is_file():
            found.append(here)
            dirnames[:] = []  # run folders do not contain other runs
        else:
            dirnames[:] = sorted(
                d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS
            )
        if len(here.parts) - base_depth >= MAX_DEPTH:
            dirnames[:] = []
        if len(found) >= MAX_RUNS:
            break
    return found


def collect(runs_dir: str | Path) -> str:
    """Read Hydra run folders under `runs_dir` and return the JSON bundle for the importer."""
    root = Path(runs_dir).expanduser().resolve()
    if not root.is_dir():
        raise ImportFormatError(f"No such folder: {root}")
    runs: list[dict[str, Any]] = []
    for d in find_run_dirs(root):
        hydra_dir = d / ".hydra"
        config = _read_yaml(hydra_dir / "config.yaml")
        if not isinstance(config, dict):
            config = {}
        overrides = _read_yaml(hydra_dir / "overrides.yaml")
        hydra_meta = _read_yaml(hydra_dir / "hydra.yaml")
        job: dict[str, Any] = {}
        if isinstance(hydra_meta, dict) and isinstance(hydra_meta.get("hydra"), dict):
            j = hydra_meta["hydra"].get("job")
            job = j if isinstance(j, dict) else {}
        rel = d.relative_to(root).as_posix() if d != root else d.name
        sweep = d.parent.relative_to(root).as_posix() if "multirun" in rel.split("/") else ""
        runs.append(
            {
                "dir": rel,
                "path": d.as_posix(),
                "job_name": str(job.get("name") or ""),
                "config": _jsonable(config),
                "overrides": [str(o) for o in overrides] if isinstance(overrides, list) else [],
                "started_at": _started_at(rel, hydra_dir / "config.yaml"),
                "metrics": _read_metrics(d),
                "sweep_dir": sweep,
            }
        )
    return json.dumps({"format": FORMAT, "version": 1, "root": root.as_posix(), "runs": runs})


# --------------------------------------------------------------------------- import


def _load(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ImportFormatError(
            "Expected the JSON bundle made by `cairn import hydra <runs-dir>`."
        ) from e
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ImportFormatError(
            "Expected the JSON bundle made by `cairn import hydra <runs-dir>` (format cairn-hydra)."
        )
    if not isinstance(data.get("runs"), list):
        raise ImportFormatError("The bundle has no runs list.")
    return data


def _relative_to_root(path: str, loc: Location | None) -> tuple[str, Location | None]:
    if loc is None or not loc.root:
        return path, None
    root = loc.root.rstrip("/")
    if path == root:
        return ".", loc
    if path.startswith(root + "/"):
        return path[len(root) + 1 :], loc
    return path, None


def import_hydra(
    db: Session,
    project: Project,
    actor: Actor | None,
    text: str | Path,
    options: dict[str, Any] | None = None,
) -> ImportResult:
    """Import a Hydra bundle (text) or a local runs folder (Path). Does not commit."""
    opts = options or {}
    if isinstance(text, Path):
        text = collect(text)
    data = _load(text)
    result = ImportResult(kind=NAME)
    loc: Location | None = None
    if opts.get("location"):
        loc = db.scalar(
            select(Location).where(
                Location.project_id == project.id, Location.name == str(opts["location"])
            )
        )
        if loc is None:
            result.warn(f"Unknown location {opts['location']!r}; folders are stored as full paths.")
    if not data["runs"]:
        result.warn("No Hydra run folders found (folders with .hydra/config.yaml).")
        return result
    for i, r in enumerate(data["runs"][:MAX_RUNS]):
        if not isinstance(r, dict) or not r.get("dir") or not r.get("path"):
            result.warn(f"Run {i} in the bundle has no folder; skipped.")
            continue
        _import_run(db, project, actor, r, loc, result)
    return result


def _import_run(
    db: Session,
    project: Project,
    actor: Actor | None,
    r: dict[str, Any],
    loc: Location | None,
    result: ImportResult,
) -> None:
    name = short(str(r["dir"]), 300)
    path, ploc = _relative_to_root(str(r["path"]), loc)
    overrides = [str(o) for o in (r.get("overrides") or [])][:100]
    group = short(str(r.get("sweep_dir") or r.get("job_name") or ""), 200)
    config = r.get("config") if isinstance(r.get("config"), dict) else {}
    metrics = r.get("metrics") if isinstance(r.get("metrics"), dict) else {}
    started = parse_datetime(r.get("started_at"))

    run = db.scalar(
        select(Run).where(Run.project_id == project.id, Run.name == name).order_by(Run.created_at)
    )
    if run is None:
        ptr_owner = db.scalar(
            select(Pointer.owner_id).where(
                Pointer.project_id == project.id,
                Pointer.owner_type == "run",
                Pointer.path == path,
            )
        )
        run = db.get(Run, ptr_owner) if ptr_owner else None
    updates: dict[str, Any] = {"config": config, "group": group}
    if metrics:
        updates["metrics"] = metrics
    if run is None:
        intent = "Hydra overrides: " + ", ".join(f"`{o}`" for o in overrides) if overrides else ""
        run = Run(
            project_id=project.id,
            name=name,
            intent=intent,
            model_summary="",
            status="done",
            started_at=started,
            compare_to=[],
            tracker_url="",
            metrics=metrics,
            config=config,
            group=group,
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
            f'Imported run "{run.name}" from Hydra',
            {
                "name": run.name,
                "group": run.group,
                "status": run.status,
                "overrides": overrides,
                "job_name": r.get("job_name") or "",
            },
            stage="train",
        )
        action = "created"
    else:
        changed = apply_fields(run, updates)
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
                f'Updated run "{run.name}" from Hydra',
                {"fields": changed},
                stage="train",
            )
        action = "updated" if changed else "skipped"
    index(db, "run", run, run.name, run.group, run.intent, run.model_summary)
    result.add(db, project, "run", run, action)

    exists = db.scalar(
        select(Pointer.id).where(
            Pointer.project_id == project.id,
            Pointer.owner_type == "run",
            Pointer.owner_id == run.id,
            Pointer.path == path,
        )
    )
    if exists:
        return
    p = Pointer(
        project_id=project.id,
        owner_type="run",
        owner_id=run.id,
        location_id=ploc.id if ploc else None,
        path=path,
        kind="dir",
        checksum="",
        meta={"hydra": True},
        status="unknown",
        note="Hydra run folder",
        **(actor.creator_fields() if actor else {}),
    )
    db.add(p)
    db.flush()
    record(
        db,
        project,
        actor,
        NAME,
        "pointer.added",
        "pointer",
        p.id,
        f'Added pointer {short(p.path, 60)} to run "{run.name}"',
        {"owner": f"run:{run.id}", "path": p.path, "kind": "dir"},
        stage="data",
    )
    index(db, "pointer", p, p.path, p.kind, p.note)
    result.add(db, project, "pointer", p, "created")
