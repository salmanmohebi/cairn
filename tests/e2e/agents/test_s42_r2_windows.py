"""Scenario 42, round 2: two agent windows with one token, closer to a real day.

Each window is one long-lived client process (a `perl` loop, like one Claude Code process): it runs
the SessionStart hook, the MCP headersHelper and every Bash command of that window as its children,
so `cairn` finds the same window process each time. Checked:
- interleaved MCP + CLI work of A and B lands on two cards; A's MCP wrap-up closes A only;
- after a server restart (bindings are kept in memory) the windows still stay apart;
- `/clear` in window A (a new SessionStart in the same process) starts a new card for A only;
- work in A after A's wrap-up does not land on B's card;
- Codex and Cursor setups: what they write, and whether two windows stay apart there.
Set CAIRN_E2E_RESTART to a script that restarts the server for the restart check.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from agentkit import AgentBox, McpH, session_detail, sessions_of

from conftest import BASE, register, uid

LOOP = r"""$| = 1;
while (my $f = <STDIN>) { chomp $f; system("bash", $f); print "__DONE__ $?\n"; }"""


class Window:
    """One agent client process. Every command runs as its child (like Claude Code's hooks,
    headersHelper and Bash tool)."""

    def __init__(self, box: AgentBox, name: str, tmp: Path):
        self.box, self.name, self.tmp = box, name, tmp
        self.env_file = tmp / f"env-{name}.sh"
        self.n = 0
        env = box.env(CLAUDE_ENV_FILE=str(self.env_file))
        self.p = subprocess.Popen(
            ["perl", "-e", LOOP],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env=env,
            cwd=str(box.repo),
        )

    def run(self, script: str, stdin: str | None = None) -> tuple[int, str]:
        self.n += 1
        base = self.tmp / f"{self.name}-{self.n}"
        out = base.with_suffix(".out")
        body = script
        if stdin is not None:
            base.with_suffix(".in").write_text(stdin)
            body = f"( {script} ) < {base.with_suffix('.in')}"
        base.with_suffix(".sh").write_text(f"{body} > {out} 2>&1\n")
        self.p.stdin.write(str(base.with_suffix(".sh")) + "\n")
        self.p.stdin.flush()
        line = self.p.stdout.readline()
        assert line.startswith("__DONE__"), line
        return int(line.split()[1]), out.read_text() if out.exists() else ""

    def bash(self, cmd: str) -> str:
        """The Bash tool: sources the env file the hooks wrote, like Claude Code does."""
        rc, out = self.run(f"[ -f {self.env_file} ] && source {self.env_file}; {cmd}")
        assert rc == 0, out
        return out

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(5)
        except Exception:  # noqa: BLE001
            self.p.kill()


def _cards(ann, slug):
    out = []
    for c in sessions_of(ann, slug):
        d = session_detail(ann, slug, c["id"])
        out.append(
            {
                "id": c["id"],
                "titles": sorted(i["title"] for i in d["items"]),
                "note": c.get("note"),
                "key": c.get("key") or c.get("session_key"),
            }
        )
    return out


def _card_with(cards, title):
    hits = [c for c in cards if title in c["titles"]]
    assert len(hits) == 1, (title, cards)
    return hits[0]


@pytest.fixture
def claude(tmp_path):
    ann = register("Ann Windows r2")
    slug = ann.project()
    pt = ann.token(None, ["read", "write"])
    box = AgentBox(tmp_path / "box")
    box.login(pt["token"], slug)
    assert box.setup("--client", "claude-code").returncode == 0
    settings = json.loads((box.repo / ".claude" / "settings.json").read_text())
    hooks = {ev: settings["hooks"][ev][-1]["hooks"][0]["command"] for ev in settings["hooks"]}
    mcpcfg = json.loads((box.repo / ".mcp.json").read_text())["mcpServers"]["cairn"]
    wins: dict[str, dict] = {}

    def start(w: str, sid: str | None = None, source: str = "startup"):
        win = wins.get(w, {}).get("win") or Window(box, w, tmp_path)
        sid = sid or f"{w}-{uid()}"
        rc, out = win.run(
            hooks["SessionStart"],
            stdin=json.dumps(
                {"session_id": sid, "hook_event_name": "SessionStart", "source": source}
            ),
        )
        assert rc == 0 and "additionalContext" in out, out
        rc, hout = win.run(mcpcfg["headersHelper"])
        assert rc == 0, hout
        headers = json.loads(hout)
        wins[w] = {"win": win, "sid": sid, "mcp": McpH(mcpcfg["url"], headers), "h": headers}
        return wins[w]

    yield ann, slug, box, hooks, start, wins
    for w in wins.values():
        w["win"].close()


def test_interleaved_day_two_cards_and_wrap_up(claude):
    ann, slug, box, hooks, start, wins = claude
    a, b = start("A"), start("B")
    assert a["h"]["X-Cairn-Window"] != b["h"]["X-Cairn-Window"]
    for i in range(2):
        for w in ("A", "B"):
            wins[w]["mcp"].call("log_step", project=slug, title=f"mcp {i} from {w}", why="w")
            wins[w]["win"].bash(f"cairn note 'cli {i} from {w}'")
    a["mcp"].call("start_step", project=slug, title="long from A", why="w")
    cards = _cards(ann, slug)
    print(json.dumps(cards, indent=1))
    assert len(cards) == 2, cards
    for c in cards:
        assert len({t.split()[-1] for t in c["titles"]}) == 1, f"mixed card: {c}"
    # A wraps up over MCP (no session argument), B goes on
    res = a["mcp"].call("wrap_up_session", project=slug, note="A done.")
    print("wrap_up", json.dumps(res)[:500])
    b["mcp"].call("log_step", project=slug, title="mcp 9 from B", why="w")
    cards = _cards(ann, slug)
    ca, cb = _card_with(cards, "mcp 0 from A"), _card_with(cards, "mcp 0 from B")
    assert ca["note"] == "A done." and not cb["note"], cards
    assert "mcp 9 from B" in cb["titles"], cards
    # the step A left running is named in the wrap-up answer
    assert "long from A" in json.dumps(res) or "still_open" in json.dumps(res), res


def test_after_wrap_up_more_work_in_a_not_on_b(claude):
    ann, slug, box, hooks, start, wins = claude
    a, b = start("A"), start("B")
    a["mcp"].call("log_step", project=slug, title="first A", why="w")
    b["mcp"].call("log_step", project=slug, title="first B", why="w")
    a["mcp"].call("wrap_up_session", project=slug, note="A part 1 done.")
    a["mcp"].call("log_step", project=slug, title="later A", why="w")
    a["win"].bash("cairn note 'later A cli'")
    cards = _cards(ann, slug)
    print(json.dumps(cards, indent=1))
    cb = _card_with(cards, "first B")
    assert cb["titles"] == ["first B"], f"A's later work landed on B's card: {cards}"


def test_clear_in_window_a_new_card_for_a_only(claude):
    ann, slug, box, hooks, start, wins = claude
    a, b = start("A"), start("B")
    a["mcp"].call("log_step", project=slug, title="before clear A", why="w")
    b["mcp"].call("log_step", project=slug, title="before clear B", why="w")
    start("A", source="clear")  # /clear: same process, new session_id
    wins["A"]["mcp"].call("log_step", project=slug, title="after clear A", why="w")
    wins["A"]["win"].bash("cairn note 'after clear A cli'")
    b["mcp"].call("log_step", project=slug, title="after clear B", why="w")
    cards = _cards(ann, slug)
    print(json.dumps(cards, indent=1))
    assert _card_with(cards, "after clear A")["id"] == _card_with(cards, "after clear A cli")["id"]
    assert _card_with(cards, "after clear A")["id"] != _card_with(cards, "before clear A")["id"]
    cb = _card_with(cards, "before clear B")
    assert sorted(cb["titles"]) == ["after clear B", "before clear B"], cards


def test_resume_in_new_process_joins_old_card(claude):
    """`claude --resume`: a new process, the same session_id. Its work should go on the old card."""
    ann, slug, box, hooks, start, wins = claude
    a = start("A")
    sid = a["sid"]
    a["mcp"].call("log_step", project=slug, title="A day 1", why="w")
    a["win"].close()
    wins.pop("A")
    start("B")
    wins["B"]["mcp"].call("log_step", project=slug, title="B", why="w")
    start("A2", sid=sid, source="resume")
    wins["A2"]["mcp"].call("log_step", project=slug, title="A day 1 resumed", why="w")
    cards = _cards(ann, slug)
    print(json.dumps(cards, indent=1))
    assert _card_with(cards, "A day 1")["id"] == _card_with(cards, "A day 1 resumed")["id"], cards


RESTART = os.environ.get("CAIRN_E2E_RESTART")


@pytest.mark.skipif(not RESTART, reason="CAIRN_E2E_RESTART not set")
def test_server_restart_keeps_windows_apart(claude):
    """A deploy or restart in the middle of two long sessions: the windows do not run
    SessionStart again; their MCP calls must still go to their own cards."""
    ann, slug, box, hooks, start, wins = claude
    a, b = start("A"), start("B")
    a["mcp"].call("log_step", project=slug, title="pre A", why="w")
    b["mcp"].call("log_step", project=slug, title="pre B", why="w")
    p = subprocess.run([RESTART], capture_output=True, text=True, timeout=120)
    assert "up" in p.stdout, p.stdout + p.stderr
    a["mcp"] = McpH(a["mcp"].url, a["h"])
    b["mcp"] = McpH(b["mcp"].url, b["h"])
    a["mcp"].call("log_step", project=slug, title="post A", why="w")
    b["mcp"].call("log_step", project=slug, title="post B", why="w")
    a["win"].bash("cairn note 'post A cli'")
    cards = _cards(ann, slug)
    print(json.dumps(cards, indent=1))
    ca = _card_with(cards, "pre A")
    cb = _card_with(cards, "pre B")
    assert "post A" in ca["titles"] and "post B" in cb["titles"], (
        f"after a server restart MCP calls lose their window binding: {cards}"
    )


@pytest.mark.xfail(
    reason="known limit (docs/AGENTS.md): two windows with one token and no window id "
    "(Cursor; Codex without CAIRN_WINDOW) share one session card",
    strict=True,
)
@pytest.mark.parametrize("client", ["codex", "cursor"])
def test_other_clients_setup_and_two_windows(tmp_path, client):
    """Codex / Cursor: setup works, writes no token in the repo, and tells how two windows are
    kept apart. Two windows that call briefing(session=...) with their own key then work over
    MCP with the same headers (these clients have no headersHelper)."""
    ann = register(f"Ann {client}")
    slug = ann.project()
    pt = ann.token(None, ["read", "write"])
    box = AgentBox(tmp_path / "box")
    box.login(pt["token"], slug)
    p = box.setup("--client", client)
    print(p.stdout, p.stderr)
    assert p.returncode == 0, p.stdout + p.stderr
    files = {**box.repo_files()}
    for f in (box.home).rglob("*"):
        if f.is_file() and (".codex" in f.parts or ".cursor" in f.parts):
            files[str(f)] = f.read_text(errors="replace")
    print(json.dumps({k: v[:600] for k, v in files.items()}, indent=1))
    tok = box.run(["agent", "headers", "--raw"]).stdout.strip()
    assert tok.startswith("cairn_")
    for name, text in files.items():
        assert tok not in text, f"token in {name}"
    # two windows: same token, no window header; each says its session in briefing
    url = f"{BASE}/mcp?tools=core"
    h = {"Authorization": f"Bearer {tok}"}
    A, B = McpH(url, h), McpH(url, h)
    A.call("briefing", project=slug, session=f"{client}-A")
    B.call("briefing", project=slug, session=f"{client}-B")
    A.call("log_step", project=slug, title="step from A", why="w")
    B.call("log_step", project=slug, title="step from B", why="w")
    cards = _cards(ann, slug)
    print(json.dumps(cards, indent=1))
    mixed = [c for c in cards if len({t.split()[-1] for t in c["titles"]}) > 1]
    assert len(cards) == 2 and not mixed, f"{client}: two windows over MCP share a card: {cards}"
