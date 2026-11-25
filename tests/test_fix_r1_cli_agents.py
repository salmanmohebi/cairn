"""Round-1 fixes (functional plan 2026-11-24, checklist 8, 13/44, 21, 30, 39, 41, 42).

- `python -m cairn.cli` has every command (step start/finish, result add).
- A log-token agent can say from the CLI that it finished a task (`cairn task done` falls back
  to the agent state; `cairn task state`), like MCP update_task(state=...).
- An unknown tool set (?tools=cor) gives the small core set and says so, never all tools.
- Two agent windows with one token: each window's MCP writes and wrap-up go to its own card
  (X-Cairn-Window from `cairn agent headers` and `cairn hook`).
- The Stop hook does not block for "no wrap-up" alone; it blocks for a step left running, also
  one started in a later reply.
- `cairn run --save` checks the file type before it uploads or queues a file; `cairn sync` moves a
  refused file aside and goes on.
- A run from `cairn run` has a heartbeat from the start, so a SIGKILL before the first heartbeat
  is "Lost?" after 30 minutes; MCP get_entity says the run is lost.
"""

# ruff: noqa: F811 - the fixtures imported from the CLI and hook tests are used as arguments
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select, update

from cairn import agent_sessions as sessions
from cairn import cli, cli_agent, mcp_server
from cairn.db import utcnow
from cairn.mcp_server import run_tool
from cairn.models.log import Run
from cairn.models.tasks import Task
from cairn.outbox import Outbox, Record

SRC = Path(__file__).resolve().parents[1] / "src"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}

# fixtures and helpers of the CLI and hook tests (fixtures only: no test functions)
from test_agent_hooks import home, lab, runner, setup_agent  # noqa: E402, F401
from test_agent_hooks import hook as run_hook  # noqa: E402
from test_cli_daily import invoke as daily_invoke  # noqa: E402
from test_cli_daily import login as daily_login  # noqa: E402
from test_cli_daily import rec, team  # noqa: E402, F401

# --------------------------------------------------------------------------- python -m cairn.cli


@pytest.mark.parametrize(
    ("group", "names"), [("step", ("log", "start", "finish")), ("result", ("review", "add"))]
)
def test_python_m_cairn_cli_has_the_daily_subcommands(group, names, tmp_path):
    env = {**os.environ, "PYTHONPATH": str(SRC), "CAIRN_CONFIG": str(tmp_path / "c.toml")}
    p = subprocess.run(
        [sys.executable, "-m", "cairn.cli", group, "--help"],
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
        timeout=60,
    )
    assert p.returncode == 0, p.stderr
    for name in names:
        assert f" {name} " in p.stdout, p.stdout
    p = subprocess.run(
        [sys.executable, "-m", "cairn.cli", "step", "start", "--help"],
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
        timeout=60,
    )
    assert p.returncode == 0 and "No such command" not in p.stdout + p.stderr


# --------------------------------------------------------------------------- task done, log token


def test_log_token_task_done_records_the_state(team, rec, db):
    daily_login(team["log"])
    out = json.loads(daily_invoke("task", "add", "Check the tiles", "--json").stdout)
    number = str(out["number"])
    daily_invoke("task", "claim", number)
    res = daily_invoke("task", "done", number, "-m", "All 12 tiles checked")
    assert "you finished task" in res.output and "a person moves it" in res.output
    db.rollback()
    task = db.scalar(select(Task).where(Task.number == int(number)))
    assert task.status == "doing"  # a log token never moves it
    from cairn.models import Event

    ev = db.scalar(
        select(Event).where(Event.kind == "task.agent_state", Event.entity_id == task.id)
    )
    assert ev is not None and ev.payload["state"] == "done"
    assert ev.payload.get("note") == "All 12 tiles checked"
    # the direct twin of update_task(state=...)
    res = daily_invoke("task", "state", number, "waiting", "-m", "Which year?")
    assert f"Task #{number}" in res.output
    daily_invoke("task", "state", number, "sleeping", code=1)


def test_full_token_task_done_still_moves_the_task(team, rec, db):
    daily_login(team["agent"])
    out = json.loads(daily_invoke("task", "add", "Clip masks", "--json").stdout)
    daily_invoke("task", "claim", str(out["number"]))
    res = daily_invoke("task", "done", str(out["number"]))
    assert "Done: task" in res.output
    db.rollback()
    assert db.scalar(select(Task.status).where(Task.number == out["number"])) == "done"


# --------------------------------------------------------------------------- toolsets


def test_unknown_toolset_gives_core_and_says_so(client, make_user, make_project, make_agent_token):
    ann = make_user("ann@example.org", "Ann")
    make_project(ann, slug="lab")
    tok = make_agent_token(ann)
    assert mcp_server.parse_toolsets("cor") == ("core",)
    assert mcp_server.parse_toolsets("cor,review") == ("review",)
    assert mcp_server.unknown_toolsets("cor, review,all") == ("cor",)

    def tools(q: str) -> list[str]:
        r = client.post(
            f"/mcp{q}",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={**MCP_HEADERS, **tok},
        )
        return [t["name"] for t in r.json()["result"]["tools"]]

    assert sorted(tools("?tools=cor")) == sorted(tools("?tools=core"))
    assert len(tools("?tools=cor")) < len(tools(""))
    r = client.post(
        "/mcp?tools=cor",
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "briefing", "arguments": {"project": "lab"}},
        },
        headers={**MCP_HEADERS, **tok},
    )
    line = r.json()["result"]["structuredContent"]["tools"]
    assert 'Unknown tool set "cor"' in line and "Tools: core (" in line


# --------------------------------------------------------------------------- two windows


def _mcp_call(client, tok, name: str, args: dict, window: str) -> dict:
    r = client.post(
        "/mcp?tools=core",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": args},
        },
        headers={**MCP_HEADERS, **tok, "X-Cairn-Window": window},
    )
    body = r.json()
    assert "error" not in body and not body["result"].get("isError"), body
    return body["result"]["structuredContent"]


def test_two_windows_mcp_writes_and_wrap_up_go_to_their_own_card(client, lab, make_agent_token, db):
    tok = make_agent_token(lab["ann"])
    sessions._BOUND_WINDOW.clear()
    # each window's SessionStart hook: REST briefing with its key and its window id
    for w in ("A", "B"):
        r = client.get(
            "/api/projects/lab/briefing",
            params={"session": f"claude-{w}", "detail": "short", "format": "text"},
            headers={**tok, "X-Cairn-Window": f"win{w}"},
        )
        assert r.status_code == 200, r.text
    # both windows work at once: MCP (no session key, only the window id) and the CLI
    for w in ("A", "B"):
        _mcp_call(client, tok, "log_step", {"project": "lab", "title": f"mcp {w}", "why": "x",
                                            "outcome": "y"}, f"win{w}")  # fmt: skip
        r = client.post(
            "/api/projects/lab/steps",
            json={"title": f"cli {w}", "why": "x", "status": "done"},
            headers={**tok, "X-Cairn-Session": f"claude-{w}"},
        )
        assert r.status_code == 201, r.text
    # window A ends: its wrap-up (no session argument) closes A, not B
    _mcp_call(client, tok, "wrap_up_session", {"project": "lab", "note": "A is done."}, "winA")
    db.rollback()
    rows = {
        r.client_key: r
        for r in db.scalars(
            select(sessions.AgentSession).where(sessions.AgentSession.project_id == lab["p"].id)
        )
    }
    assert sorted(rows) == ["claude-A", "claude-B"]
    assert rows["claude-A"].note == "A is done." and not rows["claude-B"].note
    for w in ("A", "B"):
        titles = {
            ev.summary for ev in sessions.session_events(db, lab["p"].id, rows[f"claude-{w}"])
        }
        assert any(f"mcp {w}" in t for t in titles) and any(f"cli {w}" in t for t in titles)
        other = "B" if w == "A" else "A"
        assert not any(f"mcp {other}" in t or f"cli {other}" in t for t in titles), titles


def test_a_call_without_window_keeps_the_old_binding(lab, make_agent_token, db):
    """No window id (an old helper): the newest briefing(session=) still binds the agent."""
    tok = make_agent_token(lab["ann"])
    run_tool("briefing", tok.token, project="lab", session="claude-solo")
    run_tool("log_step", tok.token, project="lab", title="solo", why="x", outcome="y")
    db.rollback()
    keys = [
        r.client_key
        for r in db.scalars(
            select(sessions.AgentSession).where(sessions.AgentSession.project_id == lab["p"].id)
        )
    ]
    assert keys == ["claude-solo"]


def test_window_id_is_the_nearest_non_shell_parent(monkeypatch):
    monkeypatch.delenv("CAIRN_WINDOW", raising=False)
    table = {
        50: (40, "Wed Nov 25 10:00:03 2026", "/usr/bin/python3.12"),  # cairn itself
        40: (30, "Wed Nov 25 10:00:02 2026", "/bin/sh"),
        30: (20, "Wed Nov 25 09:00:00 2026", "/opt/claude/native-binary/claude"),
        20: (1, "Wed Nov 25 08:00:00 2026", "-zsh"),
        51: (41, "Wed Nov 25 10:00:05 2026", "/usr/bin/python3.12"),  # the headers helper
        41: (30, "Wed Nov 25 10:00:04 2026", "/bin/bash"),
        60: (61, "Wed Nov 25 10:01:00 2026", "python"),  # another window
        61: (31, "Wed Nov 25 10:01:00 2026", "sh"),
        31: (20, "Wed Nov 25 09:30:00 2026", "/opt/claude/native-binary/claude"),
    }
    a1 = cli_agent.window_id(table, pid=50)
    a2 = cli_agent.window_id(table, pid=51)
    b = cli_agent.window_id(table, pid=60)
    assert a1 and a1 == a2 and b and b != a1
    monkeypatch.setenv("CAIRN_WINDOW", "w-test")
    assert cli_agent.window_id(table, pid=50) == "w-test"


def test_headers_helper_and_hook_send_the_window(runner, lab, monkeypatch):
    from test_agent_hooks import invoke as hooks_invoke

    setup_agent(runner, lab)
    monkeypatch.setenv("CAIRN_WINDOW", "w-one")
    out = json.loads(hooks_invoke(runner, "agent", "headers", "--project", "lab").stdout)
    assert out["Authorization"].startswith("Bearer cairn_") and out["X-Cairn-Window"] == "w-one"
    assert "X-Cairn-Session" not in out
    out = json.loads(
        hooks_invoke(
            runner, "agent", "headers", "--project", "lab", env={"CAIRN_SESSION": "claude-x"}
        ).stdout
    )
    assert out["X-Cairn-Session"] == "claude-x"
    conn = cli_agent._hook_api("lab", None, "claude-k")
    assert conn is not None and conn[0].client.headers["X-Cairn-Window"] == "w-one"


# --------------------------------------------------------------------------- Stop hook (41)


def test_stop_hook_does_not_block_for_no_wrap_up_only_but_for_a_later_step(runner, lab):
    tok = setup_agent(runner, lab)
    run_tool("briefing", tok, project="lab", session="claude-t1")
    run_tool("log_step", tok, project="lab", title="Looked at the data", why="x", outcome="y")
    # reply 1 ends: nothing runs, no wrap-up yet -> no block (Stop runs after every reply)
    assert run_hook(runner, "stop", {"session_id": "t1"}).output.strip() == ""
    # reply 2 starts a long step -> the Stop after it blocks, once
    run_tool("start_step", tok, project="lab", title="Train for 6 hours", why="baseline")
    out = json.loads(run_hook(runner, "stop", {"session_id": "t1"}).output)
    assert out["decision"] == "block" and "still running" in out["reason"]
    assert run_hook(runner, "stop", {"session_id": "t1"}).output.strip() == ""
    # a second step left running later blocks again
    run_tool("start_step", tok, project="lab", title="Eval", why="x")
    out = json.loads(run_hook(runner, "stop", {"session_id": "t1"}).output)
    assert out["decision"] == "block"


# --------------------------------------------------------------------------- --save offline (30)


def test_save_skips_a_refused_file_before_queueing(tmp_path, monkeypatch):
    calls: list[str] = []

    class FakeApi:
        queued = 0

        def upload(self, path, name, data, **kw):
            calls.append(name)
            self.queued += 1

    (tmp_path / "tool.exe").write_bytes(b"MZ\x00\x01")
    (tmp_path / "fake.parquet").write_bytes(b"not parquet")
    (tmp_path / "fig.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 20)
    (tmp_path / "loss.csv").write_text("step,loss\n1,0.5\n")
    n = cli.save_run_files(FakeApi(), "demo", "local:x", tmp_path, ["*"])
    assert n == 2 and sorted(calls) == ["fig.png", "loss.csv"]


def test_sync_moves_a_refused_upload_aside_and_goes_on(tmp_path):
    box = Outbox("demo", tmp_path / "ob")
    box.add("POST", "/api/projects/demo/runs/R1/attachments", None, server="http://s",
            upload={"name": "tool.exe", "data": b"MZ"})  # fmt: skip
    box.add("POST", "/api/projects/demo/runs", {"name": "later run"}, "k1", server="http://s")
    sent: list[str] = []

    class Refused(Exception):
        status = 415

    def send(record: Record, body, upload):
        if upload is not None:
            raise Refused("415: This file type is not allowed.")
        sent.append(record.path)
        return {"id": "R2"}

    res = box.replay(send, server="http://s")
    assert res.ok and res.parked == 1 and sent == ["/api/projects/demo/runs"]
    assert box.count() == 0 and len(list((box.dir / "failed").glob("*.json"))) == 1
    assert (box.dir / "failed").glob("*.blob")


# --------------------------------------------------------------------------- lost runs (21)


def test_cairn_run_create_says_it_sends_heartbeats(monkeypatch):
    seen: dict = {}

    class FakeApi:
        url = "http://s"

        def post(self, path, json=None):
            seen.update(json)
            return {"id": "r1", "status": "running"}

    cli._start_run(FakeApi(), "demo", "n", "why", "", [], "2026-11-25T10:00:00+00:00")
    assert seen["heartbeat_at"] == "2026-11-25T10:00:00+00:00"


def test_run_killed_before_the_first_heartbeat_is_lost_after_30_min(
    client, db, make_user, make_project, make_agent_token
):
    ann = make_user("ann@example.org", "Ann")
    make_project(ann, slug="lab")
    tok = make_agent_token(ann)
    r = client.post(
        "/api/projects/lab/runs",
        json={"name": "killed", "status": "running", "heartbeat_at": "2000-01-01T00:00:00Z"},
        headers=tok,
    )
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    db.rollback()
    hb = db.scalar(select(Run.heartbeat_at).where(Run.id == rid))
    assert hb is not None and hb.year > 2000  # the server's clock for a live create
    # nothing for 35 minutes (SIGKILL before the first heartbeat)
    past = utcnow() - timedelta(minutes=35)
    db.execute(
        update(Run)
        .where(Run.id == rid)
        .values(heartbeat_at=past, started_at=past, created_at=past, updated_at=past)
    )
    db.commit()
    got = client.get(f"/api/projects/lab/runs/{rid}", headers=tok).json()
    assert got["lost"] is True
    ent = run_tool("get_entity", tok.token, project="lab", ref=f"run:{rid}")
    assert ent["lost"] is True and "Lost?" in ent["lost_why"]
    assert ent["fields"]["status"] == "running"  # the stored status stays


def test_get_entity_of_a_live_run_is_not_lost(client, make_user, make_project, make_agent_token):
    ann = make_user("ann@example.org", "Ann")
    make_project(ann, slug="lab")
    tok = make_agent_token(ann)
    r = client.post(
        "/api/projects/lab/runs", json={"name": "alive", "status": "running"}, headers=tok
    )
    ent = run_tool("get_entity", tok.token, project="lab", ref=f"run:{r.json()['id']}")
    assert ent["lost"] is False and "lost_why" not in ent
