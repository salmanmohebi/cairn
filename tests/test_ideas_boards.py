"""Module I: brainstorm boards (notes, moves, clusters, dot voting, polling, promote)."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.events import verify_chain
from cairn.models import Event

URL = "/api/projects/lab/boards"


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


def _events(db, project_id, kind_prefix=""):
    db.rollback()
    stmt = select(Event).where(Event.project_id == project_id).order_by(Event.seq)
    return [e for e in db.scalars(stmt) if e.kind.startswith(kind_prefix)]


def _board(client, url=URL, **kw):
    body = {"title": "How can we cut melt-season error?", "prompt": "One idea per note.", **kw}
    r = client.post(url, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _note(client, board_id, text, url=URL, **kw):
    r = client.post(f"{url}/{board_id}/notes", json={"text": text, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def test_board_crud_and_notes(client, login, setup, db):
    login(client, setup["ana"])
    b = _board(client, votes_per_person=2)
    assert b["status"] == "open" and b["votes_per_person"] == 2 and b["note_count"] == 0
    n1 = _note(client, b["id"], "  Use slope  ")
    n2 = _note(client, b["id"], "More stations", color="blue", cluster="data")
    assert n1["text"] == "Use slope" and n1["color"] == "yellow"
    assert (n1["x"], n1["y"]) != (n2["x"], n2["y"])  # placed on a free spot
    n3 = _note(client, b["id"], "Placed", x=500, y=40)
    assert (n3["x"], n3["y"]) == (500, 40)
    assert client.post(f"{URL}/{b['id']}/notes", json={"text": "  "}).status_code == 422
    assert (
        client.post(f"{URL}/{b['id']}/notes", json={"text": "x", "color": "red"}).status_code == 422
    )

    d = client.get(f"{URL}/{b['id']}").json()
    assert d["note_count"] == 3 and len(d["notes"]) == 3 and d["cursor"] > 0
    assert {c["name"] for c in d["clusters"]} == {"", "data"}
    assert d["my_votes_left"] == 2

    r = client.patch(f"{URL}/{b['id']}/notes/{n1['id']}", json={"x": 10.04, "y": 20})
    assert r.status_code == 200 and r.json()["x"] == 10.0
    r = client.patch(
        f"{URL}/{b['id']}/notes/{n1['id']}",
        json={"text": "Use terrain slope", "cluster": " terrain ", "color": "green"},
    )
    assert r.json()["cluster"] == "terrain" and r.json()["color"] == "green"
    assert client.delete(f"{URL}/{b['id']}/notes/{n3['id']}").status_code == 204
    assert client.get(f"{URL}/{b['id']}").json()["note_count"] == 2

    kinds = [e.kind for e in _events(db, setup["priv"].id)]
    assert kinds.count("note.added") == 3
    assert "note.moved" in kinds and "note.edited" in kinds and "note.deleted" in kinds
    assert "board.created" in kinds
    assert verify_chain(db, setup["priv"].id)["ok"]

    hits = client.get("/api/projects/lab/search", params={"q": "stations"}).json()["items"]
    assert any(h["type"] == "note" for h in hits)
    hits = client.get("/api/projects/lab/search", params={"q": "melt"}).json()["items"]
    assert any(h["type"] == "board" for h in hits)

    lst = client.get(URL).json()
    assert lst["total"] == 1 and lst["items"][0]["note_count"] == 2
    assert lst["items"][0]["cluster_count"] == 2

    r = client.patch(f"{URL}/{b['id']}", json={"title": "New title", "votes_per_person": 5})
    assert r.json()["title"] == "New title" and r.json()["votes_per_person"] == 5


def test_dot_voting_limit(client, login, setup, new_client, db):
    login(client, setup["ana"])
    b = _board(client, votes_per_person=2)
    a = _note(client, b["id"], "A")
    c = _note(client, b["id"], "C")
    vote = f"{URL}/{b['id']}/notes/{a['id']}/vote"
    # not open for voting yet
    assert client.post(vote, json={"delta": 1}).status_code == 409
    r = client.patch(f"{URL}/{b['id']}", json={"status": "voting"})
    assert r.json()["status"] == "voting"
    assert _events(db, setup["priv"].id, "board.updated")[-1].summary.startswith("Started voting")

    r = client.post(vote, json={"delta": 1})
    assert r.status_code == 200 and r.json()["my_votes_left"] == 1
    r = client.post(vote, json={"delta": 1})  # two dots on one note is fine
    assert r.json()["my_votes_left"] == 0
    r = client.post(f"{URL}/{b['id']}/notes/{c['id']}/vote", json={"delta": 1})
    assert r.status_code == 409 and "all your 2 votes" in r.json()["detail"]
    # take one back and use it elsewhere
    assert client.post(vote, json={"delta": -1}).status_code == 200
    assert (
        client.post(f"{URL}/{b['id']}/notes/{c['id']}/vote", json={"delta": 1}).status_code == 200
    )
    assert (
        client.post(f"{URL}/{b['id']}/notes/{c['id']}/vote", json={"delta": -1}).status_code == 200
    )
    r = client.post(f"{URL}/{b['id']}/notes/{c['id']}/vote", json={"delta": -1})
    assert r.status_code == 409  # nothing to take back

    eve = login(new_client(), setup["eve"])
    r = eve.post(vote, json={"delta": 1})
    assert r.status_code == 200 and r.json()["my_votes_left"] == 1
    d = client.get(f"{URL}/{b['id']}").json()
    na = next(n for n in d["notes"] if n["id"] == a["id"])
    assert na["votes"] == 2 and na["voters"] == 2 and na["my_votes"] == 1
    assert d["vote_count"] == 2

    # closed board: no votes, no notes, no edits
    client.patch(f"{URL}/{b['id']}", json={"status": "closed"})
    assert client.post(vote, json={"delta": 1}).status_code == 409
    assert client.post(f"{URL}/{b['id']}/notes", json={"text": "late"}).status_code == 409
    assert client.patch(f"{URL}/{b['id']}/notes/{a['id']}", json={"x": 1}).status_code == 409
    assert client.delete(f"{URL}/{b['id']}/notes/{a['id']}").status_code == 409
    assert len(_events(db, setup["priv"].id, "note.voted")) == 6


def test_changes_polling(client, login, setup, new_client):
    login(client, setup["ana"])
    b = _board(client)
    d = client.get(f"{URL}/{b['id']}").json()
    cursor = d["cursor"]
    r = client.get(f"{URL}/{b['id']}/changes", params={"after": cursor}).json()
    assert r == {**r, "changed": False, "cursor": cursor}

    eve = login(new_client(), setup["eve"])
    n = _note(eve, b["id"], "From Eve")
    r = client.get(f"{URL}/{b['id']}/changes", params={"after": cursor}).json()
    assert r["changed"] and [x["id"] for x in r["notes"]] == [n["id"]]
    assert r["notes"][0]["created_by"]["user"]["name"] == "Eve"
    cursor = r["cursor"]

    # unrelated board: no change seen here
    other = _board(eve, title="Other")
    _note(eve, other["id"], "elsewhere")
    r = client.get(f"{URL}/{b['id']}/changes", params={"after": cursor}).json()
    assert not r["changed"]
    cursor = r["cursor"]

    eve.patch(f"{URL}/{b['id']}/notes/{n['id']}", json={"x": 300})
    eve.delete(f"{URL}/{b['id']}/notes/{n['id']}")
    r = client.get(f"{URL}/{b['id']}/changes", params={"after": cursor}).json()
    assert r["changed"] and r["deleted"] == [n["id"]] and r["notes"] == []
    cursor = r["cursor"]

    eve.patch(f"{URL}/{b['id']}", json={"status": "voting"})
    r = client.get(f"{URL}/{b['id']}/changes", params={"after": cursor}).json()
    assert r["changed"] and r["board"]["status"] == "voting"


def test_arrange_by_cluster(client, login, setup, db):
    login(client, setup["ana"])
    b = _board(client)
    for text, cl in [("a", "data"), ("b", "model"), ("c", "data"), ("d", "")]:
        _note(client, b["id"], text, cluster=cl, x=999, y=999)
    r = client.post(f"{URL}/{b['id']}/arrange")
    assert r.status_code == 200 and r.json()["moved"] == 4
    notes = client.get(f"{URL}/{b['id']}").json()["notes"]
    xs = {n["text"]: n["x"] for n in notes}
    assert xs["a"] == xs["c"] != xs["b"]  # same cluster -> same column
    assert xs["d"] == max(xs.values())  # notes without a cluster go last
    assert len(_events(db, setup["priv"].id, "board.arranged")) == 1
    assert client.post(f"{URL}/{b['id']}/arrange").json()["moved"] == 0


def test_promote_note_and_cluster(client, login, setup, db):
    login(client, setup["ana"])
    b = _board(client)
    n1 = _note(client, b["id"], "Use terrain slope", cluster="terrain")
    _note(client, b["id"], "Add aspect", cluster="terrain")
    solo = _note(client, b["id"], "Try a bigger model")

    r = client.post(f"{URL}/{b['id']}/promote", json={"note_id": solo["id"]})
    assert r.status_code == 201, r.text
    idea = r.json()["idea"]
    assert idea["title"] == "Try a bigger model" and idea["source"] == "brainstorm"

    r = client.post(f"{URL}/{b['id']}/promote", json={"cluster": "terrain"})
    assert r.status_code == 201
    cl = r.json()
    assert cl["idea"]["title"] == "terrain: Use terrain slope, Add aspect"
    assert cl["idea"]["tags"] == ["terrain"]
    assert set(cl["note_ids"]) >= {n1["id"]}
    assert "- Use terrain slope" in cl["idea"]["body"]

    d = client.get(f"{URL}/{b['id']}").json()
    assert d["promoted_count"] == 3
    terrain = next(c for c in d["clusters"] if c["name"] == "terrain")
    assert terrain["promoted_idea"]["number"] == cl["idea"]["number"]
    note = next(n for n in d["notes"] if n["id"] == n1["id"])
    assert note["promoted_idea"]["id"] == cl["idea"]["id"]

    detail = client.get(f"/api/projects/lab/ideas/{cl['idea']['number']}").json()
    assert len(detail["source_notes"]) == 2 and detail["source_notes"][0]["board_id"] == b["id"]

    assert client.post(f"{URL}/{b['id']}/promote", json={}).status_code == 422
    assert client.post(f"{URL}/{b['id']}/promote", json={"cluster": "nope"}).status_code == 404
    assert len(_events(db, setup["priv"].id, "idea.promoted")) == 2


def test_board_permissions(client, login, setup, new_client, anon_client):
    login(client, setup["ana"])
    b = _board(client)
    n = _note(client, b["id"], "x")
    vic = login(new_client(), setup["vic"])
    assert vic.get(f"{URL}/{b['id']}").status_code == 200
    assert vic.get(f"{URL}/{b['id']}/changes").status_code == 200
    assert vic.post(URL, json={"title": "x"}).status_code == 403
    assert vic.post(f"{URL}/{b['id']}/notes", json={"text": "x"}).status_code == 403
    assert vic.patch(f"{URL}/{b['id']}/notes/{n['id']}", json={"x": 1}).status_code == 403
    assert vic.post(f"{URL}/{b['id']}/promote", json={"note_id": n["id"]}).status_code == 403
    sam = login(new_client(), setup["sam"])
    assert sam.get(URL).status_code == 404
    assert sam.get(f"{URL}/{b['id']}").status_code == 404
    assert anon_client.get(f"{URL}/{b['id']}/changes").status_code == 404
    # a board id from another project is not found here
    other = _board(client, url="/api/projects/open/boards")
    assert client.get(f"{URL}/{other['id']}").status_code == 404


def test_public_board_anonymous(client, login, setup, anon_client):
    login(client, setup["ana"])
    url = "/api/projects/open/boards"
    b = _board(client, url=url)
    _note(client, b["id"], "Public note", url=url)
    r = anon_client.get(f"{url}/{b['id']}")
    assert r.status_code == 200 and len(r.json()["notes"]) == 1
    assert r.json()["my_votes_left"] == 0
    assert anon_client.post(f"{url}/{b['id']}/notes", json={"text": "x"}).status_code == 401


def test_agent_adds_note(anon_client, setup, make_agent_token, db):
    h = make_agent_token(setup["ana"])
    r = anon_client.post(URL, json={"title": "Agent board"}, headers=h)
    assert r.status_code == 201
    b = r.json()
    r = anon_client.post(f"{URL}/{b['id']}/notes", json={"text": "agent note"}, headers=h)
    assert r.status_code == 201
    assert r.json()["created_by"]["agent"]["name"] == "claude-code"
    ev = _events(db, setup["priv"].id, "note.added")[-1]
    assert ev.actor_agent_id == h.agent_id and ev.actor_user_id == h.user_id
    assert ev.payload["board_id"] == b["id"]


def test_delete_board(client, login, setup, db):
    login(client, setup["ana"])
    b = _board(client)
    _note(client, b["id"], "stations")
    assert client.delete(f"{URL}/{b['id']}").status_code == 204
    assert client.get(f"{URL}/{b['id']}").status_code == 404
    hits = client.get("/api/projects/lab/search", params={"q": "stations"}).json()["items"]
    assert not any(h["type"] == "note" for h in hits)
    assert _events(db, setup["priv"].id)[-1].kind == "board.deleted"
