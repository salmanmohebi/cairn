"""Scenario 41 (new): session start injects the briefing; Stop blocks once when a step is left
running; SessionEnd writes an automatic note when none exists.

Drives the real hook commands that `cairn agent setup` writes into .claude/settings.json, with the
JSON Claude Code sends on stdin, in a temp HOME. The agent then works through the .mcp.json
entry (headersHelper) and through `cairn` in a shell that sources $CLAUDE_ENV_FILE, as Claude
Code's Bash tool does. The web check (Playwright) looks for "Automatic note" on the session card.
"""

from __future__ import annotations

import json
import re

import pytest
from agentkit import AgentBox, McpH, sessions_of

from conftest import BASE, PASSWORD, register, uid

HOOK_BUDGET_S = 3.0


@pytest.fixture
def setup_box(tmp_path):
    ann = register("Ann Hooks")
    slug = ann.project()
    base = f"/api/projects/{slug}"
    ann.put(f"{base}/agent-rules", json={"agent_rules": "Always log the seed."})
    pt = ann.token(None, ["read", "write"])
    box = AgentBox(tmp_path / "box")
    box.login(pt["token"], slug)
    p = box.setup("--client", "claude-code")
    assert p.returncode == 0, p.stdout + p.stderr
    settings = json.loads((box.repo / ".claude" / "settings.json").read_text())
    mcpcfg = json.loads((box.repo / ".mcp.json").read_text())
    cmds = {ev: settings["hooks"][ev][-1]["hooks"][0]["command"] for ev in settings["hooks"]}
    return ann, slug, box, cmds, mcpcfg


def _run_hook(box: AgentBox, cmd: str, payload: dict, env_file=None):
    """Run the hook command line from settings.json exactly (through bash, like Claude Code)."""
    import subprocess
    import time

    env = box.env()
    if env_file is not None:
        env["CLAUDE_ENV_FILE"] = str(env_file)
    t0 = time.time()
    p = subprocess.run(
        ["bash", "-c", cmd],
        input=json.dumps(payload),
        env=env,
        cwd=str(box.repo),
        capture_output=True,
        text=True,
        timeout=30,
    )
    return p, time.time() - t0


def test_start_stop_end_cycle(setup_box, tmp_path):
    ann, slug, box, cmds, mcpcfg = setup_box
    sid = f"win-{uid()}"
    env_file = tmp_path / "claude-env.sh"

    # ---- SessionStart: briefing in additionalContext; env file with the session key, no token
    p, dt = _run_hook(
        box,
        cmds["SessionStart"],
        {
            "session_id": sid,
            "source": "startup",
            "hook_event_name": "SessionStart",
            "cwd": str(box.repo),
        },
        env_file,
    )
    assert p.returncode == 0 and dt < HOOK_BUDGET_S, (p.returncode, dt, p.stderr)
    out = json.loads(p.stdout)
    ctx = out["hookSpecificOutput"]["additionalContext"]
    assert out["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert "Always log the seed." in ctx and slug in ctx
    assert f"claude-{sid}" in ctx, ctx
    env_text = env_file.read_text()
    assert f"CAIRN_SESSION=claude-{sid}" in env_text and "CAIRN_AGENT=" in env_text
    assert "cairn_" not in env_text, "a token in the env file"

    # ---- the agent works: MCP through the headersHelper, CLI through the env file
    h = box.headers_from_helper(mcpcfg)
    m = McpH(mcpcfg["mcpServers"]["cairn"]["url"], h)
    step = m.call("start_step", project=slug, title="Train long", why="baseline")
    q = box.sh(f"source {env_file}; cairn note 'Looked at the loss curve' --json")
    assert q.returncode == 0, q.stdout + q.stderr
    cards = sessions_of(ann, slug)
    assert len(cards) == 1, [c["id"] for c in cards]
    assert cards[0]["counts"]["steps"] == 2, cards[0]["counts"]
    assert cards[0]["who"].startswith("claude-code (for Ann Hooks)")

    # ---- PreCompact keeps the open ids
    p, dt = _run_hook(
        box,
        cmds["PreCompact"],
        {"session_id": sid, "trigger": "auto", "hook_event_name": "PreCompact"},
    )
    assert p.returncode == 0 and dt < HOOK_BUDGET_S
    assert step["id"] in p.stdout, p.stdout

    # ---- Stop: blocks once (step running, no wrap-up), never with stop_hook_active
    stop = {"session_id": sid, "hook_event_name": "Stop", "stop_hook_active": True}
    p, _ = _run_hook(box, cmds["Stop"], stop)
    assert p.stdout.strip() == "", f"blocked while stop_hook_active: {p.stdout}"
    stop["stop_hook_active"] = False
    p, dt = _run_hook(box, cmds["Stop"], stop)
    assert p.returncode == 0 and dt < HOOK_BUDGET_S
    dec = json.loads(p.stdout)
    assert dec["decision"] == "block" and step["id"] in dec["reason"], dec
    assert "wrap" in dec["reason"].lower()
    p, _ = _run_hook(box, cmds["Stop"], stop)
    assert p.stdout.strip() == "", f"blocked a second time: {p.stdout}"

    # ---- SessionEnd without a wrap-up: automatic note from facts
    p, dt = _run_hook(
        box,
        cmds["SessionEnd"],
        {"session_id": sid, "reason": "prompt_input_exit", "hook_event_name": "SessionEnd"},
    )
    assert p.returncode == 0 and dt < 5, (dt, p.stderr)
    card = sessions_of(ann, slug)[0]
    assert card.get("note_auto") is True, card
    assert "Ended without a wrap-up" in card["note"] and step["id"] in card["note"], card["note"]
    left = (card.get("wrap_up") or {}).get("left_open") or []
    assert any(x["ref"].endswith(step["id"]) for x in left), left

    # ---- web: the card shows "Automatic note" and the left-open step
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as pwr:
        b = pwr.chromium.launch()
        page = b.new_page()
        try:
            page.goto(f"{BASE}/login")
            page.get_by_label(re.compile("e-?mail", re.I)).fill(ann.email)
            page.get_by_label(re.compile("password", re.I)).fill(PASSWORD)
            page.get_by_role("button", name=re.compile("log in|sign in", re.I)).click()
            page.wait_for_url(re.compile(r"^(?!.*/login).*$"), timeout=15000)
            page.goto(f"{BASE}/p/{slug}/agents")
            page.get_by_text("Automatic note").first.wait_for(timeout=15000)
            page.get_by_text(re.compile("Ended without a wrap-up")).first.wait_for(timeout=5000)
            # open the card: its body lists what the session left open
            page.get_by_role(
                "button", name=re.compile("claude-code \\(for Ann Hooks\\)")
            ).first.click()
            sid_card = sessions_of(ann, slug)[0]["id"]
            chk = ann.get(f"/api/projects/{slug}/agent-sessions/{sid_card}/check")
            assert chk.status_code == 200 and chk.json()["items"], chk.text
            page.get_by_text(re.compile("^Left open$")).first.wait_for(timeout=10000)
            page.get_by_text(re.compile("Train long")).first.wait_for(timeout=5000)
            page.screenshot(path=str(box.root.parent / "s41-card.png"), full_page=True)
        finally:
            b.close()


def test_session_end_keeps_a_manual_wrap_up(setup_box, tmp_path):
    ann, slug, box, cmds, mcpcfg = setup_box
    sid = f"win-{uid()}"
    env_file = tmp_path / "env.sh"
    _run_hook(box, cmds["SessionStart"], {"session_id": sid, "source": "startup"}, env_file)
    q = box.sh(
        f"source {env_file}; cairn note 'Small fix' && "
        f"cairn wrap-up -m 'Fixed the loader; all done.' --next 'Rerun the sweep'"
    )
    assert q.returncode == 0, q.stdout + q.stderr
    p, _ = _run_hook(box, cmds["Stop"], {"session_id": sid, "stop_hook_active": False})
    assert p.stdout.strip() == "", f"Stop blocked after a clean wrap-up: {p.stdout}"
    _run_hook(box, cmds["SessionEnd"], {"session_id": sid, "reason": "logout"})
    cards = sessions_of(ann, slug)
    assert len(cards) == 1, cards
    assert cards[0]["note"] == "Fixed the loader; all done.", cards[0]["note"]
    assert not cards[0].get("note_auto")


def test_hooks_are_silent_and_fast_when_cairn_is_down(setup_box, tmp_path):
    ann, slug, box, cmds, _ = setup_box
    import subprocess
    import time

    for ev in ("SessionStart", "PreCompact", "Stop", "SessionEnd"):
        env = box.env(CAIRN_URL="http://127.0.0.1:9")  # nothing listens there
        env["CLAUDE_ENV_FILE"] = str(tmp_path / "e.sh")
        t0 = time.time()
        p = subprocess.run(
            ["bash", "-c", cmds[ev]],
            input=json.dumps({"session_id": "x"}),
            env=env,
            cwd=str(box.repo),
            capture_output=True,
            text=True,
            timeout=30,
        )
        dt = time.time() - t0
        assert p.returncode == 0, (ev, p.returncode)
        assert p.stdout.strip() == "", (ev, p.stdout)
        assert dt < HOOK_BUDGET_S, (ev, dt)
    # a non-routable address (connect hangs): still within the budget
    env = box.env(CAIRN_URL="http://10.255.255.1:9")
    t0 = time.time()
    p = subprocess.run(
        ["bash", "-c", cmds["SessionStart"]],
        input="{}",
        env=env,
        cwd=str(box.repo),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p.returncode == 0 and p.stdout.strip() == ""
    assert time.time() - t0 < HOOK_BUDGET_S + 1, time.time() - t0


def test_window_with_no_work_leaves_no_card(setup_box, tmp_path):
    """Open Claude Code in the repo, ask a question, quit: no Cairn writes, so no session card
    (an empty "Ended without a wrap-up" card for every window would bury the real ones)."""
    ann, slug, box, cmds, _ = setup_box
    sid = f"idle-{uid()}"
    _run_hook(
        box, cmds["SessionStart"], {"session_id": sid, "source": "startup"}, tmp_path / "e.sh"
    )
    p, _ = _run_hook(box, cmds["Stop"], {"session_id": sid, "stop_hook_active": False})
    assert p.stdout.strip() == "", f"Stop blocked a window that did nothing: {p.stdout}"
    _run_hook(box, cmds["SessionEnd"], {"session_id": sid, "reason": "prompt_input_exit"})
    cards = sessions_of(ann, slug)
    assert cards == [], [(c["counts_text"], c["note"]) for c in cards]


def test_revoked_agent_token_hooks_stay_silent(setup_box, tmp_path):
    ann, slug, box, cmds, _ = setup_box
    agent = next(a for a in ann.get("/api/agents").json() if a["name"] == "claude-code")
    for t in ann.get("/api/tokens").json():
        if (t.get("agent") or {}).get("id") == agent["id"] or t.get("agent_id") == agent["id"]:
            ann.post(f"/api/tokens/{t['id']}/revoke")
    p, dt = _run_hook(
        box, cmds["SessionStart"], {"session_id": "r1", "source": "startup"}, tmp_path / "e.sh"
    )
    assert p.returncode == 0 and dt < HOOK_BUDGET_S
    assert "Traceback" not in p.stderr, p.stderr
    print("session-start with a revoked token:", repr(p.stdout[:300]), repr(p.stderr[:300]))


def test_stop_after_first_turn_then_more_work(setup_box, tmp_path):
    """Claude Code runs the Stop hook at the end of every reply, not only at the end of the
    session. Turn 1: the agent logs a done step and replies -> Stop. Then the person asks for
    more; turn 2 starts a long step; the window is closed. The card should not end with a
    turn-1 note that says nothing about turn 2 while a step is still running."""
    ann, slug, box, cmds, mcpcfg = setup_box
    sid = f"turns-{uid()}"
    env_file = tmp_path / "env.sh"
    _run_hook(box, cmds["SessionStart"], {"session_id": sid, "source": "startup"}, env_file)
    m = McpH(mcpcfg["mcpServers"]["cairn"]["url"], box.headers_from_helper(mcpcfg))
    m.call("log_step", project=slug, title="Read the data", why="first look")
    p, _ = _run_hook(box, cmds["Stop"], {"session_id": sid, "stop_hook_active": False})
    first_block = p.stdout.strip()
    print("turn 1 Stop:", first_block[:200])
    if first_block:  # the agent obeys: wraps up after turn 1
        m.call("wrap_up_session", project=slug, note="Looked at the data.")
        _run_hook(box, cmds["Stop"], {"session_id": sid, "stop_hook_active": True})
    # turn 2
    st = m.call("start_step", project=slug, title="Train for 6 hours", why="baseline")
    p2, _ = _run_hook(box, cmds["Stop"], {"session_id": sid, "stop_hook_active": False})
    print("turn 2 Stop:", p2.stdout[:200])
    _run_hook(box, cmds["SessionEnd"], {"session_id": sid, "reason": "prompt_input_exit"})
    card = sessions_of(ann, slug)[0]
    print("final note:", card["note"], card.get("note_auto"))
    assert st["id"] in (card["note"] or "") or p2.stdout.strip(), (
        f"turn-1 block made an early wrap-up; turn 2's running step {st['id']} is neither "
        f"blocked at Stop nor in the final note: {card['note']!r}"
    )
