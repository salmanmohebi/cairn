"""Night build lane B, items 3 (server rules) and 4 (find runs): the run query, GET /runs with
`where`, `columns=varying` and `format=csv`, the MCP tool find_runs, `cairn runs`, the faster
"Lost?" rule, synced runs, the same-run check with a seed, and the W&B fetch on a new link."""

from __future__ import annotations

import base64
import csv
import io
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from cairn import experiments as xp
from cairn.models import Dataset
from cairn.models.log import Run


@pytest.fixture
def lab(db, make_user, make_project, add_member, make_agent_token, actor_for):
    ana = make_user("ana@example.org", "Ana")
    tom = make_user("tom@example.org", "Tom")
    gus = make_user("gus@example.org", "Gus")
    p = make_project(ana, "private", slug="lab")
    add_member(p, tom, "editor")
    add_member(p, gus, "viewer")
    ds = Dataset(
        project_id=p.id, name="Snow daily", slug="snow-daily", version="v3",
        **actor_for(ana).creator_fields(),
    )  # fmt: skip
    db.add(ds)
    db.commit()
    return {"ana": ana, "tom": tom, "gus": gus, "p": p, "ds": ds, "tok": make_agent_token(ana)}


def _run(client, **kw):
    body = {"name": "r", "group": "sweep", "status": "done"}
    body.update(kw)
    r = client.post("/api/projects/lab/runs", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _sweep(client):
    """Six runs: lr x seed, plus one failed and one in another group."""
    out = {}
    for lr, rmse in ((0.1, 0.30), (0.01, 0.21), (0.001, 0.15)):
        for seed in (1, 2):
            out[(lr, seed)] = _run(
                client,
                name=f"lr{lr}-s{seed}",
                config={"lr": lr, "model": "unet", "seed": seed},
                seed=seed,
                metrics={"val_rmse": rmse + seed / 1000, "acc": 1 - rmse},
                inputs=["dataset:snow-daily"] if lr == 0.001 else [],
            )
    out["failed"] = _run(
        client, name="lr1-crash", config={"lr": 1.0, "model": "unet"}, status="failed"
    )
    out["other"] = _run(client, name="baseline", group="base", config={"lr": 0.01, "model": "mlp"})
    return out


# --------------------------------------------------------------------------- parser


PARSE_CASES = [
    ("lr<0.01", [("lr", "<", "0.01")], []),
    ("lr<0.01 val_rmse<0.2", [("lr", "<", "0.01"), ("val_rmse", "<", "0.2")], []),
    ("lr<0.01 and val_rmse<=0.2", [("lr", "<", "0.01"), ("val_rmse", "<=", "0.2")], []),
    ("config.model=unet", [("config.model", "=", "unet")], []),
    ("metric.acc>=0.9", [("metric.acc", ">=", "0.9")], []),
    ("status!=failed", [("status", "!=", "failed")], []),
    ("name~base", [("name", "~", "base")], []),
    ('name="a b"', [("name", "=", "a b")], []),
    ("lr = 0.1", [("lr", "=", "0.1")], []),
    ("data:snow-daily", [("data", "=", "snow-daily")], []),
    ("data:snow-daily@v3", [("data", "=", "snow-daily@v3")], []),
    ("trust:needs-check", [("trust", "=", "needs-check")], []),
    ("since:7d until:2026-11-20", [("since", "=", "7d"), ("until", "=", "2026-11-20")], []),
    ("by:lena agent:claude-code", [("by", "=", "lena"), ("agent", "=", "claude-code")], []),
    ("GROUP:sweep", [("group", "=", "sweep")], []),
    ("unet lr>1e-3", [("lr", ">", "1e-3")], ["unet"]),
    ("", [], []),
]


@pytest.mark.parametrize(("text", "terms", "words"), PARSE_CASES)
def test_parse_run_query(text, terms, words):
    q = xp.parse_run_query(text)
    assert [(t.field, t.op, t.value) for t in q.terms] == terms
    assert q.words == words


@pytest.mark.parametrize(
    ("text", "needle"),
    [
        ("lr<", "Cannot read"),
        ("lr<abc", "needs a number"),
        ("trust:maybe", "trust:checked"),
        ("since:yesterday", "not a date"),
        ("lr<0.1 or lr>1", "not supported"),
        ("data<3", 'Use "data:<value>"'),
    ],
)
def test_parse_errors_have_an_example(text, needle):
    with pytest.raises(xp.QueryError) as e:
        xp.parse_run_query(text)
    assert needle in str(e.value) and "Example:" in str(e.value)


# --------------------------------------------------------------------------- REST where


def _names(r):
    assert r.status_code == 200, r.text
    return sorted(i["name"] for i in r.json()["items"])


def test_where_through_rest(client, login, lab):
    login(client, lab["ana"])
    _sweep(client)
    base = "/api/projects/lab/runs"
    assert _names(client.get(base, params={"where": "lr<0.05 val_rmse<0.2"})) == [
        "lr0.001-s1",
        "lr0.001-s2",
    ]
    assert _names(client.get(base, params={"where": "lr=0.01"})) == [
        "baseline",
        "lr0.01-s1",
        "lr0.01-s2",
    ]
    assert _names(client.get(base, params={"where": "config.model=mlp"})) == ["baseline"]
    assert _names(client.get(base, params={"where": "status=failed"})) == ["lr1-crash"]
    assert _names(client.get(base, params={"where": "group=sweep seed=2 acc>0.75"})) == [
        "lr0.001-s2",
        "lr0.01-s2",
    ]
    assert _names(client.get(base, params={"where": "name~crash"})) == ["lr1-crash"]
    assert _names(client.get(base, params={"where": "data:snow-daily"})) == [
        "lr0.001-s1",
        "lr0.001-s2",
    ]
    assert _names(client.get(base, params={"where": "data:snow-daily@v3"})) == [
        "lr0.001-s1",
        "lr0.001-s2",
    ]
    assert _names(client.get(base, params={"where": "data:snow-daily@v2"})) == []
    assert len(_names(client.get(base, params={"where": "by:ana"}))) == 8
    assert _names(client.get(base, params={"where": "by:tom"})) == []
    assert len(_names(client.get(base, params={"where": "since:1d"}))) == 8
    assert _names(client.get(base, params={"where": "until:2000-01-01"})) == []
    assert len(_names(client.get(base, params={"where": "trust:unchecked"}))) == 8
    assert _names(client.get(base, params={"where": "trust:checked"})) == []
    # with the old filters, and sorted by a metric (best first, and reversed)
    r = client.get(base, params={"where": "lr<1", "group": "sweep", "sort": "metric:val_rmse"})
    assert r.json()["items"][0]["name"] == "lr0.001-s1"
    r = client.get(base, params={"where": "lr<1", "sort": "-metric:val_rmse"})
    assert r.json()["items"][0]["name"] == "lr0.1-s2"
    # a bad query: 400 with one clear sentence and an example
    r = client.get(base, params={"where": "lr<<1"})
    assert r.status_code == 400 and "Example:" in r.json()["detail"]


def test_varying_config_and_csv(client, login, lab):
    login(client, lab["ana"])
    _sweep(client)
    base = "/api/projects/lab/runs"
    r = client.get(base, params={"group": "sweep", "columns": "varying"})
    assert r.status_code == 200
    # lr and seed vary in the sweep; model does not (seed keys come last)
    assert r.json()["varying_config"] == ["lr", "seed"]
    assert client.get(base, params={"group": "sweep"}).json().get("varying_config") == []
    r = client.get(base, params={"format": "csv", "where": "group=sweep"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert len(rows) == 7  # one row per run
    head = list(rows[0])
    assert head[:8] == ["id", "name", "group", "status", "seed", "created", "commit", "tracker_url"]
    assert {"config.lr", "config.model", "metric.val_rmse", "metric.acc"} <= set(head)
    row = next(x for x in rows if x["name"] == "lr0.001-s1")
    assert float(row["config.lr"]) == 0.001 and float(row["metric.val_rmse"]) == pytest.approx(
        0.151
    )
    # fold: mean / std per seed group
    r = client.get(base, params={"format": "csv", "group": "sweep", "fold": "true"})
    rows = list(csv.DictReader(io.StringIO(r.text)))
    row = next(x for x in rows if x["name"] == "lr0.001-s1")
    assert row["seeds"] == "2" and row["seed_group"]
    assert float(row["metric.val_rmse.mean"]) == pytest.approx(0.1515)
    assert float(row["metric.val_rmse.std"]) > 0


# --------------------------------------------------------------------------- MCP + CLI


def test_find_runs_mcp_matches_rest(client, login, lab):
    from cairn.mcp_server import CairnToolError, run_tool

    login(client, lab["ana"])
    _sweep(client)
    where = "lr<0.05 val_rmse<0.2"
    rest = {
        i["id"]
        for i in client.get("/api/projects/lab/runs", params={"where": where}).json()["items"]
    }
    out = run_tool("find_runs", lab["tok"].token, project="lab", where=where)
    assert {r["id"].removeprefix("run:") for r in out["runs"]} == rest
    assert out["total"] == 2
    row = out["runs"][0]
    assert set(row) == {"id", "name", "group", "status", "seed", "config", "metrics"}
    assert set(row["config"]) <= {"lr", "seed"}  # only the settings that vary
    assert "compare_runs" in out["hint"]
    out = run_tool(
        "find_runs", lab["tok"].token, project="lab", group="sweep", sort="metric:val_rmse"
    )
    assert out["runs"][0]["name"] == "lr0.001-s1" and out["varying_config"] == ["lr", "seed"]
    with pytest.raises(CairnToolError, match="Example"):
        run_tool("find_runs", lab["tok"].token, project="lab", where="lr<")


def test_find_runs_caps_rows(client, login, lab, db, actor_for):
    from cairn.mcp_server import run_tool

    who = actor_for(lab["ana"]).creator_fields()
    for i in range(130):
        db.add(Run(project_id=lab["p"].id, name=f"r{i}", group="big", status="done",
                   config={"i": i}, metrics={"m": i / 10}, **who))  # fmt: skip
    db.commit()
    out = run_tool("find_runs", lab["tok"].token, project="lab", group="big", limit=500)
    assert out["total"] == 130
    assert len(out["runs"]) <= 100
    assert len(json.dumps(out["runs"])) < 6000  # about 4k characters
    assert "Showing" in out["hint"]


def test_cairn_runs_cli(client, login, lab, monkeypatch, tmp_path):
    from typer.testing import CliRunner

    from cairn import cli

    login(client, lab["ana"])
    runs = _sweep(client)
    monkeypatch.setattr(cli, "CLIENT_FACTORY", lambda url, headers: _proxy(client, headers))
    monkeypatch.setenv("CAIRN_URL", "http://testserver")
    monkeypatch.setenv("CAIRN_TOKEN", lab["tok"].token)
    monkeypatch.setenv("CAIRN_PROJECT", "lab")
    monkeypatch.setenv("CAIRN_OUTBOX", str(tmp_path / "outbox"))
    monkeypatch.setenv("HOME", str(tmp_path))
    runner = CliRunner()
    res = runner.invoke(cli.app, ["runs", "--where", "lr<0.05 val_rmse<0.2", "--json"])
    assert res.exit_code == 0, res.output
    ids = {i["id"] for i in json.loads(res.output)["items"]}
    assert ids == {runs[(0.001, 1)]["id"], runs[(0.001, 2)]["id"]}
    res = runner.invoke(cli.app, ["runs", "ls", "--group", "sweep", "--sort", "val_rmse"])
    assert res.exit_code == 0, res.output
    lines = res.output.splitlines()
    assert lines[0].split()[:5] == ["id", "name", "group", "status", "seed"]
    assert "lr" in lines[0].split() and lines[1].split()[1] == "lr0.001-s1"
    out = tmp_path / "runs.csv"
    res = runner.invoke(cli.app, ["runs", "export", "-o", str(out)])
    assert res.exit_code == 0 and "Wrote 8 run(s)" in res.output
    assert out.read_text().startswith("id,name,group")
    # --wait: the failed run makes the exit code 1; nothing is running, so no wait
    res = runner.invoke(cli.app, ["runs", "--group", "sweep", "--wait", "--every", "1"])
    assert res.exit_code == 1, res.output
    res = runner.invoke(cli.app, ["runs", "--group", "base", "--wait"])
    assert res.exit_code == 0 and "All runs finished" in res.output


def test_cairn_runs_wait_polls(client, login, lab, monkeypatch, tmp_path):
    from cairn import cli, cli_runs

    login(client, lab["ana"])
    run = _run(client, name="long", group="g1", status="running")
    monkeypatch.setattr(cli, "CLIENT_FACTORY", lambda url, headers: _proxy(client, headers))
    monkeypatch.setenv("CAIRN_URL", "http://testserver")
    monkeypatch.setenv("CAIRN_TOKEN", lab["tok"].token)
    monkeypatch.setenv("CAIRN_PROJECT", "lab")
    monkeypatch.setenv("CAIRN_OUTBOX", str(tmp_path / "outbox"))
    sleeps = []

    def fake_sleep(s):
        sleeps.append(s)
        assert len(sleeps) < 5, "the wait never ended"
        r = client.patch(
            f"/api/projects/lab/runs/{run['id']}", json={"status": "done"}, headers=lab["tok"]
        )
        assert r.status_code == 200, r.text

    assert cli_runs.wait_for_group(None, "g1", None, "1h", 5, sleep=fake_sleep) == 0
    assert sleeps == [5]


class _proxy(httpx.Client):
    """An httpx client that sends requests to the TestClient (the app in this process)."""

    def __init__(self, test_client, headers):
        self._tc = test_client
        self._headers = dict(headers)

    def request(self, method, url, **kw):  # noqa: ANN001, ANN003, ANN201
        headers = {**self._headers, **(kw.pop("headers", None) or {})}
        self._tc.cookies.clear()
        return self._tc.request(method, url, headers=headers, **kw)

    def close(self) -> None:
        pass


# --------------------------------------------------------------------------- item 3 rules


def _row(db, rid):
    db.rollback()  # end an old read snapshot (SQLite WAL), then read fresh
    return db.get(Run, rid)


def test_lost_after_three_missed_heartbeats(client, login, lab, db):
    login(client, lab["ana"])
    now = datetime.now(UTC)
    hb = _run(client, name="hb", status="running")
    row = _row(db, hb["id"])
    row.heartbeat_at = now - timedelta(minutes=31)
    row.updated_at = now - timedelta(minutes=31)
    row.started_at = row.created_at = now - timedelta(hours=2)
    db.commit()
    assert xp.is_lost(_row(db, hb["id"])) is True
    assert client.get(f"/api/projects/lab/runs/{hb['id']}").json()["lost"] is True
    row = _row(db, hb["id"])
    row.heartbeat_at = now - timedelta(minutes=29)
    db.commit()
    assert xp.is_lost(_row(db, hb["id"])) is False
    # no heartbeat at all: 47 hours is not lost yet, 49 hours is
    quiet = _run(client, name="quiet", status="running")
    row = _row(db, quiet["id"])
    row.heartbeat_at = None
    row.updated_at = row.started_at = row.created_at = now - timedelta(hours=47)
    db.commit()
    assert xp.is_lost(_row(db, quiet["id"])) is False
    row = _row(db, quiet["id"])
    row.updated_at = row.started_at = row.created_at = now - timedelta(hours=49)
    db.commit()
    assert xp.is_lost(_row(db, quiet["id"])) is True
    # the run query knows "lost"
    assert _names(client.get("/api/projects/lab/runs", params={"where": "status=lost"})) == [
        "quiet"
    ]


def test_synced_run_keeps_past_times_and_is_never_lost(client, login, lab, db):
    login(client, lab["ana"])
    start = datetime(2026, 11, 1, 8, 0, tzinfo=UTC)
    end = start + timedelta(hours=3)
    out = _run(
        client,
        name="offline",
        status="running",
        source="sync",
        started_at=start.isoformat(),
        heartbeat_at=(start + timedelta(minutes=10)).isoformat(),
        client_key="cli:01SYNC",
    )
    assert out["source"] == "sync"
    r = client.patch(
        f"/api/projects/lab/runs/{out['id']}",
        json={"ended_at": end.isoformat(), "heartbeat_at": end.isoformat()},
    )
    assert r.status_code == 200, r.text
    row = _row(db, out["id"])
    assert xp._aware(row.started_at) == start and xp._aware(row.ended_at) == end
    assert xp._aware(row.heartbeat_at) == end
    assert xp.is_lost(row) is False  # a synced run with an end is never "Lost?"
    r = client.patch(f"/api/projects/lab/runs/{out['id']}", json={"status": "done"})
    row = _row(db, out["id"])
    assert row.status == "done" and xp._aware(row.ended_at) == end  # the past end is kept
    # the same client_key again: the same run, duplicate true
    again = client.post(
        "/api/projects/lab/runs",
        json={"name": "offline", "status": "done", "client_key": "cli:01SYNC"},
    )
    assert again.json()["id"] == out["id"] and again.json()["duplicate"] is True
    assert again.headers.get("x-cairn-duplicate") == "true"


def test_same_run_check_with_config_and_seed(client, login, lab):
    login(client, lab["ana"])
    code = {"commit": "a" * 40, "dirty": False}
    first = _run(client, name="s1", config={"lr": 0.1}, seed=1, code=code)
    base = "/api/projects/lab/runs/same"
    conf = json.dumps({"lr": 0.1})
    hits = client.get(base, params={"commit": "a" * 40, "config": conf, "seed": "1"}).json()
    assert [h["id"] for h in hits] == [first["id"]]
    # another seed is a new repeat, not the same run
    assert client.get(base, params={"commit": "a" * 40, "config": conf, "seed": "2"}).json() == []
    # without a seed the old rule (code + config) still finds it
    assert len(client.get(base, params={"commit": "a" * 40, "config": conf}).json()) == 1


def test_wandb_link_fetches_metrics_in_background(client, login, lab, db, monkeypatch):
    from cairn import wandb_client
    from cairn.models import Event

    key = "wandb-key-0123456789abcdef"

    def handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization", "")
        user, _, k = base64.b64decode(auth.split(" ", 1)[1]).decode().partition(":")
        if k != key:
            return httpx.Response(401, json={"errors": [{"message": "unauthorized"}]})
        q = json.loads(request.content)["query"]
        if "viewer" in q:
            return httpx.Response(
                200, json={"data": {"viewer": {"username": "ana", "entity": "t"}}}
            )
        node = {
            "name": "abc123", "displayName": "x", "state": "finished", "group": "", "jobType": "",
            "notes": "", "tags": [], "config": json.dumps({"lr": {"value": 0.5}, "depth": {"value": 4}}),
            "summaryMetrics": json.dumps({"val_rmse": 0.9, "wandb_only": 1.5}),
            "createdAt": "2026-11-10T08:00:00", "heartbeatAt": "2026-11-10T10:00:00",
        }  # fmt: skip
        return httpx.Response(200, json={"data": {"project": {"run": node}}})

    wandb_client.set_transport(httpx.MockTransport(handler))
    try:
        login(client, lab["ana"])
        assert client.put("/api/me/wandb", json={"api_key": key}).status_code == 200
        out = _run(client, name="w", config={"lr": 0.1}, metrics={"val_rmse": 0.2})
        r = client.patch(
            f"/api/projects/lab/runs/{out['id']}",
            json={"tracker_url": "https://wandb.ai/t/p/runs/abc123"},
        )
        assert r.status_code == 200
        row = _row(db, out["id"])
        # W&B values are added; Cairn's own values win on clashes
        assert row.metrics == {"val_rmse": 0.2, "wandb_only": 1.5}
        assert row.config == {"lr": 0.1, "depth": 4}
        assert db.scalar(select(Event).where(Event.kind == "run.wandb_fetched")) is not None
    finally:
        wandb_client.set_transport(None)
