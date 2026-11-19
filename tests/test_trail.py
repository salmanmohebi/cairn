"""Final round, PLAN C4 (backend): step outcome and done_on, run trail fields, client_key
retries, and GET /trail-health."""

from __future__ import annotations

from datetime import timedelta

import pytest

from cairn import demo
from cairn.db import utcnow
from cairn.models.core import User
from cairn.models.log import Step

P = "/api/projects/lab"


@pytest.fixture
def lab(client, login, make_user, make_project):
    ana = make_user("ana@example.org", "Ana")
    make_project(ana, "private", slug="lab")
    login(client, ana)
    return client


def test_finish_takes_an_outcome_and_lists_sort_by_done_on(lab) -> None:
    s = lab.post(f"{P}/steps/start", json={"title": "Train unet", "stage": "train"}).json()
    r = lab.post(f"{P}/steps/{s['id']}/finish", json={"outcome": "RMSE 0.31 (was 0.40)"})
    assert r.status_code == 200, r.text
    assert r.json()["outcome"] == "RMSE 0.31 (was 0.40)" and r.json()["status"] == "done"
    # a step logged today about work done two weeks ago sorts by that day
    old = lab.post(f"{P}/steps", json={"title": "Old regrid", "done_on": "2020-01-02"}).json()
    lab.post(f"{P}/steps", json={"title": "Today"})
    titles = [x["title"] for x in lab.get(f"{P}/steps").json()["items"]]
    assert titles[-1] == "Old regrid"
    assert lab.get(f"{P}/steps?order=asc").json()["items"][0]["id"] == old["id"]
    # null clears done_on
    r = lab.patch(f"{P}/steps/{old['id']}", json={"done_on": None})
    assert r.status_code == 200 and r.json()["done_on"] is None


def test_client_key_retry_returns_the_same_row(lab, client, make_agent_token, db) -> None:
    ana = db.query(User).filter_by(email="ana@example.org").one()
    agent = make_agent_token(ana)
    body = {"title": "Regrid", "client_key": "abc-1"}
    a = client.post(f"{P}/steps", json=body, headers=agent)
    b = client.post(f"{P}/steps", json=body, headers=agent)
    assert a.status_code == b.status_code == 201
    assert a.json()["id"] == b.json()["id"]
    run = {"name": "unet", "client_key": "run-1"}
    assert (
        client.post(f"{P}/runs", json=run, headers=agent).json()["id"]
        == client.post(f"{P}/runs", json=run, headers=agent).json()["id"]
    )
    res = {"title": "It works", "client_key": "res-1"}
    first = client.post(f"{P}/findings", json=res, headers=agent).json()
    assert first["client_key"] == "res-1"
    assert client.post(f"{P}/findings", json=res, headers=agent).json()["id"] == first["id"]
    issue = {"title": "Gap", "client_key": "iss-1"}
    i1 = client.post(f"{P}/issues", json=issue, headers=agent).json()
    assert client.post(f"{P}/issues", json=issue, headers=agent).json()["id"] == i1["id"]
    # the same key from the person (no agent) is a different key space
    c = lab.post(f"{P}/steps", json=body).json()
    assert c["id"] != a.json()["id"]


def test_trail_health_counts_and_fixes(lab, db) -> None:
    empty = lab.get(f"{P}/trail-health").json()
    assert empty["ok"] is True and empty["counts"]["steps"] == 0 and empty["fixes"] == []
    good = lab.post(
        f"{P}/steps",
        json={
            "title": "Train",
            "stage": "train",
            "why": "Baseline",
            "git_commit": "a" * 40,
            "outcome": "RMSE 0.4",
        },
    ).json()
    lab.post(f"{P}/steps", json={"title": "Eval", "stage": "eval"})
    stale = lab.post(f"{P}/steps/start", json={"title": "Long job", "why": "Sweep"}).json()
    row = db.get(Step, stale["id"])
    row.started_at = utcnow() - timedelta(hours=30)
    db.commit()
    lab.post(f"{P}/runs", json={"name": "bare"})
    lab.post(
        f"{P}/runs",
        json={"name": "pinned", "code": {"commit": "b" * 40}, "environment": {"python": "3.12"}},
    )
    lab.post(f"{P}/runs", json={"name": "repo only", "code": {"repo": "x"}})
    r = lab.get(f"{P}/trail-health")
    assert r.status_code == 200, r.text
    out = r.json()
    c = out["counts"]
    assert (c["steps"], c["runs"]) == (3, 3)
    assert c["steps_without_commit"] == 1  # Eval
    assert c["steps_without_why"] == 1  # Eval
    assert c["steps_without_outcome"] == 1  # Eval (Long job is still running)
    assert c["stale_running_steps"] == 1
    assert c["runs_without_code"] == 2 and c["runs_without_environment"] == 2
    assert out["ok"] is False
    assert out["fixes"][0]["id"] == stale["id"]  # stale running steps first
    assert out["fixes"][0]["problems"] == ["stale_running"]
    by_title = {f["title"]: f for f in out["fixes"]}
    assert good["id"] not in {f["id"] for f in out["fixes"]}
    assert set(by_title["Eval"]["problems"]) == {"no_commit", "no_why", "no_outcome"}
    assert by_title["Eval"]["labels"][0] == out["problems"][by_title["Eval"]["problems"][0]]
    assert by_title["bare"]["problems"] == ["no_code", "no_environment"]
    assert by_title["repo only"]["problems"] == ["no_code", "no_environment"]
    assert "pinned" not in by_title
    assert by_title["bare"]["url"].startswith("/p/lab/runs/")


def test_trail_health_on_the_demo(settings, client, anon_client) -> None:
    demo.seed(settings)
    r = anon_client.get(f"/api/projects/{demo.DEMO_SLUG}/trail-health")
    assert r.status_code == 200, r.text  # the demo project is public
    out = r.json()
    assert out["counts"]["steps"] > 0 and out["counts"]["runs"] > 0
    for fix in out["fixes"]:
        assert fix["problems"] and len(fix["labels"]) == len(fix["problems"])
    # PLAN A7 "done when": anonymous readers of the public demo see no internal paths
    for url in ("locations", "steps", "runs"):
        items = anon_client.get(f"/api/projects/{demo.DEMO_SLUG}/{url}").json()["items"]
        assert items, url
        for it in items:
            assert it.get("root", "") == "" and it.get("access_note", "") == ""
            assert it.get("cwd", "") == "" and it.get("env", {}) == {}
            assert "host" not in (it.get("environment") or {})
