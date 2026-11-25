"""Scenario 39, round 2: what an agent really gets for odd ?tools= values (typo, mixed known and
unknown, case, header), and whether it is told. Pass: a typo never brings back the long list, the
agent is told in the briefing and in tools/list or results, and known names still work."""

from __future__ import annotations

import json

import httpx
import pytest

from conftest import BASE, MCP_HEADERS, Mcp, _json_or_sse, register

CORE_N = 22


def _names(m: Mcp) -> list[str]:
    return [t["name"] for t in m.tools()]


@pytest.fixture(scope="module")
def agent():
    ann = register("Ann Sets r2")
    slug = ann.project()
    return slug, ann.agent(slug)["token"]


@pytest.mark.parametrize(
    "q,want_max,must",
    [
        ("?tools=cor", CORE_N, {"log_step"}),  # typo -> small set
        ("?tools=core,bogus", CORE_N, {"log_step"}),  # one known, one unknown
        ("?tools=Core", CORE_N, {"log_step"}),  # case
        ("?tools=core,review", 40, {"compare_runs"}),
        ("?tools=%20core%20", CORE_N, {"log_step"}),  # spaces
    ],
)
def test_odd_values_stay_small(agent, q, want_max, must):
    slug, tok = agent
    names = _names(Mcp(tok, q))
    print(q, len(names))
    assert len(names) <= want_max, f"{q}: {len(names)} tools"
    assert must <= set(names), f"{q}: missing {must - set(names)}"


def test_typo_is_told_in_briefing_and_results(agent):
    slug, tok = agent
    m = Mcp(tok, "?tools=cor")
    br = m.call("briefing", project=slug)
    txt = json.dumps(br)
    print(br.get("tools"))
    assert "cor" in txt and "nknown" in txt, (
        f"briefing does not name the unknown set: {br.get('tools')}"
    )
    # an ordinary tool result also says it (the agent may never call briefing)
    res = m.call("list_projects")
    print(json.dumps(res)[:400])
    assert "nknown tool set" in json.dumps(res), "list_projects result has no word about ?tools=cor"


def test_header_typo_same_as_query(agent):
    slug, tok = agent
    m = Mcp(tok, "")
    h = {**MCP_HEADERS, "Authorization": f"Bearer {tok}", "X-Cairn-Tools": "cor"}
    r = httpx.post(
        f"{BASE}/mcp",
        headers=h,
        timeout=30,
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )
    names = [t["name"] for t in _json_or_sse(r)["result"]["tools"]]
    assert len(names) <= CORE_N, len(names)


def test_no_value_and_all_keep_every_tool(agent):
    slug, tok = agent
    n_none = len(_names(Mcp(tok, "")))
    n_all = len(_names(Mcp(tok, "?tools=all")))
    n_empty = len(_names(Mcp(tok, "?tools=")))
    print(n_none, n_all, n_empty)
    assert n_none == n_all == n_empty and n_all > 40


def test_toolsets_json_lists_every_set_small(agent):
    d = httpx.get(f"{BASE}/mcp/toolsets", timeout=30).json()
    for name, tools in d["sets"].items():
        if name != "all":
            assert len(tools) <= 40, (name, len(tools))
