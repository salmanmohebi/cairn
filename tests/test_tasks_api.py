"""Module D: tasks API (kanban, list filters, claim, permissions, events, search)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from cairn.events import verify_chain
from cairn.models import Event, Link, Meeting, Task


@pytest.fixture
def setup(db, make_user, make_project, add_member, actor_for):
    ana = make_user("ana@example.org", "Ana")
    eve = make_user("eve@example.org", "Eve")
    vic = make_user("vic@example.org", "Vic")
    sam = make_user("sam@example.org", "Sam")
    priv = make_project(ana, "private", slug="lab")
    pub = make_project(ana, "public", slug="open")
    add_member(priv, eve, "editor")
    add_member(priv, vic, "viewer")
    meeting = Meeting(
        project_id=priv.id, date=date(2026, 3, 2), title="Weekly", **actor_for(ana).creator_fields()
    )
    db.add(meeting)
    db.commit()
    return {"ana": ana, "eve": eve, "vic": vic, "sam": sam, "priv": priv, "pub": pub, "m": meeting}


URL = "/api/projects/lab/tasks"


def _events(db, project_id, entity_id=None):
    db.rollback()  # end the read snapshot (SQLite WAL)
    stmt = select(Event).where(Event.project_id == project_id)
    if entity_id:
        stmt = stmt.where(Event.entity_id == entity_id)
    return list(db.scalars(stmt.order_by(Event.seq)))


def test_create_get_and_list(client, login, setup, db):
    login(client, setup["ana"])
    r = client.post(
        URL,
        json={
            "title": "  Regrid   ERA5 to 1 km ",
            "body": "Use conservative remapping.",
            "priority": "high",
            "stage": "data",
            "labels": ["Data", "data", " urgent "],
            "due_date": "2026-04-01",
            "source_meeting_id": setup["m"].id,
            "assignee_user_id": setup["eve"].id,
        },
    )
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["number"] == 1 and t["title"] == "Regrid ERA5 to 1 km"
    assert t["status"] == "todo" and t["priority"] == "high" and t["stage"] == "data"
    assert t["labels"] == ["data", "urgent"]
    assert t["assignee"] == {"user": {"id": setup["eve"].id, "name": "Eve"}, "agent": None}
    assert t["source_meeting"]["title"] == "Weekly"
    assert t["created_by"]["user"]["name"] == "Ana"
    assert t["comment_count"] == 0

    r2 = client.post(URL, json={"title": "Second"}).json()
    assert r2["number"] == 2 and r2["position"] > t["position"]

    assert client.get(f"{URL}/1").json()["id"] == t["id"]
    assert client.get(f"{URL}/{t['id']}").json()["number"] == 1
    assert client.get(f"{URL}/99").status_code == 404

    page = client.get(URL).json()
    assert page["total"] == 2 and [x["number"] for x in page["items"]] == [1, 2]

    evs = _events(db, setup["priv"].id, t["id"])
    assert evs[0].kind == "task.created" and evs[0].stage == "data"
    assert evs[0].payload["assignee_user_id"] == setup["eve"].id
    assert verify_chain(db, setup["priv"].id)["ok"]

    hits = client.get("/api/projects/lab/search", params={"q": "remapping"}).json()
    assert any(h["type"] == "task" and h["id"] == t["id"] for h in hits["items"])
    hits = client.get("/api/projects/lab/search", params={"q": "urgent"}).json()
    assert any(h["id"] == t["id"] for h in hits["items"])


def test_validation(client, login, setup):
    login(client, setup["ana"])
    assert client.post(URL, json={"title": "   "}).status_code == 422
    assert client.post(URL, json={"title": "x", "status": "nope"}).status_code == 422
    assert client.post(URL, json={"title": "x", "stage": "lunch"}).status_code == 422
    # assignee must be a member; meeting must be in the project
    r = client.post(URL, json={"title": "x", "assignee_user_id": setup["sam"].id})
    assert r.status_code == 422
    assert client.post(URL, json={"title": "x", "source_meeting_id": "nope"}).status_code == 422


def test_filters_and_sort(client, login, setup, make_agent_token, anon_client):
    login(client, setup["ana"])
    h = make_agent_token(setup["eve"], agent_name="eve-bot")
    today = date.today()
    client.post(URL, json={"title": "Alpha", "priority": "low", "stage": "code"})
    client.post(
        URL,
        json={
            "title": "Beta snow",
            "priority": "high",
            "stage": "data",
            "labels": ["snow"],
            "due_date": (today - timedelta(days=2)).isoformat(),
            "assignee_user_id": setup["ana"].id,
        },
    )
    client.post(
        URL,
        json={
            "title": "Gamma",
            "status": "doing",
            "assignee_agent_id": h.agent_id,
            "due_date": (today + timedelta(days=3)).isoformat(),
        },
    )
    client.post(URL, json={"title": "Delta", "status": "done", "body": "about snow cover"})

    def numbers(**params):
        r = client.get(URL, params=params)
        assert r.status_code == 200, r.text
        return [t["number"] for t in r.json()["items"]]

    assert numbers(status="todo") == [1, 2]
    assert numbers(status="doing,done") == [3, 4]
    assert numbers(priority="high") == [2]
    assert numbers(stage="data,code") == [1, 2]
    assert numbers(assignee="me") == [2]
    assert numbers(assignee=setup["eve"].id) == [3]  # the agent acts for Eve
    assert numbers(assignee=h.agent_id) == [3]
    assert numbers(assignee_kind="agent") == [3]
    assert numbers(assignee_kind="user") == [2]
    assert numbers(assignee="none") == [1, 4]
    assert numbers(label="snow") == [2]
    assert numbers(q="snow") == [2, 4]
    assert numbers(due="overdue") == [2]
    assert numbers(due="week") == [3]
    assert numbers(sort="priority")[0] == 2
    assert numbers(sort="-number") == [4, 3, 2, 1]
    assert numbers(sort="due")[:2] == [2, 3]
    assert client.get(URL, params={"limit": 2}).json()["total"] == 4
    assert numbers(label="snow", limit=1) == [2]
    gamma = client.get(f"{URL}/3").json()
    assert gamma["assignee"]["agent"]["name"] == "eve-bot"
    assert gamma["assignee"]["user"]["name"] == "Eve"

    stats = client.get(f"{URL}/stats").json()
    assert stats["by_status"] == {"backlog": 0, "todo": 2, "doing": 1, "review": 0, "done": 1}
    assert stats["open"] == 3 and stats["overdue"] == 1 and stats["mine"] == 1

    # private project: outsiders see 404
    assert anon_client.get(URL).status_code == 404


def test_move_and_reorder(client, login, setup, db):
    login(client, setup["ana"])
    ids = [client.post(URL, json={"title": f"T{i}"}).json()["id"] for i in range(3)]

    def column(status):
        items = client.get(URL, params={"status": status}).json()["items"]
        return [t["id"] for t in items]

    assert column("todo") == ids
    # move T2 to the top of todo (before T0)
    r = client.post(f"{URL}/3/move", json={"status": "todo", "before_id": ids[0]})
    assert r.status_code == 200, r.text
    assert column("todo") == [ids[2], ids[0], ids[1]]
    # move T0 to doing (empty column)
    client.post(f"{URL}/{ids[0]}/move", json={"status": "doing"})
    assert column("doing") == [ids[0]]
    # move T1 into doing after T0
    client.post(f"{URL}/2/move", json={"status": "doing", "after_id": ids[0]})
    assert column("doing") == [ids[0], ids[1]]
    # explicit position
    client.post(f"{URL}/2/move", json={"status": "doing", "position": -5})
    assert column("doing") == [ids[1], ids[0]]
    # a neighbour from another column is refused
    r = client.post(f"{URL}/1/move", json={"status": "review", "after_id": ids[2]})
    assert r.status_code == 422

    kinds = [e.kind for e in _events(db, setup["priv"].id, ids[0])]
    assert kinds == ["task.created", "task.moved"]
    ev = _events(db, setup["priv"].id, ids[0])[-1]
    assert ev.payload["from"] == "todo" and ev.payload["to"] == "doing"
    # moving to the same place records nothing
    pos = client.get(f"{URL}/1").json()["position"]
    client.post(f"{URL}/1/move", json={"status": "doing", "position": pos})
    assert len(_events(db, setup["priv"].id, ids[0])) == 2


def test_reorder_respaces_when_no_room(client, login, setup, db):
    login(client, setup["ana"])
    a = client.post(URL, json={"title": "A", "position": 1.0}).json()
    b = client.post(URL, json={"title": "B", "position": 1.0 + 1e-9}).json()
    c = client.post(URL, json={"title": "C"}).json()
    r = client.post(f"{URL}/{c['id']}/move", json={"status": "todo", "after_id": a["id"]})
    assert r.status_code == 200
    items = client.get(URL, params={"status": "todo"}).json()["items"]
    assert [t["id"] for t in items] == [a["id"], c["id"], b["id"]]
    positions = [t["position"] for t in items]
    assert positions == sorted(positions) and len(set(positions)) == 3


def test_patch_records_specific_events(client, login, setup, db):
    login(client, setup["ana"])
    t = client.post(URL, json={"title": "Write intro", "stage": "write"}).json()
    r = client.patch(
        f"{URL}/1",
        json={
            "title": "Write the intro",
            "status": "review",
            "assignee_user_id": setup["eve"].id,
            "due_date": "2026-05-01",
            "labels": ["paper"],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "review" and body["title"] == "Write the intro"
    assert body["assignee"]["user"]["name"] == "Eve" and body["due_date"] == "2026-05-01"
    kinds = [e.kind for e in _events(db, setup["priv"].id, t["id"])]
    assert kinds == ["task.created", "task.assigned", "task.moved", "task.updated"]
    upd = _events(db, setup["priv"].id, t["id"])[-1]
    assert set(upd.payload["changes"]) == {"title", "due_date", "labels"}
    assert upd.stage == "write"

    # clearing with null
    r = client.patch(f"{URL}/1", json={"assignee_user_id": None, "due_date": None, "stage": None})
    body = r.json()
    assert body["assignee"] is None and body["due_date"] is None and body["stage"] is None
    # title cannot be null; nothing-changed patch records nothing
    assert client.patch(f"{URL}/1", json={"title": None}).status_code == 422
    n = len(_events(db, setup["priv"].id, t["id"]))
    assert client.patch(f"{URL}/1", json={"priority": "normal"}).status_code == 200
    assert len(_events(db, setup["priv"].id, t["id"])) == n


def test_wikilinks_in_body_become_mentions(client, login, setup, db):
    login(client, setup["ana"])
    other = client.post(URL, json={"title": "Other"}).json()
    t = client.post(URL, json={"title": "Main", "body": "Needs [[task:1]] first."}).json()
    db.rollback()  # end the read snapshot (SQLite WAL)
    links = list(db.scalars(select(Link).where(Link.src_id == t["id"])))
    assert [(lk.rel, lk.dst_id) for lk in links] == [("mentions", other["id"])]
    client.patch(f"{URL}/2", json={"body": "No links now."})
    db.rollback()  # end the read snapshot (SQLite WAL)
    assert list(db.scalars(select(Link).where(Link.src_id == t["id"]))) == []


def test_claim(client, login, setup, db, make_agent_token, new_client):
    login(client, setup["ana"])
    t = client.post(URL, json={"title": "Train baseline", "stage": "train"}).json()
    # claim for myself
    r = client.post(f"{URL}/1/claim")
    assert r.status_code == 200, r.text
    assert r.json()["assignee"] == {"user": {"id": setup["ana"].id, "name": "Ana"}, "agent": None}
    ev = _events(db, setup["priv"].id, t["id"])[-1]
    assert ev.kind == "task.assigned" and ev.payload["claimed"] is True
    assert ev.summary.startswith("Ana claimed task #1")

    # claim for my agent, and start it
    h = make_agent_token(setup["ana"], agent_name="ana-bot")
    r = client.post(f"{URL}/1/claim", json={"agent_id": h.agent_id, "start": True})
    body = r.json()
    assert body["assignee"]["agent"]["name"] == "ana-bot" and body["status"] == "doing"

    # someone else's agent is refused
    eh = make_agent_token(setup["eve"], agent_name="eve-bot")
    r = client.post(f"{URL}/1/claim", json={"agent_id": eh.agent_id})
    assert r.status_code == 422

    # an agent claims with its own token: the agent is the assignee and the actor
    r = new_client().post(f"{URL}/1/claim", headers=eh)
    assert r.status_code == 200
    assert r.json()["assignee"]["agent"]["id"] == eh.agent_id
    assert r.json()["assignee"]["user"]["id"] == setup["eve"].id
    ev = _events(db, setup["priv"].id, t["id"])[-1]
    assert ev.actor_agent_id == eh.agent_id and ev.actor_user_id == setup["eve"].id
    assert ev.payload["assignee_agent_id"] == eh.agent_id


def test_agent_actor_recorded(anon_client, setup, make_agent_token, db):
    h = make_agent_token(setup["ana"])
    r = anon_client.post(URL, headers=h, json={"title": "Agent task"})
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["created_by"]["agent"]["name"] == "claude-code"
    assert t["created_by"]["user"]["name"] == "Ana"
    ev = _events(db, setup["priv"].id, t["id"])[0]
    assert ev.actor_agent_id == h.agent_id and ev.actor_user_id == setup["ana"].id


def test_permissions(client, new_client, anon_client, login, setup, make_agent_token, db):
    login(client, setup["ana"])
    client.post(URL, json={"title": "Secret task"})
    vic = login(new_client(), setup["vic"])
    eve = login(new_client(), setup["eve"])
    sam = login(new_client(), setup["sam"])

    # viewers read but cannot write
    assert vic.get(URL).json()["total"] == 1
    assert vic.post(URL, json={"title": "x"}).status_code == 403
    assert vic.patch(f"{URL}/1", json={"title": "x"}).status_code == 403
    assert vic.post(f"{URL}/1/move", json={"status": "done"}).status_code == 403
    assert vic.post(f"{URL}/1/claim").status_code == 403
    assert vic.delete(f"{URL}/1").status_code == 403
    # editors write
    assert eve.post(f"{URL}/1/move", json={"status": "doing"}).status_code == 200
    # outsiders and anonymous: 404 everywhere (private project)
    for c in (sam, anon_client):
        assert c.get(URL).status_code == 404
        assert c.get(f"{URL}/1").status_code == 404
        assert c.get(f"{URL}/assignees").status_code == 404
        assert c.post(URL, json={"title": "x"}).status_code == 404
    # read-only token
    ro = make_agent_token(setup["ana"], scopes=("read",), agent_name="ro")
    assert anon_client.get(URL, headers=ro).status_code == 200
    assert anon_client.post(URL, headers=ro, json={"title": "x"}).status_code == 403
    # delete
    t_id = client.get(f"{URL}/1").json()["id"]
    assert eve.delete(f"{URL}/1").status_code == 204
    assert client.get(f"{URL}/1").status_code == 404
    evs = _events(db, setup["priv"].id, t_id)
    assert evs[-1].kind == "task.deleted"
    hits = client.get("/api/projects/lab/search", params={"q": "Secret"}).json()
    assert not any(h["id"] == t_id for h in hits["items"])
    assert db.get(Task, t_id) is None


def test_public_project_read_only_for_everyone(client, anon_client, new_client, login, setup):
    login(client, setup["ana"])
    url = "/api/projects/open/tasks"
    client.post(url, json={"title": "Public task"})
    assert anon_client.get(url).json()["total"] == 1
    assert anon_client.get(f"{url}/1").status_code == 200
    assert anon_client.get(f"{url}/stats").json()["mine"] == 0
    assert anon_client.get(url, params={"assignee": "me"}).json()["total"] == 0
    assert anon_client.post(url, json={"title": "x"}).status_code == 401
    assert anon_client.post(f"{url}/1/claim").status_code == 401
    sam = login(new_client(), setup["sam"])
    assert sam.get(f"{url}/1").status_code == 200
    assert sam.patch(f"{url}/1", json={"title": "x"}).status_code == 403


def test_assignees(client, login, setup, make_agent_token):
    login(client, setup["ana"])
    make_agent_token(setup["eve"], agent_name="eve-bot")
    make_agent_token(setup["sam"], agent_name="sam-bot")  # not a member: not listed
    r = client.get(f"{URL}/assignees").json()
    assert [u["name"] for u in r["users"]] == ["Ana", "Eve", "Vic"]
    assert [(a["name"], a["owner"]["name"]) for a in r["agents"]] == [("eve-bot", "Eve")]
    # assigning a non-member's agent is refused
    sam_bot = make_agent_token(setup["sam"], agent_name="sam-bot")
    r = client.post(URL, json={"title": "x", "assignee_agent_id": sam_bot.agent_id})
    assert r.status_code == 422
    # agent + wrong user is refused
    eve_bot = make_agent_token(setup["eve"], agent_name="eve-bot")
    r = client.post(
        URL,
        json={
            "title": "x",
            "assignee_agent_id": eve_bot.agent_id,
            "assignee_user_id": setup["ana"].id,
        },
    )
    assert r.status_code == 422


def test_source_meeting_filter(client, login, setup):
    login(client, setup["ana"])
    client.post(URL, json={"title": "From meeting", "source_meeting_id": setup["m"].id})
    client.post(URL, json={"title": "Not from meeting"})
    r = client.get(URL, params={"source_meeting": setup["m"].id}).json()
    assert [t["title"] for t in r["items"]] == ["From meeting"]


def test_entity_resolver_and_comment_count(client, login, setup, db, actor_for):
    from cairn.models import Comment

    login(client, setup["ana"])
    t = client.post(URL, json={"title": "Resolve me"}).json()
    info = client.get("/api/projects/lab/entities/task/1").json()
    assert info["url"] == "/p/lab/tasks/1" and info["title"] == "#1 Resolve me"
    db.add(
        Comment(
            project_id=setup["priv"].id,
            target_type="task",
            target_id=t["id"],
            body="hi",
            **actor_for(setup["ana"]).creator_fields(),
        )
    )
    db.commit()
    assert client.get(f"{URL}/1").json()["comment_count"] == 1
    assert client.get(URL).json()["items"][0]["comment_count"] == 1
