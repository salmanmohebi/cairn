"""Round-1 fixes in `cairn import runs` (runs_table.py): a "W&B" column (and similar names) is
the tracker link, a column of web links with no tracker name is taken as the link, and a dry run
lists the first 5 rows with their values after the column mapping."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.importers import runs_table
from cairn.models.log import Run

P = "/api/projects/lab"


@pytest.fixture
def lab(make_user, make_project, client, login):
    ana = make_user("ana@example.org", "Ana")
    p = make_project(ana, "private", slug="lab")
    login(client, ana)
    return {"ana": ana, "p": p}


def _sheet(n: int, link_col: str) -> str:
    rows = [f"name,group,seed,lr,val_rmse,{link_col}"]
    for i in range(1, n + 1):
        rows.append(f"old-{i:02d},g,{i},0.001,0.{80 + i},https://wandb.ai/team/proj/runs/r{i}")
    return "\n".join(rows) + "\n"


def _import(client, text, dry=False):
    r = client.post(
        f"{P}/import/runs",
        json={"text": text, "options": {"filename": "runs.csv"}},
        params={"dry_run": "true"} if dry else None,
    )
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("col", ["W&B", "w&b link", "Weights & Biases", "WandB URL", "MLflow"])
def test_w_and_b_header_is_the_tracker_link(client, lab, db, col) -> None:
    out = _import(client, _sheet(3, col))
    assert f"{col} -> tracker_url" in out["warnings"][0], out["warnings"][0]
    assert not any("has text" in w for w in out["warnings"])
    db.rollback()
    run = db.scalar(select(Run).where(Run.name == "old-01"))
    assert run.tracker_url == "https://wandb.ai/team/proj/runs/r1"
    assert col not in (run.config or {})


def test_a_column_of_links_is_the_tracker_link(client, lab, db) -> None:
    out = _import(client, _sheet(2, "where"))
    assert "where -> tracker_url" in out["warnings"][0]
    db.rollback()
    assert db.scalar(select(Run).where(Run.name == "old-02")).tracker_url.endswith("/r2")


def test_a_loose_link_name_with_text_stays_a_setting(client, lab, db) -> None:
    text = "name,link\na,see notes\nb,https://wandb.ai/x\n"
    out = _import(client, text)
    assert "link -> config.link" in out["warnings"][0]
    db.rollback()
    assert db.scalar(select(Run).where(Run.name == "a")).config == {"link": "see notes"}


def test_dry_run_lists_the_first_five_rows(client, lab, db) -> None:
    out = _import(client, _sheet(50, "W&B"), dry=True)
    assert out["dry_run"] is True and out["created"] == 50
    w = out["warnings"]
    assert w[0].startswith("Columns:")
    rows = [x for x in w if x.startswith("Row ")]
    assert len(rows) == 5, w
    assert rows[0] == (
        "Row 2: name=old-01, group=g, seed=1; config lr=0.001; metrics val_rmse=0.81; "
        "tracker https://wandb.ai/team/proj/runs/r1"
    )
    assert "... and 45 more rows." in w
    # a real import does not list rows
    out = _import(client, _sheet(3, "W&B"))
    assert not any(x.startswith("Row ") for x in out["warnings"])


def test_squash_unit() -> None:
    assert runs_table._squash("W & B link") == "wblink"
    assert runs_table._squash("wandb_url") == "wandburl"
