"""Review fixes (rfix-2, 2026-11-25) for `cairn agent ...`, the hooks and wrap-up.

- The stored per-project agent token wins over $CAIRN_AGENT_TOKEN (set in the shell for Codex /
  Cursor, maybe for another project), and `cairn agent setup` twice makes no second token.
- The agent token file names its server: a token kept for one Cairn server is never read for
  another one.
- Codex setup / remove change only the `[mcp_servers.cairn]` table of ~/.codex/config.toml:
  comments and the person's other tables stay as they were.
- After a compaction (SessionStart with source "compact") the open ids come back in the
  context (Claude Code drops PreCompact output).
- `cairn wrap-up` in a shell without CAIRN_SESSION writes the note into the agent's current
  session (the one `cairn agent check` reports), not into a new empty one.
"""

# ruff: noqa: F811 - the fixtures imported from the hook tests are used as arguments
from __future__ import annotations

import json
import tomllib

from sqlalchemy import func, select

from cairn import agent_sessions as sessions
from cairn import cli, cli_agent  # noqa: F401 - cli first (it registers cli_agent)
from cairn.mcp_server import run_tool
from cairn.models.core import ApiToken

# fixtures and helpers of the hook tests (fixtures only: no test functions)
from test_agent_hooks import URL, home, invoke, lab, runner, setup_agent  # noqa: E402, F401
from test_agent_hooks import hook as run_hook  # noqa: E402

# --------------------------------------------------------------------------- the token


def test_stored_token_wins_over_the_env_token_and_setup_twice_makes_no_new_token(
    runner, lab, db, monkeypatch
):
    tok = setup_agent(runner, lab)
    # the shell profile exports the token of another project (Codex / Cursor setup line)
    monkeypatch.setenv("CAIRN_AGENT_TOKEN", "cairn_" + "x" * 40)
    assert cli_agent.load_token(URL, "lab", "claude-code") == tok
    res = invoke(runner, "agent", "headers", "--project", "lab", "--raw")
    assert res.output.strip() == tok
    db.rollback()
    before = db.scalar(select(func.count()).select_from(ApiToken))
    res = invoke(runner, "agent", "setup", "--project", "lab", "--repo", str(lab["repo"]))
    assert "kept the agent token" in res.output
    db.rollback()
    assert db.scalar(select(func.count()).select_from(ApiToken)) == before
    # with no stored token the env token is still the fallback
    assert cli_agent.load_token(URL, "other", "claude-code") == "cairn_" + "x" * 40


def test_token_file_is_tied_to_the_server_url(home, monkeypatch):
    monkeypatch.delenv("CAIRN_AGENT_TOKEN", raising=False)
    where = cli_agent.store_token(URL, "lab", "bot", "cairn_" + "a" * 30)
    assert where == str(cli_agent.token_file("lab", "bot", URL))  # the server is in the name
    assert where != str(cli_agent.token_file("lab", "bot", "http://other-host"))
    assert cli_agent.load_token(URL, "lab", "bot") == "cairn_" + "a" * 30
    assert cli_agent.load_token(URL + "/", "lab", "bot") == "cairn_" + "a" * 30
    # `cairn login --url http://other-host` with the same project slug: no token for it
    assert cli_agent.load_token("http://other-host", "lab", "bot") is None
    # an older file with no server address in it is not sent anywhere
    legacy = cli_agent.token_file("lab", "old")
    legacy.write_text("cairn_" + "b" * 30 + "\n", encoding="utf-8")
    assert cli_agent.load_token(URL, "lab", "old") is None


# --------------------------------------------------------------------------- codex toml


CODEX = """\
# my Codex settings (keep this comment)
model = "o4-mini"  # the default model

[profiles.fast]
# a profile note
model = "gpt-5-mini"

[mcp_servers.other]
command = "other-mcp"
args = ["--x"]  # an inline note
"""


def test_codex_setup_and_remove_keep_comments_and_other_tables(home):
    path = home / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text(CODEX, encoding="utf-8")
    new = cli_agent._toml_merge_codex(path, URL)
    assert new.startswith(CODEX)  # every line of the person's file stays as it was
    data = tomllib.loads(new)
    assert data["mcp_servers"]["cairn"] == {
        "url": f"{URL}/mcp?tools=core",
        "bearer_token_env_var": "CAIRN_AGENT_TOKEN",
        # Codex sends $CAIRN_WINDOW as X-Cairn-Window (two Codex windows, two session cards)
        "env_http_headers": {"X-Cairn-Window": "CAIRN_WINDOW"},
    }
    assert data["mcp_servers"]["other"]["command"] == "other-mcp"
    path.write_text(new, encoding="utf-8")
    assert cli_agent._toml_merge_codex(path, URL) == new  # twice: no change
    # a changed URL replaces only the cairn table
    newer = cli_agent._toml_merge_codex(path, "http://elsewhere")
    assert newer.count("[mcp_servers.cairn]") == 1 and "# an inline note" in newer
    path.write_text(newer, encoding="utf-8")
    removed = cli_agent._toml_remove_codex(path)
    assert removed == CODEX


# --------------------------------------------------------------------------- compaction


def test_session_start_after_compaction_brings_back_the_open_ids(runner, lab):
    tok = setup_agent(runner, lab)
    run_tool("briefing", tok, project="lab", session="claude-c1")
    step = run_tool("start_step", tok, project="lab", title="Train", why="baseline")
    res = run_hook(
        runner,
        "session-start",
        {"session_id": "c1", "hook_event_name": "SessionStart", "source": "compact"},
    )
    ctx = json.loads(res.output)["hookSpecificOutput"]["additionalContext"]
    assert "Keep these Cairn ids" in ctx and "session claude-c1" in ctx
    assert f"step:{step['id']}" in ctx
    # a normal start has no such lines
    res = run_hook(runner, "session-start", {"session_id": "c1", "source": "startup"})
    assert (
        "Keep these Cairn ids"
        not in json.loads(res.output)["hookSpecificOutput"]["additionalContext"]
    )


# --------------------------------------------------------------------------- wrap-up


def test_cli_wrap_up_without_session_key_goes_to_the_current_session(runner, lab, db):
    tok = setup_agent(runner, lab)
    # Codex: the session-start hook bound the window's session; the shell has no CAIRN_SESSION
    run_tool("briefing", tok, project="lab", session="codex-w1")
    run_tool("log_step", tok, project="lab", title="Cleaned the data", why="x", outcome="y")
    db.rollback()
    real = db.scalar(
        select(sessions.AgentSession).where(sessions.AgentSession.client_key == "codex-w1")
    )
    assert real is not None
    check = json.loads(invoke(runner, "agent", "check", "--json", code=1).output)
    assert check["session"] == real.id
    out = json.loads(invoke(runner, "wrap-up", "-m", "Cleaned the data.", "--json").output)
    assert out["session"] == real.id
    check = json.loads(invoke(runner, "agent", "check", "--json").output)
    assert check["session"] == real.id
    assert not any(x["kind"] == "no_wrap_up" for x in check["items"])
    db.rollback()
    n = db.scalar(
        select(func.count())
        .select_from(sessions.AgentSession)
        .where(sessions.AgentSession.project_id == lab["p"].id)
    )
    assert n == 1  # no new, empty session holds the note
