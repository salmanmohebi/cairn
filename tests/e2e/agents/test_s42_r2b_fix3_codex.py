"""Fixer 3 (round 2b), scenario 42 / 4: Codex with CAIRN_WINDOW gives two cards; identical
clients (no window id) are warned; wrap_up_session(session=<key without work>) says where the
work went. Run from e2e/agents (needs its conftest + agentkit on sys.path)."""

from __future__ import annotations

import json
import tomllib

from agentkit import AgentBox, McpH, session_detail, sessions_of

from conftest import BASE, register


def _cards(ann, slug):
    out = []
    for c in sessions_of(ann, slug):
        d = session_detail(ann, slug, c["id"])
        out.append(sorted(i["title"] for i in d["items"]))
    return sorted(out)


def test_codex_windows_with_cairn_window(tmp_path):
    ann = register("Ann codex fix3")
    slug = ann.project()
    pt = ann.token(None, ["read", "write"])
    box = AgentBox(tmp_path / "box")
    box.login(pt["token"], slug)
    p = box.setup("--client", "codex")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "CAIRN_WINDOW=" in p.stdout
    cfg = tomllib.loads((box.home / ".codex" / "config.toml").read_text())
    entry = cfg["mcp_servers"]["cairn"]
    assert entry["env_http_headers"] == {"X-Cairn-Window": "CAIRN_WINDOW"}
    hooks = json.loads((box.repo / ".codex" / "hooks.json").read_text())["hooks"]
    start = hooks["SessionStart"][-1]["hooks"][0]["command"]
    tok = box.run(["agent", "headers", "--raw"]).stdout.strip()
    url = f"{BASE}/mcp?tools=core"
    mcp = {}
    for w in ("A", "B"):
        win = f"cx{w}-1234"
        # the Codex SessionStart hook runs as a child of that Codex (it has CAIRN_WINDOW)
        r = box.hook(
            "session-start",
            {"session_id": f"s{w}", "source": "startup"},
            args=["--client", "codex"],
            CAIRN_AGENT_TOKEN=tok,
            CAIRN_WINDOW=win,
        )[0]
        assert r.returncode == 0, r.stdout + r.stderr
        # what Codex sends: the bearer token and $CAIRN_WINDOW as X-Cairn-Window
        mcp[w] = McpH(url, {"Authorization": f"Bearer {tok}", "X-Cairn-Window": win})
    for i in range(2):
        for w in ("A", "B"):
            out = mcp[w].call("log_step", project=slug, title=f"s{i} from {w}", why="w")
            assert "session_warning" not in out, out
    res = mcp["A"].call("wrap_up_session", project=slug, note="A done.")
    assert res.get("session")
    cards = _cards(ann, slug)
    print(json.dumps(cards))
    assert cards == [["s0 from A", "s1 from A"], ["s0 from B", "s1 from B"]], cards


def test_identical_clients_are_warned(tmp_path):
    ann = register("Ann same fix3")
    slug = ann.project()
    pt = ann.token(None, ["read", "write"])
    box = AgentBox(tmp_path / "box")
    box.login(pt["token"], slug)
    assert box.setup("--client", "cursor").returncode == 0
    tok = box.run(["agent", "headers", "--raw"]).stdout.strip()
    url = f"{BASE}/mcp?tools=core"
    h = {"Authorization": f"Bearer {tok}"}
    A, B = McpH(url, h), McpH(url, h)
    a = A.call("briefing", project=slug, session="cursor-A")
    assert "session_warning" not in a
    b = B.call("briefing", project=slug, session="cursor-B")
    assert "cursor-A" in b.get("session_warning", ""), b
    out = A.call("log_step", project=slug, title="step from A", why="w")
    assert "session_warning" in out, out
    r = A.result(
        "tools/call",
        {
            "name": "wrap_up_session",
            "arguments": {"project": slug, "note": "A", "session": "cursor-A"},
        },
    )
    text = json.dumps(r)
    print(text[:800])
    assert r.get("isError") and "Nothing was written under cursor-A" in text, text
