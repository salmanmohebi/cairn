"""Module D: decisions API (ADR log, status, supersede chain, permissions, events)."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from cairn.events import verify_chain
from cairn.models import Event, Link, Meeting

URL = "/api/projects/lab/decisions"


@pytest.fixture
def setup(db, make_user, make_project, add_member, actor_for):
    ana = make_user("ana@example.org", "Ana")
    eve = make_user("eve@example.org", "Eve")
    vic = make_user("vic@example.org", "Vic")
    sam = make_user("sam@example.org", "Sam")
    priv = make_project(ana, "private", slug="lab")
    make_project(ana, "public", slug="open")
    add_member(priv, eve, "editor")
    add_member(priv, vic, "viewer")
    meeting = Meeting(
        project_id=priv.id,
        date=date(2026, 3, 2),
        title="Kickoff",
        **actor_for(ana).creator_fields(),
    )
    db.add(meeting)
    db.commit()
    return {"ana": ana, "eve": eve, "vic": vic, "sam": sam, "priv": priv, "m": meeting}


def _events(db, project_id, entity_id):
    db.rollback()  # end the read snapshot (SQLite WAL)
    return list(
        db.scalars(
            select(Event)
            .where(Event.project_id == project_id, Event.entity_id == entity_id)
            .order_by(Event.seq)
        )
    )


def test_create_get_list(client, login, setup, db):
    login(client, setup["ana"])
    r = client.post(
        URL,
        json={
            "title": "Use 1 km grid",
            "context": "Models need a common grid.",
            "decision": "We regrid all inputs to 1 km.",
            "alternatives": "- 500 m (too big)\n- native grids",
            "source_meeting_id": setup["m"].id,
        },
    )
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["number"] == 1 and d["status"] == "proposed" and d["decided_on"] is None
    assert d["source_meeting"]["title"] == "Kickoff"
    assert d["chain"] == [
        {
            "id": d["id"],
            "number": 1,
            "title": "Use 1 km grid",
            "status": "proposed",
            "decided_on": None,
        }
    ]
    assert d["superseded_by"] is None and d["supersedes"] == []

    r = client.post(URL, json={"title": "Train on GPUs", "status": "accepted"}).json()
    assert r["decided_on"] == date.today().isoformat()

    assert client.get(f"{URL}/1").json()["id"] == d["id"]
    assert client.get(f"{URL}/D1").status_code == 404  # route key is number or id
    assert client.get(f"{URL}/{d['id']}").json()["number"] == 1
    page = client.get(URL).json()
    assert page["total"] == 2 and [x["number"] for x in page["items"]] == [2, 1]
    assert [
        x["number"] for x in client.get(URL, params={"status": "accepted"}).json()["items"]
    ] == [2]
    assert [x["number"] for x in client.get(URL, params={"q": "regrid"}).json()["items"]] == [1]
    assert [x["number"] for x in client.get(URL, params={"sort": "number"}).json()["items"]] == [
        1,
        2,
    ]
    by_meeting = client.get(URL, params={"source_meeting": setup["m"].id}).json()
    assert [x["number"] for x in by_meeting["items"]] == [1]

    evs = _events(db, setup["priv"].id, d["id"])
    assert evs[0].kind == "decision.created" and 'D1 "Use 1 km grid"' in evs[0].summary
    hits = client.get("/api/projects/lab/search", params={"q": "regrid"}).json()["items"]
    assert any(h["type"] == "decision" and h["id"] == d["id"] for h in hits)
    info = client.get("/api/projects/lab/entities/decision/1").json()
    assert info["url"] == "/p/lab/decisions/1"


def test_status_changes(client, login, setup, db):
    login(client, setup["ana"])
    d = client.post(URL, json={"title": "Use Zarr"}).json()
    r = client.patch(f"{URL}/1", json={"status": "accepted"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "accepted" and r.json()["decided_on"] == date.today().isoformat()
    r = client.patch(f"{URL}/1", json={"decided_on": "2026-01-15", "decision": "Zarr v3."})
    assert r.json()["decided_on"] == "2026-01-15" and r.json()["decision"] == "Zarr v3."
    client.patch(f"{URL}/1", json={"status": "rejected"})
    kinds = [e.kind for e in _events(db, setup["priv"].id, d["id"])]
    assert kinds == [
        "decision.created",
        "decision.accepted",
        "decision.updated",
        "decision.rejected",
    ]
    assert client.patch(f"{URL}/1", json={"status": "maybe"}).status_code == 422
    assert client.patch(f"{URL}/1", json={"title": None}).status_code == 422
    assert verify_chain(db, setup["priv"].id)["ok"]


def test_supersede_chain(client, login, setup, db):
    login(client, setup["ana"])
    d1 = client.post(URL, json={"title": "Grid 5 km", "status": "accepted"}).json()
    d2 = client.post(
        URL, json={"title": "Grid 1 km", "status": "accepted", "supersedes": "1"}
    ).json()
    assert [c["number"] for c in d2["chain"]] == [1, 2]
    assert d2["supersedes"][0]["number"] == 1
    old = client.get(f"{URL}/1").json()
    assert old["status"] == "superseded" and old["superseded_by"]["number"] == 2
    assert [c["number"] for c in old["chain"]] == [1, 2]

    # supersede an existing decision with a separate route
    d3 = client.post(URL, json={"title": "Grid 500 m"}).json()
    r = client.post(f"{URL}/2/supersede", json={"by": "3"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "superseded" and r.json()["superseded_by"]["id"] == d3["id"]
    chain = client.get(f"{URL}/3").json()["chain"]
    assert [c["number"] for c in chain] == [1, 2, 3]

    # loops and self-links are refused
    assert client.post(f"{URL}/3/supersede", json={"by": "1"}).status_code == 422
    assert client.post(f"{URL}/3/supersede", json={"by": "3"}).status_code == 422
    assert client.post(f"{URL}/3/supersede", json={"by": "99"}).status_code == 422
    assert client.post(URL, json={"title": "x", "supersedes": "42"}).status_code == 422

    # events and the link between them
    kinds = [e.kind for e in _events(db, setup["priv"].id, d1["id"])]
    assert kinds == ["decision.created", "decision.superseded"]
    links = list(db.scalars(select(Link).where(Link.src_id == d2["id"], Link.dst_id == d1["id"])))
    assert links and links[0].note == "supersedes"

    # re-opening a superseded decision clears superseded_by
    r = client.patch(f"{URL}/1", json={"status": "proposed"}).json()
    assert r["superseded_by"] is None and r["status"] == "proposed"
    # list shows the chain refs
    items = {x["number"]: x for x in client.get(URL).json()["items"]}
    assert items[2]["superseded_by"]["number"] == 3 and items[3]["supersedes"][0]["number"] == 2


def test_delete_owner_only(client, new_client, login, setup, db):
    login(client, setup["ana"])
    client.post(URL, json={"title": "Old"})
    d2 = client.post(URL, json={"title": "New", "supersedes": "1"}).json()
    eve = login(new_client(), setup["eve"])
    assert eve.delete(f"{URL}/2").status_code == 403
    assert client.delete(f"{URL}/2").status_code == 204
    assert client.get(f"{URL}/2").status_code == 404
    old = client.get(f"{URL}/1").json()
    assert old["superseded_by"] is None
    assert _events(db, setup["priv"].id, d2["id"])[-1].kind == "decision.deleted"


def test_permissions_and_agents(
    client, new_client, anon_client, login, setup, make_agent_token, db
):
    login(client, setup["ana"])
    client.post(URL, json={"title": "Private decision"})
    vic = login(new_client(), setup["vic"])
    sam = login(new_client(), setup["sam"])
    assert vic.get(URL).json()["total"] == 1
    assert vic.post(URL, json={"title": "x"}).status_code == 403
    assert vic.patch(f"{URL}/1", json={"status": "accepted"}).status_code == 403
    assert vic.post(f"{URL}/1/supersede", json={"by": "1"}).status_code == 403
    for c in (sam, anon_client):
        assert c.get(URL).status_code == 404
        assert c.get(f"{URL}/1").status_code == 404
    # agent writes record the agent and its user
    h = make_agent_token(setup["eve"])
    r = anon_client.post(URL, headers=h, json={"title": "Agent decision"})
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["created_by"]["agent"]["name"] == "claude-code"
    assert d["created_by"]["user"]["name"] == "Eve"
    ev = _events(db, setup["priv"].id, d["id"])[0]
    assert ev.actor_agent_id == h.agent_id and ev.actor_user_id == setup["eve"].id
    ro = make_agent_token(setup["eve"], scopes=("read",), agent_name="ro")
    assert anon_client.post(URL, headers=ro, json={"title": "x"}).status_code == 403


def test_public_project(client, anon_client, login, setup):
    login(client, setup["ana"])
    url = "/api/projects/open/decisions"
    client.post(url, json={"title": "Open decision"})
    assert anon_client.get(url).json()["total"] == 1
    assert anon_client.get(f"{url}/1").json()["title"] == "Open decision"
    assert anon_client.post(url, json={"title": "x"}).status_code == 401
    assert anon_client.patch(f"{url}/1", json={"title": "x"}).status_code == 401
