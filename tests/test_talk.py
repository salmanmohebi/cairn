"""Module J: discussions (threads and posts)."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.events import verify_chain
from cairn.models import Decision, Event, Follow, Idea, Link, Notification


@pytest.fixture
def team(db, make_user, make_project, add_member, actor_for):
    ana = make_user("ana@example.org", "Ana Berg")
    ed = make_user("ed@example.org", "Ed Stone")
    vic = make_user("vic@example.org", "Vic")
    out = make_user("out@example.org", "Outsider")
    p = make_project(ana, "private", slug="priv")
    add_member(p, ed, "editor")
    add_member(p, vic, "viewer")
    pub = make_project(ana, "public", slug="pub")
    idea = Idea(
        project_id=p.id, number=1, title="Use snow depth", **actor_for(ana).creator_fields()
    )
    db.add(idea)
    db.commit()
    return {"ana": ana, "ed": ed, "vic": vic, "out": out, "p": p, "pub": pub, "idea": idea}


URL = "/api/projects/priv/threads"


def start(client, **kw):
    body = {"title": "Which loss?", "body": "Should we use **MAE** or MSE?", "category": "question"}
    body.update(kw)
    r = client.post(URL, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_thread_lifecycle(client, new_client, login, team, db):
    login(client, team["ana"])
    t = start(client)
    assert t["number"] == 1 and t["status"] == "open" and t["category"] == "question"
    assert t["posts"][0]["is_first"] and t["created_by"]["user"]["name"] == "Ana Berg"
    assert t["url"] == "/p/priv/discussions/1"

    # a viewer (member) can reply; reply to a post
    vc = login(new_client(), team["vic"])
    r = vc.post(f"{URL}/1/posts", json={"body": "MAE is more robust."})
    assert r.status_code == 201, r.text
    answer = r.json()
    r = client.post(f"{URL}/1/posts", json={"body": "Agreed", "parent_post_id": answer["id"]})
    assert r.status_code == 201 and r.json()["parent_post_id"] == answer["id"]

    # viewer cannot mark the answer on someone else's thread; the author can
    assert vc.post(f"{URL}/1/answer/{answer['id']}").status_code == 403
    r = client.post(f"{URL}/1/answer/{answer['id']}")
    assert r.status_code == 200 and r.json()["status"] == "answered"
    assert r.json()["answer_post_id"] == answer["id"]
    first_id = t["posts"][0]["id"]
    assert client.post(f"{URL}/1/answer/{first_id}").status_code == 422

    # list: counts, participants, reply count
    data = client.get(URL).json()
    assert data["total"] == 1
    item = data["items"][0]
    assert item["reply_count"] == 2 and len(item["participants"]) == 2
    assert item["excerpt"].startswith("Should we use MAE")
    assert data["categories"] == {"question": 1} and data["statuses"] == {"answered": 1}

    # edit own post only
    assert vc.patch(f"{URL}/1/posts/{first_id}", json={"body": "hijack"}).status_code == 403
    r = client.patch(f"{URL}/1/posts/{first_id}", json={"body": "MAE or MSE or Huber?"})
    assert r.status_code == 200 and r.json()["edited_at"] and r.json()["is_first"]

    # resolve with a summary, reopen
    r = client.post(f"{URL}/1/resolve", json={"resolution": "We use MAE."})
    assert r.json()["status"] == "resolved" and r.json()["resolution"] == "We use MAE."
    r = client.post(f"{URL}/1/reopen")
    assert r.json()["status"] == "answered"
    r = client.post(f"{URL}/1/resolve", json={"resolution": "", "status": "closed"})
    assert r.json()["status"] == "closed" and r.json()["resolution"] == "We use MAE."
    assert vc.post(f"{URL}/1/posts", json={"body": "late"}).status_code == 409

    # first post cannot be deleted; deleting the answer resets status (after reopen)
    client.post(f"{URL}/1/reopen")
    assert client.delete(f"{URL}/1/posts/{first_id}").status_code == 409
    assert client.delete(f"{URL}/1/posts/{answer['id']}").status_code == 204
    detail = client.get(f"{URL}/1").json()
    assert detail["status"] == "open" and len(detail["posts"]) == 1  # reply cascaded

    # search finds threads and posts
    hits = client.get("/api/projects/priv/search", params={"q": "Huber"}).json()["items"]
    assert any(h["type"] == "thread" for h in hits)

    kinds = [
        e.kind for e in db.scalars(select(Event).where(Event.entity_type.in_(["thread", "post"])))
    ]
    for k in (
        "thread.created",
        "post.added",
        "thread.answered",
        "post.edited",
        "thread.resolved",
        "thread.reopened",
        "thread.closed",
        "post.deleted",
    ):
        assert k in kinds
    assert verify_chain(db, team["p"].id)["ok"]


def test_filters_pin_and_order(client, new_client, login, team):
    login(client, team["ana"])
    start(client, title="General chat", category="general")
    start(client, title="Proposal: new split", category="proposal")
    start(client, title="Announcement", category="announcement")
    vc = login(new_client(), team["vic"])
    # viewers cannot pin, editors can
    assert vc.patch(f"{URL}/1", json={"pinned": True}).status_code == 403
    assert vc.post(URL, json={"title": "x", "body": "y", "pinned": True}).status_code == 403
    r = client.patch(f"{URL}/1", json={"pinned": True})
    assert r.status_code == 200 and r.json()["pinned"] is True
    items = client.get(URL).json()["items"]
    assert [i["number"] for i in items] == [1, 3, 2]  # pinned first, then newest activity
    # a reply bumps a thread up
    vc.post(f"{URL}/2/posts", json={"body": "+1"})
    assert [i["number"] for i in client.get(URL).json()["items"]] == [1, 2, 3]
    r = client.get(URL, params={"category": "proposal,announcement"}).json()
    assert r["total"] == 2 and r["categories"]["general"] == 1
    assert client.get(URL, params={"status": "resolved"}).json()["total"] == 0
    assert client.get(URL, params={"q": "split"}).json()["total"] == 1
    assert client.get(URL, params={"q": "+1"}).json()["total"] == 1  # matches post body
    # viewer cannot change the title of someone else's thread
    assert vc.patch(f"{URL}/1", json={"title": "mine"}).status_code == 403
    assert client.patch(f"{URL}/1", json={"title": "General"}).json()["title"] == "General"


def test_thread_about_entity(client, login, team, db):
    login(client, team["ana"])
    idea = team["idea"]
    t = start(client, title="Is this feasible?", target_type="idea", target_id="1")
    assert t["target_type"] == "idea" and t["target_id"] == idea.id
    assert t["target"]["title"] == "#1 Use snow depth"
    start(client, title="Unrelated")
    r = client.get(URL, params={"target_type": "idea", "target_id": idea.id}).json()
    assert r["total"] == 1 and r["items"][0]["title"] == "Is this feasible?"
    r = client.get(URL, params={"target_type": "idea", "target_id": "1"}).json()
    assert r["total"] == 1
    link = db.scalar(select(Link).where(Link.src_type == "thread", Link.dst_id == idea.id))
    assert link is not None
    assert (
        client.post(
            URL, json={"title": "x", "body": "y", "target_type": "idea", "target_id": "99"}
        ).status_code
        == 404
    )
    assert (
        client.post(URL, json={"title": "x", "body": "y", "target_type": "idea"}).status_code == 422
    )


def test_turn_into_decision(client, new_client, login, team, db):
    login(client, team["ana"])
    start(client, title="Pick a grid")
    client.post(f"{URL}/1/posts", json={"body": "Use the 1 km grid."})
    vc = login(new_client(), team["vic"])
    assert vc.post(f"{URL}/1/to-decision", json={}).status_code == 403
    ec = login(new_client(), team["ed"])
    client.post(f"{URL}/1/resolve", json={"resolution": "We use the 1 km grid."})
    r = ec.post(f"{URL}/1/to-decision", json={})
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["decision"]["title"].startswith("D1 Pick a grid")
    assert out["thread"]["status"] == "resolved"
    assert out["thread"]["resolved_decision"]["id"] == out["decision"]["id"]
    d = db.get(Decision, out["decision"]["id"])
    # the link names the discussion file (D12), so it also works in Obsidian
    assert d.decision == "We use the 1 km grid." and "[[0001-pick-a-grid|#1]]" in d.context
    assert d.status == "accepted" and d.decided_on is not None
    assert db.scalar(
        select(Link).where(
            Link.src_type == "decision", Link.src_id == d.id, Link.dst_type == "thread"
        )
    )
    ev = db.scalar(select(Event).where(Event.kind == "decision.created"))
    assert ev.actor_user_id == team["ed"].id and ev.payload["thread_number"] == 1
    assert ec.post(f"{URL}/1/to-decision", json={}).status_code == 409
    # the decision is searchable
    hits = client.get("/api/projects/priv/search", params={"q": "grid", "types": "decision"})
    assert hits.json()["total"] == 1


def test_permissions_private_public(client, new_client, anon_client, login, team, make_user_token):
    # private: outsiders and anonymous get 404
    login(client, team["ana"])
    start(client)
    oc = login(new_client(), team["out"])
    assert oc.get(URL).status_code == 404
    assert oc.get(f"{URL}/1").status_code == 404
    assert anon_client.get(URL).status_code == 404
    assert oc.post(URL, json={"title": "x", "body": "y"}).status_code == 404
    # read-only token cannot post
    h = make_user_token(team["vic"], scopes=("read",))
    assert anon_client.get(URL, headers=h).status_code == 200
    assert anon_client.post(f"{URL}/1/posts", headers=h, json={"body": "x"}).status_code == 403

    # public: anyone can read, only members can write
    pub = "/api/projects/pub/threads"
    r = client.post(pub, json={"title": "Open question", "body": "Hello world"})
    assert r.status_code == 201
    assert anon_client.get(pub).json()["total"] == 1
    assert anon_client.get(f"{pub}/1").status_code == 200
    assert anon_client.post(f"{pub}/1/posts", json={"body": "x"}).status_code == 401
    assert oc.get(f"{pub}/1").status_code == 200
    assert oc.post(f"{pub}/1/posts", json={"body": "x"}).status_code == 403
    assert client.get(f"{URL}/99").status_code == 404
    # deleting: only author or owner
    vc = login(new_client(), team["vic"])
    assert vc.delete(f"{URL}/1").status_code == 403
    assert client.delete(f"{URL}/1").status_code == 204
    assert client.get(f"{URL}/1").status_code == 404


def test_agent_actor_and_auto_follow(client, anon_client, login, team, make_agent_token, db):
    h = make_agent_token(team["ed"])
    r = anon_client.post(URL, headers=h, json={"title": "Agent report", "body": "Ran checks."})
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["created_by"]["agent"]["name"] == "claude-code"
    assert t["created_by"]["user"]["name"] == "Ed Stone"
    ev = db.scalar(select(Event).where(Event.kind == "thread.created"))
    assert ev.actor_agent_id == h.agent_id and ev.actor_user_id == team["ed"].id
    # the user behind the agent follows the thread
    assert db.scalar(
        select(Follow).where(Follow.user_id == team["ed"].id, Follow.target_id == t["id"])
    )
    # replies notify the thread author (reason reply)
    login(client, team["ana"])
    client.post(f"{URL}/1/posts", json={"body": "Thanks!"})
    db.rollback()  # end the test session's read snapshot
    n = db.scalar(select(Notification).where(Notification.user_id == team["ed"].id))
    assert n is not None and n.reason == "reply"
    # an agent of the author can edit the author's post (same user)
    pid = t["posts"][0]["id"]
    r = anon_client.patch(f"{URL}/1/posts/{pid}", headers=h, json={"body": "Ran all checks."})
    assert r.status_code == 200


def test_mentions_in_posts_notify(client, login, team, db):
    login(client, team["ana"])
    start(client, title="Review please", body="@Ed Stone and @vic can you check? `@Outsider`")
    rows = list(db.scalars(select(Notification)))
    assert {(n.user_id, n.reason) for n in rows} == {
        (team["ed"].id, "mention"),
        (team["vic"].id, "mention"),
    }
    # editing the first post does not notify the same people again
    pid = client.get(f"{URL}/1").json()["posts"][0]["id"]
    client.patch(f"{URL}/1/posts/{pid}", json={"body": "@Ed Stone @vic please check now"})
    db.rollback()
    assert len(list(db.scalars(select(Notification).where(Notification.reason == "mention")))) == 2
