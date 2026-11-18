"""Module H: Hydra runs importer. Builds fictional run folders in tmp_path."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select

from cairn.importers import ImportFormatError, run_import
from cairn.importers.hydra import collect
from cairn.models.core import Event
from cairn.models.data import Location, Pointer
from cairn.models.log import Run


def _run_dir(base: Path, rel: str, config: str, overrides: list[str], metrics=None) -> Path:
    d = base / rel
    (d / ".hydra").mkdir(parents=True)
    (d / ".hydra" / "config.yaml").write_text(config)
    (d / ".hydra" / "overrides.yaml").write_text("".join(f"- {o}\n" for o in overrides))
    (d / ".hydra" / "hydra.yaml").write_text("hydra:\n  job:\n    name: train\n")
    if metrics is not None:
        (d / "metrics.json").write_text(json.dumps(metrics))
    return d


@pytest.fixture
def runs(tmp_path: Path) -> Path:
    base = tmp_path / "outputs"
    _run_dir(
        base,
        "2026-11-03/10-22-01",
        "model: unet\nlr: 0.001\n",
        [],
        {"rmse": 0.2, "note": "x", "skill": float("nan")},
    )
    _run_dir(base, "multirun/2026-11-04/08-00-00/0", "model: unet\nlr: 0.01\n", ["lr=0.01"])
    _run_dir(base, "multirun/2026-11-04/08-00-00/1", "model: unet\nlr: 0.1\n", ["lr=0.1"])
    (base / "multirun/2026-11-04/08-00-00/1/checkpoints").mkdir()
    (base / "not-a-run").mkdir()
    return base


def test_collect(runs: Path):
    bundle = json.loads(collect(runs))
    assert bundle["format"] == "cairn-hydra"
    dirs = [r["dir"] for r in bundle["runs"]]
    assert dirs == [
        "2026-11-03/10-22-01",
        "multirun/2026-11-04/08-00-00/0",
        "multirun/2026-11-04/08-00-00/1",
    ]
    first = bundle["runs"][0]
    assert first["config"] == {"model": "unet", "lr": 0.001}
    assert first["metrics"] == {"rmse": 0.2}  # only finite numbers
    assert first["job_name"] == "train"
    assert first["started_at"] == "2026-11-03T10:22:01"
    assert bundle["runs"][1]["overrides"] == ["lr=0.01"]
    assert bundle["runs"][1]["sweep_dir"] == "multirun/2026-11-04/08-00-00"


def test_import_runs_and_pointers(db, make_user, make_project, actor_for, runs: Path):
    u = make_user("ada@example.org")
    p = make_project(u)
    loc = Location(project_id=p.id, name="scratch", kind="hpc", root=str(runs.parent))
    db.add(loc)
    db.commit()
    res = run_import(db, p, actor_for(u), "hydra", collect(runs), {"location": "scratch"})
    db.commit()
    assert res.created == 6  # 3 runs + 3 folder pointers
    r0 = db.scalar(select(Run).where(Run.name == "2026-11-03/10-22-01"))
    assert r0.status == "done" and r0.metrics == {"rmse": 0.2} and r0.group == "train"
    r1 = db.scalar(select(Run).where(Run.name == "multirun/2026-11-04/08-00-00/1"))
    assert r1.group == "multirun/2026-11-04/08-00-00"
    assert r1.intent == "Hydra overrides: `lr=0.1`"
    ptr = db.scalar(select(Pointer).where(Pointer.owner_id == r1.id))
    assert ptr.location_id == loc.id and ptr.kind == "dir"
    assert ptr.path == "outputs/multirun/2026-11-04/08-00-00/1"
    ev = db.scalars(select(Event).where(Event.kind == "run.registered")).all()
    assert len(ev) == 3 and ev[0].payload["source"] == "import"

    # re-import: unchanged; edited name in Cairn is kept (matched by its folder pointer)
    r1.name = "lr sweep, high lr"
    r1.intent = "Check if a high lr diverges."
    db.commit()
    again = run_import(db, p, actor_for(u), "hydra", collect(runs), {"location": "scratch"})
    db.commit()
    assert (again.created, again.updated, again.skipped) == (0, 0, 3)
    db.refresh(r1)
    assert r1.name == "lr sweep, high lr" and r1.intent == "Check if a high lr diverges."

    # a config change updates the run
    (runs / "2026-11-03/10-22-01/.hydra/config.yaml").write_text("model: unet\nlr: 0.002\n")
    upd = run_import(db, p, actor_for(u), "hydra", collect(runs), {"location": "scratch"})
    assert upd.updated == 1


def test_unknown_location_and_empty(db, make_user, make_project, actor_for, tmp_path: Path):
    u = make_user("ada@example.org")
    p = make_project(u)
    empty = tmp_path / "empty"
    empty.mkdir()
    res = run_import(db, p, actor_for(u), "hydra", collect(empty), {"location": "nope"})
    assert res.created == 0
    assert any("Unknown location" in w for w in res.warnings)
    assert any("No Hydra run folders" in w for w in res.warnings)
    with pytest.raises(ImportFormatError):
        collect(tmp_path / "missing")
