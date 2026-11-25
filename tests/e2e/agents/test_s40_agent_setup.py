"""Scenario 40 (new): `cairn agent setup --client claude-code` on a clean repo -> hooks, MCP
entry and CLAUDE.md block; no token in any repo file; running it twice changes nothing.

Runs the real CLI in a temp HOME (agentkit.AgentBox); the person logs in with a personal token.
Also: --dry-run writes nothing; the MCP entry's headersHelper gives a working MCP connection
with the core tools; `cairn agent remove` takes it all out again and keeps the user's own text;
codex and cursor clients write their files with an env reference, never the token.
"""

from __future__ import annotations

import json
import os
import stat

import pytest
from agentkit import AgentBox, McpH

from conftest import BASE, register


@pytest.fixture
def lab(tmp_path):
    ann = register("Ann Setup")
    slug = ann.project()
    pt = ann.token(None, ["read", "write"])
    box = AgentBox(tmp_path / "box")
    box.login(pt["token"], slug)
    return ann, slug, box, pt["token"]


def _agent_token(box: AgentBox) -> str:
    files = list((box.home / ".config" / "cairn").glob("agent-*.token"))
    assert len(files) == 1, files
    mode = stat.S_IMODE(files[0].stat().st_mode)
    assert mode == 0o600, oct(mode)
    return files[0].read_text().strip()


def test_setup_claude_code_clean_repo(lab):
    ann, slug, box, person_token = lab
    (box.repo / "CLAUDE.md").write_text("# My repo\n\nOwn rules stay.\n", encoding="utf-8")
    (box.repo / ".claude").mkdir()
    (box.repo / ".claude" / "settings.json").write_text(
        json.dumps(
            {
                "permissions": {"allow": ["Bash(ls:*)"]},
                "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo mine"}]}]},
            }
        ),
        encoding="utf-8",
    )

    p = box.setup("--client", "claude-code")
    out = p.stdout + p.stderr
    assert p.returncode == 0, out
    assert "MCP ping: ok" in out, out
    assert "whoami: claude-code" in out, out
    tok = _agent_token(box)
    assert tok.startswith("cairn_") and tok != person_token

    files = box.repo_files()
    # MCP entry with ?tools=core and no token
    mcp = json.loads(files[".mcp.json"])
    entry = mcp["mcpServers"]["cairn"]
    assert entry["url"] == f"{BASE}/mcp?tools=core", entry
    # hooks: four events, plus the user's own Stop hook and permissions kept
    st = json.loads(files[".claude/settings.json"])
    assert st["permissions"] == {"allow": ["Bash(ls:*)"]}
    cmds = {ev: [h["command"] for g in st["hooks"][ev] for h in g["hooks"]] for ev in st["hooks"]}
    assert set(cmds) == {"SessionStart", "PreCompact", "Stop", "SessionEnd"}, cmds
    assert "echo mine" in cmds["Stop"]
    for ev, want in (
        ("SessionStart", "session-start"),
        ("Stop", "stop"),
        ("SessionEnd", "session-end"),
        ("PreCompact", "pre-compact"),
    ):
        assert any(c.startswith(f"cairn hook {want}") and slug in c for c in cmds[ev]), cmds[ev]
    # rules block in CLAUDE.md, own text kept
    md = files["CLAUDE.md"]
    assert md.startswith("# My repo\n\nOwn rules stay.\n")
    assert md.count("<!-- cairn -->") == 1 and slug in md
    # no token anywhere in the repo
    for name, text in files.items():
        assert tok not in text and person_token not in text, f"token in {name}"
        assert "cairn_" not in text or "cairn_" in name, (name, text[:200])

    # the headersHelper gives a working MCP connection with the core tools, as the agent
    h = box.headers_from_helper(mcp)
    # round 2: the helper also sends X-Cairn-Window (one id per window, for scenario 42)
    assert h.get("Authorization") == f"Bearer {tok}", h
    assert set(h) <= {"Authorization", "X-Cairn-Window"}, h
    m = McpH(entry["url"], h)
    names = m.tools()
    assert len(names) <= 22 and "log_step" in names
    who = m.call("whoami")
    assert "claude-code" in json.dumps(who), who
    # the agent token can log only (log + read), and only this project
    me = box.run(["whoami"], CAIRN_TOKEN=tok).stdout
    assert "log" in me and "write" not in me.split("scopes:")[1].split("\n")[0], me

    # twice: no file changes, same token
    before = box.repo_files()
    p2 = box.setup("--client", "claude-code")
    assert p2.returncode == 0, p2.stdout + p2.stderr
    assert box.repo_files() == before
    assert "kept the agent token" in p2.stdout, p2.stdout
    assert _agent_token(box) == tok
    agents = [a for a in ann.get("/api/agents").json() if a["name"] == "claude-code"]
    assert len(agents) == 1, agents


def test_setup_dry_run_writes_nothing(lab):
    ann, slug, box, _ = lab
    cfg_before = (box.home / ".config" / "cairn" / "config.toml").read_text()
    p = box.setup("--client", "claude-code", "--dry-run")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "Dry run" in p.stdout and ".mcp.json" in p.stdout
    assert box.repo_files() == {}
    assert not list((box.home / ".config" / "cairn").glob("agent-*.token"))
    assert (box.home / ".config" / "cairn" / "config.toml").read_text() == cfg_before
    assert not [a for a in ann.get("/api/agents").json() if a["name"] == "claude-code"], (
        "dry run made an agent on the server"
    )


def test_remove_reverses_and_keeps_own_text(lab):
    ann, slug, box, _ = lab
    (box.repo / "CLAUDE.md").write_text("# Mine\n", encoding="utf-8")
    assert box.setup("--client", "claude-code").returncode == 0
    p = box.run(["agent", "remove", "--client", "claude-code"])
    assert p.returncode == 0, p.stdout + p.stderr
    files = box.repo_files()
    assert files.get("CLAUDE.md") == "# Mine\n", files.get("CLAUDE.md")
    assert "cairn" not in files.get(".mcp.json", "{}").replace("mcpServers", "")
    st = json.loads(files.get(".claude/settings.json", "{}") or "{}")
    assert "cairn hook" not in json.dumps(st)


@pytest.mark.parametrize(
    "client,mcp_file,hooks_file,rules",
    [
        ("codex", None, ".codex/hooks.json", "AGENTS.md"),
        ("cursor", ".cursor/mcp.json", ".cursor/hooks.json", "AGENTS.md"),
    ],
)
def test_setup_codex_and_cursor(lab, client, mcp_file, hooks_file, rules):
    ann, slug, box, person_token = lab
    p = box.setup("--client", client)
    assert p.returncode == 0, p.stdout + p.stderr
    tok = _agent_token(box)
    files = box.repo_files()
    assert hooks_file in files and rules in files, sorted(files)
    if mcp_file:
        e = json.loads(files[mcp_file])["mcpServers"]["cairn"]
        assert e["url"].endswith("/mcp?tools=core")
        assert "CAIRN_AGENT_TOKEN" in json.dumps(e)
    else:
        cfg = (box.home / ".codex" / "config.toml").read_text()
        assert "tools=core" in cfg and "CAIRN_AGENT_TOKEN" in cfg and tok not in cfg
    for name, text in files.items():
        assert tok not in text and person_token not in text, f"token in {name}"
    raw = box.run(["agent", "headers", "--raw", "--project", slug])
    assert raw.stdout.strip() == tok
    before = box.repo_files()
    assert box.setup("--client", client).returncode == 0
    assert box.repo_files() == before
    assert os.environ.get("HOME") != str(box.home)
