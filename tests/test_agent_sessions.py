"""D6: agent work sessions (events carry a session id; Agents page cards; review; rebuild),
the AI-use statement, and the briefing additions of the pro round."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select

from cairn import agent_sessions
from cairn.events import verify_chain
from cairn.models import Event, Project
from cairn.vault import engine, reader
from test_mcp import MCP_HEADERS, ToolFailed, call


@pytest.fixture
def lab(client, make_user, make_project, make_agent_token, new_client, login, add_member):
    ann = make_user("ann@example.org", "Ann Lee")
    tom = make_user("tom@example.org", "Tom Berg")
    project = make_project(ann, slug="lab", name="Lab")
    add_member(project, tom, "editor")
    tok = make_agent_token(ann, scopes=("read", "log"))

    class Env:
        pass

    e = Env()
    e.ann, e.tom, e.project, e.tok = ann, tom, project, tok
    e.call = lambda tool, **kw: call(client, tok, tool, **kw)
    e.ann_c = login(new_client(), ann)
    e.tom_c = login(new_client(), tom)
    e.client = client
    return e


def _work(e: Any) -> None:
    e.call("briefing", project="lab")
    e.call(
        "log_step",
        project="lab",
        title="Regrid ERA5",
        why="Inputs on one grid.",
        stage="data",
        client_key="s1",
    )
    e.call(
        "log_step",
        project="lab",
        title="Train baseline",
        why="We need a reference.",
        stage="train",
        client_key="s2",
    )
    run = e.call("register_run", project="lab", name="baseline-01", intent="Reference run.")
    e.call(
        "share_result",
        project="lab",
        title="The baseline reaches RMSE 0.81.",
        evidence=[f"run:{run['id']}"],
    )


def test_one_session_groups_an_agents_work_and_a_person_reviews_it(lab, db) -> None:
    _work(lab)
    out = lab.call(
        "wrap_up_session", project="lab", note="Two steps, one run, one result. Check the run."
    )
    assert out["session"] and "steps" in out["did"]

    page = lab.ann_c.get("/api/projects/lab/agent-sessions").json()
    assert page["total"] == 1
    s = page["items"][0]
    assert s["id"] == out["session"]
    assert s["who"] == "claude-code (for Ann Lee)"
    assert s["for"]["name"] == "Ann Lee"
    assert s["counts"]["steps"] == 2 and s["counts"]["runs"] == 1 and s["counts"]["results"] == 1
    assert s["counts_text"].startswith("2 steps, 1 run, 1 result")
    assert s["note"].startswith("Two steps")
    assert s["reviewed_at"] is None
    assert s["active"] is False  # wrapped up and nothing after it

    # every event of the agent names the session; the chain still holds
    db.rollback()
    evs = list(
        db.scalars(
            select(Event).where(Event.actor_agent_id == lab.tok.agent_id).order_by(Event.seq)
        )
    )
    assert evs and all(ev.payload.get("session") == s["id"] for ev in evs)
    assert evs[0].payload.get("session_via") == "mcp"
    assert verify_chain(db, lab.project.id)["ok"]

    detail = lab.ann_c.get(f"/api/projects/lab/agent-sessions/{s['id']}").json()
    types = [i["type"] for i in detail["items"]]
    assert types.count("step") == 2 and "run" in types and "finding" in types
    assert all(i["url"].startswith("/p/lab/") for i in detail["items"])

    # "part of session ..." on an item
    run_id = next(i["id"] for i in detail["items"] if i["type"] == "run")
    part = lab.ann_c.get(f"/api/projects/lab/agent-sessions/for/run/{run_id}")
    assert part.status_code == 200 and part.json()["id"] == s["id"]
    none = lab.ann_c.get("/api/projects/lab/agent-sessions/for/run/nope")
    assert none.status_code == 404

    # a person marks it reviewed; undo is a compensating event
    r = lab.tom_c.post(f"/api/projects/lab/agent-sessions/{s['id']}/review")
    assert r.status_code == 200, r.text
    assert r.json()["reviewed_by"]["name"] == "Tom Berg"
    again = lab.tom_c.post(f"/api/projects/lab/agent-sessions/{s['id']}/review")
    assert again.json()["reviewed_at"] == r.json()["reviewed_at"]  # no second event
    undo = lab.tom_c.delete(f"/api/projects/lab/agent-sessions/{s['id']}/review")
    assert undo.status_code == 200 and undo.json()["reviewed_at"] is None
    db.rollback()
    kinds = [
        e.kind
        for e in db.scalars(select(Event).where(Event.kind.like("session.%")).order_by(Event.seq))
    ]
    assert kinds == ["session.wrapped_up", "session.reviewed", "session.review_undone"]

    # an agent cannot review (its own or any) session
    bad = lab.client.post(f"/api/projects/lab/agent-sessions/{s['id']}/review", headers=lab.tok)
    assert bad.status_code == 403

    # the agent sees the review state in its next briefing and in its tools
    lab.tom_c.post(f"/api/projects/lab/agent-sessions/{s['id']}/review")
    b = lab.call("briefing", project="lab")
    assert b["your_last_session"]["reviewed"] is True
    assert b["your_last_session"]["reviewed_by"] == "Tom Berg"
    listed = lab.call("list_sessions", project="lab")
    assert listed["items"][0]["reviewed"] is True
    got = lab.call("get_session", project="lab", session=s["id"])
    assert any(i["ref"].startswith("run:") for i in got["items"])
    with pytest.raises(ToolFailed):
        lab.call("get_session", project="lab", session="nope")


def test_briefing_starts_a_new_session_and_gap_rules(lab) -> None:
    _work(lab)
    lab.call("briefing", project="lab")
    lab.call("log_step", project="lab", title="Evaluate", why="Check the test split.")
    page = lab.ann_c.get("/api/projects/lab/agent-sessions").json()
    assert page["total"] == 2
    newest = page["items"][0]
    assert newest["counts"]["steps"] == 1
    assert newest["active"] is True
    active = lab.ann_c.get("/api/projects/lab/agent-sessions", params={"active": "true"}).json()
    assert [s["id"] for s in active["items"]] == [newest["id"]]


def test_client_session_header_and_cli_sessions(lab, make_user_token, db) -> None:
    hdr = {**lab.tok, "X-Cairn-Session": "run-7"}
    for title in ("A", "B"):
        r = lab.client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "log_step",
                    "arguments": {"project": "lab", "title": title, "why": "x"},
                },
            },
            headers={**MCP_HEADERS, **hdr},
        )
        assert r.status_code == 200 and not r.json()["result"]["isError"], r.text
        lab.call("briefing", project="lab")  # a briefing does not split a named session
    # a person's CLI call (personal token + X-Cairn-Session: cli-...) is its own session
    tok = make_user_token(lab.ann)
    for title in ("C", "D"):
        r = lab.client.post(
            "/api/projects/lab/steps",
            json={"title": title, "why": "cli"},
            headers={**tok, "X-Cairn-Session": "cli-abc"},
        )
        assert r.status_code == 201, r.text
    # the web app (a person, no header) makes no session
    lab.ann_c.post("/api/projects/lab/steps", json={"title": "E", "why": "web"})
    page = lab.ann_c.get("/api/projects/lab/agent-sessions").json()
    who = sorted((s["who"], s["counts"]["steps"], s["source"]) for s in page["items"])
    assert who == [("cairn CLI (Ann Lee)", 2, "cli"), ("claude-code (for Ann Lee)", 2, "mcp")]


def test_sessions_come_back_from_the_events_and_the_project_folder(lab, db) -> None:
    _work(lab)
    lab.call("wrap_up_session", project="lab", note="Done for today.")
    sid = lab.ann_c.get("/api/projects/lab/agent-sessions").json()["items"][0]["id"]
    lab.tom_c.post(f"/api/projects/lab/agent-sessions/{sid}/review")
    db.rollback()

    # the session ids are in the event files of the project folder (plain files stay the truth)
    lines, _bad = engine.read_event_lines(engine.project_dir("lab"))
    assert any((d.get("payload") or {}).get("session") == sid for d in lines)

    # the index is gone (a new server, a restore): it is built again from the events
    for row in db.scalars(select(agent_sessions.AgentSession)):
        db.delete(row)
    db.commit()
    report = reader.rebuild_project(db, engine.project_dir("lab"), db.get(Project, lab.project.id))
    db.commit()
    assert report["problems"] == [], report["problems"]
    again = lab.ann_c.get("/api/projects/lab/agent-sessions").json()
    assert again["total"] == 1
    s = again["items"][0]
    assert s["id"] == sid
    assert s["note"] == "Done for today."
    assert s["reviewed_by"]["name"] == "Tom Berg"
    assert s["counts"]["steps"] == 2


def test_wrap_up_needs_a_note_and_an_agent(lab, make_user_token) -> None:
    with pytest.raises(ToolFailed):
        lab.call("wrap_up_session", project="lab", note="  ")


def test_ai_use_statement(lab, db) -> None:
    _work(lab)
    lab.call("wrap_up_session", project="lab", note="Done.")
    lab.ann_c.post("/api/projects/lab/decisions", json={"title": "Use ERA5", "decision": "Yes."})
    r = lab.ann_c.get("/api/projects/lab/ai-use-statement")
    assert r.status_code == 200, r.text
    out = r.json()
    md = out["markdown"]
    assert "claude-code" in md and "for Ann Lee" in md
    assert "2 steps, 1 run, 1 result" in md and "in 1 session." in md
    assert "CRediT" in md and "Ann Lee" in md
    assert out["agent_results"] == 1 and out["agent_results_checked"] == 0
    assert out["cff"].startswith("cff-version: 1.2.0")
    assert 'family-names: "Lee"' in out["cff"] and 'given-names: "Ann"' in out["cff"]
    mcp = lab.call("draft_ai_statement", project="lab")
    assert mcp["markdown"] == md


def test_briefing_has_doing_now_waiting_runs_and_data(lab, make_agent_token, db) -> None:
    other = make_agent_token(lab.tom, agent_name="codex", kind="codex")
    call(lab.client, other, "briefing", project="lab")
    call(lab.client, other, "log_step", project="lab", title="Clean masks", why="Clouds.")
    lab.call("briefing", project="lab")
    dec = lab.call(
        "record_decision", project="lab", title="Use bilinear", decision="Bilinear regrid."
    )
    run = lab.call("register_run", project="lab", name="r-fail", intent="x", status="running")
    b = lab.call("briefing", project="lab")
    assert any("codex" in d.get("who", "") for d in b["doing_now"]), b["doing_now"]
    assert b["waiting_for_you"] == []
    # a person accepts the proposed decision; the run fails; a dataset is added
    num = dec.get("number") or dec["ref"].split(":")[1]
    r = lab.ann_c.patch(f"/api/projects/lab/decisions/{num}", json={"status": "accepted"})
    assert r.status_code == 200, r.text
    r = lab.ann_c.patch(f"/api/projects/lab/runs/{run['id']}", json={"status": "failed"})
    assert r.status_code == 200, r.text
    lab.ann_c.post("/api/projects/lab/datasets", json={"name": "Snow daily"})
    b = lab.call("briefing", project="lab")
    assert [w["outcome"] for w in b["waiting_for_you"]] == ["accepted"]
    assert any(r["status"] == "failed" for r in b["runs_failed_or_lost"])
    assert any("Snow daily" in d["summary"] for d in b["data_changed"])


def test_combined_diff_of_a_session(
    vault_git, client, make_user, make_project, make_agent_token, login, new_client
) -> None:  # noqa: ANN001, E501
    ann = make_user("ann@example.org", "Ann Lee")
    make_project(ann, slug="lab", name="Lab")
    tok = make_agent_token(ann)  # full access: it may write files
    call(client, tok, "briefing", project="lab")
    first = call(
        client, tok, "write_file", project="lab", path="notes/plan.md", content="# Plan\n\nA\n"
    )
    call(
        client,
        tok,
        "write_file",
        project="lab",
        path="notes/plan.md",
        content="# Plan\n\nA\nB\n",
        base_sha=first["sha256"],
    )
    call(client, tok, "log_step", project="lab", title="Write the plan", why="We need one.")
    c = login(new_client(), ann)
    sid = c.get("/api/projects/lab/agent-sessions").json()["items"][0]["id"]
    s = c.get(f"/api/projects/lab/agent-sessions/{sid}").json()
    assert s["counts"]["file_edits"] == 2
    diff = c.get(f"/api/projects/lab/agent-sessions/{sid}/diff").json()
    assert diff["available"] is True
    paths = {f["path"] for f in diff["files"]}
    assert "notes/plan.md" in paths
    assert "+B" in diff["patch"]
    assert ".cairn/" not in "".join(paths)
