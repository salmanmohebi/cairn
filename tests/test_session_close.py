"""Item 6 (functional plan 2026-11-24): session close-out.

check_my_session lists what a session left open; the wrap-up has structured fields that the next
agent of the same person reads in its briefing (`handoff`); a session that ended without a note
gets an automatic one, and a later manual note replaces it.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select, update

from cairn import agent_sessions as sessions
from cairn.db import utcnow
from cairn.mcp_server import CairnToolError, run_tool
from cairn.models import Event, Run


@pytest.fixture
def lab(client, make_user, make_project, make_agent_token, add_member):
    ann = make_user("ann@example.org", "Ann")
    tom = make_user("tom@example.org", "Tom")
    p = make_project(ann, slug="lab", name="Lab")
    add_member(p, tom, "editor")
    tok = make_agent_token(ann)
    return {"ann": ann, "tom": tom, "p": p, "tok": tok.token, "client": client, "headers": tok}


@pytest.fixture(autouse=True)
def _clean_state():
    from cairn import agent_safety

    sessions._LAST_SWEEP.clear()
    sessions._BOUND.clear()
    sessions._FRESH.clear()
    agent_safety.RATE_LIMITER.reset() if hasattr(agent_safety.RATE_LIMITER, "reset") else None
    yield
    sessions._LAST_SWEEP.clear()
    sessions._BOUND.clear()


def call(tok: str, tool: str, **kw):
    return run_tool(tool, tok, project="lab", **kw)


def kinds(out) -> dict[str, dict]:
    return {x["kind"]: x for x in out["items"]}


def test_no_session_yet(lab):
    out = call(lab["tok"], "check_my_session")
    assert out["session"] is None and out["items"] == []


def test_each_loose_end_kind(lab, db):
    tok = lab["tok"]
    step = call(tok, "start_step", title="Train the model", why="baseline")
    run = call(tok, "register_run", name="unet-1", intent="baseline", metrics={"rmse": 0.81})
    call(tok, "share_result", title="A result with no evidence")
    call(
        tok,
        "share_result",
        title="UNet reaches RMSE 0.91",
        evidence=[f"run:{run['id']}"],
    )
    call(tok, "record_decision", title="Use UNet", decision="We use UNet", status="proposed")
    task = call(tok, "create_task", title="Clean the labels")
    call(tok, "claim_task", task=str(task["number"]))
    call(tok, "report_issue", title="Labels shifted by one day", body="seen in March")
    # the run had no update for 20 minutes
    db.execute(
        update(Run)
        .where(Run.id == run["id"])
        .values(updated_at=utcnow() - timedelta(minutes=20), heartbeat_at=None)
    )
    db.commit()

    out = call(tok, "check_my_session")
    k = kinds(out)
    assert set(k) == {
        "step_running",
        "run_running_stale",
        "no_wrap_up",
        "result_no_evidence",
        "result_number_mismatch",
        "decision_proposed_no_links",
        "task_claimed_no_state",
        "issue_no_affects",
    }
    assert k["step_running"]["ref"] == f"step:{step['id']}"
    assert "finish_step" in k["step_running"]["fix"]
    assert "rmse" in k["result_number_mismatch"]["why"].lower()
    # blocking flags
    assert {x["kind"] for x in out["items"] if x["blocking"]} == {
        "step_running",
        "run_running_stale",
        "no_wrap_up",
    }
    assert out["blocking"] == 3
    # blocking first
    assert [x["blocking"] for x in out["items"]] == sorted(
        [x["blocking"] for x in out["items"]], reverse=True
    )


def test_wrap_up_lists_still_open_and_clears_no_wrap_up(lab):
    tok = lab["tok"]
    call(tok, "start_step", title="Long job", why="needed")
    out = call(tok, "wrap_up_session", note="Started the long job.", next=["finish the job"])
    assert [x["kind"] for x in out["still_open"]] == ["step_running"]
    assert out["handoff"]["next"] == ["finish the job"]
    k = kinds(call(tok, "check_my_session"))
    assert "no_wrap_up" not in k and "step_running" in k


def test_structured_fields_round_trip_through_reindex(lab, db):
    tok = lab["tok"]
    call(tok, "log_step", title="Cleaned data", why="labels", outcome="done")
    call(
        tok,
        "wrap_up_session",
        note="Cleaned the data.",
        done=["cleaned labels"],
        open=["step:1 review"],
        check=["dataset:x"],
        next=["train the model", "compare with baseline"],
        for_agent="codex",
    )
    pid = lab["p"].id
    ev = db.scalar(select(Event).where(Event.kind == "session.wrapped_up"))
    assert ev.payload["next"] == ["train the model", "compare with baseline"]
    assert ev.payload["for_agent"] == "codex"
    sessions.reindex(db, pid)
    db.commit()
    items, _ = sessions.list_sessions(db, pid)
    assert items[0]["note"] == "Cleaned the data."
    assert items[0]["wrap_up"]["next"] == ["train the model", "compare with baseline"]
    assert items[0]["wrap_up"]["done"] == ["cleaned labels"]
    assert items[0]["note_auto"] is False


def test_handoff_for_the_same_person_not_for_others(lab, make_agent_token):
    tok = lab["tok"]
    call(tok, "log_step", title="Prepared data", why="for training", outcome="ok")
    call(
        tok,
        "wrap_up_session",
        note="Data ready.",
        next=["train unet", "b", "c", "d"],
        check=["result:9"],
    )
    # the same person's next agent session
    other = make_agent_token(lab["ann"], agent_name="codex", kind="codex").token
    b = call(other, "briefing")
    assert b["handoff"]["next"] == ["train unet", "b", "c"]
    assert b["handoff"]["from"].startswith("claude-code (for Ann)")
    # Tom's agent does not get Ann's handoff
    toms = make_agent_token(lab["tom"], agent_name="tom-bot", kind="custom").token
    assert "handoff" not in call(toms, "briefing")


def test_for_agent_handoff_reaches_that_agent(lab, make_agent_token):
    tok = lab["tok"]
    call(tok, "log_step", title="x", why="y", outcome="z")
    call(tok, "wrap_up_session", note="Over to Tom's bot.", next=["run eval"], for_agent="tom-bot")
    toms = make_agent_token(lab["tom"], agent_name="tom-bot", kind="custom").token
    assert call(toms, "briefing")["handoff"]["next"] == ["run eval"]


def test_newer_wrap_up_replaces_the_handoff(lab):
    tok = lab["tok"]
    call(tok, "log_step", title="a", why="b", outcome="c")
    call(tok, "wrap_up_session", note="first", next=["old"])
    call(tok, "briefing")
    call(tok, "log_step", title="d", why="e", outcome="f")
    call(tok, "wrap_up_session", note="second", next=["new"])
    assert call(tok, "briefing")["handoff"]["next"] == ["new"]


def _age_session(db, sid: str, minutes: int) -> None:
    """Move a session and its events back in time (as if it ended `minutes` ago)."""
    delta = timedelta(minutes=minutes)
    for ev in db.scalars(select(Event)):
        if (ev.payload or {}).get("session") == sid:
            ev.ts = ev.ts - delta
    row = db.get(sessions.AgentSession, sid)
    row.started_at = row.started_at - delta
    row.last_at = row.last_at - delta
    db.commit()


def test_auto_note_after_the_gap_and_manual_note_replaces_it(lab, db):
    tok = lab["tok"]
    call(tok, "start_step", title="Train", why="baseline")
    sid = call(tok, "check_my_session")["session"]
    db.rollback()
    _age_session(db, sid, 40)
    n = sessions.sweep_auto_wrap_ups(db, lab["p"], force=True)
    db.commit()
    assert n == 1
    row = db.get(sessions.AgentSession, sid)
    assert row.note.startswith("Ended without a wrap-up: 1 step")
    assert "Still open: step:" in row.note
    items, _ = sessions.list_sessions(db, lab["p"].id)
    card = next(i for i in items if i["id"] == sid)
    assert card["note_auto"] is True and card["active"] is False
    assert card["wrap_up"]["left_open"][0]["kind"] == "step_running"
    # the session did not get longer
    assert sessions._aware(row.last_at) < utcnow() - timedelta(minutes=30)
    # a second sweep writes nothing
    assert sessions.sweep_auto_wrap_ups(db, lab["p"], force=True) == 0
    # a later manual note replaces the automatic one
    out = call(tok, "wrap_up_session", note="Stopped early: the GPU was busy.", session=sid)
    assert out["session"] == sid
    db.rollback()
    row = db.get(sessions.AgentSession, sid)
    assert row.note == "Stopped early: the GPU was busy."
    items, _ = sessions.list_sessions(db, lab["p"].id)
    assert next(i for i in items if i["id"] == sid)["note_auto"] is False


def test_auto_note_never_replaces_a_manual_note(lab, db):
    tok = lab["tok"]
    call(tok, "log_step", title="a", why="b", outcome="c")
    out = call(tok, "wrap_up_session", note="All done.")
    sid = out["session"]
    db.rollback()
    _age_session(db, sid, 40)
    assert sessions.sweep_auto_wrap_ups(db, lab["p"], force=True) == 0


def test_agent_writes_run_the_sweep(lab, db):
    tok = lab["tok"]
    call(tok, "log_step", title="old work", why="b", outcome="c")
    sid = call(tok, "check_my_session")["session"]
    db.rollback()
    _age_session(db, sid, 45)
    sessions._LAST_SWEEP.clear()  # the first write swept a minute ago (once per 5 minutes)
    call(tok, "briefing")
    call(tok, "log_step", title="new work", why="b", outcome="c")  # a write: the sweep runs
    db.rollback()
    assert db.get(sessions.AgentSession, sid).note.startswith("Ended without a wrap-up")


def test_rest_check_and_wrap_up(lab, login, db):
    c, h = lab["client"], lab["headers"]
    call(lab["tok"], "start_step", title="Train", why="baseline")
    r = c.get("/api/projects/lab/agent-sessions/current/check", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert {x["kind"] for x in body["items"]} >= {"step_running", "no_wrap_up"}
    sid = body["session"]
    # a person reads the same list for the session card
    web = login(c, lab["ann"])
    r = web.get(f"/api/projects/lab/agent-sessions/{sid}/check")
    assert r.status_code == 200 and r.json()["blocking"] == 2
    # auto wrap-up writes the automatic note once
    r = c.post("/api/projects/lab/agent-sessions/current/wrap-up", json={"auto": True}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["auto"] is True and "Ended without a wrap-up" in r.json()["note"]
    r = c.post("/api/projects/lab/agent-sessions/current/wrap-up", json={"auto": True}, headers=h)
    assert r.json()["skipped"] is True
    # a manual wrap-up over REST
    r = c.post(
        "/api/projects/lab/agent-sessions/current/wrap-up",
        json={"note": "Done for today.", "next": ["finish training"]},
        headers=h,
    )
    assert r.status_code == 200, r.text
    assert r.json()["handoff"]["next"] == ["finish training"]


def test_wrap_up_needs_an_agent(lab, make_user_token):
    person = make_user_token(lab["ann"]).token
    with pytest.raises(CairnToolError, match="Only an agent"):
        run_tool("wrap_up_session", person, project="lab", note="x")


def test_check_my_session_refuses_other_sessions(lab, make_agent_token):
    call(lab["tok"], "log_step", title="a", why="b", outcome="c")
    sid = call(lab["tok"], "check_my_session")["session"]
    toms = make_agent_token(lab["tom"], agent_name="tom-bot", kind="custom").token
    with pytest.raises(CairnToolError, match="not yours"):
        call(toms, "check_my_session", session=sid)
