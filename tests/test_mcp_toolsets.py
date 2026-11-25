"""Item 2 (functional plan 2026-11-24): MCP toolsets, `/mcp?tools=core`.

Agents load a small set of tools; more sets are one URL parameter away. No parameter lists every
tool (old clients keep working). A tool outside the active set still runs and says which set has it.
"""

from __future__ import annotations

from typing import Any

import pytest

from cairn import mcp_server, mcp_tools

MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}

# tools the shared contract names that another lane adds (lane B); they join their sets when
# they exist and are skipped here until then
PENDING = {"find_runs", "get_upload_url", "report_reproduction"}
# tools that are only in "all" on purpose (so nothing is lost by accident when sets change)
ONLY_IN_ALL = {"ping", "whoami", "freeze_doc_numbers", "file_history", "vault_status"}


def rpc(
    client,
    headers: dict[str, str],
    method: str,
    params: dict[str, Any] | None = None,
    url: str = "/mcp",
) -> dict[str, Any]:
    r = client.post(
        url,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers={**MCP_HEADERS, **headers},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert "error" not in body, body
    return body["result"]


@pytest.fixture
def env(client, make_user, make_project, make_agent_token):
    ann = make_user("ann@example.org", "Ann")
    make_project(ann, slug="lab", name="Lab")
    return client, make_agent_token(ann, scopes=("read", "write"))


def _names(result: dict[str, Any]) -> set[str]:
    return {t["name"] for t in result["tools"]}


def test_set_sizes_and_names_exist():
    mcp_tools.load_all()
    existing = set(mcp_server.TOOLS)
    assert len(mcp_server.TOOLSETS["core"]) <= 22
    for name, tools in mcp_server.TOOLSETS.items():
        assert len(tools) <= 40, (name, len(tools))
        missing = {t for t in tools if t not in existing} - PENDING
        assert not missing, (name, missing)
        assert mcp_server.TOOLSETS["core"] <= tools


def test_tools_only_in_all_are_listed_here():
    """A new tool must be put in a set (or added to ONLY_IN_ALL on purpose)."""
    mcp_tools.load_all()
    in_a_set = set().union(*mcp_server.TOOLSETS.values())
    only_all = set(mcp_server.TOOLS) - in_a_set
    assert only_all == ONLY_IN_ALL


def test_parse_toolsets():
    assert mcp_server.parse_toolsets(None) is None
    assert mcp_server.parse_toolsets("") is None
    assert mcp_server.parse_toolsets("all") is None
    assert mcp_server.parse_toolsets("core,all") is None
    assert mcp_server.parse_toolsets("nonsense") == ("core",)  # a typo: the small set, not all
    assert mcp_server.parse_toolsets(" Core , review ") == ("core", "review")


def test_core_lists_only_core(env):
    client, tok = env
    names = _names(rpc(client, tok, "tools/list", url="/mcp?tools=core"))
    core = {t for t in mcp_server.TOOLSETS["core"] if t in mcp_server.TOOLS}
    assert names == core
    assert len(names) <= 22


def test_header_works_like_query(env):
    client, tok = env
    names = _names(rpc(client, {**tok, "X-Cairn-Tools": "core,review"}, "tools/list"))
    assert "compare_runs" in names and "briefing" in names
    assert "write_file" not in names
    assert len(names) <= 40


def test_no_parameter_lists_all(env):
    client, tok = env
    names = _names(rpc(client, tok, "tools/list"))
    mcp_tools.load_all()
    assert names == set(mcp_server.TOOLS)
    assert len(names) > 40


def test_call_outside_the_set_runs_with_a_hint(env):
    client, tok = env
    res = rpc(
        client,
        tok,
        "tools/call",
        {"name": "compare_runs", "arguments": {"project": "lab", "runs": []}},
        url="/mcp?tools=core",
    )
    text = res["content"][0]["text"]
    if res.get("isError"):
        # compare_runs needs 2 runs: the call ran (a tool answer, not "unknown tool")
        assert "Unknown tool" not in text
        res = rpc(
            client,
            tok,
            "tools/call",
            {"name": "list_sessions", "arguments": {"project": "lab"}},
            url="/mcp?tools=core",
        )
        assert not res.get("isError"), res
        hint = res["structuredContent"]["hint"]
        assert "list_sessions is in the 'review' set" in hint
        assert "?tools=core,review" in hint
    else:
        assert "?tools=core,review" in res["structuredContent"]["hint"]


def test_call_inside_the_set_has_no_hint(env):
    client, tok = env
    res = rpc(
        client,
        tok,
        "tools/call",
        {"name": "list_projects", "arguments": {}},
        url="/mcp?tools=core",
    )
    assert not res.get("isError")
    assert "hint" not in res["structuredContent"] or "set:" not in res["structuredContent"]["hint"]


def test_briefing_says_the_tools_line(env):
    client, tok = env
    res = rpc(
        client,
        tok,
        "tools/call",
        {"name": "briefing", "arguments": {"project": "lab"}},
        url="/mcp?tools=core",
    )
    line = res["structuredContent"]["tools"]
    assert line.startswith("Tools: core (")
    assert "?tools=core,review" in line


def test_toolsets_route_is_public_json(client):
    r = client.get("/mcp/toolsets")
    assert r.status_code == 200
    body = r.json()
    assert body["recommended"] == "core"
    assert "briefing" in body["sets"]["core"]
    assert body["counts"]["all"] == len(body["sets"]["all"])
