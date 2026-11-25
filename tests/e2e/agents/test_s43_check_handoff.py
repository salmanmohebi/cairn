"""Scenario 43 (new): `check_my_session` lists open steps/runs/missing wrap-up; the next agent's
briefing shows the previous `next` handoff.

MCP, REST (/agent-sessions/current/check) and CLI (`cairn agent check`, `cairn brief`) twins; the
handoff reaches the same person's next session and an agent named in for_agent, never another
person's agent; the wrap-up fields are in the project folder (.cairn/events) so they survive a
rebuild.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from conftest import Mcp, cli, join, register, rest, uid

VAULT = os.environ.get("CAIRN_E2E_VAULT_DIR")


def test_check_lists_loose_ends_and_handoff_reaches_next_session(home):
    ann = register("Ann Handoff")
    slug = ann.project()
    base = f"/api/projects/{slug}"
    t = ann.post(f"{base}/tasks", json={"title": "Clean masks"}).json()
    ag = ann.agent(slug)
    m = Mcp(ag["token"], "?tools=core")
    k1 = f"claude-one-{uid(4)}"
    m.call("briefing", project=slug, session=k1)
    st = m.call("start_step", project=slug, title="Train", why="baseline")
    res = m.call("share_result", project=slug, title="UNet wins", body="rmse 0.80")
    m.call("record_decision", project=slug, title="Use ERA5", decision="x")
    m.call("claim_task", project=slug, task=str(t["number"]))
    m.call("report_issue", project=slug, title="NaN tiles", kind="data_bug")

    c = m.call("check_my_session", project=slug)
    kinds = {x["kind"]: x for x in c["items"]}
    assert {
        "step_running",
        "no_wrap_up",
        "result_no_evidence",
        "decision_proposed_no_links",
        "task_claimed_no_state",
        "issue_no_affects",
    } <= set(kinds), sorted(kinds)
    assert kinds["step_running"]["blocking"] and kinds["no_wrap_up"]["blocking"]
    assert not kinds["result_no_evidence"]["blocking"]
    assert (
        st["id"] in kinds["step_running"]["fix"] and "finish_step" in kinds["step_running"]["fix"]
    )

    # REST twin (what the Stop hook uses) and CLI twin give the same list
    r = rest(ag["token"]).get(f"{base}/agent-sessions/current/check", params={"session": k1})
    assert r.status_code == 200, r.text
    assert {x["kind"] for x in r.json()["items"]} == set(kinds)
    p = cli(
        ["agent", "check", "--json", "--session", k1],
        ag["token"],
        slug,
        home,
        env_extra={"CAIRN_AGENT_TOKEN": ag["token"]},
    )
    assert p.returncode in (0, 1), p.stdout + p.stderr
    assert {x["kind"] for x in json.loads(p.stdout)["items"]} == set(kinds), p.stdout

    # structured wrap-up; the answer still lists what is open
    w = m.call(
        "wrap_up_session",
        project=slug,
        note="Trained a baseline; sweep next.",
        next=["Rerun the sweep with seed 2"],
        open=[f"step:{st['id']}"],
        check=[f"result:{res['id']}"],
    )
    assert any(x["kind"] == "step_running" for x in w["still_open"]), w["still_open"]
    c2 = m.call("check_my_session", project=slug)
    assert "no_wrap_up" not in {x["kind"] for x in c2["items"]}

    # the next session of the same agent: handoff in the briefing (MCP and `cairn brief`)
    k2 = f"claude-two-{uid(4)}"
    b = m.call("briefing", project=slug, session=k2)
    hand = b.get("handoff") or {}
    assert hand.get("next") == ["Rerun the sweep with seed 2"], hand
    assert hand.get("open") == [f"step:{st['id']}"] and hand.get("from"), hand
    p = cli(
        ["brief", "--short", "--session", f"claude-three-{uid(4)}"],
        ag["token"],
        slug,
        home,
        env_extra={"CAIRN_AGENT_TOKEN": ag["token"]},
    )
    assert p.returncode == 0, p.stderr
    assert "Rerun the sweep with seed 2" in p.stdout, p.stdout
    assert len(p.stdout.strip().splitlines()) <= 15, p.stdout

    # another agent of the same person gets it too (same person's sessions)
    other = Mcp(ann.agent(slug)["token"])
    assert (other.call("briefing", project=slug).get("handoff") or {}).get("next") == [
        "Rerun the sweep with seed 2"
    ]

    # the wrap-up fields are in the project folder
    if VAULT:
        ev = "".join(
            f.read_text(errors="replace")
            for f in (Path(VAULT) / slug / ".cairn").rglob("*")
            if f.is_file()
        )
        assert "Rerun the sweep with seed 2" in ev, "wrap-up `next` not in .cairn/ files"


def test_handoff_is_not_shown_to_another_persons_agent_unless_named():
    ann = register("Ann Hand2")
    slug = ann.project()
    bob = join(ann, slug, "editor", name="Bob Hand2")
    m = Mcp(ann.agent(slug)["token"])
    m.call("briefing", project=slug, session="claude-x")
    m.call("log_step", project=slug, title="Clip", why="w")
    m.call("wrap_up_session", project=slug, note="Done", next=["Secret plan of Ann's agent"])
    bob_agent = bob.agent(slug)
    bm = Mcp(bob_agent["token"])
    b = bm.call("briefing", project=slug)
    assert "Secret plan of Ann's agent" not in json.dumps(b.get("handoff")), b.get("handoff")

    # for_agent names Bob's agent: now Bob's agent gets it
    m.call("briefing", project=slug, session="claude-y")
    m.call("log_step", project=slug, title="Clip 2", why="w")
    m.call(
        "wrap_up_session",
        project=slug,
        note="For Bob's agent",
        next=["Check the masks"],
        for_agent=bob_agent["name"],
    )
    b = bm.call("briefing", project=slug)
    assert (b.get("handoff") or {}).get("next") == ["Check the masks"], b.get("handoff")
