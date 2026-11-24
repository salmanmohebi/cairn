"""Connections: fixes from the review round (one test per fix).

- suspect spreads along every "rests on" link (a decision that `relates` to a result, a doc that
  `mentions` it), never to meetings;
- the ring of an item is the same in every view; "What does this break?" names the issue;
- health per mode (up: rests on; down: breaks / used by; nearby: none; meetings: none);
- the walk keeps the newest links at its cap and counts what it left out; the MCP impact alias
  says when it is incomplete;
- clusters: a sweep of 5 runs is one box in "How we got here" with the best run of all 5;
  "For and against" never groups its evidence (each keeps its stance menu);
- a step whose input data changed is suspect too;
- loose ends: no duplicate of a check request; "Open run" instead of a "Rerun" that only opens;
- a guest's agent gets a clear message instead of "Project not found ... Did you mean <same>".
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from cairn import app as cairn_app
from cairn.connections import connections, trace_report
from cairn.links import add_link, walk
from cairn.models import Dataset, Decision, Doc, Finding, Idea, Issue, Run, Step
from cairn.models.docs import Meeting
from cairn.suspect import suspect_map


@pytest.fixture(autouse=True)
def _connections_router(monkeypatch):
    entry = ("cairn.api.connections", "/api/projects/{slug}")
    if entry not in cairn_app.ROUTERS:
        monkeypatch.setattr(cairn_app, "ROUTERS", [*cairn_app.ROUTERS, entry])


@pytest.fixture
def lab(db, make_user, make_project, actor_for):
    """raw (open issue #1) <- step <- feats <- 5 seed runs <- result WIN (tests idea #1);
    decision D1 relates to WIN (the normal way decisions link); doc mentions WIN; a meeting
    mentions WIN."""
    ana = make_user("ana@example.org", "Ana")
    p = make_project(ana, slug="lab")
    a = actor_for(ana)
    c = a.creator_fields()
    raw = Dataset(project_id=p.id, name="Raw", slug="raw", **c)
    feats = Dataset(project_id=p.id, name="Feats", slug="feats", **c)
    step = Step(project_id=p.id, title="Split", status="done", stage="data", **c)
    runs = [
        Run(project_id=p.id, name=f"seed-{i}", status="done", metrics={"rmse": 0.80 + i / 100}, **c)
        for i in range(5)
    ]
    win = Finding(project_id=p.id, title="Seeds agree", status="draft", outcome="positive", **c)
    idea = Idea(project_id=p.id, number=1, title="Seeds matter", **c)
    dec = Decision(project_id=p.id, number=1, title="Use seed 0", decided_on=date(2026, 1, 1), **c)
    doc = Doc(project_id=p.id, title="Draft", slug="draft", **c)
    issue = Issue(project_id=p.id, number=1, title="Leak", status="open", **c)
    db.add_all([raw, feats, step, *runs, win, idea, dec, doc, issue])
    db.flush()
    meeting = Meeting(project_id=p.id, title="Weekly", date=date(2026, 1, 2), **c)
    db.add(meeting)
    db.flush()
    add_link(db, p.id, a, ("step", step.id), "derived_from", ("dataset", raw.id))
    add_link(db, p.id, a, ("dataset", feats.id), "produced_by", ("step", step.id))
    for r in runs:
        add_link(db, p.id, a, ("run", r.id), "derived_from", ("dataset", feats.id))
        add_link(db, p.id, a, ("finding", win.id), "evidence", ("run", r.id))
    add_link(db, p.id, a, ("finding", win.id), "evidence", ("idea", idea.id))
    add_link(db, p.id, a, ("decision", dec.id), "relates", ("finding", win.id))
    add_link(db, p.id, a, ("doc", doc.id), "mentions", ("finding", win.id))
    add_link(db, p.id, a, ("meeting", meeting.id), "mentions", ("finding", win.id))
    add_link(db, p.id, a, ("issue", issue.id), "affects", ("dataset", raw.id))
    db.commit()
    return locals()


def _nodes(out: dict[str, Any]) -> dict[str, dict[str, Any]]:
    flat: dict[str, dict[str, Any]] = {}
    for n in out["nodes"]:
        flat[n["ref"]] = n
        for m in (n.get("cluster") or {}).get("members", []):
            flat[m["ref"]] = m
    return flat


# --------------------------------------------------------------------------- suspect spread


def test_decision_and_doc_that_rest_on_a_result_become_suspect(db, lab):
    m = suspect_map(db, lab["p"])
    assert f"decision:{lab['dec'].id}" in m  # relates -> result: rests on it
    assert f"doc:{lab['doc'].id}" in m  # mentions -> result
    assert f"meeting:{lab['meeting'].id}" not in m  # a meeting is a record, never suspect
    assert f"idea:{lab['idea'].id}" not in m  # "tests" never spreads
    assert m[f"decision:{lab['dec'].id}"].reason == 'Open data issue #1 on "Raw"'
    out = connections(db, lab["p"], "decision", lab["dec"])
    assert out["focus"]["ring"] == "suspect"


def test_ring_is_the_same_in_every_view(db, lab):
    p = lab["p"]
    run = f"run:{lab['runs'][0].id}"
    views = [
        connections(db, p, "finding", lab["win"]),  # up
        connections(db, p, "dataset", lab["raw"]),  # down
        connections(db, p, "decision", lab["dec"]),  # up from the decision
        connections(db, p, "run", lab["runs"][0]),  # its own focus
    ]
    seen = set()
    for out in views:
        nodes = _nodes(out)
        node = nodes.get(run) or (out["focus"] if out["focus"]["ref"] == run else None)
        if node is None:
            continue
        seen.add((node["ring"], node["suspect_reason"]))
    assert seen == {("suspect", 'Open data issue #1 on "Raw"')}


def test_what_does_this_break_marks_everything_with_the_issue(db, lab):
    out = connections(db, lab["p"], "issue", lab["issue"])
    assert out["mode"] == "down"
    for ref, n in _nodes(out).items():
        if ref.startswith(("meeting:", "issue:")):
            assert n["ring"] != "suspect"
            continue
        assert n["ring"] == "suspect", ref
        assert n["suspect_reason"] == 'Open data issue #1 on "Raw"'
    # the summary a PI needs: what it breaks, with owners
    assert out["health"] == "breaks 1 result, 1 decision, 1 doc · owners: Ana"
    # the 5 runs between the data and the result are one box
    clusters = [n for n in out["nodes"] if n["cluster"]]
    assert any(n["title"] == "5 runs" for n in clusters)
    # merged edges carry no "(5)": the cluster box says how many
    assert all("(" not in e["label"] for e in out["edges"])


# --------------------------------------------------------------------------- health per mode


def test_health_is_per_mode(db, lab):
    p = lab["p"]
    up = connections(db, p, "finding", lab["win"])
    assert up["health"].startswith("rests on ")
    step_down = connections(db, p, "step", lab["step"])
    assert step_down["mode"] == "down"
    assert step_down["health"].startswith("used by 1 result")  # not "rests on ..."
    nearby = connections(db, p, "finding", lab["win"], "nearby")
    assert nearby["health"] is None
    meeting = connections(db, p, "meeting", lab["meeting"])
    assert meeting["mode"] == "nearby" and "up" not in meeting["modes"]
    assert meeting["health"] is None
    idea = connections(db, p, "idea", lab["idea"])
    assert idea["health"] == "1 supports · 1 needs a new check"


def test_health_names_a_cause_beyond_the_trace_once(db, lab):
    # depth 2 from the decision: decision > result > runs; the issue is far above
    out = connections(db, lab["p"], "decision", lab["dec"], "up", 2)
    assert "run with an open issue" not in out["health"]
    assert "open issue further up" in out["health"]
    # full depth: the dataset is in the trace and named once
    full = connections(db, lab["p"], "decision", lab["dec"], "up", 6)
    assert "dataset with an open issue" in full["health"]
    assert "further up" not in full["health"]


def test_health_line_names_at_most_three_things(db, lab):
    from cairn.connections import _join_parts

    assert _join_parts(["a", "b"]) == "a, b"
    assert _join_parts(["a", "b", "c", "d", "e"]) == "a, b, c and 2 more"
    lab["runs"][0].status = "failed"
    lab["win"].status = "retracted"
    db.commit()
    out = connections(db, lab["p"], "doc", lab["doc"], "up", 6)
    assert out["health"].count(",") <= 2


# --------------------------------------------------------------------------- clusters


def test_sweep_is_one_cluster_with_the_best_of_all_runs(db, lab):
    out = connections(db, lab["p"], "finding", lab["win"])
    clusters = [n for n in out["nodes"] if n["cluster"]]
    assert len(clusters) == 1
    cl = clusters[0]
    assert cl["title"] == "5 runs" and cl["cluster"]["count"] == 5
    assert cl["cluster"]["best"] == "rmse 0.8 (seed-0)"  # seed-0 stays inside the cluster
    assert not any(n["ref"].startswith("run:") for n in out["nodes"])


def test_for_and_against_never_groups_evidence(db, lab, actor_for):
    p, a = lab["p"], actor_for(lab["ana"])
    for i in range(5):
        f = Finding(
            project_id=p.id, title=f"R{i}", status="draft", outcome="positive", **a.creator_fields()
        )
        db.add(f)
        db.flush()
        add_link(db, p.id, a, ("finding", f.id), "evidence", ("idea", lab["idea"].id))
    db.commit()
    out = connections(db, p, "idea", lab["idea"])
    assert not any(n["cluster"] for n in out["nodes"])
    # every evidence edge keeps its own link id (the stance menu needs it)
    ev = [e for e in out["edges"] if e["rel"] == "evidence"]
    assert len(ev) == 6 and all(">" not in e["id"] for e in ev)


# --------------------------------------------------------------------------- walk cap


def test_walk_cap_keeps_the_newest_links_and_counts_the_rest(db, lab, actor_for):
    from datetime import UTC, datetime, timedelta

    from cairn.models.core import Link

    p, a = lab["p"], actor_for(lab["ana"])
    old = []
    for i in range(30):
        r = Run(project_id=p.id, name=f"old-{i}", status="done", **a.creator_fields())
        db.add(r)
        old.append(r)
    db.flush()
    for r in old:
        add_link(db, p.id, a, ("run", r.id), "derived_from", ("dataset", lab["feats"].id))
    # the 30 old runs were linked long ago
    for lk in db.query(Link).filter(Link.src_id.in_([r.id for r in old])):
        lk.created_at = datetime.now(UTC) - timedelta(days=400)
    newest = Run(project_id=p.id, name="newest", status="done", **a.creator_fields())
    db.add(newest)
    db.flush()
    add_link(db, p.id, a, ("run", newest.id), "derived_from", ("dataset", lab["feats"].id))
    db.commit()
    w = walk(db, ("dataset", lab["feats"].id), "down", 1, p.id, max_nodes=10)
    got = {r.id for r in w.depth}
    assert newest.id in got  # the newest link is kept
    assert w.truncated == 36 - 9  # 5 seeds + 30 old + newest = 36 found, 9 kept
    rep = trace_report(db, p, "dataset", lab["feats"], "down", 1, max_nodes=10)
    assert rep["truncated"] == 27 and rep["total"] == 9


def test_connections_truncated_counts_items_and_cluster_counts_all(db, lab, actor_for, monkeypatch):
    import cairn.connections as conn
    import cairn.links as links

    p, a = lab["p"], actor_for(lab["ana"])
    for i in range(20):
        r = Run(project_id=p.id, name=f"more-{i}", status="done", **a.creator_fields())
        db.add(r)
        db.flush()
        add_link(db, p.id, a, ("run", r.id), "derived_from", ("dataset", lab["feats"].id))
    db.commit()
    monkeypatch.setattr(links, "MAX_WALK_NODES", 12)
    orig = links.walk

    def small_walk(*args, **kw):
        kw.setdefault("max_nodes", 12)
        return orig(*args, **kw)

    monkeypatch.setattr(conn, "walk", small_walk)
    out = connections(db, p, "dataset", lab["feats"], "down", 1)
    runs = [n for n in out["nodes"] if n["cluster"] and n["type"] == "run"]
    assert runs and runs[0]["title"] == "25 runs"  # loaded and not loaded, one honest count
    assert runs[0]["cluster"]["count"] == 25
    assert out["truncated"] == 0  # the cluster stands for the runs it did not load


def test_mcp_impact_says_when_it_is_incomplete(client, db, lab, make_agent_token, monkeypatch):
    from cairn import mcp_server
    from test_mcp import call

    tok = make_agent_token(lab["ana"])
    full = call(client, tok, "impact", project="lab", ref="dataset:raw")
    assert full["truncated"] == 0 and full["total"] >= 10
    monkeypatch.setattr(mcp_server, "IMPACT_MAX_ITEMS", 3)
    out = call(client, tok, "impact", project="lab", ref="dataset:raw")
    assert out["total"] == 2 and out["truncated"] > 0


def test_guest_agent_gets_a_clear_message(client, lab, make_user, add_member, make_agent_token):
    from test_mcp import ToolFailed, call

    gus = make_user("gus@example.org", "Gus")
    add_member(lab["p"], gus, "guest")
    tok = make_agent_token(gus)
    with pytest.raises(ToolFailed) as e:
        call(client, tok, "trace", project="lab", ref="dataset:raw")
    assert "guest" in str(e.value) and "Did you mean" not in str(e.value)


# --------------------------------------------------------------------------- changed data


def test_step_with_changed_input_data_is_suspect(db, lab):
    raw, step = lab["raw"], lab["step"]
    lab["issue"].status = "closed"
    raw.version = "v1"
    db.commit()
    step.data_used = [{"type": "dataset", "id": raw.id, "version": "v1"}]
    raw.version = "v2"
    db.commit()
    m = suspect_map(db, lab["p"])
    hit = m.get(f"step:{step.id}")
    assert hit is not None and hit.kind == "changed"
    assert hit.reason.startswith('Data changed: "Raw" since step "Split" used it')
    assert f"dataset:{lab['feats'].id}" in m  # what the step made too


# --------------------------------------------------------------------------- loose ends


def test_agent_result_with_a_check_request_is_not_a_loose_end(db, lab, actor_for, make_agent_token):
    from datetime import UTC, datetime, timedelta

    from cairn import loose_ends
    from cairn.events import record_event
    from cairn.models.core import Agent

    p, ana = lab["p"], lab["ana"]
    tok = make_agent_token(ana)
    bot = actor_for(ana, db.get(Agent, tok.agent_id))
    old = datetime.now(UTC) - timedelta(days=10)
    asked = Finding(
        project_id=p.id, title="Asked", status="draft", created_at=old, **bot.creator_fields()
    )
    quiet = Finding(
        project_id=p.id, title="Quiet", status="draft", created_at=old, **bot.creator_fields()
    )
    db.add_all([asked, quiet])
    db.flush()
    for f in (asked, quiet):
        add_link(db, p.id, bot, ("finding", f.id), "evidence", ("run", lab["runs"][0].id))
    record_event(db, p.id, bot, "finding.check_requested", "finding", asked.id, "asks Ana to check")
    db.commit()
    rows = {(i.rule, i.ref) for i in loose_ends.loose_ends(db, p).items}
    assert ("agent_unchecked", f"finding:{quiet.id}") in rows
    assert ("agent_unchecked", f"finding:{asked.id}") not in rows


def test_idea_page_evidence_carries_the_stance(client, login, db, lab, actor_for):
    p, a = lab["p"], actor_for(lab["ana"])
    lose = Finding(
        project_id=p.id, title="Lose", status="draft", outcome="negative", **a.creator_fields()
    )
    db.add(lose)
    db.flush()
    add_link(db, p.id, a, ("finding", lose.id), "evidence", ("idea", lab["idea"].id))
    db.commit()
    login(client, lab["ana"])
    ev = {
        e["entity"]["title"]: e for e in client.get("/api/projects/lab/ideas/1").json()["evidence"]
    }
    assert ev["Seeds agree"]["stance"] == "supports"
    assert ev["Lose"]["stance"] == "opposes" and ev["Lose"]["stance_explicit"] is False
    assert ev["Lose"]["unconfirmed"] is False


def test_nearby_loads_at_most_a_few_hundred_neighbours(db, lab, actor_for, monkeypatch):
    import cairn.connections as conn

    p, a = lab["p"], actor_for(lab["ana"])
    for i in range(12):
        r = Run(project_id=p.id, name=f"n-{i}", status="done", **a.creator_fields())
        db.add(r)
        db.flush()
        add_link(db, p.id, a, ("run", r.id), "derived_from", ("dataset", lab["feats"].id))
    db.commit()
    monkeypatch.setattr(conn, "HOP_ONE_MAX", 6)
    out = connections(db, p, "dataset", lab["feats"], "nearby")
    loaded = sum(len((n.get("cluster") or {}).get("members", [])) or 1 for n in out["nodes"]) - 1
    assert loaded <= 6
    # the runs it did not load are still counted, in their cluster or in `truncated`
    runs = [n for n in out["nodes"] if n["cluster"] and n["type"] == "run"]
    counted = sum(n["cluster"]["count"] for n in runs) + out["truncated"]
    assert counted >= 17  # 5 seeds + 12 new runs
