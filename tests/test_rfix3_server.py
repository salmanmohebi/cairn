# ruff: noqa: F811 - pytest fixtures imported from other test modules
"""Review fixes (round 3), the server side:

- trust: "newer run available" / "did not reproduce" count only what came after the check, so
  a re-check clears them;
- numbers.tex: a value in e-notation is math (\\ensuremath), so it works in a sentence;
- numbers.json/tex: a run the reader may not see gives the same "not found" as a missing one;
- the internal `reruns` rel cannot be made through POST /links;
- a BibTeX re-import updates the paper whose title was edited in Cairn (no second paper).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from cairn.api.live_numbers import build_numbers, numbers_tex, parse_number_refs
from cairn.importers import run_import
from cairn.models import Event, Paper
from test_numbers_tex import paper  # noqa: E402, F401
from test_reruns import P, _checked_result, _run, lab  # noqa: E402, F401

# --------------------------------------------------------------------------- trust


def test_recheck_after_an_older_redo_clears_newer_run(client, login, lab):
    login(client, lab["ana"])
    orig = _run(client, name="unet", metrics={"rmse": 0.81})
    # a debug redo that ended an hour ago: the reviewer looks at it and keeps run A
    old = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    _run(client, name="unet-debug", rerun_of=orig["id"], metrics={"rmse": 0.7},
         started_at=old, ended_at=old)  # fmt: skip
    f = _checked_result(lab, client, [orig["id"]])
    trust = client.get(f"{P}/findings/{f['id']}").json()["trust"]
    assert trust["state"] == "checked", trust


def test_recheck_after_a_differs_verdict_clears_did_not_reproduce(client, login, lab, db):
    login(client, lab["ana"])
    orig = _run(client, name="unet", metrics={"rmse": 0.81})
    f = _checked_result(lab, client, [orig["id"]])
    bad = _run(client, name="rerun", metrics={"rmse": 0.95})
    r = client.post(f"{P}/runs/{orig['id']}/reproductions", json={"new_run": bad["id"]})
    assert r.json()["verdict"] == "differs"
    assert client.get(f"{P}/findings/{f['id']}").json()["trust"]["reason"] == "did not reproduce"
    # the verdict is an hour old; Vic checks the result again now, on purpose
    db.rollback()
    for ev in db.scalars(select(Event).where(Event.kind == "run.reproduced")):
        ev.ts = datetime.now(UTC) - timedelta(hours=1)
    db.commit()
    r = lab["vic_c"].patch(f"{P}/findings/{f['id']}", json={"status": "draft"})
    assert r.status_code == 200, r.text
    r = lab["vic_c"].patch(f"{P}/findings/{f['id']}", json={"status": "checked",
                                                            "check_note": "seen; keep A"})  # fmt: skip
    assert r.status_code == 200, r.text
    trust = client.get(f"{P}/findings/{f['id']}").json()["trust"]
    assert trust["state"] == "checked", trust


# --------------------------------------------------------------------------- numbers


def test_numbers_tex_small_and_large_values_are_math(paper, db):
    from cairn.mcp_server import run_tool

    run_tool("register_run", paper["tok"], project="lab", name="tiny", intent="x", status="done",
             metrics={"val_loss": 0.000012, "n_params": 12_000_000})  # fmt: skip
    c = paper["client"]
    r = c.get("/api/projects/lab/numbers.tex",
              params={"refs": "run:tiny#val_loss,run:tiny#n_params"})  # fmt: skip
    assert r.status_code == 200, r.text
    lines = [x for x in r.text.splitlines() if x.startswith("\\newcommand{\\cairnTiny")]
    assert len(lines) == 2, r.text
    for line in lines:
        assert "\\times10^" in line and "\\ensuremath{" in line, line


def test_numbers_tex_plain_value_is_not_wrapped(paper):
    entries = [{"macro": "cairnX", "value": 0.5, "stale": False, "ref": "run:x#a"}]
    tex = numbers_tex(entries, paper["p"], "test")
    assert "\\newcommand{\\cairnX}{0.5}" in tex


def test_hidden_run_reads_like_a_missing_run(paper, db):
    refs = parse_number_refs("run:unet-v3#val_rmse, run:nope#val_rmse")
    hidden = build_numbers(db, paper["p"], refs, allows=lambda _t, _i: False)
    missing = [e for e in hidden if e.get("reason") == "not found"]
    assert len(missing) == 2, hidden
    a, b = missing
    assert {k for k in a if k not in ("ref", "key", "macro", "text")} == {
        k for k in b if k not in ("ref", "key", "macro", "text")
    }


# --------------------------------------------------------------------------- reruns rel


def test_reruns_rel_cannot_be_made_by_hand(client, login, lab):
    login(client, lab["ana"])
    a = _run(client, name="a")
    b = _run(client, name="b")
    r = client.post("/api/projects/lab/links", json={"src_type": "run", "src_id": b["id"],
                                                     "rel": "reruns", "dst_type": "run",
                                                     "dst_id": a["id"]})  # fmt: skip
    assert r.status_code == 422, r.text
    # the field is the way: it makes the link itself
    r = client.patch(f"{P}/runs/{b['id']}", json={"rerun_of": a["id"]})
    assert r.status_code == 200, r.text
    assert b["id"] in str(client.get(f"{P}/runs/{a['id']}").json()["reruns"])


# --------------------------------------------------------------------------- BibTeX


BIB = "@book{knuth1984, title={The TeXbook}, author={Knuth, Donald}, year={1984}}"


def test_bib_reimport_after_a_title_edit_updates_the_same_paper(db, make_user, make_project,
                                                                actor_for):  # fmt: skip
    u = make_user("ann@example.org", "Ann")
    p = make_project(u, slug="lab")
    actor = actor_for(u)
    run_import(db, p, actor, "papers", BIB)
    db.flush()
    (row,) = db.scalars(select(Paper).where(Paper.project_id == p.id)).all()
    row.title = "The TeXbook (2nd ed.)"
    db.flush()
    res = run_import(db, p, actor, "papers", BIB)
    db.flush()
    rows = db.scalars(select(Paper).where(Paper.project_id == p.id)).all()
    assert len(rows) == 1 and res.created == 0
    assert rows[0].title == "The TeXbook (2nd ed.)"  # the edit in Cairn is kept
    # another paper with the same key (other author and year) still gets its own key
    run_import(db, p, actor, "papers",
               "@article{knuth1984, title={Literate programming}, author={Other, Ann},"
               " year={1990}}")  # fmt: skip
    db.flush()
    keys = sorted(x.citekey for x in db.scalars(select(Paper).where(Paper.project_id == p.id)))
    assert keys == ["knuth1984", "knuth1984a"]
