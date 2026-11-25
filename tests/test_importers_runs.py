"""Night build lane B, item 4: import past runs from a CSV / TSV table (`cairn import runs`):
the header mapping, dry run, re-import without doubles, and export -> edit -> import."""

from __future__ import annotations

import csv
import io

import pytest
from sqlalchemy import func, select

from cairn.models.log import Run

P = "/api/projects/lab"

SHEET = """name,sweep,status,date,seed,lr,batch,optimizer,val_rmse,notes,wandb
unet-a,s1,finished,2026-10-01,1,0.001,32,adam,0.21,first try,https://wandb.ai/t/p/runs/a1
unet-b,s1,crashed,2026-10-02,2,0.01,32,adam,,too high lr,
unet-c,s1,,2026-10-03,3,0.0001,64,sgd,0.19,,
"""


@pytest.fixture
def lab(make_user, make_project, client, login):
    ana = make_user("ana@example.org", "Ana")
    p = make_project(ana, "private", slug="lab")
    login(client, ana)
    return {"ana": ana, "p": p}


def _import(client, text, dry=False, filename="runs.csv"):
    r = client.post(
        f"{P}/import/runs",
        json={"text": text, "options": {"filename": filename}},
        params={"dry_run": "true"} if dry else None,
    )
    assert r.status_code == 200, r.text
    return r.json()


def _count(db):
    db.rollback()
    return db.scalar(select(func.count()).select_from(Run))


def test_mapping_and_dry_run(client, lab, db):
    out = _import(client, SHEET, dry=True)
    assert out["dry_run"] is True and out["created"] == 3
    cols = out["warnings"][0]
    assert cols.startswith("Columns:")
    assert "sweep -> group" in cols and "val_rmse -> metric val_rmse" in cols  # numbers: metrics
    assert "lr -> config.lr" in cols and "batch -> config.batch" in cols  # ...but not settings
    assert any('"optimizer" has text' in w for w in out["warnings"])  # text is a setting
    assert _count(db) == 0  # a dry run saves nothing
    out = _import(client, SHEET)
    assert out["created"] == 3
    db.rollback()
    runs = {r.name: r for r in db.scalars(select(Run))}
    a = runs["unet-a"]
    assert a.group == "s1" and a.status == "done" and a.seed == 1 and a.source == "import"
    assert a.metrics == {"val_rmse": 0.21}
    assert a.config == {"lr": 0.001, "batch": 32, "optimizer": "adam"}
    assert a.intent == "first try" and a.tracker_url == "https://wandb.ai/t/p/runs/a1"
    assert a.started_at.date().isoformat() == "2026-10-01"
    assert runs["unet-b"].status == "failed" and "val_rmse" not in runs["unet-b"].metrics
    assert runs["unet-c"].status == "done"


def test_reimport_is_idempotent(client, lab, db):
    _import(client, SHEET)
    out = _import(client, SHEET)
    assert out["created"] == 0 and out["updated"] == 0 and out["skipped"] == 3
    # another file name: still matched by group, name and seed
    out = _import(client, SHEET, filename="other.csv")
    assert out["created"] == 0
    assert _count(db) == 3
    # a changed value updates the run
    out = _import(client, SHEET.replace("0.21", "0.25"))
    assert out["updated"] == 1 and _count(db) == 3


def test_tsv_and_explicit_prefixes(client, lab, db):
    text = (
        "run\tgroup\tconfig.model\tparam_lr\tmetric.acc\tmetrics.loss\nx\tg\tunet\t0.1\t0.9\t0.2\n"
    )
    out = _import(client, text)
    assert out["created"] == 1
    db.rollback()
    r = db.scalar(select(Run))
    assert r.config == {"model": "unet", "lr": 0.1} and r.metrics == {"acc": 0.9, "loss": 0.2}


def test_bad_tables(client, lab):
    r = client.post(f"{P}/import/runs", json={"text": "a,b\n1,2\n"})
    assert r.status_code == 422 and "run name" in r.json()["detail"]
    r = client.post(f"{P}/import/runs", json={"text": "name\n"})
    assert r.status_code == 422
    out = _import(client, "name,seed,date\nok,1,2026-01-01\n,2,\nbad,x,notadate\n")
    assert out["created"] == 2
    assert any("Row 3" in w and "no run name" in w for w in out["warnings"])
    assert any("not a date" in w for w in out["warnings"])


def test_export_edit_import_round_trip(client, lab, db):
    for i, seed in enumerate((1, 2)):
        client.post(f"{P}/runs", json={"name": f"run{i}", "group": "g", "status": "done",
                                       "seed": seed, "config": {"lr": 0.01, "opt": {"name": "adam"}},
                                       "metrics": {"rmse": 0.3 + i}})  # fmt: skip
    text = client.get(f"{P}/runs", params={"format": "csv"}).text
    out = _import(client, text, filename="lab-runs.csv")
    assert out["created"] == 0 and out["updated"] == 0, out  # nothing changed, nothing doubled
    rows = list(csv.DictReader(io.StringIO(text)))
    rows[0]["metric.rmse"] = "0.25"
    rows[0]["config.opt.name"] = "sgd"
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
    out = _import(client, buf.getvalue(), filename="lab-runs.csv")
    assert out["created"] == 0 and out["updated"] == 1
    assert _count(db) == 2
    r = db.scalar(select(Run).where(Run.id == rows[0]["id"]))
    assert r.metrics["rmse"] == 0.25 and r.config["opt"] == {"name": "sgd"}


def test_fifty_rows(client, lab, db):
    lines = ["name,group,seed,lr,loss"] + [f"r{i},big,{i},0.01,{i / 100}" for i in range(50)]
    out = _import(client, "\n".join(lines), dry=True)
    assert out["created"] == 50 and _count(db) == 0
    assert _import(client, "\n".join(lines))["created"] == 50
    assert _import(client, "\n".join(lines))["created"] == 0
