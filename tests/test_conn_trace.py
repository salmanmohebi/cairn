"""Connections lane A: the trace walk (up/down), GET /connections, stance on evidence links
(API, vault round trip, rebuild), agent-made links, the fixed GET /graph walk, MCP trace /
set_stance / impact alias / get_entity health, `cairn trace`, and .obsidian/graph.json."""

from __future__ import annotations

import json
import time
from typing import Any

import pytest
from sqlalchemy import select

from cairn import app as cairn_app
from cairn.connections import connections, default_mode, modes_for, trace_report
from cairn.links import Ref, add_link, impact, trace, walk
from cairn.models import (
    Dataset,
    Decision,
    Doc,
    Event,
    Finding,
    Idea,
    Issue,
    Link,
    Project,
    Run,
    Step,
)


@pytest.fixture(autouse=True)
def _connections_router(monkeypatch):
    """Until app.py lists the router (gate request), add it for these tests."""
    entry = ("cairn.api.connections", "/api/projects/{slug}")
    if entry not in cairn_app.ROUTERS:
        monkeypatch.setattr(cairn_app, "ROUTERS", [*cairn_app.ROUTERS, entry])


@pytest.fixture
def lab(db, make_user, make_project, actor_for, make_agent_token):
    """raw (open issue #1) <- step "split" <- feats <- runs xgb (Ana) and tabpfn (agent)
    <- result "TabPFN wins" (positive, tests idea #1) ; result "Wide tables lose" (negative,
    tests idea #1, rests on xgb) ; decision D1 relates to "TabPFN wins"; doc mentions it."""
    from datetime import date

    ana = make_user("ana@example.org", "Ana")
    p = make_project(ana, slug="lab")
    tok = make_agent_token(ana)
    from cairn.models.core import Agent

    agent = db.get(Agent, tok.agent_id)
    a = actor_for(ana)
    bot = actor_for(ana, agent)
    c, cb = a.creator_fields(), bot.creator_fields()
    raw = Dataset(project_id=p.id, name="Household energy", slug="household-energy", **c)
    feats = Dataset(project_id=p.id, name="Features", slug="features", **c)
    other = Dataset(project_id=p.id, name="Unrelated", slug="unrelated", **c)
    step = Step(project_id=p.id, title="Impute and split", status="done", stage="data", **c)
    xgb = Run(project_id=p.id, name="xgb-baseline", status="done", metrics={"rmse": 0.9}, **c)
    tab = Run(project_id=p.id, name="tabpfn-v2", status="done", metrics={"rmse": 0.8}, **cb)
    wins = Finding(project_id=p.id, title="TabPFN wins", status="draft", outcome="positive", **c)
    loses = Finding(
        project_id=p.id, title="Wide tables lose", status="draft", outcome="negative", **c
    )
    idea = Idea(project_id=p.id, number=1, title="Foundation models win on small tables", **c)
    dec = Decision(project_id=p.id, number=1, title="Use TabPFN", decided_on=date(2026, 1, 1), **c)
    doc = Doc(project_id=p.id, title="Paper draft", slug="paper-draft", **c)
    issue = Issue(project_id=p.id, number=1, title="Target leak", status="open", **c)
    db.add_all([raw, feats, other, step, xgb, tab, wins, loses, idea, dec, doc, issue])
    db.flush()
    add_link(db, p.id, a, ("step", step.id), "derived_from", ("dataset", raw.id))
    add_link(db, p.id, a, ("dataset", feats.id), "produced_by", ("step", step.id))
    add_link(db, p.id, a, ("run", xgb.id), "derived_from", ("dataset", feats.id))
    add_link(db, p.id, bot, ("run", tab.id), "derived_from", ("dataset", feats.id))
    add_link(db, p.id, a, ("finding", wins.id), "evidence", ("run", xgb.id))
    add_link(db, p.id, bot, ("finding", wins.id), "evidence", ("run", tab.id))
    add_link(db, p.id, a, ("finding", loses.id), "evidence", ("run", xgb.id))
    add_link(db, p.id, a, ("finding", wins.id), "evidence", ("idea", idea.id))
    add_link(db, p.id, a, ("finding", loses.id), "evidence", ("idea", idea.id))
    add_link(db, p.id, a, ("decision", dec.id), "relates", ("finding", wins.id))
    add_link(db, p.id, a, ("doc", doc.id), "mentions", ("finding", wins.id), "wikilink")
    add_link(db, p.id, a, ("issue", issue.id), "affects", ("dataset", raw.id))
    db.commit()
    return locals()


def _refs(items) -> set[tuple[str, str]]:
    return {(i.ref.type, i.ref.id) for i in items}


# --------------------------------------------------------------------------- walk


def test_trace_up_follows_lineage_and_evidence_not_tests(db, lab):
    up = trace(db, ("finding", lab["wins"].id), "up", 4, lab["p"])
    got = _refs(up)
    for key in ("xgb", "tab", "feats", "step", "raw"):
        row = lab[key]
        t = "run" if isinstance(row, Run) else "step" if isinstance(row, Step) else "dataset"
        assert (t, row.id) in got, key
    # the idea the result tests is not upstream of it
    assert ("idea", lab["idea"].id) not in got
    raw = next(i for i in up if i.ref.id == lab["raw"].id)
    assert raw.depth == 4 and [r.type for r in raw.path] == [
        "finding",
        "run",
        "dataset",
        "step",
        "dataset",
    ]
    # depth limits the walk
    short = _refs(trace(db, ("finding", lab["wins"].id), "up", 1, lab["p"]))
    assert short == {("run", lab["xgb"].id), ("run", lab["tab"].id)}


def test_trace_up_from_decision_rests_on_its_results(db, lab):
    got = _refs(trace(db, ("decision", lab["dec"].id), "up", 6, lab["p"]))
    assert ("finding", lab["wins"].id) in got and ("dataset", lab["raw"].id) in got


def test_trace_down_is_a_superset_of_impact(db, lab):
    p, issue = lab["p"], lab["issue"]
    down = _refs(trace(db, ("issue", issue.id), "down", 20, p))
    old = _refs(impact(db, Ref("issue", issue.id), p))
    assert old <= down
    # and goes further: the decision and the doc that rest on the result
    assert ("decision", lab["dec"].id) in down and ("doc", lab["doc"].id) in down
    # the issue's own targets come first
    first = [i for i in trace(db, ("issue", issue.id), "down", 20, p) if i.depth == 1]
    assert {(i.ref.type, i.ref.id) for i in first} == {("dataset", lab["raw"].id)}
    assert first[0].via == "affects"


def test_walk_records_links_and_truncates(db, lab):
    w = walk(db, ("dataset", lab["raw"].id), "down", 4, lab["p"].id, max_nodes=3)
    assert w.truncated and len(w.depth) == 3
    full = walk(db, ("dataset", lab["raw"].id), "down", 4, lab["p"].id)
    assert {lk.rel for lk in full.links} >= {"derived_from", "produced_by", "evidence"}
    # links to the idea are "tests": never in a trace
    assert not any(lk.dst_type == "idea" for lk in full.links)


# --------------------------------------------------------------------------- connections


def test_modes_by_type():
    assert default_mode("finding") == "up" and default_mode("run") == "up"
    assert default_mode("dataset") == "down" and default_mode("issue") == "down"
    assert default_mode("idea") == "for_against" and default_mode("thread") == "for_against"
    assert default_mode("task") == "nearby" and default_mode("meeting") == "nearby"
    assert modes_for("idea") == ["for_against", "nearby"]
    assert modes_for("finding") == ["up", "down", "for_against", "nearby"]
    assert modes_for("task") == ["nearby"]


def test_connections_api_trace_of_a_result(client, login, lab):
    login(client, lab["ana"])
    r = client.get(f"/api/projects/lab/connections/finding/{lab['wins'].id}")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["mode"] == "up" and out["default_mode"] == "up"
    assert out["modes"] == ["up", "down", "for_against", "nearby"]
    assert out["focus"]["ref"] == f"finding:{lab['wins'].id}"
    assert out["focus"]["family"] == "claim" and out["focus"]["side"] == "center"
    nodes = {n["ref"]: n for n in out["nodes"]}
    raw = nodes[f"dataset:{lab['raw'].id}"]
    assert raw["ring"] == "suspect" and "issue #1" in raw["suspect_reason"]
    assert raw["side"] == "up" and raw["distance"] == 4 and raw["family"] == "data"
    tab = nodes[f"run:{lab['tab'].id}"]
    # the ring is the item's own, the same in every view: the run rests on the data with the
    # open issue, so it needs a new check too (with the same plain reason)
    assert tab["ring"] == "suspect" and "issue #1" in tab["suspect_reason"]
    assert tab["owner"].startswith("claude-code (for")
    assert out["focus"]["ring"] == "suspect" and out["focus"]["suspect_reason"]
    assert f"idea:{lab['idea'].id}" not in nodes
    edges = {(e["src"], e["dst"]): e for e in out["edges"]}
    agent_edge = edges[(f"finding:{lab['wins'].id}", f"run:{lab['tab'].id}")]
    assert agent_edge["agent"] == {"name": "claude-code", "for_person": "Ana"}
    assert agent_edge["confirmed"] is False and agent_edge["style"] == "evidence"
    assert agent_edge["label"] == "rests on" and agent_edge["stance"] is None
    person_edge = edges[(f"finding:{lab['wins'].id}", f"run:{lab['xgb'].id}")]
    assert person_edge["agent"] is None and person_edge["confirmed"] is True
    lineage = edges[(f"step:{lab['step'].id}", f"dataset:{lab['raw'].id}")]
    assert lineage["style"] == "lineage" and lineage["label"] == "made from"
    assert out["health"].startswith("rests on ")
    assert "dataset with an open issue" in out["health"]
    assert out["health"] == (
        "rests on 2 unchecked runs, 1 dataset with an open issue, "
        "1 evidence link made by an agent, not confirmed"
    )
    assert out["truncated"] == 0


def test_connections_down_from_issue_and_404s(client, login, lab, make_user, anon_client):
    login(client, lab["ana"])
    out = client.get("/api/projects/lab/connections/issue/1?depth=6").json()  # by number
    assert out["mode"] == "down"
    refs = {n["ref"] for n in out["nodes"]}
    assert f"decision:{lab['dec'].id}" in refs and f"finding:{lab['wins'].id}" in refs
    affects = [e for e in out["edges"] if e["rel"] == "affects"]
    assert affects and affects[0]["style"] == "problem"
    assert client.get("/api/projects/lab/connections/issue/99").status_code == 404
    assert anon_client.get("/api/projects/lab/connections/issue/1").status_code in (401, 404)
    bad = client.get("/api/projects/lab/connections/issue/1?mode=sideways")
    assert bad.status_code == 422
    # a mode the type does not have falls back to the default
    assert client.get("/api/projects/lab/connections/issue/1?mode=up").json()["mode"] == "down"


def _close_issue(db, lab) -> None:
    lab["issue"].status = "closed"
    db.commit()


def test_for_and_against_an_idea(client, login, lab, db):
    login(client, lab["ana"])
    open_issue = client.get("/api/projects/lab/connections/idea/1").json()
    # both results rest on data with an open issue
    assert open_issue["health"] == "1 supports · 1 contradicts · 2 need a new check"
    _close_issue(db, lab)
    out = client.get("/api/projects/lab/connections/idea/1").json()
    assert out["mode"] == "for_against"
    nodes = {n["ref"]: n for n in out["nodes"]}
    wins, loses = f"finding:{lab['wins'].id}", f"finding:{lab['loses'].id}"
    assert nodes[wins]["side"] == "up" and nodes[loses]["side"] == "down"
    edges = {e["src"]: e for e in out["edges"] if e["dst"] == f"idea:{lab['idea'].id}"}
    assert edges[wins]["stance"] == "supports" and edges[wins]["label"] == "+ supports"
    assert edges[loses]["stance"] == "opposes" and edges[loses]["label"] == "- contradicts"
    assert not edges[wins]["stance_explicit"]
    assert out["health"] == "1 supports · 1 contradicts"
    # depth 2 adds what the evidence rests on, on the same side
    deep = client.get("/api/projects/lab/connections/idea/1?depth=2").json()
    run = next(n for n in deep["nodes"] if n["ref"] == f"run:{lab['tab'].id}")
    assert run["side"] == "up" and run["distance"] == 2


def test_patch_stance_overrides_outcome(client, login, lab, db, make_user, add_member):
    _close_issue(db, lab)
    login(client, lab["ana"])
    link = db.scalar(
        select(Link).where(
            Link.src_id == lab["loses"].id, Link.rel == "evidence", Link.dst_type == "idea"
        )
    )
    r = client.patch(f"/api/projects/lab/links/{link.id}", json={"stance": "informs"})
    assert r.status_code == 200, r.text
    assert r.json()["stance"] == "informs" and r.json()["stance_explicit"] is True
    out = client.get("/api/projects/lab/connections/idea/1").json()
    node = next(n for n in out["nodes"] if n["ref"] == f"finding:{lab['loses'].id}")
    assert node["side"] == "bottom"
    assert out["health"] == "1 supports · 1 informs"
    db.rollback()  # end the old read snapshot
    ev = db.scalar(select(Event).where(Event.kind == "link.updated", Event.entity_id == link.id))
    assert ev is not None and ev.payload["stance"] == "informs"
    # back to the outcome
    r = client.patch(f"/api/projects/lab/links/{link.id}", json={"stance": None})
    assert r.json()["stance"] == "opposes" and r.json()["stance_explicit"] is False
    # only evidence links have a stance
    rel = db.scalar(select(Link).where(Link.rel == "relates"))
    assert (
        client.patch(f"/api/projects/lab/links/{rel.id}", json={"stance": "supports"}).status_code
        == 422
    )
    assert client.patch(f"/api/projects/lab/links/{link.id}", json={}).status_code == 422
    assert client.patch("/api/projects/lab/links/nope", json={"stance": None}).status_code == 404
    # viewers cannot
    db.rollback()
    vic = make_user("vic@example.org", "Vic")
    add_member(lab["p"], vic, "viewer")
    login(client, vic)
    assert (
        client.patch(f"/api/projects/lab/links/{link.id}", json={"stance": "supports"}).status_code
        == 403
    )


def test_a_person_confirms_an_agent_link(client, login, lab, db, make_agent_token):
    agent_link = db.scalar(
        select(Link).where(Link.src_id == lab["wins"].id, Link.dst_id == lab["tab"].id)
    )
    # the agent itself cannot confirm
    tok = make_agent_token(lab["ana"])
    r = client.patch(
        f"/api/projects/lab/links/{agent_link.id}", json={"confirmed": True}, headers=tok
    )
    assert r.status_code == 403
    login(client, lab["ana"])
    r = client.patch(f"/api/projects/lab/links/{agent_link.id}", json={"confirmed": True})
    assert r.status_code == 200 and r.json()["confirmed"] is True
    out = client.get(f"/api/projects/lab/connections/finding/{lab['wins'].id}").json()
    e = next(e for e in out["edges"] if e["dst"] == f"run:{lab['tab'].id}")
    assert e["confirmed"] is True and e["agent"]["name"] == "claude-code"
    assert "made by an agent" not in out["health"]


def test_person_adding_the_same_link_confirms_it(db, lab, actor_for):
    from cairn.links import confirmed_ids

    lk = db.scalar(select(Link).where(Link.src_id == lab["wins"].id, Link.dst_id == lab["tab"].id))
    assert lk.id not in confirmed_ids(db, [lk])
    add_link(
        db,
        lab["p"].id,
        actor_for(lab["ana"]),
        ("finding", lab["wins"].id),
        "evidence",
        ("run", lab["tab"].id),
    )
    db.commit()
    assert lk.id in confirmed_ids(db, [lk])


def test_clusters_and_cap(client, login, lab, db, actor_for):
    p, a = lab["p"], actor_for(lab["ana"])
    c = a.creator_fields()
    sweep = [
        Run(
            project_id=p.id,
            name=f"sweep-{i:02d}",
            status="done",
            metrics={"rmse": 1 - i / 100},
            **c,
        )
        for i in range(12)
    ]
    db.add_all(sweep)
    db.flush()
    for r in sweep:
        add_link(db, p.id, a, ("run", r.id), "derived_from", ("dataset", lab["other"].id))
    db.commit()
    login(client, lab["ana"])
    out = client.get("/api/projects/lab/connections/dataset/unrelated").json()
    assert out["mode"] == "down"
    clusters = [n for n in out["nodes"] if n["cluster"]]
    assert len(clusters) == 1
    cl = clusters[0]
    assert cl["title"] == "12 runs" and cl["type"] == "run" and cl["side"] == "down"
    assert cl["cluster"]["count"] == 12 and cl["cluster"]["rel"] == "derived_from"
    assert cl["cluster"]["by_status"] == {"done": 12}
    assert cl["cluster"]["best"] == "rmse 0.89 (sweep-11)"
    assert len(cl["cluster"]["members"]) == 12
    assert [e for e in out["edges"] if e["src"] == cl["ref"]][0]["label"] == "made from"
    # many different items: at most 40 nodes, the rest counted
    many = [Step(project_id=p.id, title=f"step {i}", stage="data", **c) for i in range(30)] + [
        Doc(project_id=p.id, title=f"doc {i}", slug=f"doc-{i}", **c) for i in range(30)
    ]
    db.add_all(many)
    db.flush()
    for i, row in enumerate(many):
        t = "step" if isinstance(row, Step) else "doc"
        rel = "derived_from" if t == "step" else "relates"
        add_link(db, p.id, a, (t, row.id), rel, ("dataset", lab["feats"].id))
        if i < 4:  # a few more siblings of another type stay plain
            add_link(db, p.id, a, (t, row.id), "mentions", ("dataset", lab["other"].id), "wikilink")
    db.commit()
    big = client.get("/api/projects/lab/connections/dataset/features?mode=nearby").json()
    assert len(big["nodes"]) <= 40
    total = sum((n["cluster"] or {}).get("count", 1) for n in big["nodes"])
    assert total + big["truncated"] >= 60


def test_mentions_collapse_in_nearby(client, login, lab, db, actor_for):
    p, a = lab["p"], actor_for(lab["ana"])
    docs = [
        Doc(project_id=p.id, title=f"note {i}", slug=f"note-{i}", **a.creator_fields())
        for i in range(4)
    ]
    db.add_all(docs)
    db.flush()
    for d in docs:
        add_link(db, p.id, a, ("doc", d.id), "mentions", ("dataset", lab["other"].id), "wikilink")
    db.commit()
    login(client, lab["ana"])
    out = client.get("/api/projects/lab/connections/dataset/unrelated?mode=nearby").json()
    cl = [n for n in out["nodes"] if n["cluster"]]
    assert len(cl) == 1 and cl[0]["title"] == "Mentioned in 4"
    assert cl[0]["cluster"]["rel"] == "mentions" and cl[0]["side"] == "down"


def test_guest_sees_only_shared_items(client, login, lab, db, make_user):
    from cairn.models.core import Membership

    gus = make_user("gus@example.org", "Gus")
    db.add(
        Membership(
            project_id=lab["p"].id,
            user_id=gus.id,
            role="guest",
            scopes=["results"],
        )
    )
    db.commit()
    login(client, gus)
    r = client.get(f"/api/projects/lab/connections/finding/{lab['wins'].id}")
    assert r.status_code == 200, r.text
    types = {n["type"] for n in r.json()["nodes"]}
    assert types <= {"finding"}, types
    assert client.get(f"/api/projects/lab/connections/dataset/{lab['raw'].id}").status_code == 404


def test_connections_fast_on_5k_links(db, lab, actor_for, monkeypatch):
    """Budget: well under 100 ms for a project with 5k links (indexed walk, few queries)."""
    p, a = lab["p"], actor_for(lab["ana"])
    c = a.creator_fields()
    runs = [Run(project_id=p.id, name=f"bulk-{i}", status="done", **c) for i in range(2500)]
    db.add_all(runs)
    db.flush()
    rows = []
    for i, r in enumerate(runs):
        rows.append(
            Link(
                project_id=p.id,
                src_type="run",
                src_id=r.id,
                rel="derived_from",
                dst_type="dataset",
                dst_id=lab["other"].id,
                note="",
                **c,
            )
        )
        rows.append(
            Link(
                project_id=p.id,
                src_type="run",
                src_id=r.id,
                rel="relates",
                dst_type="run",
                dst_id=runs[i - 1].id,
                note="",
                **c,
            )
        )
    from cairn.vault import engine

    with engine.mode(db, "off"):
        db.add_all(rows)
        db.commit()
    assert db.scalar(select(Link.id).where(Link.project_id == p.id).limit(1))
    wins = db.get(Finding, lab["wins"].id)
    from cairn import connections as conn_mod

    connections(db, p, "finding", wins)  # warm up
    t0 = time.perf_counter()
    connections(db, p, "finding", wins)  # with the project-wide suspect map (Lane B)
    print(f"connections with cairn.suspect: {(time.perf_counter() - t0) * 1000:.0f} ms")
    # the walk, nodes, rings and health of this module (suspects: open issues on the trace)
    monkeypatch.setattr(conn_mod, "_project_suspects", lambda *_a, **_k: None)
    import os

    if os.environ.get("CONN_PROFILE"):
        import cProfile
        import pstats

        pr = cProfile.Profile()
        pr.enable()
        connections(db, p, "finding", wins)
        pr.disable()
        pstats.Stats(pr).sort_stats("cumulative").print_stats(35)
    t0 = time.perf_counter()
    out = connections(db, p, "finding", wins)
    took = time.perf_counter() - t0
    print(f"connections (this module): {took * 1000:.0f} ms")
    assert out["nodes"]
    assert took < 0.1, f"connections took {took * 1000:.0f} ms"
    ds = db.get(Dataset, lab["feats"].id)
    t0 = time.perf_counter()
    connections(db, p, "dataset", ds)
    assert time.perf_counter() - t0 < 0.1


# --------------------------------------------------------------------------- /graph


def test_graph_focus_walks_from_the_item_not_the_oldest_links(client, login, lab, db, actor_for):
    p, a = lab["p"], actor_for(lab["ana"])
    c = a.creator_fields()
    olds = [Run(project_id=p.id, name=f"old-{i}", **c) for i in range(30)]
    db.add_all(olds)
    db.flush()
    for r in olds:
        add_link(db, p.id, a, ("run", r.id), "derived_from", ("dataset", lab["other"].id))
    newest = Run(project_id=p.id, name="newest", **c)
    db.add(newest)
    db.flush()
    add_link(db, p.id, a, ("run", newest.id), "derived_from", ("dataset", lab["feats"].id))
    db.commit()
    login(client, lab["ana"])
    # limit 5: before the fix the 5 oldest links of the project were walked (none touch "newest")
    g = client.get(f"/api/projects/lab/graph?focus=run:{newest.id}&depth=1&limit=5").json()
    assert {n["title"] for n in g["nodes"]} == {"newest", "Features"}
    up = client.get(
        f"/api/projects/lab/graph?focus=dataset:{lab['feats'].id}&depth=1&direction=up"
    ).json()
    assert {n["title"] for n in up["nodes"]} == {"Features", "Impute and split"}
    down = client.get(
        f"/api/projects/lab/graph?focus=dataset:{lab['feats'].id}&depth=1&direction=down"
    ).json()
    assert {n["title"] for n in down["nodes"]} == {
        "Features",
        "xgb-baseline",
        "tabpfn-v2",
        "newest",
    }
    assert client.get("/api/projects/lab/graph?focus=run:x&direction=left").status_code == 422


# --------------------------------------------------------------------------- vault


def _file_of(db, project, etype, eid):
    from cairn.models import VaultFile
    from cairn.vault import engine

    vf = db.scalar(
        select(VaultFile).where(
            VaultFile.project_id == project.id,
            VaultFile.entity_type == etype,
            VaultFile.entity_id == eid,
        )
    )
    assert vf is not None
    return engine.project_dir(project.slug) / vf.path


def test_stance_round_trips_through_files_and_rebuild(client, login, lab, db):
    from cairn.vault import engine, reader

    login(client, lab["ana"])
    link = db.scalar(
        select(Link).where(
            Link.src_id == lab["loses"].id, Link.rel == "evidence", Link.dst_type == "idea"
        )
    )
    assert (
        client.patch(f"/api/projects/lab/links/{link.id}", json={"stance": "informs"}).status_code
        == 200
    )
    db.rollback()  # end the old read snapshot, see what the server committed
    text = _file_of(db, lab["p"], "finding", lab["loses"].id).read_text()
    assert "\ninforms:" in text
    assert "evidence:" in text  # the run it rests on stays under evidence
    wins_text = _file_of(db, lab["p"], "finding", lab["wins"].id).read_text()
    assert "supports:" not in wins_text  # no explicit stance: plain evidence
    # rebuild from files: the stance comes back
    pid = lab["p"].id
    pdir = engine.project_dir("lab")
    with engine.mode(db, "off"):
        db.delete(db.get(Project, pid))
        db.commit()
    db.expire_all()
    report = reader.rebuild_project(db, pdir)
    db.commit()
    assert report["problems"] == [], report["problems"]
    back = db.scalar(
        select(Link).where(
            Link.src_id == lab["loses"].id, Link.rel == "evidence", Link.dst_type == "idea"
        )
    )
    assert back is not None and back.stance == "informs"
    plain = db.scalar(
        select(Link).where(
            Link.src_id == lab["wins"].id, Link.rel == "evidence", Link.dst_type == "idea"
        )
    )
    assert plain is not None and plain.stance is None


def test_hand_edit_of_stance_key_is_read(client, login, lab, db):
    from cairn.vault import engine

    login(client, lab["ana"])
    path = _file_of(db, lab["p"], "finding", lab["wins"].id)
    text = path.read_text()
    assert "evidence:" in text
    # a person moves the idea link from evidence: to opposes:
    lines = text.splitlines()
    out, moved = [], None
    in_ev = False
    for line in lines:
        if line.startswith("evidence:"):
            in_ev = True
            out.append(line)
            continue
        if in_ev and line.startswith("  - ") and "foundation" in line.lower():
            moved = line
            continue
        if in_ev and not line.startswith("  - "):
            in_ev = False
            if moved:
                out.append("opposes:")
                out.append(moved)
        out.append(line)
    assert moved, text
    path.write_text("\n".join(out) + "\n")
    engine.ingest_path(db, lab["p"], str(path.relative_to(engine.project_dir("lab"))))
    db.commit()
    lk = db.scalar(
        select(Link).where(
            Link.src_id == lab["wins"].id, Link.rel == "evidence", Link.dst_type == "idea"
        )
    )
    assert lk.stance == "opposes"
    # the old form still works: back to evidence: means no explicit stance
    path.write_text("\n".join(lines) + "\n")
    engine.ingest_path(db, lab["p"], str(path.relative_to(engine.project_dir("lab"))))
    db.commit()
    db.refresh(lk)
    assert lk.stance is None


def test_obsidian_graph_json_only_when_missing(db, lab, settings):
    from cairn.vault import engine, reader
    from cairn.vault.obsidian_graph import GRAPH_JSON, ensure_graph_json

    pdir = engine.project_dir("lab")
    gj = pdir / GRAPH_JSON
    assert gj.exists()  # a new folder gets it
    data = json.loads(gj.read_text())
    assert data["hideUnresolved"] is True and len(data["colorGroups"]) == 6
    assert data["colorGroups"][0]["query"].startswith("path:datasets")
    # never overwritten
    gj.write_text('{"mine": true}\n')
    assert ensure_graph_json(pdir) is False
    reader.export_project(db, lab["p"])
    db.commit()
    assert json.loads(gj.read_text()) == {"mine": True}
    # written again at export when missing
    gj.unlink()
    reader.export_project(db, lab["p"])
    db.commit()
    assert json.loads(gj.read_text())["hideUnresolved"] is True


# --------------------------------------------------------------------------- MCP + CLI


def _mcp(client, headers, tool: str, **args: Any) -> dict[str, Any]:
    r = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": args},
        },
        headers={
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            **headers,
        },
    )
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    if res["isError"]:
        raise AssertionError(res["content"][0]["text"])
    return res["structuredContent"]


def test_mcp_trace_impact_set_stance_and_health(client, lab, make_agent_token, db):
    tok = make_agent_token(lab["ana"])
    up = _mcp(client, tok, "trace", project="lab", ref=f"result:{lab['wins'].id}")
    lines = up["lines"]
    assert any(
        line.startswith(
            f"finding:{lab['wins'].id} [draft, not checked] <- run:tabpfn-v2 "
            "[done, agent, not checked] <- dataset:features <- step:"
        )
        for line in lines
    ), lines
    # the cause is named once, where it starts
    assert any("<- dataset:household-energy [OPEN issue:1" in line for line in lines), lines
    assert sum(line.count("OPEN issue:1") for line in lines) == 1
    # the chain behind "features" is written once; the other run's line points to it
    assert len(lines) == 2 and lines[1].endswith("<- dataset:features (see above)")
    assert "run:xgb-baseline [done, not checked]" in lines[1]
    assert "<- step:" in lines[0] or any("<- step:" in line for line in lines)
    assert up["health"].startswith("rests on ")
    down = _mcp(
        client,
        tok,
        "trace",
        project="lab",
        ref="dataset:household-energy",
        direction="down",
        depth=6,
    )
    assert any(" -> " in line and "decision:1" in line for line in down["lines"]), down["lines"]
    imp = _mcp(client, tok, "impact", project="lab", ref="issue:1")
    got = {(i["type"], i["id"]) for i in imp["items"]}
    assert ("dataset", lab["raw"].id) in got and ("finding", lab["wins"].id) in got
    assert imp["lines"]
    # stance by the two ends, either order
    st = _mcp(
        client,
        tok,
        "set_stance",
        project="lab",
        stance="informs",
        src="idea:1",
        dst=f"result:{lab['wins'].id}",
    )
    assert st["stance"] == "informs" and st["stance_explicit"] and st["changed"]
    again = _mcp(
        client,
        tok,
        "set_stance",
        project="lab",
        stance="informs",
        src=f"result:{lab['wins'].id}",
        dst="idea:1",
    )
    assert again["changed"] is False
    auto = _mcp(client, tok, "set_stance", project="lab", stance="auto", link=st["id"])
    assert auto["stance"] == "supports" and not auto["stance_explicit"]
    with pytest.raises(AssertionError, match="no evidence link"):
        _mcp(
            client,
            tok,
            "set_stance",
            project="lab",
            stance="supports",
            src="decision:1",
            dst="idea:1",
        )
    # an agent's stance change does not confirm the link
    ev = db.scalar(select(Event).where(Event.kind == "link.updated").order_by(Event.seq.desc()))
    assert ev.actor_agent_id == tok.agent_id
    ent = _mcp(client, tok, "get_entity", project="lab", ref=f"result:{lab['wins'].id}")
    assert ent["health"].startswith("rests on ")
    idea = _mcp(client, tok, "get_entity", project="lab", ref="idea:1")
    assert idea["health"] == "1 supports · 1 contradicts · 2 need a new check"
    # add_link with a stance
    added = _mcp(
        client,
        tok,
        "add_link",
        project="lab",
        src=f"result:{lab['loses'].id}",
        rel="evidence",
        dst="decision:1",
        stance="opposes",
    )
    assert added["stance"] == "opposes"


def test_mcp_set_stance_log_token_only_own_links(client, lab, make_agent_token):
    log_tok = make_agent_token(lab["ana"], scopes=("read", "log"), agent_name="logger")
    with pytest.raises(AssertionError, match="links you made"):
        _mcp(
            client,
            log_tok,
            "set_stance",
            project="lab",
            stance="opposes",
            src=f"result:{lab['wins'].id}",
            dst="idea:1",
        )


def test_guide_lists_trace(client, lab):
    from cairn.mcp_server import full_guide

    text = full_guide()
    assert "`trace(project, ref" in text and "`set_stance(" in text


def test_cli_trace(app, lab, make_agent_token, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from typer.testing import CliRunner

    from cairn import cli

    monkeypatch.setenv("CAIRN_CONFIG", str(tmp_path / "cfg" / "config.toml"))
    for var in ("CAIRN_URL", "CAIRN_TOKEN", "CAIRN_PROJECT"):
        monkeypatch.delenv(var, raising=False)
    clients = []

    def factory(base_url, headers):
        c = TestClient(app, base_url=base_url, headers=headers)
        clients.append(c)
        return c

    monkeypatch.setattr(cli, "CLIENT_FACTORY", factory)
    tok = make_agent_token(lab["ana"])
    runner = CliRunner()
    res = runner.invoke(
        cli.app, ["login", "--url", "http://testserver", "--token", tok.token, "--project", "lab"]
    )
    assert res.exit_code == 0, res.output
    res = runner.invoke(cli.app, ["trace", f"result:{lab['wins'].id}"])
    assert res.exit_code == 0, res.output
    assert "<- run:tabpfn-v2 [done, agent, not checked]" in res.output
    assert "rests on " in res.output
    res = runner.invoke(cli.app, ["trace", "issue:1", "--down"])
    assert res.exit_code == 0 and "-> dataset:household-energy" in res.output
    res = runner.invoke(cli.app, ["trace", "nonsense"])
    assert res.exit_code == 1
    for c in clients:
        c.close()


def test_trace_report_without_links(db, lab):
    out = trace_report(db, lab["p"], "finding", db.get(Finding, lab["wins"].id), "down", 4)
    assert out["lines"]
    lonely = Finding(project_id=lab["p"].id, title="Alone", outcome="positive")
    db.add(lonely)
    db.commit()
    out = trace_report(db, lab["p"], "finding", lonely, "up", 4)
    assert out["lines"] == [f"finding:{lonely.id} [draft, not checked] rests on nothing linked yet"]
    assert out["health"] == "rests on nothing yet: no evidence linked"
