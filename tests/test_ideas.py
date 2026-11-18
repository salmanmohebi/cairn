"""Module I: ideas API (create, list/filter/sort, votes, status, sub-ideas, test, evidence)."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.events import verify_chain
from cairn.models import Event, Link, Run, Task
from cairn.models.log import Finding

URL = "/api/projects/lab/ideas"


@pytest.fixture
def setup(db, make_user, make_project, add_member):
    ana = make_user("ana@example.org", "Ana")
    eve = make_user("eve@example.org", "Eve")
    vic = make_user("vic@example.org", "Vic")
    sam = make_user("sam@example.org", "Sam")
    priv = make_project(ana, "private", slug="lab")
    pub = make_project(ana, "public", slug="open")
    add_member(priv, eve, "editor")
    add_member(priv, vic, "viewer")
    return {"ana": ana, "eve": eve, "vic": vic, "sam": sam, "priv": priv, "pub": pub}


def _events(db, project_id, entity_id=None):
    db.rollback()
    stmt = select(Event).where(Event.project_id == project_id)
    if entity_id:
        stmt = stmt.where(Event.entity_id == entity_id)
    return list(db.scalars(stmt.order_by(Event.seq)))


def _new(client, title="Use snow depth as extra input", url=URL, **kw):
    r = client.post(url, json={"title": title, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def test_create_get_and_search(client, login, setup, db):
    login(client, setup["ana"])
    i = _new(
        client,
        title="  Add   terrain slope  ",
        body="Slope may explain melt.",
        motivation="Errors are high on steep slopes.",
        hypothesis="RMSE drops by 5%.",
        expected_outcome="Better melt timing.",
        effort="m",
        risk="low",
        tags=["Terrain", "terrain", " inputs "],
    )
    assert i["number"] == 1 and i["title"] == "Add terrain slope"
    assert i["tags"] == ["terrain", "inputs"]
    assert i["status"] == "raw" and i["score"] == 0 and i["source"] == "web"
    assert i["owner"]["name"] == "Ana"  # default owner = creator
    assert i["created_by"]["user"]["name"] == "Ana" and i["created_by"]["agent"] is None

    r = client.get(f"{URL}/1")
    assert r.status_code == 200
    d = r.json()
    assert d["hypothesis"] == "RMSE drops by 5%." and d["sub_ideas"] == [] and d["evidence"] == []
    assert client.get(f"{URL}/{i['id']}").json()["number"] == 1

    ev = _events(db, setup["priv"].id, i["id"])
    assert [e.kind for e in ev] == ["idea.created"]
    assert ev[0].payload["tags"] == ["terrain", "inputs"]

    hits = client.get("/api/projects/lab/search", params={"q": "slope"}).json()
    assert any(h["type"] == "idea" and h["id"] == i["id"] for h in hits["items"])


def test_validation(client, login, setup):
    login(client, setup["ana"])
    assert client.post(URL, json={"title": "   "}).status_code == 422
    assert client.post(URL, json={"title": "x", "effort": "xl"}).status_code == 422
    assert client.post(URL, json={"title": "x", "status": "done"}).status_code == 422
    r = client.post(URL, json={"title": "x", "owner_user_id": setup["sam"].id})
    assert r.status_code == 422  # owner must be a member
    assert client.post(URL, json={"title": "x", "parent": "99"}).status_code == 422
    assert client.get(f"{URL}/99").status_code == 404


def test_list_filters_and_sort(client, login, setup):
    login(client, setup["ana"])
    a = _new(client, "Alpha", tags=["data"])
    b = _new(client, "Bravo", tags=["model"], status="discussing")
    c = _new(client, "Charlie", tags=["data", "model"], owner_user_id=setup["eve"].id)
    client.post(f"{URL}/{b['number']}/vote", json={"value": 1})
    client.post(f"{URL}/{a['number']}/vote", json={"value": -1})

    items = client.get(URL).json()["items"]  # default sort: score
    assert [i["title"] for i in items] == ["Bravo", "Charlie", "Alpha"]
    assert [i["title"] for i in client.get(URL, params={"sort": "new"}).json()["items"]] == [
        "Charlie",
        "Bravo",
        "Alpha",
    ]
    by_status = client.get(URL, params={"sort": "status"}).json()["items"]
    assert by_status[-1]["title"] == "Bravo"  # discussing comes after raw
    assert client.get(URL, params={"status": "discussing"}).json()["total"] == 1
    assert client.get(URL, params={"status": "raw,discussing"}).json()["total"] == 3
    assert {i["title"] for i in client.get(URL, params={"tag": "data"}).json()["items"]} == {
        "Alpha",
        "Charlie",
    }
    assert client.get(URL, params={"owner": "me"}).json()["total"] == 2
    assert client.get(URL, params={"owner": setup["eve"].id}).json()["items"][0]["id"] == c["id"]
    assert client.get(URL, params={"q": "brav"}).json()["total"] == 1
    page = client.get(URL, params={"limit": 2, "offset": 2}).json()
    assert page["total"] == 3 and len(page["items"]) == 1

    stats = client.get(f"{URL}/stats").json()
    assert stats["total"] == 3 and stats["by_status"]["raw"] == 2
    assert stats["tags"][0] == {"tag": "data", "count": 2}


def test_votes(client, login, setup, new_client, db):
    login(client, setup["ana"])
    i = _new(client)
    n = i["number"]
    r = client.post(f"{URL}/{n}/vote", json={"value": 1})
    assert r.json()["score"] == 1 and r.json()["my_vote"] == 1 and r.json()["up"] == 1
    # voting the same again changes nothing
    assert client.post(f"{URL}/{n}/vote", json={"value": 1}).json()["score"] == 1
    eve = login(new_client(), setup["eve"])
    r = eve.post(f"{URL}/{n}/vote", json={"value": -1})
    assert r.json()["score"] == 0 and r.json()["down"] == 1 and r.json()["my_vote"] == -1
    r = client.post(f"{URL}/{n}/vote", json={"value": 0})
    assert r.json()["score"] == -1 and r.json()["my_vote"] == 0
    assert client.post(f"{URL}/{n}/vote", json={"value": 2}).status_code == 422
    kinds = [e.kind for e in _events(db, setup["priv"].id, i["id"])]
    assert kinds.count("idea.voted") == 3


def test_status_workflow_and_patch(client, login, setup, db):
    login(client, setup["ana"])
    i = _new(client)
    for st in ("discussing", "planned", "testing", "validated"):
        r = client.patch(f"{URL}/1", json={"status": st})
        assert r.status_code == 200 and r.json()["status"] == st
    r = client.patch(
        f"{URL}/1",
        json={"effort": None, "risk": "high", "tags": ["X"], "owner_user_id": setup["eve"].id},
    )
    assert r.json()["risk"] == "high" and r.json()["tags"] == ["x"]
    assert r.json()["owner"]["name"] == "Eve"
    r = client.patch(f"{URL}/1", json={"owner_user_id": None})
    assert r.json()["owner"] is None
    assert client.patch(f"{URL}/1", json={"status": "bogus"}).status_code == 422
    evs = [e for e in _events(db, setup["priv"].id, i["id"]) if e.kind == "idea.updated"]
    assert evs[0].summary.endswith("to discussing")
    assert evs[0].payload["changes"]["status"] == {"from": "raw", "to": "discussing"}
    # a patch with no real change records nothing
    before = len(_events(db, setup["priv"].id))
    client.patch(f"{URL}/1", json={"risk": "high"})
    assert len(_events(db, setup["priv"].id)) == before


def test_sub_ideas(client, login, setup):
    login(client, setup["ana"])
    parent = _new(client, "Better inputs")
    child = _new(client, "Add slope", parent=str(parent["number"]))
    assert child["parent"]["number"] == parent["number"]
    d = client.get(f"{URL}/{parent['number']}").json()
    assert [s["title"] for s in d["sub_ideas"]] == ["Add slope"]
    assert d["sub_idea_count"] == 1
    top = client.get(URL, params={"parent": "none"}).json()
    assert [i["title"] for i in top["items"]] == ["Better inputs"]
    assert client.get(URL, params={"parent": str(parent["number"])}).json()["total"] == 1
    # no cycles
    r = client.patch(f"{URL}/{parent['number']}", json={"parent": str(child["number"])})
    assert r.status_code == 422
    r = client.patch(f"{URL}/{parent['number']}", json={"parent": parent["id"]})
    assert r.status_code == 422
    # deleting the parent makes the child top-level
    assert client.delete(f"{URL}/{parent['number']}").status_code == 204
    assert client.get(f"{URL}/{child['number']}").json()["parent_idea_id"] is None


def test_test_this_idea_task_and_run(client, login, setup, db):
    login(client, setup["ana"])
    i = _new(client, "Add slope", hypothesis="RMSE drops.")
    r = client.post(f"{URL}/1/test", json={"kind": "task", "priority": "high"})
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["created"]["type"] == "task" and out["idea"]["status"] == "testing"
    db.rollback()
    task = db.get(Task, out["created"]["id"])
    assert task.title == "Test idea #1: Add slope" and task.priority == "high"
    assert "RMSE drops." in task.body
    rels = set(db.scalars(select(Link.rel).where(Link.src_id == task.id, Link.dst_id == i["id"])))
    assert "relates" in rels  # plus "mentions" from the [[idea:1]] wikilink in the body

    r = client.post(f"{URL}/1/test", json={"kind": "run", "title": "slope-v1", "group": "abl"})
    assert r.status_code == 201
    db.rollback()
    run = db.get(Run, r.json()["created"]["id"])
    assert run.status == "planned" and run.name == "slope-v1" and run.group == "abl"

    d = client.get(f"{URL}/1").json()
    assert {e["entity"]["type"] for e in d["evidence"]} == {"task", "run"}
    assert d["evidence_count"] == 2
    kinds = [e.kind for e in _events(db, setup["priv"].id)]
    assert "task.created" in kinds and "run.registered" in kinds
    assert kinds.count("idea.test_created") == 2
    assert verify_chain(db, setup["priv"].id)["ok"]

    # move_to_testing=false keeps the status
    _new(client, "Other", status="raw")
    r = client.post(f"{URL}/2/test", json={"kind": "task", "move_to_testing": False})
    assert r.json()["idea"]["status"] == "raw"


def test_evidence(client, login, setup, db, actor_for):
    login(client, setup["ana"])
    i = _new(client)
    f = Finding(
        project_id=setup["priv"].id, title="Slope helps", **actor_for(setup["ana"]).creator_fields()
    )
    db.add(f)
    db.commit()
    r = client.post(f"{URL}/1/evidence", json={"ref": f"finding:{f.id}"})
    assert r.status_code == 201, r.text
    ev = r.json()["evidence"]
    assert len(ev) == 1 and ev[0]["entity"]["title"] == "Slope helps" and ev[0]["rel"] == "evidence"
    assert client.post(f"{URL}/1/evidence", json={"ref": "run:nope"}).status_code == 422
    assert client.post(f"{URL}/1/evidence", json={"ref": "nonsense"}).status_code == 422
    assert client.post(f"{URL}/1/evidence", json={"ref": "idea:1"}).status_code == 422
    # a result that links the idea as its evidence also shows up (incoming link)
    db.add(
        Link(
            project_id=setup["priv"].id,
            src_type="finding",
            src_id=f.id,
            rel="evidence",
            dst_type="idea",
            dst_id=i["id"],
        )
    )
    db.commit()
    d = client.get(f"{URL}/1").json()
    assert {e["direction"] for e in d["evidence"]} == {"out", "in"}


def test_permissions(client, login, setup, new_client, anon_client, make_user_token):
    login(client, setup["ana"])
    _new(client)
    vic = login(new_client(), setup["vic"])
    assert vic.get(URL).status_code == 200
    assert vic.post(URL, json={"title": "x"}).status_code == 403
    assert vic.post(f"{URL}/1/vote", json={"value": 1}).status_code == 403
    assert vic.patch(f"{URL}/1", json={"status": "planned"}).status_code == 403
    assert vic.delete(f"{URL}/1").status_code == 403
    sam = login(new_client(), setup["sam"])
    assert sam.get(URL).status_code == 404
    assert sam.get(f"{URL}/1").status_code == 404
    assert anon_client.get(URL).status_code == 404
    assert anon_client.post(URL, json={"title": "x"}).status_code == 404
    ro = make_user_token(setup["ana"], ("read",))
    assert anon_client.get(URL, headers=ro).status_code == 200
    assert anon_client.post(URL, json={"title": "x"}, headers=ro).status_code == 403


def test_public_project_read_anonymously(client, login, setup, anon_client):
    login(client, setup["ana"])
    _new(client, "Open idea", url="/api/projects/open/ideas")
    r = anon_client.get("/api/projects/open/ideas")
    assert r.status_code == 200 and r.json()["total"] == 1
    assert r.json()["items"][0]["my_vote"] == 0
    assert anon_client.get("/api/projects/open/ideas/1").status_code == 200
    r = anon_client.post("/api/projects/open/ideas/1/vote", json={"value": 1})
    assert r.status_code == 401
    assert anon_client.post("/api/projects/open/ideas", json={"title": "x"}).status_code == 401


def test_agent_actor_recorded(anon_client, setup, make_agent_token, db):
    h = make_agent_token(setup["ana"])
    r = anon_client.post(URL, json={"title": "Agent idea"}, headers=h)
    assert r.status_code == 201, r.text
    i = r.json()
    assert i["created_by"]["agent"]["name"] == "claude-code"
    assert i["created_by"]["user"]["name"] == "Ana"
    assert i["source"] == "agent"
    r = anon_client.post(f"{URL}/1/vote", json={"value": 1}, headers=h)
    assert r.json()["score"] == 1
    ev = _events(db, setup["priv"].id, i["id"])
    assert all(e.actor_agent_id == h.agent_id and e.actor_user_id == h.user_id for e in ev)


def test_delete(client, login, setup, db):
    login(client, setup["ana"])
    i = _new(client)
    client.post(f"{URL}/1/vote", json={"value": 1})
    assert client.delete(f"{URL}/1").status_code == 204
    assert client.get(f"{URL}/1").status_code == 404
    assert _events(db, setup["priv"].id, i["id"])[-1].kind == "idea.deleted"
    hits = client.get("/api/projects/lab/search", params={"q": "snow"}).json()
    assert not any(h["type"] == "idea" for h in hits["items"])
