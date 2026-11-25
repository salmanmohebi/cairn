"""Scenario 42, closer to real Claude Code (fixer 3, round 1): each window is its own client
process. Claude Code runs the SessionStart hook and the MCP headersHelper as children of the same
process, so here a small `perl` process plays "one Claude Code window": it runs the hook command
and the headersHelper command of `.claude/settings.json` / `.mcp.json`. Two perl processes = two
windows. Each window then works through MCP (with the headers its helper printed) and through
`cairn` in its own shell (its env file). Each window's work must land on its own card, and window
A's MCP wrap-up (no session argument) must close A, not B.
"""

from __future__ import annotations

import json
import subprocess

import pytest
from agentkit import AgentBox, McpH, session_detail, sessions_of

from conftest import register, uid

WINDOW = r'my ($hook, $helper) = @ARGV; system("bash", "-c", $hook); system("bash", "-c", $helper);'


@pytest.fixture
def two(tmp_path):
    ann = register("Ann Real Windows")
    slug = ann.project()
    pt = ann.token(None, ["read", "write"])
    box = AgentBox(tmp_path / "box")
    box.login(pt["token"], slug)
    assert box.setup("--client", "claude-code").returncode == 0
    settings = json.loads((box.repo / ".claude" / "settings.json").read_text())
    start_cmd = settings["hooks"]["SessionStart"][-1]["hooks"][0]["command"]
    mcpcfg = json.loads((box.repo / ".mcp.json").read_text())
    helper = mcpcfg["mcpServers"]["cairn"]["headersHelper"]
    url = mcpcfg["mcpServers"]["cairn"]["url"]
    wins = {}
    for w in ("A", "B"):
        env_file = tmp_path / f"env-{w}.sh"
        out_file = tmp_path / f"headers-{w}.json"
        env = box.env(CLAUDE_ENV_FILE=str(env_file))
        sid = f"{w}-{uid()}"
        p = subprocess.run(
            ["perl", "-e", WINDOW, start_cmd, f"{helper} > {out_file}"],
            input=json.dumps({"session_id": sid}),
            env=env,
            cwd=str(box.repo),
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert p.returncode == 0, p.stderr
        headers = json.loads(out_file.read_text())
        assert headers.get("X-Cairn-Window"), headers
        wins[w] = {
            "env": env_file,
            "key": f"claude-{sid}",
            "mcp": McpH(url, headers),
            "headers": headers,
        }
    assert wins["A"]["headers"]["X-Cairn-Window"] != wins["B"]["headers"]["X-Cairn-Window"]
    return ann, slug, box, wins


def _cards(ann, slug):
    out = {}
    for c in sessions_of(ann, slug):
        d = session_detail(ann, slug, c["id"])
        out[c["id"]] = {"titles": sorted(i["title"] for i in d["items"]), "note": c.get("note")}
    return out


def test_real_windows_mcp_and_cli_two_cards(two):
    ann, slug, box, wins = two
    for w in ("A", "B", "A", "B"):
        wins[w]["mcp"].call("log_step", project=slug, title=f"MCP step from {w}", why="w")
        q = box.sh(f"source {wins[w]['env']}; cairn note 'CLI note from {w}'")
        assert q.returncode == 0, q.stdout + q.stderr
    cards = _cards(ann, slug)
    print(json.dumps(cards, indent=1))
    assert len(cards) == 2, cards
    for c in cards.values():
        assert len({t.split()[-1] for t in c["titles"]}) == 1, f"a card mixes windows: {cards}"


def test_real_windows_wrap_up_of_a_closes_a(two):
    ann, slug, box, wins = two
    for w in ("A", "B"):
        wins[w]["mcp"].call("log_step", project=slug, title=f"MCP step from {w}", why="w")
    wins["A"]["mcp"].call("wrap_up_session", project=slug, note="Window A is done.")
    notes = {" ".join(c["titles"]): c["note"] for c in _cards(ann, slug).values()}
    print(notes)
    assert notes.get("MCP step from A") == "Window A is done.", notes
    assert not notes.get("MCP step from B"), notes
