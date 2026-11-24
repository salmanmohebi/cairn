"""Lane 2 trust: a check pins the version it approved (M2), negative and inconclusive results
(M5), one trust chip per result and run, the check card, "Amend" with a reason (D2), and the
lookup of papers that agents add."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

import cairn.mcp_tools.pro_trust  # noqa: F401  (registers the tools)
from cairn import metadata_fetch as mf
from cairn import trust
from cairn.mcp_server import CairnToolError, run_tool
from cairn.models import Event, Project
from cairn.models.log import Finding, Run
from cairn.vault import engine, reader

P = "/api/projects/lab"


@pytest.fixture
def team(db, client, new_client, login, make_user, make_project, add_member, make_agent_token):
    ana = make_user("ana@example.org", "Ana")
    tom = make_user("tom@example.org", "Tom")
    p = make_project(ana, "private", slug="lab")
    add_member(p, tom, "editor")
    login(client, ana)
    ds = client.post(f"{P}/datasets", json={"name": "ERA5", "version": "v3"}).json()
    run = client.post(
        f"{P}/runs",
        json={
            "name": "unet",
            "inputs": [f"dataset:{ds['id']}"],
            "metrics": {"val_iou": 0.89, "test_rmse": 0.181},
        },
    ).json()
    result = client.post(
        f"{P}/findings",
        json={
            "title": "UNet reaches IoU 0.91 and RMSE 0.181",
            "body": "Only in the Alps.",
            "status": "published",
            "evidence": [f"run:{run['id']}"],
        },
    ).json()
    return {
        "p": p,
        "ana": ana,
        "tom": tom,
        "ds": ds,
        "run": run,
        "result": result,
        "author": client,
        "other": login(new_client(), tom),
        "agent": make_agent_token(tom),
        "log": make_agent_token(tom, scopes=("read", "log"), agent_name="logger"),
    }


def _url(team) -> str:
    return f"{P}/findings/{team['result']['id']}"


def _check(team, **extra):
    body = {"status": "checked", "check_note": "reran it", **extra}
    r = team["other"].patch(_url(team), json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_check_pins_the_version_and_an_edit_asks_for_a_new_check(team, db) -> None:
    assert team["result"]["trust"]["state"] == "unchecked"
    assert team["result"]["trust"]["label"] == "Not checked"
    out = _check(team, check_items=["numbers", "commit", "numbers"])
    assert out["trust"]["state"] == "checked" and out["trust"]["label"] == "Checked by Tom"
    assert out["trust"]["pinned"] is True and out["checked_sha"]
    assert out["check_items"] == ["commit", "numbers"]  # known keys, in the default order
    ev = db.scalar(select(Event).where(Event.kind == "finding.checked"))
    assert ev.payload["pin"]["title"].startswith("UNet") and ev.payload["check_items"]
    # unknown boxes are refused; a note or a box is needed
    r = team["other"].patch(_url(team), json={"status": "checked", "check_items": ["vibes"]})
    assert r.status_code == 422
    # an edit by anyone (here the author) -> "Needs a new check: edited after check"
    r = team["author"].patch(_url(team), json={"body": "Only in the Alps, 2021."})
    assert r.status_code == 200
    t = r.json()["trust"]
    assert t["state"] == "needs_check" and t["reason"] == trust.REASON_EDITED
    assert t["label"] == "Needs a new check: edited after check"
    card = team["author"].get(f"{_url(team)}/check-card").json()
    since = card["since_check"]
    assert since["pinned"] and [c["field"] for c in since["changes"]] == ["body"]
    assert since["changes"][0]["before"] == "Only in the Alps."
    assert since["file"] and since["file"].startswith("results/")
    # a new check pins the new version
    out = _check(team, check_note="read the new text")
    assert out["trust"]["state"] == "checked"
    assert team["author"].get(f"{_url(team)}/check-card").json()["since_check"]["changes"] == []


def test_whitespace_is_not_an_edit(team) -> None:
    _check(team)
    r = team["author"].patch(_url(team), json={"body": "Only in the Alps.  \n\n"})
    assert r.json()["trust"]["state"] == "checked"


def test_evidence_change_and_data_issue_ask_for_a_new_check(team, db) -> None:
    _check(team)
    run = db.get(Run, team["run"]["id"])
    run.metrics = {"val_iou": 0.85, "test_rmse": 0.181}
    db.commit()
    got = team["author"].get(_url(team)).json()["trust"]
    assert got["state"] == "needs_check" and got["reason"] == trust.REASON_EVIDENCE
    card = team["author"].get(f"{_url(team)}/check-card").json()
    ch = card["since_check"]["changes"]
    assert ch[0]["field"].endswith(".metrics") and ch[0]["after"]["val_iou"] == 0.85
    # back to the checked numbers: the check holds again
    run.metrics = {"val_iou": 0.89, "test_rmse": 0.181}
    db.commit()
    assert team["author"].get(_url(team)).json()["trust"]["state"] == "checked"
    # an issue on the data opened after the check
    r = team["author"].post(
        f"{P}/issues",
        json={"title": "Bad pixels", "affects": [{"type": "dataset", "id": team["ds"]["id"]}]},
    )
    assert r.status_code == 201, r.text
    got = team["author"].get(_url(team)).json()
    assert got["trust"]["reason"] == trust.REASON_ISSUE and got["needs_recheck"] is True


def test_published_result_changes_only_with_a_reason(team, db) -> None:
    r = team["author"].patch(_url(team), json={"title": "UNet is best"})
    assert r.status_code == 409 and "reason" in r.json()["detail"]
    r = team["author"].patch(_url(team), json={"status": "retracted"})
    assert r.status_code == 409
    r = team["author"].patch(
        _url(team), json={"title": "UNet is best", "amend_reason": "shorter claim"}
    )
    assert r.status_code == 200 and r.json()["title"] == "UNet is best"
    ev = db.scalar(select(Event).where(Event.kind == "finding.amended"))
    assert ev.payload["reason"] == "shorter claim" and ev.payload["changed"] == ["title"]
    # retract with a reason; a retracted result also needs one
    r = team["author"].patch(_url(team), json={"status": "retracted", "amend_reason": "bug"})
    assert r.status_code == 200 and r.json()["trust"]["state"] == "retracted"
    assert team["author"].patch(_url(team), json={"body": "x"}).status_code == 409
    # removing evidence of a published result needs a reason too
    other = (
        team["author"]
        .post(
            f"{P}/findings",
            json={
                "title": "Two runs",
                "status": "published",
                "evidence": [f"run:{team['run']['id']}", f"dataset:{team['ds']['id']}"],
            },
        )
        .json()
    )
    url = f"{P}/findings/{other['id']}/evidence/dataset/{team['ds']['id']}"
    assert team["author"].delete(url).status_code == 409
    assert team["author"].delete(f"{url}?reason=not used").status_code == 200
    # a check does not need a reason
    assert (
        team["other"]
        .patch(f"{P}/findings/{other['id']}", json={"status": "checked", "check_items": ["claim"]})
        .status_code
        == 200
    )


def test_no_evidence_stays_draft_and_cannot_be_checked(team) -> None:
    r = team["author"].post(f"{P}/findings", json={"title": "Hunch", "status": "published"})
    assert r.status_code == 201 and r.json()["status"] == "draft"
    url = f"{P}/findings/{r.json()['id']}"
    r = team["other"].patch(url, json={"status": "checked", "check_note": "ok"})
    assert r.status_code == 422 and "evidence" in r.json()["detail"]
    card = team["other"].get(f"{url}/check-card").json()
    assert card["can_check"] is False and "evidence" in card["blocker"]


def test_outcome_and_filter(team) -> None:
    r = team["author"].post(
        f"{P}/findings",
        json={
            "title": "Elevation did not help in flat areas",
            "status": "published",
            "outcome": "negative",
            "evidence": [f"run:{team['run']['id']}"],
        },
    )
    assert r.status_code == 201 and r.json()["outcome"] == "negative"
    assert team["result"]["outcome"] == "positive"
    got = team["author"].get(f"{P}/findings", params={"outcome": "negative"}).json()
    assert [x["title"] for x in got["items"]] == ["Elevation did not help in flat areas"]
    assert (
        team["author"].post(f"{P}/findings", json={"title": "x", "outcome": "meh"}).status_code
        == 422
    )


def test_number_checks_on_the_card(team) -> None:
    card = team["other"].get(f"{_url(team)}/check-card").json()
    nums = {n["claim"]: n for n in card["numbers"]}
    assert nums["0.91"]["verdict"] == "mismatch" and nums["0.91"]["metric"] == "val_iou"
    assert nums["0.91"]["text"] == "claim 0.91 / unet logged val_iou 0.89: mismatch"
    assert nums["0.181"]["verdict"] == "match"
    assert [i["key"] for i in card["items"]] == [k for k, _ in trust.CHECK_ITEMS]
    data_hint = next(i for i in card["items"] if i["key"] == "data_version")["hint"]
    assert data_hint == ""  # the run is the evidence, not the dataset
    assert card["can_check"] is True and card["trust"]["state"] == "unchecked"
    # the author cannot check
    card = team["author"].get(f"{_url(team)}/check-card").json()
    assert card["can_check"] is False and "teammate" in card["blocker"]


def test_number_parser_unit() -> None:
    run = Run(name="r1", metrics={"acc": 0.912, "loss": {"val": 1.25}})
    run.id = "x"
    got = trust.number_checks("Accuracy 0.91, loss 1.3, up 12% over 3 seeds", [run])
    assert [(n.claim, n.verdict) for n in got] == [("0.91", "match"), ("1.3", "match")]
    assert trust.number_checks("RMSE 4.5", [run])[0].verdict == "not_found"


def test_trust_for_agent_work_and_runs(team, db) -> None:
    a = team["agent"]
    r = team["author"].post(
        f"{P}/findings",
        headers=a,
        json={"title": "Agent says 0.89", "evidence": [f"run:{team['run']['id']}"]},
    )
    assert r.status_code == 201
    assert r.json()["trust"] == {**r.json()["trust"], "state": "agent"}
    assert r.json()["trust"]["label"] == "Made by agent, not reviewed"
    arun = team["author"].post(f"{P}/runs", headers=a, json={"name": "agent-run"}).json()
    refs = f"run:{team['run']['id']},run:{arun['id']},finding:{r.json()['id']},run:nope"
    got = team["author"].get(f"{P}/findings/trust", params={"refs": refs}).json()
    assert got[f"run:{arun['id']}"]["state"] == "agent"
    assert got[f"run:{team['run']['id']}"]["state"] == "unchecked"
    assert "run:nope" not in got
    _check(team)
    got = team["author"].get(f"{P}/findings/trust", params={"refs": refs}).json()
    run_chip = got[f"run:{team['run']['id']}"]
    assert run_chip["label"] == "Checked by Tom"
    assert run_chip["via"] == f"finding:{team['result']['id']}"
    # trust_state for other modules
    row = db.get(Finding, team["result"]["id"])
    assert trust.trust_state(db, team["p"], "finding", row)["state"] == "checked"
    assert trust.trust_state(db, team["p"], "idea", row) is None


def test_check_survives_a_rebuild_from_the_folder(team, db) -> None:
    team["author"].patch(_url(team), json={"outcome": "inconclusive", "amend_reason": "mixed"})
    out = _check(team, check_items=["baseline"])
    pid = team["p"].id
    project = db.get(Project, pid)
    pdir = engine.project_dir(project.slug)
    text = next((pdir / "results").glob("*.md")).read_text("utf-8")
    assert "outcome: inconclusive" in text and "checked_sha:" in text and "baseline" in text
    with engine.mode(db, "off"):
        db.delete(db.get(Project, pid))
        db.commit()
    db.expire_all()
    report = reader.rebuild_project(db, pdir)
    db.commit()
    db.expire_all()
    assert report["problems"] == [], report["problems"]
    f = db.get(Finding, out["id"])
    assert f.outcome == "inconclusive" and f.check_items == ["baseline"]
    assert f.checked_sha == out["checked_sha"]
    project = db.get(Project, pid)
    assert trust.trust_state(db, project, "finding", f)["state"] == "checked"
    # a hand edit of the claim in the file -> needs a new check
    path = next((pdir / "results").glob("*.md"))
    path.write_text(path.read_text("utf-8").replace("Only in the Alps.", "Everywhere."), "utf-8")
    reader.reconcile_project(db, project)
    db.commit()
    db.expire_all()
    f = db.get(Finding, out["id"])
    assert f.body.strip() == "Everywhere."
    assert trust.trust_state(db, project, "finding", f)["reason"] == trust.REASON_EDITED


class FakeHttp:
    """Crossref knows one DOI title (or nothing); OpenAlex knows nothing."""

    def __init__(self, title: str | None):
        self.title = title

    def __call__(self, url, params=None):  # noqa: ANN001, ANN204
        if self.title is None or "crossref" not in url:
            return mf.HttpResponse(404, "")
        msg = {"title": [self.title], "abstract": "x", "issued": {"date-parts": [[2024]]}}
        return mf.HttpResponse(200, json.dumps({"message": msg}))


def test_agent_papers_are_looked_up(team, monkeypatch, db) -> None:
    a = team["agent"]
    monkeypatch.setattr(mf, "http_get", FakeHttp(None))
    r = team["author"].post(
        f"{P}/papers",
        headers=a,
        json={"title": "A paper that does not exist", "doi": "10.1234/nope"},
    )
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    states = team["author"].get(f"{P}/papers/lookup-states", params={"ids": pid}).json()
    assert states == {pid: "not_found"}
    ev = db.scalar(select(Event).where(Event.kind == "paper.looked_up"))
    assert ev.payload["found"] is False and "person must confirm" in ev.summary
    # an agent cannot confirm; a person can
    assert team["author"].post(f"{P}/papers/{pid}/confirm", headers=a).status_code == 403
    assert team["author"].post(f"{P}/papers/{pid}/confirm").status_code == 200
    states = team["author"].get(f"{P}/papers/lookup-states", params={"ids": pid}).json()
    assert states == {pid: "confirmed"}
    # a person's paper is not looked up
    monkeypatch.setattr(mf, "http_get", FakeHttp("Never called"))
    r = team["author"].post(f"{P}/papers", json={"title": "My own paper"})
    assert (
        team["author"].get(f"{P}/papers/lookup-states", params={"ids": r.json()["id"]}).json() == {}
    )


def test_agent_paper_found_when_the_title_matches(team, monkeypatch) -> None:
    monkeypatch.setattr(mf, "http_get", FakeHttp("Deep snow mapping"))
    a = team["agent"]
    r = team["author"].post(
        f"{P}/papers", headers=a, json={"title": "Deep Snow Mapping", "doi": "10.1/x"}
    )
    pid = r.json()["id"]
    assert team["author"].get(f"{P}/papers/lookup-states", params={"ids": pid}).json() == {
        pid: "found"
    }
    # a real DOI with another title: not found
    r = team["author"].post(
        f"{P}/papers", headers=a, json={"title": "Invented title", "doi": "10.1/y"}
    )
    pid = r.json()["id"]
    assert team["author"].get(f"{P}/papers/lookup-states", params={"ids": pid}).json() == {
        pid: "not_found"
    }
    # the check card of a result citing it says so
    res = (
        team["author"]
        .post(
            f"{P}/findings",
            json={
                "title": "As shown before",
                "evidence": [f"paper:{pid}", f"run:{team['run']['id']}"],
            },
        )
        .json()
    )
    card = team["other"].get(f"{P}/findings/{res['id']}/check-card").json()
    assert card["papers"][0]["text"] == "Not found: a person must confirm"


def test_mcp_tools(team, db) -> None:
    tok = team["agent"].token
    ref = f"result:{team['result']['id']}"
    out = run_tool("get_trust", tok, project="lab", refs=[ref, f"run:{team['run']['id']}"])
    assert out["trust"][ref]["label"] == "Not checked"
    out = run_tool("review_result", tok, project="lab", result=ref)
    assert out["trust"]["state"] == "unchecked" and out["can_check"] is False
    assert any(n["verdict"] == "mismatch" for n in out["numbers"])
    assert "request_check" in out["why_not"]
    # published: amend needs a reason
    with pytest.raises(CairnToolError, match="reason"):
        run_tool("amend_result", tok, project="lab", result=ref, title="New claim")
    out = run_tool("amend_result", tok, project="lab", result=ref, title="New claim", reason="typo")
    assert out["claim"] == "New claim" and out["changed"] is True
    # a log-only token: only its own drafts
    log = team["log"].token
    with pytest.raises(CairnToolError, match="own draft"):
        run_tool("amend_result", log, project="lab", result=ref, body="x", reason="y")
    mine = run_tool(
        "share_result",
        log,
        project="lab",
        title="Draft by logger",
        evidence=[f"run:{team['run']['id']}"],
    )
    out = run_tool(
        "amend_result", log, project="lab", result=f"result:{mine['id']}", outcome="negative"
    )
    assert out["outcome"] == "negative" and out["trust"]["state"] == "agent"
    with pytest.raises(CairnToolError, match="publishes"):
        run_tool(
            "amend_result", log, project="lab", result=f"result:{mine['id']}", status="published"
        )


def test_briefing_trust_helper(team, db, monkeypatch) -> None:
    _check(team)
    team["author"].patch(_url(team), json={"title": "UNet is fine", "amend_reason": "x"})
    a = team["agent"]
    team["author"].post(
        f"{P}/findings",
        headers=a,
        json={"title": "Agent claim", "evidence": [f"run:{team['run']['id']}"]},
    )
    monkeypatch.setattr(mf, "http_get", FakeHttp(None))
    team["author"].post(f"{P}/papers", headers=a, json={"title": "Ghost paper", "doi": "10.9/g"})
    out = trust.briefing_trust(db, team["p"], team["tom"].id, a.agent_id)
    assert out["needs_new_check"][0]["reason"] == trust.REASON_EDITED
    assert out["not_reviewed"] == 1
    assert out["papers_not_found"][0]["title"] == "Ghost paper"
