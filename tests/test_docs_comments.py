"""Module C: comments on any entity, threads, anchored comments, resolve/reopen."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.models import Event, Link
from cairn.models.data import Issue

URL = "/api/projects/priv/comments"


@pytest.fixture
def setup(db, make_user, make_project, add_member, actor_for, client, login):
    ana = make_user("ana@example.org", "Ana")
    ed = make_user("ed@example.org", "Ed")
    vic = make_user("vic@example.org", "Vic")
    sam = make_user("sam@example.org", "Sam")
    priv = make_project(ana, "private", slug="priv")
    make_project(ana, "public", slug="pub")
    add_member(priv, ed, "editor")
    add_member(priv, vic, "viewer")
    issue = Issue(project_id=priv.id, number=3, title="Bad tile", **actor_for(ana).creator_fields())
    db.add(issue)
    db.commit()
    login(client, ana)
    doc = client.post(
        "/api/projects/priv/docs", json={"title": "Draft", "body": "The snow line moves up."}
    ).json()
    pub_doc = client.post("/api/projects/pub/docs", json={"title": "Open", "body": "Hi"}).json()
    return {
        "ana": ana,
        "ed": ed,
        "vic": vic,
        "sam": sam,
        "priv": priv,
        "issue": issue,
        "doc": doc,
        "pub_doc": pub_doc,
    }


def test_threads_replies_and_events(client, new_client, login, setup, db):
    doc = setup["doc"]
    r = client.post(URL, json={"target_type": "doc", "target_id": doc["id"], "body": "Looks good"})
    assert r.status_code == 201, r.text
    root = r.json()
    assert root["created_by"]["user"]["name"] == "Ana" and root["parent_id"] is None
    # viewers are members: they may comment and reply
    vic = login(new_client(), setup["vic"])
    r = vic.post(
        URL,
        json={
            "target_type": "doc",
            "target_id": doc["id"],
            "body": "Agree",
            "parent_id": root["id"],
        },
    )
    assert r.status_code == 201, r.text
    reply = r.json()
    # a reply to a reply is attached to the root
    r = client.post(
        URL,
        json={"target_type": "doc", "target_id": doc["id"], "body": "+1", "parent_id": reply["id"]},
    )
    assert r.json()["parent_id"] == root["id"]
    # a reply must be on the same target
    r = client.post(
        URL,
        json={"target_type": "issue", "target_id": "3", "body": "x", "parent_id": root["id"]},
    )
    assert r.status_code == 422
    lst = client.get(URL, params={"target_type": "doc", "target_id": doc["id"]}).json()
    assert lst["total"] == 1 and len(lst["items"]) == 3
    assert lst["items"][0]["reply_count"] == 2
    ev = db.scalar(
        select(Event).where(Event.kind == "comment.added", Event.entity_id == reply["id"])
    )
    assert ev.payload["target_type"] == "doc" and ev.payload["target_id"] == doc["id"]
    assert ev.payload["reply_to_user_id"] == setup["ana"].id
    assert ev.actor_user_id == setup["vic"].id
    # issue comment by number key, stored with the real id
    r = client.post(URL, json={"target_type": "issue", "target_id": "3", "body": "Seen it"})
    assert r.json()["target_id"] == setup["issue"].id
    counts = client.get(
        f"{URL}/counts", params={"target_type": "doc", "ids": f"{doc['id']},nope"}
    ).json()
    assert counts["counts"] == {doc["id"]: 3} and counts["open"] == {doc["id"]: 1}
    # project-wide list (newest thread first)
    allc = client.get(URL).json()
    assert allc["total"] == 2 and allc["items"][0]["target_type"] == "issue"
    # unknown target
    r = client.post(URL, json={"target_type": "issue", "target_id": "99", "body": "x"})
    assert r.status_code == 404
    r = client.post(URL, json={"target_type": "doc", "target_id": doc["id"], "body": "   "})
    assert r.status_code == 422


def test_anchored_comment_resolve_reopen(client, new_client, login, setup, db):
    doc = setup["doc"]
    anchor = {"quote": "snow line", "prefix": "The ", "suffix": " moves"}
    r = client.post(
        URL,
        json={"target_type": "doc", "target_id": doc["id"], "body": "Which one?", "anchor": anchor},
    )
    assert r.status_code == 201
    c = r.json()
    assert c["anchor"] == anchor
    assert client.get(f"/api/projects/priv/docs/{doc['id']}").json()["open_comments"] == 1
    anchored = client.get(
        URL, params={"target_type": "doc", "target_id": doc["id"], "anchored": True}
    ).json()
    assert anchored["total"] == 1
    # replies never carry an anchor
    r = client.post(
        URL,
        json={
            "target_type": "doc",
            "target_id": doc["id"],
            "body": "The upper one",
            "parent_id": c["id"],
            "anchor": anchor,
        },
    )
    reply = r.json()
    assert reply["anchor"] is None
    # resolve via the reply resolves the thread root
    r = client.post(f"{URL}/{reply['id']}/resolve")
    assert r.status_code == 200 and r.json()["id"] == c["id"] and r.json()["resolved"]
    assert r.json()["resolved_at"] is not None
    assert (
        client.get(
            URL, params={"target_type": "doc", "target_id": doc["id"], "resolved": False}
        ).json()["total"]
        == 0
    )
    # viewer who is not the author cannot resolve or reopen
    vic = login(new_client(), setup["vic"])
    assert vic.post(f"{URL}/{c['id']}/reopen").status_code == 403
    # editor can reopen
    ed = login(new_client(), setup["ed"])
    assert ed.post(f"{URL}/{c['id']}/reopen").json()["resolved"] is False
    # a new reply re-opens a resolved thread
    client.post(f"{URL}/{c['id']}/resolve")
    client.post(
        URL,
        json={"target_type": "doc", "target_id": doc["id"], "body": "wait", "parent_id": c["id"]},
    )
    assert client.get(f"{URL}/{c['id']}").json()["resolved"] is False
    kinds = [e.kind for e in db.scalars(select(Event).where(Event.entity_id == c["id"]))]
    assert "comment.resolved" in kinds and "comment.reopened" in kinds
    # bad anchor
    r = client.post(
        URL,
        json={"target_type": "doc", "target_id": doc["id"], "body": "x", "anchor": {"quote": ""}},
    )
    assert r.status_code == 422


def test_edit_delete_rules(client, new_client, login, setup, db):
    doc = setup["doc"]
    vic = login(new_client(), setup["vic"])
    c = vic.post(
        URL, json={"target_type": "doc", "target_id": doc["id"], "body": "see [[issue:3]]"}
    ).json()
    # mention link from the comment
    assert db.scalar(select(Link).where(Link.src_id == c["id"], Link.rel == "mentions")) is not None
    # only the author edits
    ed = login(new_client(), setup["ed"])
    assert ed.patch(f"{URL}/{c['id']}", json={"body": "hack"}).status_code == 403
    r = vic.patch(f"{URL}/{c['id']}", json={"body": "edited"})
    assert r.status_code == 200 and r.json()["body"] == "edited" and r.json()["edited_at"]
    db.rollback()
    assert db.scalar(select(Link).where(Link.src_id == c["id"], Link.rel == "mentions")) is None
    # another viewer's comment cannot be deleted by a viewer; editor can delete
    c2 = client.post(
        URL, json={"target_type": "doc", "target_id": doc["id"], "body": "mine"}
    ).json()
    assert vic.delete(f"{URL}/{c2['id']}").status_code == 403
    vic.post(
        URL,
        json={"target_type": "doc", "target_id": doc["id"], "body": "r", "parent_id": c2["id"]},
    )
    assert ed.delete(f"{URL}/{c2['id']}").status_code == 204
    lst = client.get(URL, params={"target_type": "doc", "target_id": doc["id"]}).json()
    assert [i["id"] for i in lst["items"]] == [c["id"]]
    assert vic.delete(f"{URL}/{c['id']}").status_code == 204


def test_permissions_private_public_and_agent(
    client, anon_client, new_client, login, setup, make_agent_token, make_user_token, db
):
    doc = setup["doc"]
    client.post(URL, json={"target_type": "doc", "target_id": doc["id"], "body": "hello"})
    q = {"target_type": "doc", "target_id": doc["id"]}
    # private: outsiders and anonymous get 404
    sam = login(new_client(), setup["sam"])
    assert sam.get(URL, params=q).status_code == 404
    assert sam.post(URL, json={**q, "body": "x"}).status_code == 404
    assert anon_client.get(URL, params=q).status_code == 404
    # read-only token
    ro = make_user_token(setup["vic"], scopes=("read",))
    assert anon_client.post(URL, headers=ro, json={**q, "body": "x"}).status_code == 403
    # public project: anonymous reads, cannot write; non-members cannot write
    pq = {"target_type": "doc", "target_id": setup["pub_doc"]["id"]}
    client.post("/api/projects/pub/comments", json={**pq, "body": "public hello"})
    r = anon_client.get("/api/projects/pub/comments", params=pq)
    assert r.status_code == 200 and r.json()["total"] == 1
    assert (
        anon_client.post("/api/projects/pub/comments", json={**pq, "body": "x"}).status_code == 401
    )
    assert sam.post("/api/projects/pub/comments", json={**pq, "body": "x"}).status_code == 403
    # agent actor recorded
    h = make_agent_token(setup["ana"])
    r = anon_client.post(URL, headers=h, json={**q, "body": "From the agent"})
    assert r.status_code == 201
    assert r.json()["created_by"]["agent"]["name"] == "claude-code"
    ev = db.scalar(select(Event).where(Event.entity_id == r.json()["id"]))
    assert ev.actor_agent_id == h.agent_id and ev.actor_user_id == setup["ana"].id
    # need both or neither target params
    assert client.get(URL, params={"target_type": "doc"}).status_code == 422
