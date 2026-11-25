"""Scenario 39 (new): `?tools=core` lists <= 22 tools; a call outside the set works and carries a
hint; Cursor (first 40 tools only) sees every core tool; the header X-Cairn-Tools does the same;
no value keeps every tool (old clients)."""

from __future__ import annotations

import httpx

from conftest import BASE, Mcp, register, uid

CORE_PLAN = {
    "list_projects",
    "briefing",
    "search",
    "get_entity",
    "similar_items",
    "doing_now",
    "log_step",
    "start_step",
    "finish_step",
    "register_run",
    "find_runs",
    "share_result",
    "request_check",
    "report_issue",
    "record_decision",
    "add_comment",
    "create_task",
    "update_task",
    "claim_task",
    "trace",
    "check_my_session",
    "wrap_up_session",
}


def _names(m: Mcp) -> list[str]:
    return [t["name"] for t in m.tools()]


def test_core_set_lists_the_plan_tools_only():
    ann = register("Ann Sets")
    slug = ann.project()
    tok = ann.agent(slug)["token"]
    core = _names(Mcp(tok, "?tools=core"))
    assert len(core) == len(set(core))
    assert len(core) <= 22, f"core lists {len(core)} tools"
    assert set(core) == CORE_PLAN, (sorted(CORE_PLAN - set(core)), sorted(set(core) - CORE_PLAN))
    # header twin
    m = Mcp(tok)
    r = m.client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {tok}",
            "X-Cairn-Tools": "core",
        },
    )
    assert r.status_code == 200
    assert {t["name"] for t in r.json()["result"]["tools"]} == set(core)
    # no value: all tools (old clients keep working)
    every = _names(Mcp(tok))
    assert set(core) < set(every) and len(every) > 40, len(every)


def test_every_named_set_fits_cursor_and_is_known():
    info = httpx.get(f"{BASE}/mcp/toolsets", timeout=30)
    assert info.status_code == 200, info.text
    body = info.json()
    sets = body["sets"]
    assert body.get("recommended") == "core"
    for name, tools in sets.items():
        if name == "all":
            continue
        assert len(tools) <= 40, f"set {name} has {len(tools)} tools (Cursor sends only 40)"
        assert set(tools) >= CORE_PLAN, f"set {name} misses core tools"
    # every tool is in some set, at least in `all`
    assert set().union(*[set(v) for v in sets.values()]) == set(sets["all"])


def test_two_sets_and_out_of_set_call_with_hint():
    ann = register("Ann Sets2")
    slug = ann.project()
    tok = ann.agent(slug)["token"]
    a = ann.post(
        f"/api/projects/{slug}/runs",
        json={"name": f"a-{uid(4)}", "status": "done", "metrics": {"rmse": 0.8}},
    ).json()
    b = ann.post(
        f"/api/projects/{slug}/runs",
        json={"name": f"b-{uid(4)}", "status": "done", "metrics": {"rmse": 0.9}},
    ).json()
    both = set(_names(Mcp(tok, "?tools=core,review")))
    assert {"compare_runs", "get_rerun", "report_reproduction"} <= both
    assert len(both) <= 40

    m = Mcp(tok, "?tools=core")
    out = m.call("compare_runs", project=slug, runs=[f"run:{a['id']}", f"run:{b['id']}"])
    hint = str(out.get("hint") or "")
    assert "review" in hint and "?tools=core,review" in hint, out.get("hint")
    assert "rmse" in str(out), "compare_runs did not run"
    # an in-set call has no toolset hint
    out = m.call("find_runs", project=slug, where="rmse<0.85")
    assert "?tools=" not in str(out.get("hint") or ""), out.get("hint")
    ids = [r["id"] for r in out.get("runs") or out.get("items") or []]
    assert ids == [f"run:{a['id']}"], out

    # the briefing says which set is active and how to get more
    br = m.call("briefing", project=slug)
    line = str(br.get("tools") or "")
    assert "core" in line and "?tools=" in line, line


def test_unknown_set_name_is_not_silent():
    """A typo like ?tools=cor: the agent should learn that the set is unknown (today it silently
    gets every tool, which is the Cursor-40 problem again)."""
    ann = register("Ann Sets3")
    slug = ann.project()
    tok = ann.agent(slug)["token"]
    m = Mcp(tok, "?tools=cor")
    names = _names(m)
    br = m.call("briefing", project=slug)
    said = "cor" in str(br.get("tools") or "") and "unknown" in str(br).lower()
    assert len(names) <= 40 or said, (
        f"?tools=cor (typo) gives all {len(names)} tools with no word about the unknown set; "
        f"briefing tools line: {br.get('tools')!r}"
    )
