"""Fixes from the pro-round review: one trust signal, the evidence rule on every path, honest
agent states and words, sessions, the AI-use counts, seeds from the CLI and more."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.mcp_server import run_tool
from cairn.models import Event
from cairn.models.log import Finding

P = "/api/projects/lab"


@pytest.fixture
def team(db, client, new_client, login, make_user, make_project, add_member, make_agent_token):
    ana = make_user("ana@example.org", "Ana Berg")
    tom = make_user("tom@example.org", "Tom Lee")
    p = make_project(ana, "private", slug="lab")
    add_member(p, tom, "editor")
    login(client, ana)
    ds = client.post(f"{P}/datasets", json={"name": "ERA5", "version": "v3"}).json()
    run = client.post(
        f"{P}/runs",
        json={"name": "unet", "inputs": [f"dataset:{ds['id']}"], "metrics": {"test_rmse": 0.181}},
    ).json()
    result = client.post(
        f"{P}/findings",
        json={
            "title": "UNet reaches RMSE 0.181",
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
        "agent": make_agent_token(ana),
    }


# --------------------------------------------------------------------------- trust


def test_a_text_edit_of_a_result_does_not_make_its_runs_need_a_check(team) -> None:
    rid = team["result"]["id"]
    r = team["other"].patch(f"{P}/findings/{rid}", json={"status": "checked", "check_note": "ok"})
    assert r.status_code == 200, r.text
    r = team["author"].patch(f"{P}/findings/{rid}", json={"body": "Only in the Alps, 2021."})
    assert r.json()["trust"]["state"] == "needs_check"
    chips = (
        team["author"]
        .get(f"{P}/findings/trust", params={"refs": f"run:{team['run']['id']}"})
        .json()
    )
    run_chip = chips[f"run:{team['run']['id']}"]
    assert run_chip["state"] == "checked" and run_chip["label"] == "Checked by Tom Lee"


def test_the_share_view_gives_the_trust_chip_not_the_raw_status(team, client) -> None:
    rid = team["result"]["id"]
    team["other"].patch(f"{P}/findings/{rid}", json={"status": "checked", "check_note": "ok"})
    team["author"].patch(f"{P}/findings/{rid}", json={"body": "Edited after the check."})
    share = (
        team["author"]
        .post(f"{P}/shares", json={"target": {"kind": "entity", "refs": [f"finding:{rid}"]}})
        .json()
    )
    token = share["url"].rstrip("/").split("/")[-1]
    view = client.get(f"/api/share/{token}").json()
    item = next(i for i in view["items"] if i["type"] == "finding")
    assert item["trust"]["state"] == "needs_check"
    assert item["trust"]["label"].startswith("Needs a new check")
    one = client.get(f"/api/share/{token}/items/finding/{rid}").json()
    labels = {f["label"]: f["value"] for f in one["fields"]}
    assert "Status" not in labels and labels["Trust"].startswith("Needs a new check")
    # the evidence an outside reviewer needs to judge the claim
    assert "unet" in one["markdown"] and "test_rmse" in one["markdown"]


# --------------------------------------------------------------------------- evidence rule


def test_a_result_without_evidence_cannot_be_shared_from_waiting_or_published(team, db) -> None:
    agent = team["agent"]
    out = run_tool(
        "share_result", agent.token, project="lab", title="Claim with no evidence", body="x"
    )
    fid = str(out.get("id") or out["ref"]).split(":")[-1]
    f = db.get(Finding, fid)
    assert f.status == "draft"
    waiting = team["author"].get(f"{P}/waiting").json()["items"]
    item = next(i for i in waiting if i["ref"] == f"finding:{fid}")
    assert [a["key"] for a in item["actions"]] == ["discard"]
    r = team["author"].post(f"{P}/waiting/act", json={"ref": f"finding:{fid}", "action": "share"})
    assert r.status_code == 422
    r = team["author"].patch(f"{P}/findings/{fid}", json={"status": "published"})
    assert r.status_code == 422
    db.expire_all()
    assert db.get(Finding, fid).status == "draft"


# --------------------------------------------------------------------------- agent sessions


def _mcp(client, tok, tool: str, **kw):
    from test_mcp import call

    return call(client, tok, tool, **kw)


def test_cli_calls_join_the_agents_session_and_a_wrap_up_ends_it(team, client, db) -> None:
    tok = team["agent"]
    _mcp(client, tok, "briefing", project="lab")
    _mcp(client, tok, "log_step", project="lab", title="Plan", why="x")
    # three `cairn run` processes with the agent's token: each has its own cli- key
    for i in range(3):
        r = client.post(
            f"{P}/runs",
            json={"name": f"lstm-s{i}", "config": {"seed": i}},
            headers={**tok, "X-Cairn-Session": f"cli-proc{i}"},
        )
        assert r.status_code == 201, r.text
    page = team["author"].get(f"{P}/agent-sessions").json()
    assert page["total"] == 1
    assert page["items"][0]["counts"]["runs"] == 3 and page["items"][0]["counts"]["steps"] == 1
    _mcp(client, tok, "wrap_up_session", project="lab", note="Ran 3 seeds. Check run lstm-s1.")
    _mcp(client, tok, "wrap_up_session", project="lab", note="Ran 3 seeds; check lstm-s2.")
    # a write after the wrap-up starts a new session: the reviewed note stays true
    _mcp(client, tok, "log_step", project="lab", title="Drop station 12", why="bad data")
    page = team["author"].get(f"{P}/agent-sessions").json()
    assert page["total"] == 2
    new, old = page["items"]
    assert old["note"].startswith("Ran 3 seeds; check") and old["active"] is False
    assert new["counts"]["steps"] == 1 and new["note"] == "" and new["active"] is True
    wrap = db.scalars(select(Event).where(Event.kind == "session.wrapped_up")).all()
    # the Log puts the actor in front: the summary itself does not repeat it
    assert wrap and all(e.summary == "Wrapped up a work session" for e in wrap)


def test_ai_use_statement_counts_items_not_events(team, client) -> None:
    tok = team["agent"]
    run_ids = []
    for i in range(2):
        run = client.post(
            f"{P}/runs", json={"name": f"r{i}", "status": "running"}, headers=tok
        ).json()
        run_ids.append(run["id"])
        # more events on the same run: metrics, then done
        client.patch(f"{P}/runs/{run['id']}", json={"metrics": {"rmse": 0.5}}, headers=tok)
        client.patch(f"{P}/runs/{run['id']}", json={"status": "done"}, headers=tok)
    out = team["author"].get(f"{P}/ai-use-statement").json()
    assert "2 runs" in out["markdown"] and "6 runs" not in out["markdown"]


# --------------------------------------------------------------------------- cairn run seeds


def test_cairn_run_records_the_seed_and_runs_fold_by_seed(app, tmp_path, monkeypatch, make_user,
                                                          make_project, make_agent_token, db,
                                                          client, login) -> None:  # fmt: skip
    import sys

    from typer.testing import CliRunner

    from cairn import cli
    from cairn.models.log import Run
    from test_pro_experiments_cli import _repo

    monkeypatch.setenv("CAIRN_CONFIG", str(tmp_path / "cfg" / "config.toml"))
    for var in ("CAIRN_URL", "CAIRN_TOKEN", "CAIRN_PROJECT", "VIRTUAL_ENV"):
        monkeypatch.delenv(var, raising=False)
    from fastapi.testclient import TestClient

    monkeypatch.setattr(cli, "CLIENT_FACTORY", lambda b, h: TestClient(app, base_url=b, headers=h))
    runner = CliRunner()
    owner = make_user("ada@example.org", "Ada Example")
    make_project(owner, slug="demo")
    tok = make_agent_token(owner)
    r = runner.invoke(
        cli.app, ["login", "--url", "http://testserver", "--token", tok.token, "-p", "demo"]
    )
    assert r.exit_code == 0, r.output
    _repo(tmp_path, monkeypatch)
    for i in (1, 2, 3):
        r = runner.invoke(
            cli.app,
            ["run", "--group", "lstm", "--title", f"lstm-s{i}", "--", "env", f"SEED={i}",
             sys.executable, "-c", "print(1)"],
        )  # fmt: skip
        assert r.exit_code == 0, r.output
    r = runner.invoke(
        cli.app,
        ["run", "--group", "gru", "--title", "gru", "--seed", "7", "--config", "lr=0.001",
         "--config", "model=gru", "--", sys.executable, "-c", "print(1)"],
    )  # fmt: skip
    assert r.exit_code == 0, r.output
    runs = {x.name: x for x in db.scalars(select(Run))}
    assert [runs[f"lstm-s{i}"].seed for i in (1, 2, 3)] == [1, 2, 3]
    assert runs["gru"].seed == 7 and runs["gru"].config == {"lr": 0.001, "model": "gru"}
    login(client, owner)
    out = client.get("/api/projects/demo/runs", params={"group": "lstm"}).json()
    groups = {i.get("seed_group") for i in out["items"]}
    assert len(groups) == 1 and None not in groups
    assert cli.seed_from_command(["python", "train.py", "--seed", "4"]) == 4
    assert cli.seed_from_command(["python", "train.py", "seed=5"]) == 5
    assert cli.seed_from_command(["python", "train.py"]) is None


def test_one_run_has_its_trust_chip_like_the_list(team) -> None:
    rid = team["run"]["id"]
    one = team["author"].get(f"{P}/runs/{rid}").json()
    assert one["trust"]["state"] == "unchecked"


def test_a_guest_reads_that_evidence_is_not_shared_not_that_there_is_none(
    team, db, add_member, make_user, login, new_client
) -> None:
    from cairn.models.core import Membership

    gus = make_user("gus@example.org", "Gus")
    add_member(team["p"], gus, "guest")
    m = db.scalar(
        select(Membership).where(
            Membership.project_id == team["p"].id, Membership.user_id == gus.id
        )
    )
    m.scopes = ["results"]
    db.commit()
    guest = login(new_client(), gus)
    out = guest.get(f"{P}/findings/{team['result']['id']}").json()
    assert out["evidence"] == [] and out["hidden_evidence"] == {"run": 1}
    assert "unet" not in str(out)


def test_a_guest_without_the_comment_scope_gets_no_comment_box(
    team, db, add_member, make_user, login, new_client
) -> None:
    from cairn.models.core import Membership

    gus = make_user("gus@example.org", "Gus")
    add_member(team["p"], gus, "guest")
    m = db.scalar(
        select(Membership).where(
            Membership.project_id == team["p"].id, Membership.user_id == gus.id
        )
    )
    m.scopes = ["results"]
    db.commit()
    guest = login(new_client(), gus)
    params = {"target_type": "finding", "target_id": team["result"]["id"]}
    ctx = guest.get(f"{P}/comments/context", params=params)
    assert ctx.status_code == 200, ctx.text
    assert ctx.json()["can_comment"] is False
    m.scopes = ["results", "comment"]
    db.commit()
    again = guest.get(f"{P}/comments/context", params=params)
    assert again.json()["can_comment"] is True


# --------------------------------------------------------------------------- agent task states


def test_agent_task_state_names_the_person_and_ends_with_the_session(team, client, db) -> None:
    from datetime import timedelta

    from cairn.db import utcnow

    tok = team["agent"]
    task = team["author"].post(f"{P}/tasks", json={"title": "Train baseline"}).json()
    _mcp(client, tok, "claim_task", project="lab", task=str(task["number"]))
    _mcp(client, tok, "update_task", project="lab", task=str(task["number"]), state="waiting",
         state_note="Which split?")  # fmt: skip
    st = team["author"].get(f"{P}/doing").json()["task_states"][task["id"]]
    # the label names the person; the web says "Waiting for you" only to that person
    assert st["state"] == "waiting" and st["label"] == "Waiting for Ana"
    assert st["person"]["id"] == team["ana"].id
    ev = db.scalars(
        select(Event).where(Event.kind == "task.agent_state").order_by(Event.seq.desc())
    ).first()
    db.rollback()
    assert "you" not in ev.summary.split() and "Is waiting for Ana on task" in ev.summary
    # working, then the agent wraps up its session: no "Agent working" any more
    _mcp(client, tok, "update_task", project="lab", task=str(task["number"]), state="working")
    assert team["author"].get(f"{P}/doing").json()["task_states"][task["id"]]["state"] == "working"
    _mcp(client, tok, "wrap_up_session", project="lab", note="Done for today.")
    states = team["author"].get(f"{P}/doing").json()["task_states"]
    assert states.get(task["id"], {}).get("state") != "working"
    # a "working" state with no sign of life for days is shown as such
    _mcp(client, tok, "update_task", project="lab", task=str(task["number"]), state="working")
    db.rollback()  # a fresh read: the API wrote since this session last read
    last = db.scalars(
        select(Event).where(Event.kind == "task.agent_state").order_by(Event.seq.desc())
    ).first()
    last.ts = utcnow() - timedelta(days=7)
    for w in db.scalars(select(Event).where(Event.kind == "session.wrapped_up")):
        w.ts = utcnow() - timedelta(days=8)  # the wrap-up was before it
    db.commit()
    st = team["author"].get(f"{P}/doing").json()["task_states"][task["id"]]
    assert st["state"] == "quiet" and st["label"] == "No update for 7 days"


def test_an_agent_token_expires_after_90_days_by_default(team) -> None:
    r = team["author"].post("/api/agents", json={"name": "helper", "projects": ["lab"]})
    assert r.status_code in (200, 201), r.text
    exp = r.json()["token"]["expires_at"]
    assert exp is not None
    r = team["author"].post(
        "/api/agents", json={"name": "helper2", "projects": ["lab"], "expires_in_days": None}
    )
    assert r.json()["token"]["expires_at"] is None


def test_similar_items_match_hyphenated_words(team) -> None:
    team["author"].post(f"{P}/ideas", json={"title": "Use degree-day model as baseline"})
    r = team["author"].get(f"{P}/similar", params={"title": "degree day baseline", "kind": "idea"})
    assert r.status_code == 200, r.text
    body = r.json()
    items = body["items"] if isinstance(body, dict) else body
    assert any("degree-day" in i["title"] for i in items)


# --------------------------------------------------------------------------- numbers


def test_the_check_card_compares_numbers_in_the_body_too(team) -> None:
    run = (
        team["author"]
        .post(f"{P}/runs", json={"name": "lstm-s1", "metrics": {"test_rmse": 0.8027}})
        .json()
    )
    f = (
        team["author"]
        .post(
            f"{P}/findings",
            json={
                "title": "GRU beats LSTM by 0.02 test RMSE",
                "body": "GRU test_rmse 0.79 vs LSTM 0.81",
                "evidence": [f"run:{run['id']}"],
            },
        )
        .json()
    )
    card = team["other"].get(f"{P}/findings/{f['id']}/check-card").json()
    verdicts = {n["claim"]: n["verdict"] for n in card["numbers"]}
    assert verdicts.get("0.81") == "mismatch"


def test_doc_check_numbers_sees_a_number_next_to_a_live_value(team) -> None:
    text = "The GRU reaches [[run:gru-s1#test_rmse]] test RMSE; an old number 0.75 nobody logged."
    doc = team["author"].post(f"{P}/docs", json={"title": "Report", "body": text}).json()
    key = doc.get("slug") or doc["id"]
    out = team["author"].get(f"{P}/docs/{key}/check-numbers").json()
    assert any(n["value"] in ("0.75", 0.75) or "0.75" in str(n) for n in out["numbers"])


def test_briefing_lists_open_questions_whose_answer_was_marked(team, client) -> None:
    tok = team["agent"]
    _mcp(client, tok, "briefing", project="lab")
    _mcp(client, tok, "log_step", project="lab", title="Look at gaps", why="x")
    t = (
        team["author"]
        .post(
            f"{P}/threads",
            json={
                "title": "Which split for 2021?",
                "body": "Train or test?",
                "category": "question",
            },
        )
        .json()
    )
    post = team["other"].post(f"{P}/threads/{t['number']}/posts", json={"body": "Test only."})
    assert post.status_code == 201, post.text
    r = team["author"].post(f"{P}/threads/{t['number']}/answer/{post.json()['id']}")
    assert r.status_code == 200, r.text
    out = _mcp(client, tok, "briefing", project="lab")
    qs = out.get("answered_questions") or []
    assert any(q.get("on") == f"thread:{t['number']}" and "Test only" in q["answer"] for q in qs)


def test_follow_up_meeting_skips_its_own_decisions_and_writes_readable_dates(team) -> None:
    m = f"{P}/meetings"
    first = (
        team["author"]
        .post(
            m,
            json={
                "title": "Weekly sync",
                "date": "2026-11-17",
                "attendees": ["Ana Berg"],
                "notes": "## Decisions\n\nDecision: Use the 1 km grid\n",
            },
        )
        .json()
    )
    r = team["author"].post(f"{m}/{first['id']}/extract")
    assert r.status_code == 200, r.text
    new = (
        team["author"]
        .post(m, json={"title": "Weekly sync", "follow_up_of": first["id"], "date": "2026-11-24"})
        .json()
    )
    since = new["notes"].split("Since last time", 1)[1]
    assert "Use the 1 km grid" not in since
    assert "2026-11-17" not in new["notes"]


def test_the_headline_metric_prefers_the_test_split() -> None:
    from cairn.experiments import headline_metric
    from cairn.models.log import Run

    run = Run(name="x", metrics={"test_rmse": 0.8, "mae": 0.5})
    assert headline_metric(run)[0] == "test_rmse"
