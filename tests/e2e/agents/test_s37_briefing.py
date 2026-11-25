"""Scenario 37: agent `briefing` fits in about 4k chars and shows rules, own open steps, tasks,
To approve (its proposals and what people did with them), changes since the last session."""

from __future__ import annotations

import json

import httpx
import pytest

from conftest import Mcp, register, uid

LIMIT = 4500  # "about 4k"; the server aims at 4,000


def _text_len(m: Mcp, slug: str) -> tuple[int, dict]:
    res = m.raw_call("briefing", project=slug)
    assert not res.get("isError"), res
    text = "".join(c.get("text", "") for c in res.get("content", []))
    return len(text), res["structuredContent"]


def test_briefing_content_and_size():
    ann = register("Ann Brief")
    slug = ann.project()
    base = f"/api/projects/{slug}"
    rules = "Always log the seed. Never touch the test split."
    r = ann.put(f"{base}/agent-rules", json={"agent_rules": rules})
    assert r.status_code == 200, r.text

    agent = ann.agent(slug)
    m = Mcp(agent["token"])
    m.call("briefing", project=slug)
    step = m.call("start_step", project=slug, title="Long training", why="baseline")
    task = m.call("create_task", project=slug, title="Agent task", assign_to_me=True)
    dec = m.call("record_decision", project=slug, title="Use ERA5", decision="ERA5 only")
    dec2 = m.call("record_decision", project=slug, title="Drop 2003", decision="drop it")
    m.call("wrap_up_session", project=slug, note="started training; proposed two decisions")

    # the person acts after the agent's session: accepts one proposal, declines the other,
    # and makes new things
    r = ann.patch(f"{base}/decisions/{dec['number']}", json={"status": "accepted"})
    assert r.status_code == 200, r.text
    r = ann.patch(f"{base}/decisions/{dec2['number']}", json={"status": "rejected"})
    assert r.status_code in (200, 422), r.text
    ann.post(f"{base}/issues", json={"title": "Glacier pixels are zero", "kind": "data_bug"})
    ann.post(f"{base}/tasks", json={"title": "Person task after session"})

    n, b = _text_len(m, slug)
    assert b["rules_for_agents"].startswith("Always log the seed"), b["rules_for_agents"]
    assert any(
        s.get("ref", "").endswith(step["id"]) or step["id"] in json.dumps(s)
        for s in b["your_running_steps"]
    ), b["your_running_steps"]
    assert any(
        str(task["number"]) in json.dumps(t) or task["id"] in json.dumps(t) for t in b["your_tasks"]
    ), b["your_tasks"]
    since = json.dumps(b["since_your_last_session"])
    assert "Glacier pixels" in since or b["changes_since_last_session"] >= 3, since
    assert b["changes_since_last_session"] >= 3
    w = json.dumps(b.get("waiting_for_you"))
    assert "accepted" in w.lower(), f"waiting_for_you does not say the decision was accepted: {w}"
    assert n <= LIMIT, f"briefing text is {n} chars"


def test_briefing_stays_small_in_a_busy_project():
    """Many items, long rules and a long Start here: the answer must come back fast and small.

    Known bug at 029f0a8: mcp_server._fit loops forever when start_here is cut to 301 chars
    and the JSON is still over 4,000 (rules_for_agents is never cut), so the call never answers
    and a server thread spins at 100 % CPU. The call uses a 20 s timeout so the run goes on.
    WARNING: when this fails, restart the server (a thread keeps spinning)."""
    ann = register("Ann Busy")
    slug = ann.project()
    base = f"/api/projects/{slug}"
    ann.put(f"{base}/agent-rules", json={"agent_rules": "Rule. " * 300})
    ann.patch(f"/api/projects/{slug}", json={"start_here": "Read this first. " * 200})
    for i in range(25):
        ann.post(
            f"{base}/issues",
            json={
                "title": f"Issue {i} {uid(4)}",
                "kind": "data_bug",
                "workaround": "use the 2002 tiles " * 10,
            },
        )
        ann.post(f"{base}/decisions", json={"title": f"Decision {i}", "decision": "x " * 60})
    agent = ann.agent(slug)
    m = Mcp(agent["token"], timeout=20)
    for i in range(12):
        m.call("start_step", project=slug, title=f"Step {i} " + "long " * 30, why="w")
        m.call("create_task", project=slug, title=f"Task {i}", assign_to_me=True)
    try:
        n, b = _text_len(m, slug)
    except httpx.TimeoutException:
        pytest.fail("briefing did not answer within 20 s (mcp_server._fit endless loop)")
    assert n <= LIMIT, f"busy briefing text is {n} chars"
    assert b["rules_for_agents"], "rules must stay in the briefing"
    assert b["your_running_steps"], "own running steps must stay"
