"""Round-2b fixes, fixer 3 (scenario 42 and 4): agent windows and their session cards.

- After a server restart (the window bindings are in memory) two Claude Code windows' MCP calls
  still go to their own cards: the first event of a session has `session_window` in its
  payload, and a window with no binding finds its session there again.
- A call without a session key never joins a session that another window started (and a call
  without a window id never joins a window's session).
- Two windows with one token and no window id (Codex without CAIRN_WINDOW, Cursor): briefing and
  each write say so (`session_warning`), and wrap_up_session(session=<key with no work>) says
  where the work went.
- `cairn agent setup --client codex` makes Codex send $CAIRN_WINDOW as X-Cairn-Window.
"""

# ruff: noqa: F811 - the fixtures imported from the hook tests are used as arguments
from __future__ import annotations

import json
import tomllib
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from cairn import agent_sessions as sessions
from cairn.mcp_server import run_tool
from cairn.models import Event

MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}

from test_agent_hooks import home, invoke, runner  # noqa: E402, F401
from test_agent_hooks import lab as cli_lab  # noqa: E402, F401


@pytest.fixture
def lab(make_user, make_project, make_agent_token):
    ann = make_user("ann@example.org", "Ann")
    p = make_project(ann, slug="lab", name="Lab")
    return {"ann": ann, "p": p, "tok": make_agent_token(ann)}


@pytest.fixture(autouse=True)
def _clean_state():
    sessions.forget_bindings()
    sessions._LAST_SWEEP.clear()
    yield
    sessions.forget_bindings()


def _mcp(client, tok, name: str, args: dict, window: str | None = None) -> dict:
    headers = {**MCP_HEADERS, **tok}
    if window:
        headers["X-Cairn-Window"] = window
    r = client.post(
        "/mcp?tools=core",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": args},
        },
        headers=headers,
    )
    body = r.json()
    assert "error" not in body, body
    return body["result"]


def _ok(res: dict) -> dict:
    assert not res.get("isError"), res
    return res["structuredContent"]


def _cards(db, lab) -> list[set[str]]:
    """The step titles of each session card of the project."""
    db.rollback()
    rows = db.scalars(
        select(sessions.AgentSession).where(sessions.AgentSession.project_id == lab["p"].id)
    )
    out = []
    for row in rows:
        evs = sessions.session_events(db, lab["p"].id, row)
        out.append({ev.summary.split('"')[1] for ev in evs if ev.entity_type == "step"})
    return sorted(out, key=lambda c: sorted(c))


def _step(client, tok, title: str, window: str | None = None) -> dict:
    return _ok(
        _mcp(client, tok, "log_step", {"project": "lab", "title": title, "why": "w"}, window)
    )


# --------------------------------------------------------------------------- restart


def test_server_restart_keeps_two_windows_apart(client, lab, db):
    tok = lab["tok"]
    for w in ("A", "B"):  # each window's SessionStart hook: REST briefing with key + window id
        r = client.get(
            "/api/projects/lab/briefing",
            params={"session": f"claude-{w}", "detail": "short", "format": "text"},
            headers={**tok, "X-Cairn-Window": f"win{w}"},
        )
        assert r.status_code == 200, r.text
    _step(client, tok, "pre A", "winA")
    _step(client, tok, "pre B", "winB")
    sessions.forget_bindings()  # the server restarts: every binding in memory is gone
    _step(client, tok, "post A", "winA")
    _step(client, tok, "post B", "winB")
    # window A's shell (CAIRN_SESSION from the env file)
    r = client.post(
        "/api/projects/lab/steps",
        json={"title": "post A cli", "why": "x", "status": "done"},
        headers={**tok, "X-Cairn-Session": "claude-A"},
    )
    assert r.status_code == 201, r.text
    assert _cards(db, lab) == [{"pre A", "post A", "post A cli"}, {"pre B", "post B"}]
    # the MCP wrap-up of window A (no session argument) after the restart closes A only
    sessions.forget_bindings()
    _ok(_mcp(client, tok, "wrap_up_session", {"project": "lab", "note": "A done."}, "winA"))
    db.rollback()
    notes = {
        r.client_key: r.note
        for r in db.scalars(
            select(sessions.AgentSession).where(sessions.AgentSession.project_id == lab["p"].id)
        )
    }
    assert notes == {"claude-A": "A done.", "claude-B": ""}


def test_first_event_of_a_session_has_its_window(client, lab, db):
    tok = lab["tok"]
    with sessions.use_window("win-A"):
        run_tool("briefing", tok.token, project="lab", session="claude-A")
        run_tool("log_step", tok.token, project="lab", title="one", why="x", outcome="y")
        run_tool("log_step", tok.token, project="lab", title="two", why="x", outcome="y")
    db.rollback()
    evs = list(db.scalars(select(Event).where(Event.project_id == lab["p"].id).order_by(Event.seq)))
    windows = [(ev.payload or {}).get("session_window") for ev in evs if ev.entity_type == "step"]
    assert windows[0] == "win-A" and all(w is None for w in windows[1:]), windows
    # a resumed window (a new window id, the same key) is written once too
    with sessions.use_window("win-A2"):
        run_tool("briefing", tok.token, project="lab", session="claude-A")
        run_tool("log_step", tok.token, project="lab", title="three", why="x", outcome="y")
    db.rollback()
    last = db.scalars(
        select(Event).where(Event.project_id == lab["p"].id).order_by(Event.seq.desc())
    ).first()
    assert last.payload.get("session_window") == "win-A2"


def test_restart_with_a_wrapped_binding_does_not_take_the_other_window(client, lab, db):
    """A window whose only session in the log is keyless (no binding before the restart) does
    not join another window's keyed session after the restart."""
    tok = lab["tok"]
    with sessions.use_window("win-A"):
        run_tool("briefing", tok.token, project="lab", session="claude-A")
        run_tool("log_step", tok.token, project="lab", title="a1", why="x", outcome="y")
    with sessions.use_window("win-B"):
        run_tool("log_step", tok.token, project="lab", title="b1", why="x", outcome="y")
    sessions.forget_bindings()
    with sessions.use_window("win-B"):
        run_tool("log_step", tok.token, project="lab", title="b2", why="x", outcome="y")
    with sessions.use_window("win-A"):
        run_tool("log_step", tok.token, project="lab", title="a2", why="x", outcome="y")
    assert _cards(db, lab) == [{"a1", "a2"}, {"b1", "b2"}]


# --------------------------------------------------------------------------- keyless calls


def test_keyless_calls_of_two_windows_get_two_cards(client, lab, db):
    """No briefing(session=) at all (a hook that failed): window A and B each get their own
    keyless card, and a call without a window id gets a third one."""
    tok = lab["tok"]
    for title, win in (("a1", "winA"), ("b1", "winB"), ("a2", "winA"), ("n1", None)):
        _step(client, tok, title, win)
    sessions.forget_bindings()  # also after a restart (the window comes from the log)
    for title, win in (("b2", "winB"), ("n2", None), ("a3", "winA")):
        _step(client, tok, title, win)
    assert _cards(db, lab) == [{"a1", "a2", "a3"}, {"b1", "b2"}, {"n1", "n2"}]


# --------------------------------------------------------------------------- no window id


def test_two_windows_without_window_id_are_warned(client, lab, db):
    """Codex / Cursor: one token, no window id, each window calls briefing(session=...)."""
    tok = lab["tok"]
    a = _ok(_mcp(client, tok, "briefing", {"project": "lab", "session": "codex-A"}))
    assert "session_warning" not in a
    b = _ok(_mcp(client, tok, "briefing", {"project": "lab", "session": "codex-B"}))
    assert "codex-A" in b["session_warning"] and "X-Cairn-Window" in b["session_warning"]
    out = _step(client, tok, "step from A")
    assert "cannot tell which window" in out["session_warning"]
    res = _mcp(
        client, tok, "wrap_up_session", {"project": "lab", "note": "A", "session": "codex-A"}
    )
    assert res.get("isError"), res
    text = json.dumps(res)
    assert "Nothing was written under codex-A" in text and "codex-B" in text, text
    # with a window id each (Codex with CAIRN_WINDOW) the two windows are two cards, no warning
    sessions.forget_bindings()
    for w in ("C", "D"):
        out = _ok(_mcp(client, tok, "briefing", {"project": "lab", "session": f"codex-{w}"}, w))
        assert "session_warning" not in out
    for w in ("C", "D"):
        out = _step(client, tok, f"step {w}", w)
        assert "session_warning" not in out
    keys = {
        r.client_key: r.n_events
        for r in db.scalars(
            select(sessions.AgentSession).where(sessions.AgentSession.project_id == lab["p"].id)
        )
    }
    assert keys.get("codex-C") == 1 and keys.get("codex-D") == 1, keys


def test_one_window_with_a_new_key_is_not_warned(lab, db):
    """/clear in one window (the same window id, a new key) replaces the window's old key: no
    warning for a call of that agent without a window id."""
    tok = lab["tok"].token
    with sessions.use_window("win-A"):
        run_tool("briefing", tok, project="lab", session="claude-A1")
        run_tool("log_step", tok, project="lab", title="a1", why="x", outcome="y")
        run_tool("briefing", tok, project="lab", session="claude-A2")
    actor = SimpleNamespace(agent_id=lab["tok"].agent_id, user_id=lab["tok"].user_id)
    with sessions.use_hint(sessions.Hint("mcp")):
        assert sessions.mixed_windows_warning(db, lab["p"].id, actor) is None
    # the same with two windows: warned
    with sessions.use_window("win-B"):
        run_tool("briefing", tok, project="lab", session="claude-B")
    with sessions.use_hint(sessions.Hint("mcp")):
        assert "claude-A2" in (sessions.mixed_windows_warning(db, lab["p"].id, actor) or "")


def test_one_window_alone_is_not_warned(client, lab):
    tok = lab["tok"]
    out = _ok(_mcp(client, tok, "briefing", {"project": "lab", "session": "codex-solo"}))
    assert "session_warning" not in out
    assert "session_warning" not in _step(client, tok, "solo")


# --------------------------------------------------------------------------- codex setup


def test_codex_setup_sends_the_window_id_and_remove_takes_it_out(runner, cli_lab, home):
    repo = str(cli_lab["repo"])
    res = invoke(runner, "agent", "setup", "--client", "codex", "--project", "lab", "--repo", repo)
    assert "CAIRN_WINDOW=" in res.output
    path = home / ".codex" / "config.toml"
    first = path.read_text()
    entry = tomllib.loads(first)["mcp_servers"]["cairn"]
    assert entry["env_http_headers"] == {"X-Cairn-Window": "CAIRN_WINDOW"}
    assert entry["bearer_token_env_var"] == "CAIRN_AGENT_TOKEN"
    invoke(runner, "agent", "setup", "--client", "codex", "--project", "lab", "--repo", repo)
    assert path.read_text() == first  # twice: the same file
    invoke(runner, "agent", "remove", "--client", "codex", "--repo", repo)
    left = path.read_text() if path.exists() else ""  # an empty config is removed
    assert "cairn" not in (tomllib.loads(left).get("mcp_servers") or {})
