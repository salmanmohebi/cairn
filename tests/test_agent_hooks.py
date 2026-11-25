"""Item 5 (functional plan 2026-11-24): `cairn agent setup`, the hooks, the REST briefing and
wrap-up, one session per agent window.

Everything runs against the test app (CliRunner + CLIENT_FACTORY); HOME, the config and the
cache are temp folders, so nothing touches a real ~/.claude, ~/.codex or ~/.cursor.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from typer.testing import CliRunner

from cairn import agent_sessions as sessions
from cairn import cli
from cairn.mcp_server import run_tool
from cairn.models.core import Agent

URL = "http://testserver"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("XDG_CACHE_HOME", str(h / ".cache"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(h / ".config"))
    monkeypatch.setenv("CAIRN_CONFIG", str(h / ".config" / "cairn" / "config.toml"))
    monkeypatch.setenv("CAIRN_NO_KEYRING", "1")
    monkeypatch.setenv("CAIRN_NO_CLAUDE_CLI", "1")
    for var in (
        "CAIRN_URL",
        "CAIRN_TOKEN",
        "CAIRN_PROJECT",
        "CAIRN_SESSION",
        "CAIRN_AGENT_TOKEN",
        "CLAUDE_ENV_FILE",
    ):
        monkeypatch.delenv(var, raising=False)
    return h


@pytest.fixture
def runner(app, home, monkeypatch) -> CliRunner:
    clients: list[TestClient] = []

    def factory(base_url: str, headers: dict[str, str]) -> TestClient:
        c = TestClient(app, base_url=base_url, headers=headers)
        clients.append(c)
        return c

    monkeypatch.setattr(cli, "CLIENT_FACTORY", factory)
    yield CliRunner()
    for c in clients:
        c.close()


def invoke(runner: CliRunner, *args: str, code: int = 0, input: str | None = None, env=None):
    res = runner.invoke(cli.app, list(args), input=input, env=env)
    assert res.exit_code == code, f"exit {res.exit_code}\n{res.output}\n{res.exception!r}"
    return res


@pytest.fixture
def lab(runner, make_user, make_project, make_user_token, add_member, tmp_path):
    ann = make_user("ann@example.org", "Ann")
    tom = make_user("tom@example.org", "Tom")
    p = make_project(ann, slug="lab", name="Lab")
    add_member(p, tom, "editor")
    person = make_user_token(ann)
    invoke(runner, "login", "--url", URL, "--token", person.token, "--project", "lab")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "CLAUDE.md").write_text("# My repo\n\nOwn rules.\n", encoding="utf-8")
    sessions._BOUND.clear()
    sessions._LAST_SWEEP.clear()
    return {"ann": ann, "tom": tom, "p": p, "person": person, "repo": repo}


def snapshot(*roots: Path) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    for root in roots:
        for f in sorted(root.rglob("*")):
            if f.is_file():
                out[str(f)] = f.read_bytes()
    return out


def setup_agent(runner, lab) -> str:
    invoke(
        runner,
        "agent",
        "setup",
        "--client",
        "claude-code",
        "--project",
        "lab",
        "--repo",
        str(lab["repo"]),
    )
    from cairn.cli_agent import load_token

    tok = load_token(URL, "lab", "claude-code")
    assert tok and tok.startswith("cairn_")
    return tok


# --------------------------------------------------------------------------- setup


def test_setup_dry_run_writes_nothing(runner, lab, home, db):
    before = snapshot(home, lab["repo"])
    res = invoke(
        runner, "agent", "setup", "--project", "lab", "--repo", str(lab["repo"]), "--dry-run"
    )
    assert "Dry run" in res.output and "headersHelper" in res.output
    assert "cairn hook session-start" in res.output
    assert snapshot(home, lab["repo"]) == before
    db.rollback()
    assert db.scalar(select(Agent).where(Agent.name == "claude-code")) is None


def test_setup_writes_hooks_mcp_rules_and_no_token(runner, lab, home, db):
    tok = setup_agent(runner, lab)
    repo = lab["repo"]
    settings = json.loads((repo / ".claude" / "settings.json").read_text())
    hooks = settings["hooks"]
    assert set(hooks) == {"SessionStart", "PreCompact", "Stop", "SessionEnd"}
    cmd = hooks["SessionStart"][0]["hooks"][0]
    assert cmd["type"] == "command" and cmd["command"] == "cairn hook session-start --project lab"
    assert hooks["SessionEnd"][0]["hooks"][0]["timeout"] == 5
    mcp = json.loads((repo / ".mcp.json").read_text())["mcpServers"]["cairn"]
    assert mcp["type"] == "http" and mcp["url"] == f"{URL}/mcp?tools=core"
    assert mcp["headersHelper"].startswith("cairn agent headers --project lab")
    claude_md = (repo / "CLAUDE.md").read_text()
    assert claude_md.startswith("# My repo\n\nOwn rules.\n")
    assert claude_md.count("<!-- cairn -->") == 1 and "check_my_session" in claude_md
    # no token in any repo file; the token file is private
    for f in repo.rglob("*"):
        if f.is_file():
            assert tok not in f.read_text(errors="ignore"), f
    from cairn.cli_agent import token_file as agent_token_file

    # the file name carries a hash of the server (a token never goes to another server)
    token_file = agent_token_file("lab", "claude-code", URL)
    assert token_file.read_text().strip() == tok
    assert oct(token_file.stat().st_mode & 0o777) == "0o600"
    # the agent is an agent token with the log scope, limited to the project
    db.rollback()
    agent = db.scalar(select(Agent).where(Agent.name == "claude-code"))
    assert agent is not None and agent.owner_user_id == lab["ann"].id
    # the headers helper prints the header for Claude Code
    res = invoke(runner, "agent", "headers", "--project", "lab")
    headers = json.loads(res.output)  # + X-Cairn-Window: the agent window it runs in
    assert headers["Authorization"] == f"Bearer {tok}"
    assert set(headers) <= {"Authorization", "X-Cairn-Window"}


def test_setup_twice_changes_nothing(runner, lab, home, db):
    setup_agent(runner, lab)
    first = snapshot(home, lab["repo"])
    res = invoke(runner, "agent", "setup", "--project", "lab", "--repo", str(lab["repo"]))
    assert "kept the agent token" in res.output
    assert snapshot(home, lab["repo"]) == first
    db.rollback()
    assert len(list(db.scalars(select(Agent).where(Agent.name == "claude-code")))) == 1


def test_setup_keeps_other_hooks_and_remove_undoes_it(runner, lab):
    repo = lab["repo"]
    (repo / ".claude").mkdir()
    own = {
        "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "say done"}]}]},
        "model": "x",
    }
    (repo / ".claude" / "settings.json").write_text(json.dumps(own))
    setup_agent(runner, lab)
    settings = json.loads((repo / ".claude" / "settings.json").read_text())
    stop_cmds = [h["command"] for g in settings["hooks"]["Stop"] for h in g["hooks"]]
    assert stop_cmds == ["say done", "cairn hook stop --project lab"]
    invoke(runner, "agent", "remove", "--repo", str(repo))
    assert json.loads((repo / ".claude" / "settings.json").read_text()) == own
    assert "<!-- cairn -->" not in (repo / "CLAUDE.md").read_text()
    assert (repo / "CLAUDE.md").read_text() == "# My repo\n\nOwn rules.\n"
    assert not (repo / ".mcp.json").exists()


def test_setup_refuses_an_agent_login(runner, lab, make_agent_token):
    tok = make_agent_token(lab["ann"])
    invoke(runner, "login", "--url", URL, "--token", tok.token, "--project", "lab")
    res = invoke(runner, "agent", "setup", "--repo", str(lab["repo"]), code=1)
    assert "agent token" in res.output


def test_setup_codex_and_cursor(runner, lab, home):
    invoke(
        runner,
        "agent",
        "setup",
        "--client",
        "codex",
        "--project",
        "lab",
        "--repo",
        str(lab["repo"]),
    )
    toml = (home / ".codex" / "config.toml").read_text()
    assert 'bearer_token_env_var = "CAIRN_AGENT_TOKEN"' in toml and "tools=core" in toml
    codex_hooks = json.loads((lab["repo"] / ".codex" / "hooks.json").read_text())["hooks"]
    assert codex_hooks["SessionEnd"][0]["hooks"][0]["timeout"] == 3
    assert "--client codex" in codex_hooks["Stop"][0]["hooks"][0]["command"]
    assert "<!-- cairn -->" in (lab["repo"] / "AGENTS.md").read_text()
    invoke(
        runner,
        "agent",
        "setup",
        "--client",
        "cursor",
        "--project",
        "lab",
        "--repo",
        str(lab["repo"]),
    )
    cursor = json.loads((lab["repo"] / ".cursor" / "hooks.json").read_text())
    assert cursor["version"] == 1 and "sessionStart" in cursor["hooks"]
    mcp = json.loads((lab["repo"] / ".cursor" / "mcp.json").read_text())["mcpServers"]["cairn"]
    assert mcp["headers"]["Authorization"] == "Bearer ${env:CAIRN_AGENT_TOKEN}"


# --------------------------------------------------------------------------- hooks


def hook(runner, event: str, data: dict, env=None, code: int = 0):
    return invoke(
        runner, "hook", event, "--project", "lab", input=json.dumps(data), env=env, code=code
    )


def test_session_start_injects_the_briefing_and_sets_the_session(runner, lab, home):
    setup_agent(runner, lab)
    env_file = home / "claude.env"
    res = hook(
        runner,
        "session-start",
        {"session_id": "abc", "hook_event_name": "SessionStart", "source": "startup"},
        env={"CLAUDE_ENV_FILE": str(env_file)},
    )
    out = json.loads(res.output)
    ctx = out["hookSpecificOutput"]["additionalContext"]
    assert out["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert "Cairn briefing for Lab (lab)" in ctx
    assert "Your Cairn session: claude-abc" in ctx
    assert "Tools: core (" in ctx
    assert len(ctx.splitlines()) <= 16
    text = env_file.read_text()
    assert "export CAIRN_SESSION=claude-abc" in text and "export CAIRN_PROJECT=lab" in text
    assert "export CAIRN_AGENT=claude-code" in text and "cairn_" not in text  # never the token
    assert ctx.count("Your Cairn session") == 1


def test_stop_blocks_once_never_when_active(runner, lab):
    tok = setup_agent(runner, lab)
    run_tool("briefing", tok, project="lab", session="claude-s1")
    run_tool("start_step", tok, project="lab", title="Train", why="baseline")
    res = hook(runner, "stop", {"session_id": "s1", "stop_hook_active": True})
    assert res.output.strip() == ""
    res = hook(runner, "stop", {"session_id": "s1", "stop_hook_active": False})
    out = json.loads(res.output)
    assert out["decision"] == "block"
    assert "still running" in out["reason"] and "no wrap-up" in out["reason"]
    assert "wrap_up_session" in out["reason"]
    # only once per session
    assert (
        hook(runner, "stop", {"session_id": "s1", "stop_hook_active": False}).output.strip() == ""
    )


def test_stop_does_not_block_a_clean_session(runner, lab):
    tok = setup_agent(runner, lab)
    run_tool("briefing", tok, project="lab", session="claude-s2")
    run_tool("log_step", tok, project="lab", title="Done", why="x", outcome="y")
    run_tool("wrap_up_session", tok, project="lab", note="All done.")
    assert hook(runner, "stop", {"session_id": "s2"}).output.strip() == ""


def test_pre_compact_prints_the_open_ids(runner, lab):
    tok = setup_agent(runner, lab)
    run_tool("briefing", tok, project="lab", session="claude-s3")
    step = run_tool("start_step", tok, project="lab", title="Train", why="baseline")
    res = hook(runner, "pre-compact", {"session_id": "s3", "trigger": "auto"})
    assert "session claude-s3" in res.output and f"step:{step['id']}" in res.output


def test_session_end_writes_the_automatic_note_once(runner, lab, db):
    tok = setup_agent(runner, lab)
    run_tool("briefing", tok, project="lab", session="claude-s4")
    run_tool("start_step", tok, project="lab", title="Train", why="baseline")
    hook(runner, "session-end", {"session_id": "s4", "reason": "prompt_input_exit"})
    db.rollback()
    row = db.scalar(
        select(sessions.AgentSession).where(sessions.AgentSession.client_key == "claude-s4")
    )
    assert row.note.startswith("Ended without a wrap-up: 1 step")
    hook(runner, "session-end", {"session_id": "s4"})
    db.rollback()
    items, _ = sessions.list_sessions(db, lab["p"].id)
    assert [i["note_auto"] for i in items if i["id"] == row.id] == [True]


def test_hooks_exit_0_with_no_output_when_cairn_is_down(runner, lab, monkeypatch):
    setup_agent(runner, lab)
    monkeypatch.setattr(cli, "CLIENT_FACTORY", None)
    from cairn import cli_agent

    monkeypatch.setattr(cli_agent, "HOOK_TIMEOUT_S", 0.5)
    env = {"CAIRN_URL": "http://127.0.0.1:9"}
    for event in ("session-start", "pre-compact", "stop", "session-end"):
        res = hook(runner, event, {"session_id": "down"}, env=env)
        assert res.output.strip() == "", (event, res.output)


def test_hook_with_garbage_input_exits_0(runner, lab):
    setup_agent(runner, lab)
    res = runner.invoke(cli.app, ["hook", "stop", "--project", "lab"], input="not json")
    assert res.exit_code == 0
    res = runner.invoke(cli.app, ["hook", "nonsense"], input="{}")
    assert res.exit_code == 0 and res.output == ""


# --------------------------------------------------------------------------- REST and sessions


def test_rest_briefing_equals_mcp_briefing(client, lab, make_agent_token):
    tok = make_agent_token(lab["ann"])
    r = client.post(
        "/mcp?tools=core",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "briefing", "arguments": {"project": "lab"}},
        },
        headers={**MCP_HEADERS, **tok},
    )
    mcp_out = r.json()["result"]["structuredContent"]
    rest = client.get("/api/projects/lab/briefing", params={"tools": "core"}, headers=tok)
    assert rest.status_code == 200, rest.text
    assert rest.json() == mcp_out
    text = client.get(
        "/api/projects/lab/briefing", params={"detail": "short", "format": "text"}, headers=tok
    )
    assert text.status_code == 200 and text.text.startswith("Cairn briefing for Lab")
    assert len(text.text.strip().splitlines()) <= 15
    # no token: 401; another project: 404
    assert client.get("/api/projects/lab/briefing").status_code == 401
    assert client.get("/api/projects/nope/briefing", headers=tok).status_code == 404


def test_two_windows_with_one_token_are_two_sessions(client, lab, make_agent_token, db):
    tok = make_agent_token(lab["ann"])
    for key in ("claude-A", "claude-B"):
        run_tool("briefing", tok.token, project="lab", session=key)
        # the CLI of that window (CAIRN_SESSION) and an MCP write without a key
        r = client.post(
            "/api/projects/lab/steps",
            json={"title": f"step of {key}", "why": "x", "status": "done"},
            headers={**tok, "X-Cairn-Session": key},
        )
        assert r.status_code == 201, r.text
        run_tool("log_step", tok.token, project="lab", title=f"mcp of {key}", why="x", outcome="y")
    db.rollback()
    rows = list(
        db.scalars(
            select(sessions.AgentSession).where(sessions.AgentSession.project_id == lab["p"].id)
        )
    )
    assert sorted(r.client_key for r in rows) == ["claude-A", "claude-B"]
    assert all(r.n_events == 2 for r in rows)


def test_cli_brief_wrap_up_and_check(runner, lab):
    tok = setup_agent(runner, lab)
    env = {"CAIRN_SESSION": "claude-cli"}
    res = invoke(runner, "brief", "--short", env=env)
    assert res.output.startswith("Cairn briefing for Lab")
    run_tool("start_step", tok, project="lab", title="Train", why="baseline")
    res = invoke(runner, "agent", "check", env=env, code=1)
    assert "[blocking]" in res.output and "finish_step" in res.output
    res = invoke(
        runner,
        "wrap-up",
        "-m",
        "Started training.",
        "--next",
        "finish it",
        "--check",
        "run:1",
        env=env,
    )
    assert "Wrapped up session" in res.output and "still open" in res.output
    res = invoke(runner, "brief", "--json", env=env)
    assert json.loads(res.output)["handoff"]["next"] == ["finish it"]
