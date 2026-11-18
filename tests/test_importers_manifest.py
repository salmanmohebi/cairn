"""Module H: manifest (cairn.yaml) importer. The manifest is fictional."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.importers import ImportFormatError, run_import
from cairn.links import Ref, impact, links_of
from cairn.models.core import Event
from cairn.models.data import Dataset, Issue, Location, Pointer
from cairn.models.log import Run

MANIFEST = """
version: 1
default_location: demo-store
locations:
  - name: demo-store
    kind: hpc
    root: /store/demo/snow
    env_var: DEMO_DATA_ROOT
    access_note: Needs the demo-data group.
datasets:
  - name: Snow cover (daily, 1 km)
    slug: snow-daily
    role: target
    license: CC-BY-4.0
    version: "2.1"
    card:
      variables: [snow_cover]
      units: {snow_cover: "%"}
      temporal_coverage: 2000-01-01/2020-12-31
    derived_from: [reanalysis-hourly]
    pointers:
      - path: snow/daily.zarr
        kind: zarr
        note: main copy
      - raw/snow/2020.nc
  - name: Reanalysis hourly
    slug: reanalysis-hourly
    role: input
    pointers:
      - {path: reanalysis/hourly.zarr, kind: zarr}
runs:
  - name: unet-baseline-01
    group: baseline
    intent: First baseline to compare against.
    status: done
    config: {model: unet, lr: 0.001}
    metrics: {rmse: 0.12}
    started_at: 2026-11-01T10:00:00Z
    derived_from: [dataset:snow-daily, reanalysis-hourly]
    pointers:
      - {path: runs/unet-baseline-01, kind: dir}
issues:
  - title: Snow cover is zero over glaciers in 2003
    kind: data_bug
    severity: high
    stage: data
    affects: [dataset:snow-daily]
"""


def _counts(res):
    return res.created, res.updated, res.skipped


def test_import_manifest(db, make_user, make_project, actor_for):
    u = make_user("ada@example.org")
    p = make_project(u)
    res = run_import(db, p, actor_for(u), "manifest", MANIFEST)
    db.commit()
    assert res.warnings == []
    by_type: dict[str, int] = {}
    for item in res.items:
        by_type[item.type] = by_type.get(item.type, 0) + 1
    assert by_type == {"location": 1, "dataset": 2, "pointer": 4, "run": 1, "issue": 1}
    loc = db.scalar(select(Location).where(Location.project_id == p.id))
    assert (loc.kind, loc.root, loc.env_var) == ("hpc", "/store/demo/snow", "DEMO_DATA_ROOT")
    snow = db.scalar(select(Dataset).where(Dataset.slug == "snow-daily"))
    assert snow.role == "target" and snow.card["units"] == {"snow_cover": "%"}
    assert snow.card["temporal_coverage"] == "2000-01-01/2020-12-31"
    ptrs = db.scalars(select(Pointer).where(Pointer.owner_id == snow.id)).all()
    assert {(x.path, x.kind, x.location_id) for x in ptrs} == {
        ("snow/daily.zarr", "zarr", loc.id),
        ("raw/snow/2020.nc", "file", loc.id),
    }
    run = db.scalar(select(Run).where(Run.name == "unet-baseline-01"))
    assert run.config == {"model": "unet", "lr": 0.001} and run.status == "done"
    assert run.started_at is not None
    outgoing = links_of(db, ("run", run.id), "derived_from")["outgoing"]
    assert len(outgoing) == 2
    issue = db.scalar(select(Issue).where(Issue.project_id == p.id))
    assert issue.number == 1 and issue.severity == "high"
    # impact: the issue affects snow-daily, which the run was derived from
    hit = {i.ref for i in impact(db, Ref("issue", issue.id), p)}
    assert Ref("dataset", snow.id) in hit and Ref("run", run.id) in hit
    ev = db.scalar(select(Event).where(Event.kind == "issue.opened"))
    assert ev.payload["source"] == "import" and ev.payload["importer"] == "manifest"


def test_manifest_is_idempotent_and_updates(db, make_user, make_project, actor_for):
    u = make_user("ada@example.org")
    p = make_project(u)
    run_import(db, p, actor_for(u), "manifest", MANIFEST)
    db.commit()
    n_events = db.query(Event).count()
    again = run_import(db, p, actor_for(u), "manifest", MANIFEST)
    db.commit()
    assert _counts(again) == (0, 0, 9)
    assert db.query(Event).count() == n_events  # nothing changed, nothing recorded

    edited = MANIFEST.replace("status: done", "status: failed").replace(
        "severity: high", "severity: critical"
    )
    res = run_import(db, p, actor_for(u), "manifest", edited)
    db.commit()
    assert _counts(res) == (0, 2, 7)
    assert db.scalar(select(Run)).status == "failed"
    assert db.scalar(select(Issue)).severity == "critical"
    assert db.query(Issue).count() == 1 and db.query(Pointer).count() == 4


def test_manifest_warnings(db, make_user, make_project, actor_for):
    u = make_user("ada@example.org")
    p = make_project(u)
    text = """
extra: 1
datasets:
  - name: Lonely
    role: weird
    pointers:
      - {path: a.nc, location: nowhere}
issues:
  - title: Broken link
    affects: [dataset:missing, run:nope]
"""
    res = run_import(db, p, actor_for(u), "manifest", text)
    joined = "\n".join(res.warnings)
    assert "Unknown top-level key 'extra'" in joined
    assert "Unknown dataset role 'weird'" in joined
    assert "unknown location 'nowhere'" in joined
    assert "'dataset:missing' was not found" in joined
    assert db.scalar(select(Dataset)).role == "input"


@pytest.mark.parametrize(
    "text, msg",
    [
        ("a: [1, 2", "not valid YAML"),
        ("- a\n- b\n", "must be a YAML mapping"),
        ("version: 2\n", "Unknown manifest version"),
        ("version: 1\n", "Nothing to import"),
    ],
)
def test_manifest_errors(db, make_user, make_project, actor_for, text, msg):
    u = make_user("ada@example.org")
    p = make_project(u)
    with pytest.raises(ImportFormatError, match=msg):
        run_import(db, p, actor_for(u), "manifest", text)


def test_documented_example_imports_cleanly(db, make_user, make_project, actor_for):
    import re
    from pathlib import Path

    doc = (Path(__file__).parent.parent / "docs" / "manifest.md").read_text()
    example = re.search(r"```yaml\n(.*?)```", doc, re.S).group(1)
    u = make_user("ada@example.org")
    p = make_project(u)
    res = run_import(db, p, actor_for(u), "manifest", example)
    db.commit()
    assert res.warnings == []
    issue = db.scalar(select(Issue))
    run = db.scalar(select(Run))
    assert Ref("run", run.id) in {i.ref for i in impact(db, Ref("issue", issue.id), p)}


def test_manifest_nan_values_are_stable_on_reimport(db, make_user, make_project, actor_for):
    """NaN is stored as null; a re-import must not see a change every time."""
    u = make_user("ada@example.org")
    p = make_project(u)
    text = (
        "runs:\n  - name: r1\n    metrics: {rmse: 0.5, skill: .nan}\n"
        "    config: {lr: .inf, model: unet}\n"
    )
    run_import(db, p, actor_for(u), "manifest", text)
    db.commit()
    run = db.scalar(select(Run))
    assert run.metrics == {"rmse": 0.5, "skill": None}
    assert run.config == {"lr": None, "model": "unet"}
    again = run_import(db, p, actor_for(u), "manifest", text)
    db.commit()
    assert _counts(again) == (0, 0, 1)
