"""Scenario 46: agent write rate limits (30/min, 500/day) give a clear error with a retry hint,
and the bell does not flood (agent notify cap: 5 follow/reply items per person per hour;
mentions always come through).

The 500/day limit is not checked here: the 30/min limit makes 500 writes take 17 minutes.
"""

from __future__ import annotations

import re

from conftest import Mcp, join, register, rest


def test_mcp_write_limit_30_per_minute():
    ann = register("Ann Rate")
    slug = ann.project()
    m = Mcp(ann.agent(slug)["token"])
    ok = 0
    msg = ""
    for i in range(35):
        res = m.raw_call(
            "log_step", project=slug, title=f"Step {i}", why="rate test", client_key=f"rl-{i}"
        )
        if res.get("isError"):
            msg = res["content"][0]["text"]
            break
        ok += 1
    assert ok == 30, f"{ok} writes passed before the limit"
    assert re.search(r"try again in \d+ s", msg, re.I), msg
    assert "30 per minute" in msg, msg
    # reads still work under the write limit
    assert m.call("briefing", project=slug)["project"]["slug"] == slug


def test_rest_agent_writes_are_limited_too():
    """The same agent token over REST (the CLI, shell-only agents). docs/AGENTS.md says the
    limit is per token."""
    ann = register("Ann RestRate")
    slug = ann.project()
    c = rest(ann.agent(slug)["token"])
    codes = []
    for i in range(35):
        r = c.post(f"/api/projects/{slug}/steps", json={"title": f"REST step {i}", "why": "w"})
        codes.append(r.status_code)
        if r.status_code == 429:
            assert "try again" in r.text.lower(), r.text
            break
    assert 429 in codes, f"35 REST writes by one agent token in a few seconds, no limit: {codes}"


def test_bell_does_not_flood():
    ann = register("Ann Bell")
    slug = ann.project()
    bob = join(ann, slug, "editor", name="Bob Bell")
    idea = bob.post(
        f"/api/projects/{slug}/ideas", json={"title": "Bob's idea", "body": "try a UNet"}
    ).json()
    m = Mcp(ann.agent(slug)["token"])
    for i in range(12):
        m.call("add_comment", project=slug, target=f"idea:{idea['number']}", body=f"agent note {i}")
    handle = bob.get("/api/me").json()["user"].get("handle") or "Bob"
    m.call(
        "add_comment",
        project=slug,
        target=f"idea:{idea['number']}",
        body=f"@{handle} please look at note 3",
    )
    items = bob.get("/api/notifications", params={"project": slug, "limit": 100}).json()["items"]
    from_agent = [
        n
        for n in items
        if (n.get("actor") or {}).get("agent")
        or "agent" in str(n.get("event", {}).get("actor", ""))
    ]
    non_mention = [n for n in items if n.get("reason") != "mention"]
    mentions = [n for n in items if n.get("reason") == "mention"]
    print("bell:", [n.get("reason") for n in items])
    assert len(non_mention) <= 5, f"{len(non_mention)} bell items from 12 agent comments"
    assert len(non_mention) >= 1, "the agent comments gave no bell item at all (check the setup)"
    assert mentions, f"the @mention did not reach the bell: {[n.get('reason') for n in items]}"
    assert from_agent or items
