"""Module B (log): runs API."""

import pytest
from sqlalchemy import select

from cairn.models import Dataset, Event, Issue, Link


@pytest.fixture
def setup(db, make_user, make_project, add_member, actor_for):
    ana = make_user("ana@example.org", "Ana")
    vic = make_user("vic@example.org", "Vic")
    out = make_user("out@example.org", "Out")
    p = make_project(ana, "private", slug="priv")
    pub = make_project(ana, "public", slug="pub")
    add_member(p, vic, "viewer")
    who = actor_for(ana).creator_fields()
    raw = Dataset(project_id=p.id, name="Raw", slug="raw", **who)
    clean = Dataset(project_id=p.id, name="Clean", slug="clean", **who)
    db.add_all([raw, clean])
    db.flush()
    issue = Issue(project_id=p.id, number=1, title="Bad stations in raw data", **who)
    db.add(issue)
    db.flush()
    db.add(
        Link(
            project_id=p.id,
            src_type="issue",
            src_id=issue.id,
            rel="affects",
            dst_type="dataset",
            dst_id=raw.id,
            **who,
        )
    )
    db.commit()
    return {
        "ana": ana,
        "vic": vic,
        "out": out,
        "p": p,
        "pub": pub,
        "raw": raw,
        "clean": clean,
        "issue": issue,
    }


def _run(client, slug="priv", **kw):
    body = {"name": "baseline", "group": "unet", "intent": "First try", "config": {"lr": 0.001}}
    body.update(kw)
    r = client.post(f"/api/projects/{slug}/runs", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_register_and_detail_with_lineage_and_issues(client, login, setup, db):
    login(client, setup["ana"])
    # a step made "clean" from "raw"
    client.post(
        "/api/projects/priv/steps",
        json={
            "title": "Clean",
            "stage": "data",
            "inputs": ["dataset:raw"],
            "outputs": ["dataset:clean"],
        },
    )
    run = _run(client, inputs=["dataset:clean"], status="running", metrics={"val_loss": 0.4})
    assert run["started_at"] and run["status"] == "running"
    assert [i["title"] for i in run["inputs"]] == ["Clean"]
    # upstream: clean -> step -> raw
    assert {u["type"] for u in run["upstream"]} == {"dataset", "step"}
    # the issue on raw affects the run through its lineage
    assert len(run["issues"]) == 1
    hit = run["issues"][0]
    assert (
        hit["issue"]["title"].endswith("Bad stations in raw data") and hit["via"]["title"] == "Raw"
    )
    assert hit["depth"] == 3
    # steps attached to the run
    client.post(
        "/api/projects/priv/steps", json={"title": "Launch", "stage": "train", "run_id": run["id"]}
    )
    d = client.get(f"/api/projects/priv/runs/{run['id']}").json()
    assert [s["title"] for s in d["steps"]] == ["Launch"]
    # events and search
    ev = db.scalar(select(Event).where(Event.kind == "run.registered"))
    assert ev.stage == "train" and ev.payload["group"] == "unet"
    hits = client.get("/api/projects/priv/search", params={"q": "baseline"}).json()["items"]
    assert any(h["type"] == "run" for h in hits)


def test_list_filters_groups_and_sort(client, login, setup):
    login(client, setup["ana"])
    _run(client, name="a", group="unet", status="done", metrics={"val_loss": 0.5})
    _run(client, name="b", group="unet", status="failed", metrics={"val_loss": 0.3})
    _run(client, name="c", group="vit", metrics={"val_loss": 0.9, "acc": 0.7})
    _run(client, name="d", group="")
    url = "/api/projects/priv/runs"
    assert client.get(url).json()["total"] == 4
    assert client.get(url, params={"group": "unet"}).json()["total"] == 2
    assert client.get(url, params={"group": "-"}).json()["total"] == 1
    assert client.get(url, params={"status": "done,failed"}).json()["total"] == 2
    assert client.get(url, params={"q": "vit"}).json()["total"] == 1
    names = [r["name"] for r in client.get(url, params={"sort": "metric:val_loss"}).json()["items"]]
    assert names == ["b", "a", "c", "d"]  # lower loss first, missing last
    names = [r["name"] for r in client.get(url, params={"sort": "name"}).json()["items"]]
    assert names == ["a", "b", "c", "d"]
    assert client.get(url, params={"sort": "nope"}).status_code == 422
    groups = client.get(f"{url}/groups").json()
    assert {g["group"]: g["count"] for g in groups} == {"": 1, "unet": 2, "vit": 1}


def test_compare(client, login, setup):
    login(client, setup["ana"])
    a = _run(
        client,
        name="a",
        config={"lr": 0.001, "model": {"depth": 4, "act": "relu"}},
        metrics={"val_loss": 0.5, "acc": 0.8},
    )
    b = _run(
        client,
        name="b",
        config={"lr": 0.01, "model": {"depth": 4}},
        metrics={"val_loss": 0.3, "acc": 0.7},
    )
    r = client.get("/api/projects/priv/runs/compare", params={"ids": f"{a['id']},{b['id']}"})
    assert r.status_code == 200, r.text
    c = r.json()
    rows = {row["key"]: row for row in c["config"]}
    assert rows["lr"]["differs"] and not rows["model.depth"]["differs"]
    assert rows["model.act"]["values"] == ["relu", None] and rows["model.act"]["differs"]
    assert c["config"][-1]["key"] == "model.depth"  # same values last
    m = {row["key"]: row for row in c["metrics"]}
    assert m["val_loss"]["best"] == 1 and m["val_loss"]["lower_is_better"] is True
    assert m["acc"]["best"] == 0
    assert client.get("/api/projects/priv/runs/compare", params={"ids": a["id"]}).status_code == 422
    assert (
        client.get("/api/projects/priv/runs/compare", params={"ids": f"{a['id']},nope"}).status_code
        == 404
    )


def test_patch_status_metrics_and_delete(client, login, setup, db):
    login(client, setup["ana"])
    a = _run(client, name="a")
    b = _run(client, name="b", compare_to=[a["id"]])
    assert [x["title"] for x in b["compare_runs"]] == ["a"]
    r = client.patch(f"/api/projects/priv/runs/{a['id']}", json={"status": "done"})
    assert r.status_code == 200 and r.json()["ended_at"]
    r = client.post(f"/api/projects/priv/runs/{a['id']}/metrics", json={"metrics": {"acc": 0.9}})
    assert r.json()["metrics"] == {"acc": 0.9}
    r = client.post(f"/api/projects/priv/runs/{a['id']}/metrics", json={"metrics": {"f1": 0.5}})
    assert r.json()["metrics"] == {"acc": 0.9, "f1": 0.5}
    kinds = [e.kind for e in db.scalars(select(Event).where(Event.entity_type == "run"))]
    assert "run.finished" in kinds and kinds.count("run.metrics_logged") == 2
    # inputs replace
    r = client.patch(f"/api/projects/priv/runs/{a['id']}", json={"inputs": ["dataset:raw"]})
    assert [i["title"] for i in r.json()["inputs"]] == ["Raw"]
    assert (
        client.patch(
            f"/api/projects/priv/runs/{a['id']}", json={"compare_to": ["nope"]}
        ).status_code
        == 422
    )
    # delete a: removed from b's compare_to
    assert client.delete(f"/api/projects/priv/runs/{a['id']}").status_code == 204
    assert client.get(f"/api/projects/priv/runs/{a['id']}").status_code == 404
    assert client.get(f"/api/projects/priv/runs/{b['id']}").json()["compare_to"] == []


def test_permissions(client, new_client, anon_client, login, setup, make_agent_token, db):
    login(client, setup["ana"])
    run = _run(client)
    url = "/api/projects/priv/runs"
    vc = login(new_client(), setup["vic"])
    assert vc.get(f"{url}/{run['id']}").status_code == 200
    assert vc.post(url, json={"name": "x"}).status_code == 403
    assert vc.patch(f"{url}/{run['id']}", json={"name": "y"}).status_code == 403
    assert vc.delete(f"{url}/{run['id']}").status_code == 403
    oc = login(new_client(), setup["out"])
    assert oc.get(url).status_code == 404
    assert anon_client.get(f"{url}/{run['id']}").status_code == 404
    # public: anonymous read
    pr = _run(client, slug="pub")
    assert anon_client.get("/api/projects/pub/runs").json()["total"] == 1
    assert anon_client.get(f"/api/projects/pub/runs/{pr['id']}").status_code == 200
    assert anon_client.post("/api/projects/pub/runs", json={"name": "x"}).status_code == 401
    # agent actor recorded
    h = make_agent_token(setup["ana"])
    r = anon_client.post(url, headers=h, json={"name": "agent run"})
    assert r.status_code == 201
    assert r.json()["created_by"]["agent"]["name"] == "claude-code"
    ev = db.scalar(select(Event).where(Event.entity_id == r.json()["id"]))
    assert ev.actor_agent_id == h.agent_id
