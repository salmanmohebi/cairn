"""Scenario 38: a retried create with the same client_key (MCP and REST) gives one row and
`duplicate: true`."""

from __future__ import annotations

import pytest

from conftest import Mcp, register, rest, uid


@pytest.fixture
def lab():
    ann = register("Ann Keys")
    slug = ann.project()
    ds = ann.post(f"/api/projects/{slug}/datasets", json={"name": f"snow {uid(4)}"}).json()
    agent = ann.agent(slug)
    return ann, slug, ds, agent


def _mcp_creates(slug: str, ds_slug: str) -> list[tuple[str, dict]]:
    return [
        ("log_step", {"title": "Clip masks", "why": "NaN borders"}),
        ("start_step", {"title": "Train long", "why": "baseline"}),
        ("register_run", {"name": f"run-{uid(4)}", "intent": "baseline"}),
        ("share_result", {"title": "UNet wins", "body": "RMSE 0.8"}),
        ("report_issue", {"title": "Zero pixels over glaciers", "kind": "data_bug"}),
        ("create_task", {"title": "Clean the masks"}),
        ("record_decision", {"title": "Use ERA5", "decision": "ERA5 only"}),
        ("propose_idea", {"title": "Try a UNet", "body": "A UNet may beat the CNN."}),
        ("add_dataset", {"name": f"era5 {uid(4)}"}),
        ("add_comment", {"target": f"dataset:{ds_slug}", "body": "Looks fine"}),
        ("start_thread", {"title": "Which split?", "body": "2020 or 2021?"}),
        ("add_pointer", {"owner": f"dataset:{ds_slug}", "path": f"/data/{uid(4)}.zarr"}),
    ]


def _id(out: dict) -> str:
    for k in ("id", "slug", "number", "key", "ref"):
        if out.get(k) not in (None, ""):
            return str(out[k])
    raise AssertionError(f"no id in {out}")


def test_mcp_client_key_retry(lab):
    ann, slug, ds, agent = lab
    m = Mcp(agent["token"])
    tools = {t["name"]: t for t in m.tools()}
    problems = []
    for tool, args in _mcp_creates(slug, ds["slug"]):
        props = tools[tool]["inputSchema"].get("properties", {})
        if "client_key" not in props:
            problems.append(f"{tool}: no client_key parameter")
            continue
        if tool == "add_pointer" and "owner" not in props:
            # name of the owner parameter differs; find it
            owner_key = next((k for k in props if k.startswith("owner") or k == "target"), None)
            args = {owner_key: args.pop("owner"), **args} if owner_key else args
        key = f"k-{tool}-{uid()}"
        first = m.call(tool, project=slug, client_key=key, **args)
        again = m.call(tool, project=slug, client_key=key, **args)
        if _id(first) != _id(again):
            problems.append(f"{tool}: retry made a second row ({_id(first)} vs {_id(again)})")
        if again.get("duplicate") is not True:
            problems.append(f"{tool}: retry answer has no duplicate=true: {list(again)[:12]}")
        if first.get("duplicate"):
            problems.append(f"{tool}: first call says duplicate")
    assert not problems, "\n".join(problems)


REST_CREATES = [
    ("steps", {"title": "Clip masks", "why": "NaN borders"}),
    ("runs", {"name": "r-x", "status": "running"}),
    ("findings", {"title": "UNet wins", "body": "x"}),
    ("issues", {"title": "NaN borders", "kind": "data_bug"}),
    ("tasks", {"title": "Clean"}),
    ("decisions", {"title": "Use ERA5", "decision": "ERA5 only"}),
    ("ideas", {"title": "Try UNet", "body": "maybe"}),
]


def _retry(client, base, who):
    out = {}
    for path, body in REST_CREATES:
        key = f"rk-{who}-{path}-{uid()}"
        body = {**body, "client_key": key}
        if path == "runs":
            body["name"] = f"r-{uid(4)}"
        a = client.post(f"{base}/{path}", json=body)
        b = client.post(f"{base}/{path}", json=body)
        out[path] = (a, b)
    return out


def test_rest_client_key_retry_one_row(lab):
    """The core: the same key again returns the first row (person token and agent token)."""
    ann, slug, ds, agent = lab
    base = f"/api/projects/{slug}"
    problems = []
    for who, client in (("agent", rest(agent["token"])), ("person", ann.client)):
        for path, (a, b) in _retry(client, base, who).items():
            if a.status_code == 403 and who == "agent":
                continue  # see test_rest_log_token_can_create_like_mcp
            if a.status_code != 201 or b.status_code not in (200, 201):
                problems.append(f"{who} {path}: {a.status_code}/{b.status_code} {b.text[:200]}")
            elif a.json()["id"] != b.json()["id"]:
                problems.append(f"{who} {path}: second row made")
    rows = ann.get(f"{base}/tasks").json()["items"]
    keys = [r.get("client_key") for r in rows if r.get("client_key")]
    assert len(keys) == len(set(keys)), keys
    assert not problems, "\n".join(problems)


def test_rest_retry_says_duplicate(lab):
    """Plan: REST retries answer duplicate: true too (so a client knows nothing new was made)."""
    ann, slug, ds, agent = lab
    base = f"/api/projects/{slug}"
    missing = [
        p
        for p, (a, b) in _retry(ann.client, base, "person").items()
        if b.status_code in (200, 201) and b.json().get("duplicate") is not True
    ]
    assert not missing, f"REST retry answers without duplicate=true: {missing}"


def test_rest_log_token_can_create_like_mcp(lab):
    """A log token may create_task and record_decision(proposed) over MCP; the REST twin (CLI,
    shell-only agents) must allow the same."""
    ann, slug, ds, agent = lab
    base = f"/api/projects/{slug}"
    c = rest(agent["token"])
    m = Mcp(agent["token"])
    m.call("create_task", project=slug, title="MCP task")
    m.call("record_decision", project=slug, title="MCP dec", decision="x")
    refused = []
    for path, body in [
        ("tasks", {"title": "REST task"}),
        ("decisions", {"title": "REST dec", "decision": "x", "status": "proposed"}),
        ("meetings", {"title": "REST meeting"}),
    ]:
        r = c.post(f"{base}/{path}", json=body)
        if r.status_code == 403:
            refused.append(f"POST {path}: 403 {r.json().get('detail')}")
    assert not refused, "log token: MCP allows, REST refuses:\n" + "\n".join(refused)
