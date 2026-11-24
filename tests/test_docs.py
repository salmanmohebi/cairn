"""Module C: docs, versions, optimistic concurrency, wikilinks and backlinks."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.models import Event, Link
from cairn.models.data import Dataset, Issue
from cairn.models.log import Run
from cairn.models.tasks import Task
from cairn.wikilinks import parse_wikilinks


@pytest.fixture
def setup(db, make_user, make_project, add_member, actor_for):
    ana = make_user("ana@example.org", "Ana")
    ed = make_user("ed@example.org", "Ed")
    vic = make_user("vic@example.org", "Vic")
    sam = make_user("sam@example.org", "Sam")
    priv = make_project(ana, "private", slug="priv")
    pub = make_project(ana, "public", slug="pub")
    add_member(priv, ed, "editor")
    add_member(priv, vic, "viewer")
    creator = actor_for(ana).creator_fields()
    db.add_all(
        [
            Issue(project_id=priv.id, number=12, title="Snow mask shifted", **creator),
            Task(project_id=priv.id, number=5, title="Rerun baseline", **creator),
            Run(project_id=priv.id, name="baseline-v2", **creator),
            Dataset(project_id=priv.id, name="ERA5 hourly", slug="era5", **creator),
        ]
    )
    db.commit()
    return {"ana": ana, "ed": ed, "vic": vic, "sam": sam, "priv": priv, "pub": pub}


def _create(client, slug="priv", **kw):
    body = {"title": "Plan", "body": "Hello", "kind": "note", **kw}
    r = client.post(f"/api/projects/{slug}/docs", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_parse_wikilinks_ignores_code_and_dedupes():
    md = (
        "See [[Plan]] and [[issue:12]], [[issue:12|the bug]] again, [[result:abc]].\n"
        "`[[task:1]]` is code.\n```\n[[run:x]]\n```\n[[foo:bar]] [[ ]]"
    )
    refs = parse_wikilinks(md)
    assert [(r.type, r.key) for r in refs] == [
        (None, "Plan"),
        ("issue", "12"),
        ("finding", "abc"),
        (None, "foo:bar"),
    ]


def test_create_get_list_and_events(client, login, setup, db):
    login(client, setup["ana"])
    doc = _create(client, title="Data plan", body="# Data plan\n\nWe use ERA5.")
    assert doc["slug"] == "data-plan" and doc["version"] == 1
    assert doc["created_by"]["user"]["name"] == "Ana"
    assert doc["url"] == f"/p/priv/docs/{doc['id']}"
    # by id, slug and title
    for key in (doc["id"], "data-plan", "Data plan"):
        assert client.get(f"/api/projects/priv/docs/{key}").json()["id"] == doc["id"]
    lst = client.get("/api/projects/priv/docs").json()
    assert (
        lst["total"] == 1 and lst["items"][0]["excerpt"] == "We use ERA5."
    )  # the H1 = title is left out
    assert client.get("/api/projects/priv/docs?q=era5").json()["total"] == 1
    assert client.get("/api/projects/priv/docs?q=nothing").json()["total"] == 0
    assert client.get("/api/projects/priv/docs?kind=report").json()["total"] == 0
    # same title again -> 409; slug gets a suffix for a different title with the same slug
    assert client.post("/api/projects/priv/docs", json={"title": "data plan"}).status_code == 409
    assert _create(client, title="Data-plan!")["slug"] == "data-plan-2"
    ev = db.scalar(select(Event).where(Event.kind == "doc.created", Event.entity_id == doc["id"]))
    assert ev is not None and ev.actor_user_id == setup["ana"].id
    # search index
    hits = client.get("/api/projects/priv/search?q=ERA5").json()
    assert any(h["id"] == doc["id"] for h in hits["items"])


def test_versions_and_conflict(client, new_client, login, setup):
    login(client, setup["ana"])
    doc = _create(client, body="line one\n")
    url = f"/api/projects/priv/docs/{doc['id']}"
    ed = login(new_client(), setup["ed"])
    # Ed saves v2
    r = ed.put(url, json={"base_version": 1, "body": "line one\nline two\n", "message": "add"})
    assert r.status_code == 200 and r.json()["version"] == 2
    assert r.json()["last_edited_by"]["user"]["name"] == "Ed"
    # Ana still edits from v1 -> 409 with the server version and her base
    r = client.put(url, json={"base_version": 1, "body": "line zero\nline one\n"})
    assert r.status_code == 409
    data = r.json()
    assert "Someone else saved" in data["detail"]
    assert data["current"]["version"] == 2 and data["current"]["body"] == "line one\nline two\n"
    assert data["base"]["version"] == 1 and data["base"]["body"] == "line one\n"
    # overwrite with the merged text on top of v2
    r = client.put(url, json={"base_version": 2, "body": "line zero\nline one\nline two\n"})
    assert r.status_code == 200 and r.json()["version"] == 3
    # no-op save makes no new version
    r = client.put(url, json={"base_version": 3, "body": "line zero\nline one\nline two\n"})
    assert r.json()["version"] == 3
    vs = client.get(f"{url}/versions").json()
    assert vs["total"] == 3 and [v["version"] for v in vs["items"]] == [3, 2, 1]
    assert vs["items"][1]["author"]["user"]["name"] == "Ed"
    assert vs["items"][1]["message"] == "add"
    v1 = client.get(f"{url}/versions/1").json()
    assert v1["body"] == "line one\n"
    assert client.get(f"{url}/versions/99").status_code == 404
    # rename
    r = client.put(url, json={"base_version": 3, "title": "Renamed"})
    assert r.json()["title"] == "Renamed" and r.json()["version"] == 4


def test_append(client, login, setup):
    login(client, setup["ana"])
    doc = _create(client, body="Start")
    r = client.post(
        f"/api/projects/priv/docs/{doc['id']}/append", json={"text": "More", "heading": "Log"}
    )
    assert r.status_code == 200
    assert r.json()["body"] == "Start\n\n## Log\n\nMore\n" and r.json()["version"] == 2


def test_wikilinks_create_mentions_and_backlinks(client, login, setup, db):
    login(client, setup["ana"])
    target = _create(client, title="Methods", body="")
    body = (
        "See [[Methods]], [[issue:#12]], [[task:5]], [[run:baseline-v2]], "
        "[[dataset:era5]] and [[Missing page]]."
    )
    doc = _create(client, title="Report", body=body)
    links = list(db.scalars(select(Link).where(Link.src_id == doc["id"], Link.rel == "mentions")))
    assert {lk.dst_type for lk in links} == {"doc", "issue", "task", "run", "dataset"}
    assert all(lk.note == "wikilink" for lk in links)
    ev = db.scalar(select(Event).where(Event.kind == "doc.created", Event.entity_id == doc["id"]))
    assert ev.payload["unresolved"] == ["[[Missing page]]"]

    bl = client.get(f"/api/projects/priv/docs/{target['id']}/backlinks").json()
    assert [b["id"] for b in bl["backlinks"]] == [doc["id"]] and bl["backlinks"][0]["auto"]
    out = client.get(f"/api/projects/priv/docs/{doc['id']}/backlinks").json()["outgoing"]
    missing = [o for o in out if o["resolved"] is None]
    assert [m["key"] for m in missing] == ["Missing page"]
    assert {o["type"] for o in out if o["resolved"]} == {"doc", "issue", "task", "run", "dataset"}

    # a hand-made mentions link survives; removed wikilinks disappear
    other = Dataset(project_id=setup["priv"].id, name="Other", slug="other")
    db.add(other)
    db.commit()
    r = client.post(
        "/api/projects/priv/links",
        json={
            "src_type": "doc",
            "src_id": doc["id"],
            "rel": "mentions",
            "dst_type": "dataset",
            "dst_id": other.id,
        },
    )
    assert r.status_code in (200, 201), r.text
    r = client.put(
        f"/api/projects/priv/docs/{doc['id']}", json={"base_version": 1, "body": "[[Methods]]"}
    )
    assert r.status_code == 200
    db.rollback()  # end the old read snapshot (SQLite WAL)
    left = {
        (lk.dst_type, lk.dst_id)
        for lk in db.scalars(select(Link).where(Link.src_id == doc["id"], Link.rel == "mentions"))
    }
    assert left == {("doc", target["id"]), ("dataset", other.id)}


def test_permissions_private_public_and_agent(
    client, anon_client, new_client, login, setup, make_agent_token, make_user_token, db
):
    login(client, setup["ana"])
    doc = _create(client)
    url = f"/api/projects/priv/docs/{doc['id']}"
    # outsiders and anonymous get 404 on a private project
    sam = login(new_client(), setup["sam"])
    assert sam.get("/api/projects/priv/docs").status_code == 404
    assert sam.get(url).status_code == 404
    assert anon_client.get(url).status_code == 404
    # viewer reads but cannot write
    vic = login(new_client(), setup["vic"])
    assert vic.get(url).status_code == 200
    assert vic.put(url, json={"base_version": 1, "body": "x"}).status_code == 403
    assert vic.post("/api/projects/priv/docs", json={"title": "V"}).status_code == 403
    assert vic.delete(url).status_code == 403
    # read-only token cannot write
    ro = make_user_token(setup["ana"], scopes=("read",))
    assert (
        anon_client.put(url, headers=ro, json={"base_version": 1, "body": "x"}).status_code == 403
    )
    # public project: anonymous can read, not write
    pub_doc = _create(client, slug="pub", title="Public note")
    assert anon_client.get(f"/api/projects/pub/docs/{pub_doc['id']}").status_code == 200
    assert anon_client.get("/api/projects/pub/docs").json()["total"] == 1
    assert anon_client.post("/api/projects/pub/docs", json={"title": "x"}).status_code == 401
    # agent actor is recorded on the version and the event
    h = make_agent_token(setup["ana"])
    r = anon_client.put(url, headers=h, json={"base_version": 1, "body": "by agent"})
    assert r.status_code == 200
    assert r.json()["last_edited_by"]["agent"]["name"] == "claude-code"
    assert r.json()["last_edited_by"]["user"]["name"] == "Ana"
    ev = db.scalar(select(Event).where(Event.kind == "doc.edited", Event.entity_id == doc["id"]))
    assert ev.actor_agent_id == h.agent_id and ev.actor_user_id == setup["ana"].id
    v = anon_client.get(f"{url}/versions", headers=h).json()["items"][0]
    assert v["author"]["agent"]["name"] == "claude-code"


def test_delete_doc_removes_comments_links_and_search(client, login, setup, db):
    login(client, setup["ana"])
    a = _create(client, title="A", body="")
    b = _create(client, title="B", body="[[A]]")
    r = client.post(
        "/api/projects/priv/comments",
        json={"target_type": "doc", "target_id": b["id"], "body": "nice"},
    )
    cid = r.json()["id"]
    client.post(
        "/api/projects/priv/comments",
        json={"target_type": "doc", "target_id": b["id"], "body": "reply", "parent_id": cid},
    )
    assert client.delete(f"/api/projects/priv/docs/{b['id']}").status_code == 204
    assert client.get(f"/api/projects/priv/docs/{b['id']}").status_code == 404
    assert client.get(f"/api/projects/priv/comments/{cid}").status_code == 404
    assert client.get(f"/api/projects/priv/docs/{a['id']}/backlinks").json()["backlinks"] == []
    hits = client.get("/api/projects/priv/search?q=nice").json()["items"]
    assert hits == []
    assert db.scalar(select(Event).where(Event.kind == "doc.deleted")) is not None
