"""Module O4: Weights & Biases link. The W&B GraphQL API is mocked (httpx.MockTransport); no
network. Keys are stored encrypted and never returned."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from typer.testing import CliRunner

from cairn import cli, wandb_client
from cairn.models import Event, Run, UserSecret
from cairn.secrets import decrypt

GOOD_KEY = "wandb-key-0123456789abcdef"


def _node(name, display, state="finished", group="sweep-1", summary=None, config=None, notes=""):
    return {
        "name": name,
        "displayName": display,
        "state": state,
        "group": group,
        "jobType": "train",
        "notes": notes,
        "tags": ["a"],
        "config": json.dumps(
            config or {"lr": {"value": 0.001, "desc": None}, "_wandb": {"value": {}}, "layers": 4}
        ),
        "summaryMetrics": json.dumps(
            summary or {"val/rmse": 0.42, "_step": 99, "_runtime": 12.5, "img": {"_type": "image"}}
        ),
        "createdAt": "2026-11-10T08:00:00",
        "heartbeatAt": "2026-11-10T10:00:00",
    }


class FakeWandb:
    """A tiny W&B GraphQL server: one entity "team", project "snow" with 3 runs (2 pages)."""

    def __init__(self) -> None:
        self.runs = [
            _node("aaa111", "baseline", notes="Baseline with default lr."),
            _node("bbb222", "bigger-model", state="running", summary={"val/rmse": 0.40}),
            _node("ccc333", "other-group", group="sweep-2", state="crashed"),
        ]
        self.calls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization", "")
        user, _, key = base64.b64decode(auth.split(" ", 1)[1]).decode().partition(":")
        if user != "api" or key != GOOD_KEY:
            return httpx.Response(401, json={"errors": [{"message": "unauthorized"}]})
        body = json.loads(request.content)
        q, v = body["query"], body["variables"]
        self.calls.append(q.split("(")[0].split()[-1])
        if "viewer" in q:
            return httpx.Response(200, json={"data": {"viewer": {"username": "ana",
                                                                  "entity": "team"}}})  # fmt: skip
        if v.get("entity") != "team" or v.get("project") != "snow":
            return httpx.Response(200, json={"data": {"project": None}})
        if "run(name" in q:
            node = next((r for r in self.runs if r["name"] == v["name"]), None)
            return httpx.Response(200, json={"data": {"project": {"run": node}}})
        if "runs(" in q:
            group = json.loads(v["filters"])["group"] if v.get("filters") else None
            rows = [r for r in self.runs if group is None or r["group"] == group]
            start = int(v["cursor"] or 0)
            page = rows[start : start + 2]
            more = start + 2 < len(rows)
            data = {
                "pageInfo": {"hasNextPage": more, "endCursor": str(start + 2) if more else None},
                "edges": [{"node": n} for n in page],
            }
            return httpx.Response(200, json={"data": {"project": {"runs": data}}})
        return httpx.Response(200, json={"data": {"project": {"name": "snow"}}})


@pytest.fixture
def fake() -> Iterator[FakeWandb]:
    f = FakeWandb()
    wandb_client.set_transport(httpx.MockTransport(f.handler))
    yield f
    wandb_client.set_transport(None)


@pytest.fixture
def team(make_user, make_project, add_member, make_agent_token):
    ana = make_user("ana@example.org", "Ana")
    vic = make_user("vic@example.org", "Vic")
    p = make_project(ana, "private", slug="lab")
    add_member(p, vic, "viewer")
    return {"ana": ana, "vic": vic, "p": p, "tok": make_agent_token(ana)}


# --------------------------------------------------------------------------- client


def test_parse_urls_and_cleaning():
    assert wandb_client.parse_run_url("https://wandb.ai/team/snow/runs/aaa111/overview?x=1") == (
        "team",
        "snow",
        "aaa111",
    )
    assert wandb_client.parse_run_url("https://example.org/team/snow/runs/a") is None
    assert wandb_client.parse_run_url("https://wandb.ai/team/snow") is None
    assert wandb_client.parse_run_url("") is None
    assert wandb_client.parse_target("team/snow") == ("team", "snow")
    assert wandb_client.parse_target("https://wandb.ai/team/snow/workspace") == ("team", "snow")
    with pytest.raises(wandb_client.WandbError):
        wandb_client.parse_target("snow")
    assert wandb_client.clean_config({"lr": {"value": 1, "desc": None}, "_x": 1, "b": [1]}) == {
        "b": [1],
        "lr": 1,
    }
    assert wandb_client.clean_summary('{"a": 1, "_step": 2, "img": {}, "n": NaN}') == {"a": 1}


def test_client_errors(fake):
    with pytest.raises(wandb_client.WandbError, match="did not accept"):
        wandb_client.WandbClient("wrong-key-123").viewer()
    c = wandb_client.WandbClient(GOOD_KEY)
    with pytest.raises(wandb_client.WandbError, match="not found"):
        c.get_run("team", "snow", "zzz")
    with pytest.raises(wandb_client.WandbError, match="not found"):
        list(c.list_runs("team", "nope"))
    runs = list(c.list_runs("team", "snow"))
    assert [r.id for r in runs] == ["aaa111", "bbb222", "ccc333"]  # two pages
    assert [r.status for r in runs] == ["done", "running", "failed"]
    assert [r.id for r in c.list_runs("team", "snow", group="sweep-2")] == ["ccc333"]
    with pytest.raises(wandb_client.WandbError):
        wandb_client.WandbClient("  ")

    def down(_request):
        raise httpx.ConnectError("no network")

    wandb_client.set_transport(httpx.MockTransport(down))
    with pytest.raises(wandb_client.WandbError, match="Cannot reach W&B"):
        wandb_client.WandbClient(GOOD_KEY).viewer()


# --------------------------------------------------------------------------- key


def test_key_lifecycle(client, login, team, db, fake, anon_client):
    assert anon_client.get("/api/me/wandb").status_code == 401
    login(client, team["ana"])
    assert client.get("/api/me/wandb").json()["connected"] is False
    r = client.put("/api/me/wandb", json={"api_key": "wrong-key-123"})
    assert r.status_code == 422 and "did not accept" in r.json()["detail"]
    r = client.put("/api/me/wandb", json={"api_key": GOOD_KEY})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out == {
        "connected": True,
        "login": "ana",
        "entity": "team",
        "last4": "cdef",
        "checked_at": out["checked_at"],
        "error": "",
    }
    assert GOOD_KEY not in r.text and GOOD_KEY not in client.get("/api/me/wandb").text
    row = db.scalar(select(UserSecret).where(UserSecret.kind == "wandb"))
    assert row.ciphertext != GOOD_KEY and decrypt(row.ciphertext) == GOOD_KEY
    assert client.post("/api/me/wandb/test").json()["error"] == ""
    # an agent cannot change the key
    r = anon_client.put("/api/me/wandb", json={"api_key": GOOD_KEY}, headers=team["tok"])
    assert r.status_code == 403
    assert client.delete("/api/me/wandb").status_code == 204
    assert client.get("/api/me/wandb").json()["connected"] is False
    assert client.post("/api/me/wandb/test").status_code == 404


def test_key_save_when_wandb_is_down_is_502(client, login, team):
    """W&B cannot be reached: nothing is saved, and the answer is 502 (not the user's fault)."""

    def down(_request):
        raise httpx.ConnectError("no network")

    wandb_client.set_transport(httpx.MockTransport(down))
    try:
        login(client, team["ana"])
        r = client.put("/api/me/wandb", json={"api_key": GOOD_KEY})
        assert r.status_code == 502 and "Cannot reach W&B" in r.json()["detail"]
        assert client.get("/api/me/wandb").json()["connected"] is False
    finally:
        wandb_client.set_transport(None)


# --------------------------------------------------------------------------- fetch


def _run(client, url="https://wandb.ai/team/snow/runs/aaa111"):
    r = client.post(
        "/api/projects/lab/runs",
        json={"name": "baseline", "intent": "Check the baseline", "tracker_url": url,
              "metrics": {"val/rmse": 0.5, "kept": 1}, "config": {"seed": 1}},
    )  # fmt: skip
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_fetch_run(client, login, team, db, fake, new_client):
    login(client, team["ana"])
    rid = _run(client)
    base = f"/api/projects/lab/runs/{rid}/wandb"
    info = client.get(base).json()
    assert info["linked"] is True and info["run_id"] == "aaa111" and info["has_key"] is False
    assert info["last_fetched_at"] is None
    r = client.post(f"{base}/fetch")
    assert r.status_code == 400 and "Account settings" in r.json()["detail"]
    client.put("/api/me/wandb", json={"api_key": GOOD_KEY})
    r = client.post(f"{base}/fetch")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["metrics_changed"] == ["val/rmse"] and out["config_changed"] == ["layers", "lr"]
    assert out["last_fetched_by"] == "Ana" and out["last_fetched_at"]
    db.rollback()
    db.expire_all()
    run = db.get(Run, rid)
    assert run.metrics == {"kept": 1, "val/rmse": 0.42}
    assert run.config == {"seed": 1, "lr": 0.001, "layers": 4}
    ev = db.scalar(select(Event).where(Event.kind == "run.wandb_fetched"))
    assert ev.payload["metrics"] == {"val/rmse": 0.42}
    # again: nothing new, still recorded as a fetch
    out = client.post(f"{base}/fetch").json()
    assert out["metrics_changed"] == [] and out["config_changed"] == []

    viewer = login(new_client(), team["vic"])
    assert viewer.get(base).status_code == 200
    assert viewer.post(f"{base}/fetch").status_code == 403

    # runs without a W&B link, and runs W&B does not know
    plain = _run(client, url="")
    assert client.get(f"/api/projects/lab/runs/{plain}/wandb").json()["linked"] is False
    assert client.post(f"/api/projects/lab/runs/{plain}/wandb/fetch").status_code == 422
    gone = _run(client, url="https://wandb.ai/team/snow/runs/zzz")
    r = client.post(f"/api/projects/lab/runs/{gone}/wandb/fetch")
    assert r.status_code == 422 and "not found" in r.json()["detail"]
    assert client.get("/api/projects/lab/runs/nope/wandb").status_code == 404


def test_fetch_by_agent_uses_its_person_key(client, login, team, db, fake, anon_client):
    login(client, team["ana"])
    client.put("/api/me/wandb", json={"api_key": GOOD_KEY})
    rid = _run(client)
    r = anon_client.post(f"/api/projects/lab/runs/{rid}/wandb/fetch", headers=team["tok"])
    assert r.status_code == 200, r.text
    assert r.json()["last_fetched_by"] == "claude-code (for Ana)"
    ev = db.scalar(select(Event).where(Event.kind == "run.wandb_fetched"))
    assert ev.actor_agent_id == team["tok"].agent_id


# --------------------------------------------------------------------------- import


def test_import_is_idempotent(client, login, team, db, fake):
    login(client, team["ana"])
    url = "/api/projects/lab/wandb/import"
    r = client.post(url, json={"target": "team/snow"})
    assert r.status_code == 400  # no key yet
    client.put("/api/me/wandb", json={"api_key": GOOD_KEY})
    dry = client.post(url, json={"target": "team/snow", "dry_run": True}).json()
    assert (dry["dry_run"], dry["created"], dry["updated"]) == (True, 3, 0)
    assert db.scalar(select(Run)) is None
    r = client.post(url, json={"target": "team/snow", "group": "sweep-1"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["created"], out["updated"], out["skipped"]) == (2, 0, 0)
    db.rollback()
    db.expire_all()
    runs = {r.name: r for r in db.scalars(select(Run))}
    assert set(runs) == {"baseline", "bigger-model"}
    b = runs["baseline"]
    assert b.group == "sweep-1" and b.status == "done" and b.intent == "Baseline with default lr."
    assert b.tracker_url == "https://wandb.ai/team/snow/runs/aaa111"
    assert b.metrics == {"val/rmse": 0.42} and b.config == {"layers": 4, "lr": 0.001}
    assert b.started_at is not None and b.ended_at is not None
    assert runs["bigger-model"].status == "running" and runs["bigger-model"].ended_at is None
    assert runs["bigger-model"].intent == "Imported from W&B (team/snow)."

    # same import again: nothing changes
    out = client.post(url, json={"target": "team/snow", "group": "sweep-1"}).json()
    assert (out["created"], out["updated"], out["skipped"]) == (0, 0, 2)
    # W&B moved on: the running run finished with a better metric
    fake.runs[1] = _node("bbb222", "bigger-model", summary={"val/rmse": 0.38})
    out = client.post(url, json={"target": "https://wandb.ai/team/snow"}).json()
    assert (out["created"], out["updated"], out["skipped"]) == (1, 1, 1)
    db.rollback()
    db.expire_all()
    big = db.scalar(select(Run).where(Run.name == "bigger-model"))
    assert big.status == "done" and big.metrics["val/rmse"] == 0.38 and big.ended_at is not None
    kinds = [e.kind for e in db.scalars(select(Event).where(Event.entity_type == "run"))]
    assert kinds.count("run.registered") == 3 and kinds.count("run.updated") == 1

    r = client.post(url, json={"target": "team/nope"})
    assert r.status_code == 422 and "not found" in r.json()["detail"]
    r = client.post(url, json={"target": "snow"})
    assert r.status_code == 422


def test_import_permissions_and_one_time_key(
    client, login, team, fake, new_client, anon_client, make_user
):
    url = "/api/projects/lab/wandb/import"
    viewer = login(new_client(), team["vic"])
    assert viewer.post(url, json={"target": "team/snow"}).status_code == 403
    out = make_user("out@example.org", "Out")
    assert login(new_client(), out).post(url, json={"target": "team/snow"}).status_code == 404
    assert anon_client.post(url, json={"target": "team/snow"}).status_code == 404
    # an agent may send a key once (WANDB_API_KEY of the CLI); it is not stored
    r = anon_client.post(url, json={"target": "team/snow", "api_key": GOOD_KEY},
                         headers=team["tok"])  # fmt: skip
    assert r.status_code == 200 and r.json()["created"] == 3
    login(client, team["ana"])
    assert client.get("/api/me/wandb").json()["connected"] is False


@pytest.fixture
def runner(app, tmp_path: Path, monkeypatch) -> Iterator[CliRunner]:
    monkeypatch.setenv("CAIRN_CONFIG", str(tmp_path / "cfg" / "config.toml"))
    for var in ("CAIRN_URL", "CAIRN_TOKEN", "CAIRN_PROJECT", "WANDB_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    clients: list[TestClient] = []

    def factory(base_url: str, headers: dict[str, str]) -> TestClient:
        c = TestClient(app, base_url=base_url, headers=headers)
        clients.append(c)
        return c

    monkeypatch.setattr(cli, "CLIENT_FACTORY", factory)
    yield CliRunner()
    for c in clients:
        c.close()


def test_cli_import_wandb(runner, team, fake, monkeypatch, db):
    res = runner.invoke(cli.app, ["login", "--url", "http://testserver", "--token",
                                  team["tok"].token, "--project", "lab"])  # fmt: skip
    assert res.exit_code == 0, res.output
    res = runner.invoke(cli.app, ["import", "wandb", "team/snow"])
    assert res.exit_code == 1 and "No W&B API key" in res.output
    monkeypatch.setenv("WANDB_API_KEY", GOOD_KEY)
    res = runner.invoke(cli.app, ["import", "wandb", "team/snow", "--group", "sweep-2",
                                  "--dry-run"])  # fmt: skip
    assert res.exit_code == 0, res.output
    assert "Dry run (nothing saved): would import 1 new" in res.output
    res = runner.invoke(cli.app, ["import", "wandb", "team/snow"])
    assert res.exit_code == 0, res.output
    assert "created  run       baseline" in res.output
    assert "Imported 3 new, 0 updated, 0 unchanged." in res.output
    res = runner.invoke(cli.app, ["import", "wandb", "team/snow", "-q"])
    assert "Imported 0 new, 0 updated, 3 unchanged." in res.output
    res = runner.invoke(cli.app, ["import", "wandb", "snow"])
    assert res.exit_code == 1 and "<entity>/<project>" in res.output


def test_cli_extras_digest_and_templates(runner, team, db):
    res = runner.invoke(cli.app, ["login", "--url", "http://testserver", "--token",
                                  team["tok"].token, "--project", "lab"])  # fmt: skip
    assert res.exit_code == 0, res.output
    res = runner.invoke(cli.app, ["extras", "digest", "--days", "3"])
    assert res.exit_code == 0, res.output
    assert res.output.startswith("# This week in ")
    res = runner.invoke(cli.app, ["extras", "digest", "--save"])
    assert res.exit_code == 0 and "Saved as doc: http://testserver/p/lab/docs/" in res.output
    res = runner.invoke(cli.app, ["extras", "templates"])
    assert res.exit_code == 0 and "ml-research" in res.output and "meeting-notes" in res.output
