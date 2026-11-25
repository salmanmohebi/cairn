"""Round-2 fixes (fixer 2): a table column with only placeholders (NaN, n/a) is skipped on
`cairn import runs`, and the server compare CSV escapes text metric values (formula guard).
Each test fails without its fix."""

from __future__ import annotations

import csv
import io

import pytest
from sqlalchemy import select

from cairn.models.log import Run

P = "/api/projects/lab"


@pytest.fixture
def lab(make_user, make_project, client, login):
    ana = make_user("ana@example.org", "Ana")
    p = make_project(ana, "private", slug="lab")
    login(client, ana)
    return {"ana": ana, "p": p}


def _import(client, text, dry=False):
    r = client.post(
        f"{P}/import/runs",
        json={"text": text, "options": {"filename": "s.csv"}},
        params={"dry_run": "true"} if dry else None,
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_a_column_of_only_placeholders_is_skipped(client, lab, db) -> None:
    text = "name,val_rmse,test_rmse\nr1,0.8,NaN\nr2,0.7,n/a\n"
    out = _import(client, text, dry=True)
    cols = out["warnings"][0]
    assert "test_rmse -> skipped (no values)" in cols, cols
    assert "config.test_rmse" not in cols
    assert any('"test_rmse" has no values' in w for w in out["warnings"]), out["warnings"]
    assert not any("has text" in w for w in out["warnings"])
    _import(client, text)
    db.rollback()
    for name, rmse in (("r1", 0.8), ("r2", 0.7)):
        run = db.scalar(select(Run).where(Run.name == name))
        assert run.config == {}, run.config
        assert run.metrics == {"val_rmse": rmse}, run.metrics


def test_a_setting_that_is_none_everywhere_stays_a_setting(client, lab, db) -> None:
    # "none" alone can be a real setting (scheduler = none): not dropped
    _import(client, "name,scheduler\nr1,none\nr2,None\n")
    db.rollback()
    assert db.scalar(select(Run).where(Run.name == "r1")).config == {"scheduler": "none"}


def test_a_number_column_with_some_placeholders_is_still_a_metric(client, lab, db) -> None:
    _import(client, "name,test_rmse\nr1,0.5\nr2,NaN\n")
    db.rollback()
    assert db.scalar(select(Run).where(Run.name == "r1")).metrics == {"test_rmse": 0.5}
    assert db.scalar(select(Run).where(Run.name == "r2")).metrics == {}


def _run(client, **kw):
    body = {"status": "done", **kw}
    r = client.post(f"{P}/runs", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_compare_csv_escapes_text_metrics(client, lab) -> None:
    a = _run(client, name="a", metrics={"rmse": -0.5, "note": "=1+1", "tag": "@x"})
    b = _run(client, name="b", metrics={"rmse": 0.4})
    text = client.get(
        f"{P}/runs/compare",
        params={"ids": f"{a['id']},{b['id']}", "format": "csv", "all_rows": "true"},
    ).text
    rows = {r[0]: r[1:] for r in csv.reader(io.StringIO(text)) if r}
    assert rows["note"][0] == "'=1+1", text
    assert rows["tag"][0] == "'@x", text
    assert rows["note"][1] == "", text  # no value: an empty cell, not "-"
    # a negative number stays a number (pandas still reads it)
    assert rows["rmse"][0].split(" ")[0] == "-0.5", text
    for cells in csv.reader(io.StringIO(text)):
        for c in cells:
            assert not c.startswith(("=", "+", "@", "\t", "\r")), (c, text)
            if c.startswith("-"):
                float(c.split(" ")[0])
