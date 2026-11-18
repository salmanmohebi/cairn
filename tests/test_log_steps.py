"""Module B (log): steps API."""

import pytest
from sqlalchemy import select

from cairn.models import Dataset, Event, Link


@pytest.fixture
def setup(db, make_user, make_project, add_member, actor_for):
    ana = make_user("ana@example.org", "Ana")
    ed = make_user("ed@example.org", "Ed")
    vic = make_user("vic@example.org", "Vic")
    out = make_user("out@example.org", "Out")
    priv = make_project(ana, "private", slug="priv")
    pub = make_project(ana, "public", slug="pub")
    add_member(priv, ed, "editor")
    add_member(priv, vic, "viewer")
    raw = Dataset(
        project_id=priv.id, name="Raw snow", slug="raw-snow", **actor_for(ana).creator_fields()
    )
    clean = Dataset(
        project_id=priv.id, name="Clean snow", slug="clean-snow", **actor_for(ana).creator_fields()
    )
    db.add_all([raw, clean])
    db.commit()
    return {
        "ana": ana,
        "ed": ed,
        "vic": vic,
        "out": out,
        "priv": priv,
        "pub": pub,
        "raw": raw,
        "clean": clean,
    }


def test_log_step_with_inputs_outputs(client, login, setup, db):
    login(client, setup["ed"])
    r = client.post(
        "/api/projects/priv/steps",
        json={
            "stage": "data",
            "title": "Clean the raw snow data",
            "why": "Remove bad stations",
            "how": "Drop rows with **flag=1**",
            "command": "python clean.py",
            "git_repo": "https://example.org/repo.git",
            "git_commit": "abc123",
            "inputs": ["dataset:raw-snow"],
            "outputs": [{"type": "dataset", "id": setup["clean"].id}],
        },
    )
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["status"] == "done" and s["source"] == "web" and s["stage"] == "data"
    assert [i["title"] for i in s["inputs"]] == ["Raw snow"]
    assert [o["title"] for o in s["outputs"]] == ["Clean snow"]
    assert s["created_by"]["user"]["name"] == "Ed"
    # links: step derived_from raw; clean produced_by step
    links = {(lk.src_type, lk.rel, lk.dst_type) for lk in db.scalars(select(Link))}
    assert ("step", "derived_from", "dataset") in links
    assert ("dataset", "produced_by", "step") in links
    ev = db.scalar(select(Event).where(Event.kind == "step.logged"))
    assert ev.stage == "data" and ev.payload["inputs"] == [f"dataset:{setup['raw'].id}"]
    # impact of the raw dataset reaches the step and the clean dataset
    imp = client.get(f"/api/projects/priv/impact/dataset/{setup['raw'].id}").json()["items"]
    assert {i["type"] for i in imp} == {"step", "dataset"}
    # search finds the step
    hits = client.get("/api/projects/priv/search", params={"q": "stations"}).json()
    assert any(h["type"] == "step" for h in hits["items"])
    # get + list with filters
    assert client.get(f"/api/projects/priv/steps/{s['id']}").json()["title"] == s["title"]
    lst = client.get("/api/projects/priv/steps", params={"stage": "data"}).json()
    assert lst["total"] == 1
    assert client.get("/api/projects/priv/steps", params={"stage": "train"}).json()["total"] == 0
    assert client.get("/api/projects/priv/steps", params={"q": "clean.py"}).json()["total"] == 1


def test_bad_refs_are_rejected(client, login, setup):
    login(client, setup["ana"])
    r = client.post("/api/projects/priv/steps", json={"title": "x", "inputs": ["dataset:nope"]})
    assert r.status_code == 422 and "not found" in r.json()["detail"]
    r = client.post("/api/projects/priv/steps", json={"title": "x", "inputs": ["bad"]})
    assert r.status_code == 422
    r = client.post("/api/projects/priv/steps", json={"title": "x", "run_id": "nope"})
    assert r.status_code == 422
    r = client.post("/api/projects/priv/steps", json={"title": "x", "stage": "cooking"})
    assert r.status_code == 422


def test_start_and_finish(client, login, setup, db):
    login(client, setup["ana"])
    r = client.post(
        "/api/projects/priv/steps/start",
        json={"title": "Train baseline", "stage": "train", "inputs": ["dataset:clean-snow"]},
    )
    assert r.status_code == 201
    s = r.json()
    assert s["status"] == "running" and s["started_at"]
    r = client.post(
        f"/api/projects/priv/steps/{s['id']}/finish",
        json={"exit_code": 1, "outputs": ["dataset:raw-snow"]},
    )
    assert r.status_code == 200, r.text
    f = r.json()
    assert f["status"] == "failed" and f["exit_code"] == 1 and f["ended_at"]
    assert f["duration_s"] is not None and len(f["outputs"]) == 1
    kinds = [e.kind for e in db.scalars(select(Event).order_by(Event.seq))]
    assert "step.started" in kinds and "step.finished" in kinds
    # finish with a non-final status is refused
    r = client.post(f"/api/projects/priv/steps/{s['id']}/finish", json={"status": "running"})
    assert r.status_code == 422


def test_patch_replaces_links_and_delete(client, login, setup, db):
    login(client, setup["ana"])
    s = client.post(
        "/api/projects/priv/steps", json={"title": "Step", "inputs": ["dataset:raw-snow"]}
    ).json()
    r = client.patch(
        f"/api/projects/priv/steps/{s['id']}",
        json={"why": "because", "inputs": ["dataset:clean-snow"], "outputs": []},
    )
    assert r.status_code == 200
    assert [i["title"] for i in r.json()["inputs"]] == ["Clean snow"]
    ev = db.scalars(select(Event).where(Event.kind == "step.updated")).all()
    assert (
        len(ev) == 1 and "links" in ev[0].payload["changed"] and "why" in ev[0].payload["changed"]
    )
    # no-op patch records nothing
    client.patch(f"/api/projects/priv/steps/{s['id']}", json={"why": "because"})
    assert len(db.scalars(select(Event).where(Event.kind == "step.updated")).all()) == 1
    assert client.delete(f"/api/projects/priv/steps/{s['id']}").status_code == 204
    assert client.get(f"/api/projects/priv/steps/{s['id']}").status_code == 404
    db.rollback()  # new read snapshot
    assert db.scalars(select(Link)).all() == []


def test_permissions(client, new_client, anon_client, login, setup, make_agent_token):
    url = "/api/projects/priv/steps"
    # viewer can read, not write
    vc = login(new_client(), setup["vic"])
    assert vc.get(url).status_code == 200
    assert vc.post(url, json={"title": "x"}).status_code == 403
    # outsider and anonymous get 404 on private
    oc = login(new_client(), setup["out"])
    assert oc.get(url).status_code == 404
    assert oc.post(url, json={"title": "x"}).status_code == 404
    assert anon_client.get(url).status_code == 404
    # read-only token cannot write
    h = make_agent_token(setup["ed"], scopes=("read",))
    assert anon_client.post(url, headers=h, json={"title": "x"}).status_code == 403
    # public project: anonymous can read, cannot write
    login(client, setup["ana"])
    s = client.post("/api/projects/pub/steps", json={"title": "Public step"}).json()
    assert anon_client.get("/api/projects/pub/steps").json()["total"] == 1
    assert anon_client.get(f"/api/projects/pub/steps/{s['id']}").status_code == 200
    assert anon_client.post("/api/projects/pub/steps", json={"title": "x"}).status_code == 401
    # a step id of another project is not visible through this project
    assert client.get(f"/api/projects/priv/steps/{s['id']}").status_code == 404


def test_agent_actor_recorded(anon_client, setup, make_agent_token, db):
    h = make_agent_token(setup["ed"], agent_name="claude-code")
    r = anon_client.post(
        "/api/projects/priv/steps", headers=h, json={"title": "Agent step", "stage": "code"}
    )
    assert r.status_code == 201
    s = r.json()
    assert s["source"] == "mcp"
    assert s["created_by"]["agent"]["name"] == "claude-code"
    assert s["created_by"]["user"]["name"] == "Ed"
    ev = db.scalar(select(Event).where(Event.kind == "step.logged"))
    assert ev.actor_agent_id == h.agent_id and ev.actor_user_id == h.user_id
    # filter by agent
    lst = anon_client.get("/api/projects/priv/steps", headers=h, params={"actor_kind": "agent"})
    assert lst.json()["total"] == 1
    lst = anon_client.get("/api/projects/priv/steps", headers=h, params={"actor_kind": "user"})
    assert lst.json()["total"] == 0
