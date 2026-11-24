"""Graph design, Phase 2 (lane B): suspect items, loose ends (rules, Ignore, MCP gaps, briefing
line), For and against counts, and the suspect gap of record health."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select, update

from cairn.db import utcnow
from cairn.models.core import Event, Link, Project
from cairn.models.data import Dataset
from cairn.models.ideas import Idea
from cairn.models.log import Finding, Run
from cairn.models.talk import Thread
from cairn.models.tasks import Decision


def _api(client, method, path, json=None, headers=None, status=None, params=None):
    r = client.request(method, path, json=json, headers=headers or {}, params=params)
    if status is not None:
        assert r.status_code == status, r.text
    else:
        assert r.status_code < 400, r.text
    return r.json() if r.content else None


def P(slug, path=""):
    return f"/api/projects/{slug}{path}"


@pytest.fixture
def team(client, make_user, make_project, add_member, login, make_agent_token):
    """Owner Ana (logged in on `client`), editor Tom, viewer Vic, Ana's agent (full token)."""
    ana = make_user("ana@example.org", "Ana Arts")
    tom = make_user("tom@example.org", "Tom Berg")
    vic = make_user("vic@example.org", "Vic Viewer")
    p = make_project(ana, slug="river")
    add_member(p, tom, "editor")
    add_member(p, vic, "viewer")
    login(client, ana)
    bot = make_agent_token(ana, scopes=("read", "write"))
    return {"ana": ana, "tom": tom, "vic": vic, "p": p, "bot": bot, "slug": p.slug}


def _project(db, slug):
    db.rollback()  # a fresh snapshot (and no read lock left that blocks the next API write)
    db.expire_all()
    return db.scalar(select(Project).where(Project.slug == slug))


def _smap(db, slug, visible=None):
    from cairn.suspect import suspect_map

    m = suspect_map(db, _project(db, slug), visible)
    db.rollback()
    return m


def _link(client, slug, src, rel, dst, headers=None):
    return _api(
        client,
        "POST",
        P(slug, "/links"),
        {"src_type": src[0], "src_id": src[1], "rel": rel, "dst_type": dst[0], "dst_id": dst[1]},
        headers,
    )


def _age(db, model, ids, days):
    db.execute(
        update(model).where(model.id.in_(ids)).values(created_at=utcnow() - timedelta(days=days))
    )
    db.commit()


def _chain(client, slug):
    """dataset raw -> dataset tiles (derived) -> run -> result <- decision; idea tested by result."""
    raw = _api(client, "POST", P(slug, "/datasets"), {"name": "Raw gauges", "slug": "raw"})
    tiles = _api(client, "POST", P(slug, "/datasets"), {"name": "Tiles", "slug": "tiles"})
    _link(client, slug, ("dataset", tiles["id"]), "derived_from", ("dataset", raw["id"]))
    run = _api(
        client,
        "POST",
        P(slug, "/runs"),
        {"name": "lstm-1", "status": "done", "inputs": [{"type": "dataset", "id": tiles["id"]}]},
    )
    res = _api(
        client,
        "POST",
        P(slug, "/findings"),
        {
            "title": "LSTM beats persistence",
            "status": "draft",
            "evidence": [{"type": "run", "id": run["id"]}],
        },
    )
    dec = _api(
        client,
        "POST",
        P(slug, "/decisions"),
        {"title": "Use the LSTM", "decision": "We use it.", "status": "accepted"},
    )
    _link(client, slug, ("decision", dec["id"]), "evidence", ("finding", res["id"]))
    idea = _api(client, "POST", P(slug, "/ideas"), {"title": "Sequence models help"})
    _link(client, slug, ("finding", res["id"]), "evidence", ("idea", idea["id"]))
    return {"raw": raw, "tiles": tiles, "run": run, "res": res, "dec": dec, "idea": idea}


# --------------------------------------------------------------------------- suspect


def test_suspect_spreads_down_from_an_open_issue(client, team, db):
    slug = team["slug"]
    c = _chain(client, slug)
    assert _smap(db, slug) == {}
    issue = _api(
        client,
        "POST",
        P(slug, "/issues"),
        {
            "title": "Gauge 7 has a unit error",
            "kind": "data_bug",
            "affects": [{"type": "dataset", "id": c["raw"]["id"]}],
        },
    )
    m = _smap(db, slug)
    want = {
        f"dataset:{c['raw']['id']}": 0,
        f"dataset:{c['tiles']['id']}": 1,
        f"run:{c['run']['id']}": 2,
        f"finding:{c['res']['id']}": 3,
        f"decision:{c['dec']['id']}": 4,
    }
    assert {k: v.depth for k, v in m.items() if k in want} == want
    reason = m[f"decision:{c['dec']['id']}"].reason
    assert reason == f'Open data issue #{issue["number"]} on "Raw gauges"'
    # "tests" never spreads: the idea the result tests is not suspect
    assert f"idea:{c['idea']['id']}" not in m
    assert m[f"finding:{c['res']['id']}"].kind == "issue"

    # the API: one item, or every item; the issue fixed = nothing suspect
    out = _api(client, "GET", P(slug, "/suspect"), params={"refs": f"run:{c['run']['id']}"})
    assert list(out["items"]) == [f"run:{c['run']['id']}"]
    _api(client, "PATCH", P(slug, f"/issues/{issue['number']}"), {"status": "fixed"})
    assert _api(client, "GET", P(slug, "/suspect"))["items"] == {}


def test_suspect_from_retracted_superseded_deprecated_and_changed(client, team, db):
    slug = team["slug"]
    c = _chain(client, slug)
    # a result that rests on the first result
    later = _api(
        client,
        "POST",
        P(slug, "/findings"),
        {
            "title": "Ensembles help too",
            "status": "draft",
            "evidence": [{"type": "finding", "id": c["res"]["id"]}],
        },
    )
    _api(client, "PATCH", P(slug, f"/findings/{c['res']['id']}"), {"status": "retracted"})
    m = _smap(db, slug)
    assert m[f"finding:{later['id']}"].kind == "retracted"
    assert m[f"finding:{later['id']}"].reason == 'Retracted result: "LSTM beats persistence"'
    assert m[f"decision:{c['dec']['id']}"].kind == "retracted"
    # the retracted result itself is dead, not suspect
    assert f"finding:{c['res']['id']}" not in m

    # a superseded decision: a doc that rests on it
    old = _api(
        client, "POST", P(slug, "/decisions"), {"title": "Daily steps", "status": "accepted"}
    )
    doc = _api(client, "POST", P(slug, "/docs"), {"title": "Plan", "body": "x"})
    _link(client, slug, ("doc", doc["id"]), "evidence", ("decision", old["id"]))
    db.execute(update(Decision).where(Decision.id == old["id"]).values(status="superseded"))
    db.commit()
    m = _smap(db, slug)
    assert m[f"doc:{doc['id']}"].kind == "superseded"
    assert m[f"doc:{doc['id']}"].reason == f'Superseded decision #{old["number"]}: "Daily steps"'
    assert f"decision:{old['id']}" not in m  # dead

    # a deprecated dataset: everything below it
    db.execute(update(Dataset).where(Dataset.id == c["raw"]["id"]).values(status="deprecated"))
    db.commit()
    m = _smap(db, slug)
    assert m[f"run:{c['run']['id']}"].kind == "deprecated"
    assert m[f"run:{c['run']['id']}"].reason == 'Deprecated dataset: "Raw gauges"'


def test_suspect_when_data_changed_since_the_run(client, team, db):
    slug = team["slug"]
    ds = _api(
        client, "POST", P(slug, "/datasets"), {"name": "Stations", "slug": "st", "version": "v1"}
    )
    run = _api(
        client,
        "POST",
        P(slug, "/runs"),
        {"name": "eval-1", "status": "done", "inputs": [{"type": "dataset", "id": ds["id"]}]},
    )
    res = _api(
        client,
        "POST",
        P(slug, "/findings"),
        {"title": "MAE 8 cm", "status": "draft", "evidence": [{"type": "run", "id": run["id"]}]},
    )
    assert _smap(db, slug) == {}
    _api(client, "PATCH", P(slug, "/datasets/st"), {"version": "v2"})
    m = _smap(db, slug)
    assert m[f"run:{run['id']}"].kind == "changed"
    assert m[f"run:{run['id']}"].depth == 0
    assert 'Data changed: "Stations" since run "eval-1" used it' in m[f"run:{run['id']}"].reason
    assert m[f"finding:{res['id']}"].kind == "changed"
    # the dataset itself is fine (it is the newer version)
    assert f"dataset:{ds['id']}" not in m


def test_suspect_hides_items_and_causes_a_guest_cannot_see(client, team, db):
    slug = team["slug"]
    c = _chain(client, slug)
    _api(
        client,
        "POST",
        P(slug, "/issues"),
        {"title": "Bad gauge", "affects": [{"type": "dataset", "id": c["raw"]["id"]}]},
    )
    only_results = lambda t, _i: t == "finding"  # noqa: E731
    m = _smap(db, slug, only_results)
    assert set(m) == {f"finding:{c['res']['id']}"}
    assert m[f"finding:{c['res']['id']}"].reason == "Rests on an item with a problem"


def test_record_health_names_a_suspect_decision(client, team, db):
    slug = team["slug"]
    c = _chain(client, slug)
    _api(client, "PATCH", P(slug, f"/findings/{c['res']['id']}"), {"status": "retracted"})
    out = _api(client, "GET", P(slug, "/missing"), params={"ref": f"decision:{c['dec']['number']}"})
    gaps = {g["key"]: g for g in out["gaps"]}
    assert gaps["suspect"]["label"] == "rests on a retracted result"
    assert gaps["suspect"]["kind"] == "warn"
    assert "LSTM beats persistence" in gaps["suspect"]["hint"]
    assert gaps["suspect"]["fix"].endswith(f"/results/{c['res']['id']}")


# --------------------------------------------------------------------------- loose ends


def _rules(client, slug):
    return {(i["rule"], i["ref"]) for i in _api(client, "GET", P(slug, "/loose-ends"))["items"]}


def test_loose_end_rules(client, team, db):
    slug, bot = team["slug"], team["bot"]
    # results: no evidence; one run; agent-made and not checked
    bare = _api(client, "POST", P(slug, "/findings"), {"title": "Bare claim", "status": "draft"})
    run1 = _api(client, "POST", P(slug, "/runs"), {"name": "solo", "status": "done"})
    one = _api(
        client,
        "POST",
        P(slug, "/findings"),
        {"title": "One run", "status": "draft", "evidence": [{"type": "run", "id": run1["id"]}]},
    )
    agent_res = _api(
        client,
        "POST",
        P(slug, "/findings"),
        {
            "title": "Agent claim",
            "status": "draft",
            "evidence": [{"type": "run", "id": run1["id"]}],
        },
        bot,
    )
    # a decision without evidence, and one with
    d1 = _api(client, "POST", P(slug, "/decisions"), {"title": "Bare", "status": "accepted"})
    d2 = _api(client, "POST", P(slug, "/decisions"), {"title": "Backed", "status": "accepted"})
    _link(client, slug, ("decision", d2["id"]), "evidence", ("finding", one["id"]))
    # ideas: one untested, one tested by a run, one rejected
    i1 = _api(client, "POST", P(slug, "/ideas"), {"title": "Untested"})
    i2 = _api(client, "POST", P(slug, "/ideas"), {"title": "Tested"})
    _api(client, "POST", P(slug, f"/ideas/{i2['number']}/test"), {"kind": "run"})
    i3 = _api(client, "POST", P(slug, "/ideas"), {"title": "Dropped"})
    _api(client, "PATCH", P(slug, f"/ideas/{i3['number']}"), {"status": "rejected"})
    # an open question
    q = _api(
        client, "POST", P(slug, "/threads"), {"title": "Why?", "category": "question", "body": "?"}
    )
    # a run nobody links to; a run a result uses
    orphan = _api(client, "POST", P(slug, "/runs"), {"name": "lonely", "status": "done"})
    # datasets: unused, used by a run
    unused = _api(client, "POST", P(slug, "/datasets"), {"name": "Unused", "slug": "unused"})
    used = _api(client, "POST", P(slug, "/datasets"), {"name": "Used", "slug": "used"})
    _api(
        client,
        "POST",
        P(slug, "/runs"),
        {"name": "user", "status": "running", "inputs": [{"type": "dataset", "id": used["id"]}]},
    )

    # nothing is old enough yet
    assert _rules(client, slug) == set()

    _age(db, Finding, [bare["id"], one["id"], agent_res["id"]], 8)
    _age(db, Decision, [d1["id"], d2["id"]], 2)
    _age(db, Idea, [i1["id"], i2["id"], i3["id"]], 15)
    _age(db, Thread, [q["id"]], 15)
    _age(db, Run, [run1["id"], orphan["id"]], 8)
    _age(db, Dataset, [unused["id"], used["id"]], 15)
    got = _rules(client, slug)
    assert got == {
        ("agent_unchecked", f"finding:{agent_res['id']}"),
        ("result_no_evidence", f"finding:{bare['id']}"),
        ("result_one_run", f"finding:{one['id']}"),
        ("decision_no_evidence", f"decision:{d1['id']}"),
        ("idea_untested", f"idea:{i1['id']}"),
        ("question_open", f"thread:{q['id']}"),
        ("run_orphan", f"run:{orphan['id']}"),
        ("dataset_unused", f"dataset:{unused['id']}"),
    }
    out = _api(client, "GET", P(slug, "/loose-ends"))
    rows = {i["rule"]: i for i in out["items"]}
    # rule order, one action each
    assert [i["rule"] for i in out["items"]][:3] == [
        "agent_unchecked",
        "result_no_evidence",
        "result_one_run",
    ]
    assert rows["agent_unchecked"]["why"].startswith("Made by claude-code (for Ana) 8 days ago")
    assert rows["result_no_evidence"]["action"]["kind"] == "link_evidence"
    assert rows["result_no_evidence"]["action"]["url"].endswith("?fix=run")
    assert rows["result_one_run"]["action"]["kind"] == "open"
    assert rows["result_one_run"]["action"]["label"] == "Open run"
    assert rows["result_one_run"]["action"]["url"].endswith(f"/runs/{run1['id']}")
    plan = rows["idea_untested"]["action"]
    assert plan["api"] == {
        "method": "POST",
        "path": f"/ideas/{i1['number']}/test",
        "body": {"kind": "run"},
    }
    assert rows["idea_untested"]["key"] == f"idea:{i1['number']}"
    assert rows["dataset_unused"]["key"] == "dataset:unused"
    assert rows["idea_untested"]["age_days"] == 15
    # the cheap action of an idea works and closes the loose end
    _api(client, plan["api"]["method"], P(slug, plan["api"]["path"]), plan["api"]["body"])
    assert ("idea_untested", f"idea:{i1['id']}") not in _rules(client, slug)


def test_a_result_with_seeds_is_not_on_one_run(client, team, db):
    slug = team["slug"]
    conf = {"model": "lstm", "lr": 0.001}
    runs = [
        _api(
            client,
            "POST",
            P(slug, "/runs"),
            {"name": f"s{s}", "group": "g", "status": "done", "config": conf, "seed": s},
        )
        for s in (1, 2)
    ]
    res = _api(
        client,
        "POST",
        P(slug, "/findings"),
        {"title": "Seeded", "status": "draft", "evidence": [{"type": "run", "id": runs[0]["id"]}]},
    )
    _age(db, Finding, [res["id"]], 3)
    assert ("result_one_run", f"finding:{res['id']}") not in _rules(client, slug)


def test_ignore_and_undo(client, team, db, new_client, login, vault_dir):
    slug = team["slug"]
    i1 = _api(client, "POST", P(slug, "/ideas"), {"title": "Untested"})
    _age(db, Idea, [i1["id"]], 20)
    ref = f"idea:{i1['id']}"
    assert ("idea_untested", ref) in _rules(client, slug)

    # a viewer may not ignore; a bad rule is a clear 422
    vic = login(new_client(), team["vic"])
    _api(
        vic,
        "POST",
        P(slug, "/loose-ends/ignore"),
        {"rule": "idea_untested", "ref": ref},
        status=403,
    )
    _api(client, "POST", P(slug, "/loose-ends/ignore"), {"rule": "nope", "ref": ref}, status=422)
    _api(
        client,
        "POST",
        P(slug, "/loose-ends/ignore"),
        {"rule": "idea_untested", "ref": "idea:999"},
        status=422,
    )

    # a number works as the key too
    out = _api(
        client,
        "POST",
        P(slug, "/loose-ends/ignore"),
        {"rule": "idea_untested", "ref": f"idea:{i1['number']}"},
    )
    assert out == {"ok": True, "ignored": 1}
    res = _api(client, "GET", P(slug, "/loose-ends"))
    assert res["total"] == 0 and res["ignored"] == 1
    # the team sees the same (it is kept on the project, and in project.md)
    assert _api(vic, "GET", P(slug, "/loose-ends"))["total"] == 0
    p = _project(db, slug)
    assert p.settings["loose_ends_ignored"] == [f"idea_untested {ref}"]
    assert "loose_ends_ignored" in (vault_dir / slug / "project.md").read_text()
    ev = db.scalar(
        select(Event).where(Event.project_id == p.id, Event.kind == "project.loose_end_ignored")
    )
    assert ev is not None and ev.payload["ref"] == ref and "idea" in ev.summary

    # undo shows it again; twice is harmless
    for _ in range(2):
        _api(
            client,
            "POST",
            P(slug, "/loose-ends/ignore"),
            {"rule": "idea_untested", "ref": ref, "undo": True},
        )
    assert ("idea_untested", ref) in _rules(client, slug)
    assert "loose_ends_ignored" not in (_project(db, slug).settings or {})


def test_gaps_tool_and_briefing_line(client, team, db):
    import cairn.mcp_tools.loose_ends as tools
    from cairn.mcp_server import run_tool

    slug, bot = team["slug"], team["bot"]
    i1 = _api(client, "POST", P(slug, "/ideas"), {"title": "Untested idea"})
    assert tools.BRIEFING(db, None, _project(db, slug)) == {}
    db.rollback()
    _age(db, Idea, [i1["id"]], 20)
    out = run_tool("gaps", bot.token, project=slug)
    assert out["count"] == 1
    assert f'idea:{i1["number"]} "Untested idea": No run or result after 20 days' in out["text"]
    assert "next: plan a run" in out["text"]
    assert out["items"][0]["ref"] == f"idea:{i1['number']}"
    line = tools.BRIEFING(db, None, _project(db, slug))["loose_ends"]
    db.rollback()
    assert line.startswith("1 loose end you could take (1 idea not tested)")
    assert "gaps(project)" in line


# --------------------------------------------------------------------------- for and against


def test_for_and_against_counts(client, team, db, new_client, login):
    from cairn.for_against import summaries

    slug, bot = team["slug"], team["bot"]
    idea = _api(client, "POST", P(slug, "/ideas"), {"title": "Rain helps"})

    def result(title, outcome, headers=None):
        return _api(
            client,
            "POST",
            P(slug, "/findings"),
            {"title": title, "status": "draft", "outcome": outcome},
            headers,
        )

    good = result("Works on gauges", "positive")
    good2 = result("Works on radar", "positive", bot)
    bad = result("Fails in winter", "negative")
    unsure = result("Unclear in spring", "inconclusive")
    gone = result("Old claim", "positive")
    # links in both directions (log_finding: result -> idea; the idea page: idea -> result)
    _link(client, slug, ("finding", good["id"]), "evidence", ("idea", idea["id"]))
    _link(client, slug, ("idea", idea["id"]), "evidence", ("finding", good2["id"]))
    _link(client, slug, ("finding", bad["id"]), "evidence", ("idea", idea["id"]))
    _link(client, slug, ("finding", unsure["id"]), "evidence", ("idea", idea["id"]))
    _link(client, slug, ("finding", gone["id"]), "evidence", ("idea", idea["id"]))
    # a related (not evidence) result does not count
    rel = result("Related", "negative")
    _link(client, slug, ("finding", rel["id"]), "relates", ("idea", idea["id"]))
    # Tom checks the first result; the old claim is retracted (no longer counts)
    tom = login(new_client(), team["tom"])
    _api(
        tom, "PATCH", P(slug, f"/findings/{good['id']}"), {"status": "checked", "check_note": "ok"}
    )
    _api(client, "PATCH", P(slug, f"/findings/{gone['id']}"), {"status": "retracted"})

    out = _api(client, "GET", P(slug, "/for-against"), params={"refs": f"idea:{idea['id']}"})
    fa = out[f"idea:{idea['id']}"]
    assert (fa["supports"], fa["supports_checked"], fa["opposes"], fa["informs"]) == (2, 1, 1, 1)
    assert fa["line"] == "2 support (1 checked) · 1 contradicts · 1 informs"

    # a stance set by hand wins over the outcome (Link.stance, when the column exists)
    link = db.scalar(select(Link).where(Link.src_id == unsure["id"], Link.dst_id == idea["id"]))
    if not hasattr(Link, "stance"):
        pytest.skip("Link.stance is not there yet (lane A)")
    link.stance = "supports"
    db.commit()
    p = _project(db, slug)
    fa2 = summaries(db, p, [("idea", idea["id"])])[f"idea:{idea['id']}"]
    assert fa2.line == "3 support (1 checked) · 1 contradicts"
    assert fa2.refs[f"finding:{unsure['id']}"] == "supports"


def test_for_and_against_of_a_result(client, team, db):
    slug = team["slug"]
    main = _api(client, "POST", P(slug, "/findings"), {"title": "Main", "status": "draft"})
    rep = _api(
        client,
        "POST",
        P(slug, "/findings"),
        {
            "title": "Replication",
            "status": "draft",
            "outcome": "negative",
            "evidence": [{"type": "finding", "id": main["id"]}],
        },
    )
    out = _api(
        client,
        "GET",
        P(slug, "/for-against"),
        params={"refs": f"finding:{main['id']},finding:{rep['id']},task:x"},
    )
    assert out[f"finding:{main['id']}"]["line"] == "1 contradicts"
    # the replication itself has nothing for or against it; other types are skipped
    assert out[f"finding:{rep['id']}"]["line"] == ""
    assert "task:x" not in out


def test_effective_stance_and_badge_words():
    from cairn.for_against import ForAgainst, badge_line, effective_stance

    class L:
        stance = None

    assert effective_stance(L(), "positive") == "supports"
    assert effective_stance(L(), "negative") == "opposes"
    assert effective_stance(L(), "inconclusive") == "informs"
    explicit = L()
    explicit.stance = "informs"
    assert effective_stance(explicit, "negative") == "informs"
    assert badge_line(ForAgainst(supports=1, opposes=2, opposes_checked=2)) == (
        "1 supports · 2 contradict (2 checked)"
    )
    assert badge_line(ForAgainst()) == ""


def test_briefing_has_the_loose_ends_line(client, team, db):
    from cairn import mcp_tools
    from cairn.mcp_server import run_tool

    if "cairn.mcp_tools.loose_ends" not in getattr(mcp_tools, "OPTIONAL_MODULES", ()) + tuple(
        mcp_tools.MODULES
    ):
        pytest.skip("mcp_tools.loose_ends is not registered yet (lane A / gate)")
    slug, bot = team["slug"], team["bot"]
    i1 = _api(client, "POST", P(slug, "/ideas"), {"title": "Untested idea"})
    _age(db, Idea, [i1["id"]], 20)
    out = run_tool("briefing", bot.token, project=slug)
    assert out["loose_ends"].startswith("1 loose end you could take")
