"""Trace as text (`cairn trace`, MCP trace, GET /trace): 5+ sibling runs of one item fold into
one line like the Connections panel ("48 runs (3 with open issue #4)"), each item shows why it
needs a new check, and a checked item never says "checked" twice."""

from __future__ import annotations

import pytest

from cairn.connections import trace_report
from cairn.links import add_link
from cairn.models import Dataset, Finding, Issue, Run


@pytest.fixture
def sweep(db, client, login, make_user, make_project, add_member, actor_for):
    """result "Sweep wins" (Ana's, checked by Bob) <- 48 runs <- dataset "features"; 3 runs also
    rest on dataset "raw". After the check, issue #4 "Target leak" is opened on "raw", so the
    result needs a new check."""
    ana = make_user("ana@example.org", "Ana")
    bob = make_user("bob@example.org", "Bob")
    p = make_project(ana, slug="lab")
    add_member(p, bob, "editor")
    a = actor_for(ana)
    c = a.creator_fields()
    feats = Dataset(project_id=p.id, name="Features", slug="features", **c)
    raw = Dataset(project_id=p.id, name="Raw", slug="raw", **c)
    runs = [
        Run(project_id=p.id, name=f"lr-{i:02d}", status="done", metrics={"rmse": 1 - i / 100}, **c)
        for i in range(48)
    ]
    db.add_all([feats, raw, *runs])
    db.flush()
    for i, r in enumerate(runs):
        add_link(db, p.id, a, ("run", r.id), "derived_from", ("dataset", feats.id))
        if i < 3:
            add_link(db, p.id, a, ("run", r.id), "derived_from", ("dataset", raw.id))
    db.commit()
    login(client, ana)
    made = client.post(
        "/api/projects/lab/findings",
        json={"title": "Sweep wins", "claim": "lr 0.01 is best", "outcome": "positive"},
    )
    assert made.status_code == 201, made.text
    fid = made.json()["id"]
    for r in runs:
        add_link(db, p.id, a, ("finding", fid), "evidence", ("run", r.id))
    db.commit()
    login(client, bob)
    r = client.patch(
        f"/api/projects/lab/findings/{fid}", json={"status": "checked", "check_note": "ok"}
    )
    assert r.status_code == 200, r.text
    issue = Issue(project_id=p.id, number=4, title="Target leak", status="open", **c)
    db.add(issue)
    db.flush()
    add_link(db, p.id, a, ("issue", issue.id), "affects", ("dataset", raw.id))
    db.commit()
    return {"p": p, "fid": fid, "runs": runs, "issue": issue, "ana": ana}


def _report(db, sweep):
    db.commit()
    f = db.get(Finding, sweep["fid"])
    return trace_report(db, sweep["p"], "finding", f, "up", 4)


def test_trace_text_folds_sibling_runs_with_their_problem(db, sweep):
    rep = _report(db, sweep)
    text = "\n".join(rep["lines"])
    # one folded line for the 48 runs, not one line per run
    assert len(rep["lines"]) < 10, text
    assert "48 runs" in text and "3 with open issue #4" in text, text
    assert "lr-17" not in text, text
    # the problem behind the 3 runs is still named
    assert "issue:4" in text or "open issue #4" in text
    # items keep the full list
    assert sum(1 for i in rep["items"] if i["type"] == "run") == 48


def test_trace_text_shows_why_a_new_check_is_needed_and_no_double_word(db, sweep):
    rep = _report(db, sweep)
    text = "\n".join(rep["lines"])
    assert "checked, checked" not in text, text
    # the result rests on runs with an open issue: its check does not hold, and the text says why
    first = rep["lines"][0]
    assert first.startswith("finding:"), first
    assert "[needs a new check: data issue]" in first, first
    # what only some of the folded runs rest on says how many
    assert any("(3 of the 48 runs rest on it)" in ln for ln in rep["lines"]), rep["lines"]
    # a stale check whose reason is "data issue" is not an open issue further up
    assert "further up" not in rep["health"], rep["health"]
    assert "48 runs that need a new check" in rep["health"], rep["health"]


def test_small_trace_keeps_one_line_per_path(db, sweep, actor_for):
    from cairn.models import Finding as F

    p, ana = sweep["p"], sweep["ana"]
    a = actor_for(ana)
    small = F(project_id=p.id, title="Two runs", status="draft", **a.creator_fields())
    db.add(small)
    db.flush()
    for r in sweep["runs"][3:5]:
        add_link(db, p.id, a, ("finding", small.id), "evidence", ("run", r.id))
    db.commit()
    rep = trace_report(db, p, "finding", small, "up", 4)
    text = "\n".join(rep["lines"])
    assert "lr-03" in text and "lr-04" in text, text
    assert "2 runs" not in text


def test_cli_and_mcp_trace_print_the_folded_text(client, db, sweep, make_agent_token):
    tok = make_agent_token(sweep["ana"])
    r = client.get(
        f"/api/projects/lab/trace/finding/{sweep['fid']}",
        params={"direction": "up", "depth": 4},
        headers=tok,
    )
    assert r.status_code == 200, r.text
    lines = r.json()["lines"]
    assert len(lines) < 10 and any("48 runs" in ln for ln in lines), lines
    from test_mcp import rpc

    res = rpc(
        client,
        tok,
        "tools/call",
        {"name": "trace", "arguments": {"project": "lab", "ref": f"finding:{sweep['fid']}"}},
    )
    text = res["content"][0]["text"]
    assert "48 runs" in text and "3 with open issue #4" in text, text


def test_checked_result_says_checked_once(client, db, sweep, login, actor_for):
    p, ana = sweep["p"], sweep["ana"]
    a = actor_for(ana)
    login(client, ana)
    fid = client.post(
        "/api/projects/lab/findings", json={"title": "Clean", "claim": "x", "outcome": "positive"}
    ).json()["id"]
    for r in sweep["runs"][10:12]:
        add_link(db, p.id, a, ("finding", fid), "evidence", ("run", r.id))
    db.commit()
    from sqlalchemy import select

    login(client, db.scalar(select(type(ana)).filter_by(name="Bob")))
    r = client.patch(
        f"/api/projects/lab/findings/{fid}", json={"status": "checked", "check_note": "re-ran it"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "checked", r.json()
    db.commit()  # end the read snapshot taken before the check
    rep = trace_report(db, p, "finding", db.get(Finding, fid), "up", 4)
    text = "\n".join(rep["lines"])
    assert f"finding:{fid} [checked] <- run:lr-10 [done, checked]" in text, text
    assert "checked, checked" not in text
