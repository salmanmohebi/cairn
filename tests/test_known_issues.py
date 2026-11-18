"""Regression: a data bug is reported once and every place that rests on the buggy data shows it.

Results, steps, runs (list), datasets (also derived ones) and feed cards carry `open_issues`;
writes through REST, MCP and the CLI warn when their inputs are affected.
"""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from cairn import cli

URL = "http://testserver"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def call(client, headers, tool: str, **args):
    r = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": args},
        },
        headers={**MCP_HEADERS, **headers},
    )
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert not res["isError"], res["content"][0]["text"]
    return res["structuredContent"]


@pytest.fixture
def world(client, login, make_user, make_project):
    ana = make_user("ana@example.org", "Ana")
    make_project(ana, slug="snow")
    login(client, ana)
    base = "/api/projects/snow"
    raw = client.post(f"{base}/datasets", json={"name": "Satellite snow", "slug": "sat"}).json()
    tiles = client.post(f"{base}/datasets", json={"name": "Tiles", "slug": "tiles"}).json()
    other = client.post(f"{base}/datasets", json={"name": "Clean", "slug": "clean"}).json()
    r = client.post(
        f"{base}/links",
        json={
            "src_type": "dataset",
            "src_id": tiles["id"],
            "rel": "derived_from",
            "dst_type": "dataset",
            "dst_id": raw["id"],
        },
    )
    assert r.status_code == 201, r.text
    issue = client.post(
        f"{base}/issues",
        json={"title": "Cloud mask is shifted", "affects": [{"type": "dataset", "id": "sat"}]},
    ).json()
    return {"ana": ana, "base": base, "raw": raw, "tiles": tiles, "other": other, "issue": issue}


def _numbers(hits: list[dict]) -> list[int]:
    return [h["issue"]["number"] for h in hits]


def test_open_issues_show_on_results_steps_runs_datasets_and_feed(client, world):
    base, num = world["base"], world["issue"]["number"]
    # a step that uses derived data: the POST answer already warns
    step = client.post(
        f"{base}/steps", json={"title": "Train", "why": "baseline", "inputs": ["dataset:tiles"]}
    ).json()
    assert _numbers(step["open_issues"]) == [num]
    assert step["open_issues"][0]["via"]["title"] == "Satellite snow"
    assert step["open_issues"][0]["depth"] == 2  # step -> tiles -> satellite snow
    clean_step = client.post(
        f"{base}/steps", json={"title": "Other", "why": "x", "inputs": ["dataset:clean"]}
    ).json()
    assert clean_step["open_issues"] == []

    run = client.post(f"{base}/runs", json={"name": "unet", "inputs": ["dataset:tiles"]}).json()
    assert _numbers(run["open_issues"]) == [num]
    runs = client.get(f"{base}/runs").json()["items"]
    assert _numbers(next(r for r in runs if r["name"] == "unet")["open_issues"]) == [num]

    result = client.post(
        f"{base}/findings",
        json={"title": "RMSE down", "status": "published", "evidence": [f"run:{run['id']}"]},
    ).json()
    assert _numbers(result["open_issues"]) == [num]
    assert _numbers(client.get(f"{base}/findings/{result['id']}").json()["open_issues"]) == [num]
    items = client.get(f"{base}/findings").json()["items"]
    assert _numbers(items[0]["open_issues"]) == [num]
    assert _numbers(client.get(f"{base}/steps/{step['id']}").json()["open_issues"]) == [num]

    datasets = {d["slug"]: d for d in client.get(f"{base}/datasets").json()["items"]}
    assert datasets["tiles"]["open_issue_count"] == 1
    assert _numbers(datasets["tiles"]["open_issues"]) == [num]
    assert datasets["sat"]["open_issues"][0]["depth"] == 0
    assert datasets["clean"]["open_issue_count"] == 0

    feed = client.get(f"{base}/feed").json()["items"]
    card = next(i for i in feed if i["type"] == "finding")
    assert _numbers(card["open_issues"]) == [num]

    # once the issue is fixed, the warnings go away
    r = client.patch(f"{base}/issues/{num}", json={"status": "fixed"})
    assert r.status_code == 200, r.text
    assert client.get(f"{base}/findings/{result['id']}").json()["open_issues"] == []
    assert client.get(f"{base}/datasets/tiles").json()["open_issue_count"] == 0


def test_mcp_write_tools_warn_about_affected_inputs(client, world, make_agent_token):
    tok = make_agent_token(world["ana"])
    out = call(
        client,
        tok,
        "log_step",
        project="snow",
        title="x",
        why="y",
        stage="train",
        inputs=["dataset:tiles"],
    )
    assert [a["number"] for a in out["affected_by"]] == [world["issue"]["number"]]
    assert "#1" in out["warning"]
    out = call(
        client, tok, "start_step", project="snow", title="s", why="y", inputs=["dataset:sat"]
    )
    assert out["affected_by"][0]["depth"] == 1  # the step uses the affected dataset
    out = call(
        client, tok, "register_run", project="snow", name="r1", intent="i", inputs=["dataset:tiles"]
    )
    assert out["affected_by"]
    out = call(
        client, tok, "log_step", project="snow", title="ok", why="y", inputs=["dataset:clean"]
    )
    assert "affected_by" not in out


def test_cli_warns_when_inputs_are_affected(app, world, make_agent_token, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("CAIRN_CONFIG", str(tmp_path / "cfg" / "config.toml"))
    for var in ("CAIRN_URL", "CAIRN_TOKEN", "CAIRN_PROJECT"):
        monkeypatch.delenv(var, raising=False)
    clients: list[TestClient] = []

    def factory(base_url: str, headers: dict[str, str]) -> TestClient:
        c = TestClient(app, base_url=base_url, headers=headers)
        clients.append(c)
        return c

    monkeypatch.setattr(cli, "CLIENT_FACTORY", factory)
    runner = CliRunner()
    tok = make_agent_token(world["ana"])
    res = runner.invoke(cli.app, ["login", "--url", URL, "--token", tok.token, "--project", "snow"])
    assert res.exit_code == 0, res.output
    res = runner.invoke(
        cli.app,
        ["step", "log", "--title", "t", "-m", "why", "--in", "dataset:tiles", "--no-git"],
    )
    assert res.exit_code == 0, res.output
    assert "Warning: issue #1 (open)" in res.output
    assert "Cloud mask is shifted" in res.output
    for c in clients:
        c.close()


def test_mark_fixed_records_the_fix_and_old_work_keeps_a_warning(
    client, world, db, make_agent_token
):
    """Regression: "Mark fixed" must be able to record what fixed the issue (`fixes` links),
    and results/runs/steps made before the fix must still say they were made with the bug."""
    from sqlalchemy import select

    from cairn.models.core import Event

    base, num = world["base"], world["issue"]["number"]
    step = client.post(
        f"{base}/steps", json={"title": "Train", "why": "baseline", "inputs": ["dataset:tiles"]}
    ).json()
    run = client.post(f"{base}/runs", json={"name": "unet", "inputs": ["dataset:tiles"]}).json()
    result = client.post(
        f"{base}/findings",
        json={"title": "RMSE down", "status": "published", "evidence": [f"run:{run['id']}"]},
    ).json()
    fix = client.post(
        f"{base}/steps",
        json={"title": "Shift the cloud mask back", "why": "fix #1", "inputs": ["dataset:sat"]},
    ).json()

    # only steps and runs can fix an issue
    r = client.patch(
        f"{base}/issues/{num}",
        json={"status": "fixed", "fixed_by": [{"type": "dataset", "id": "tiles"}]},
    )
    assert r.status_code == 422
    assert client.get(f"{base}/issues/{num}").json()["status"] == "open"

    r = client.patch(
        f"{base}/issues/{num}",
        json={
            "status": "fixed",
            "fixed_by": [{"type": "step", "id": fix["id"], "note": "moved by one pixel"}],
        },
    )
    assert r.status_code == 200, r.text
    issue = r.json()
    assert issue["status"] == "fixed"
    assert [f["id"] for f in issue["fixed_by"]] == [fix["id"]]
    db.expire_all()
    ev = db.scalars(
        select(Event).where(Event.kind == "issue.resolved").order_by(Event.seq.desc())
    ).first()
    assert ev.payload["fixed_by"] == [f"step:{fix['id']}"]
    db.rollback()  # end the read transaction (SQLite)

    # the warning stays on what was made before the fix, as a fixed issue
    res = client.get(f"{base}/findings/{result['id']}").json()
    assert res["open_issues"] == []
    assert _numbers(res["fixed_issues"]) == [num]
    assert res["fixed_issues"][0]["issue"]["status"] == "fixed"
    assert res["fixed_issues"][0]["fixed_at"]
    assert _numbers(client.get(f"{base}/runs/{run['id']}").json()["fixed_issues"]) == [num]
    runs = client.get(f"{base}/runs").json()["items"]
    assert _numbers(next(x for x in runs if x["id"] == run["id"])["fixed_issues"]) == [num]
    assert _numbers(client.get(f"{base}/steps/{step['id']}").json()["fixed_issues"]) == [num]
    feed = client.get(f"{base}/feed").json()["items"]
    card = next(i for i in feed if i["type"] == "finding")
    assert card["open_issues"] == [] and _numbers(card["fixed_issues"]) == [num]
    # the fixing step and new work made after the fix carry no warning
    assert client.get(f"{base}/steps/{fix['id']}").json()["fixed_issues"] == []
    new_run = client.post(f"{base}/runs", json={"name": "unet-v2", "inputs": ["dataset:tiles"]})
    assert new_run.json()["fixed_issues"] == [] and new_run.json()["open_issues"] == []

    # a fix can be linked later too (no status change): its own event
    run_fix = client.post(f"{base}/runs", json={"name": "rerun", "inputs": ["dataset:sat"]}).json()
    r = client.patch(
        f"{base}/issues/{num}", json={"fixed_by": [{"type": "run", "id": run_fix["id"]}]}
    )
    assert r.status_code == 200 and len(r.json()["fixed_by"]) == 2
    kinds = [
        e["kind"]
        for e in client.get(f"{base}/events", params={"entity_type": "issue"}).json()["items"]
    ]
    assert "issue.fix_linked" in kinds

    # reopened: the warning is an open issue again
    client.patch(f"{base}/issues/{num}", json={"status": "open"})
    res = client.get(f"{base}/findings/{result['id']}").json()
    assert _numbers(res["open_issues"]) == [num] and res["fixed_issues"] == []

    # fixed again over MCP: the fix time comes from the MCP event
    tok = make_agent_token(world["ana"])
    call(client, tok, "update_issue", project="snow", issue=str(num), status="fixed")
    res = client.get(f"{base}/findings/{result['id']}").json()
    assert res["open_issues"] == [] and _numbers(res["fixed_issues"]) == [num]
