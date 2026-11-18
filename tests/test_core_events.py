from cairn import notify
from cairn.events import record_event, verify_chain
from cairn.models.core import Event


def test_hash_chain_per_project(db, make_user, make_project, actor_for):
    ana = make_user("ana@example.org")
    p1 = make_project(ana)
    p2 = make_project(ana)
    actor = actor_for(ana)
    e1 = record_event(
        db, p1.id, actor, "dataset.created", "dataset", "D1", "Created dataset", {"stage": "data"}
    )
    e2 = record_event(db, p1.id, actor, "issue.opened", "issue", "I1", "Opened issue")
    f1 = record_event(db, p2.id, actor, "task.created", "task", "T1", "Created task")
    db.commit()
    assert e1.stage == "data"
    assert e2.prev_hash == e1.hash and e2.seq == e1.seq + 1
    assert f1.seq == 2  # project.created is 1 in p2
    assert verify_chain(db, p1.id) == {"ok": True, "count": 3, "broken_at": None}

    # tampering is detected
    e1.summary = "Something else"
    db.commit()
    result = verify_chain(db, p1.id)
    assert result["ok"] is False and result["broken_at"] == e1.seq
    assert verify_chain(db, p2.id)["ok"] is True


def test_events_api_filters(
    client, db, make_user, make_project, actor_for, make_agent_token, login
):
    ana = make_user("ana@example.org")
    p = make_project(ana, slug="p1")
    h = make_agent_token(ana)
    agent_id = h.agent_id
    from cairn.models.core import Agent

    agent = db.get(Agent, agent_id)
    record_event(
        db,
        p.id,
        actor_for(ana),
        "dataset.created",
        "dataset",
        "D1",
        "Created dataset ERA5",
        {"stage": "data"},
    )
    record_event(
        db,
        p.id,
        actor_for(ana, agent),
        "issue.opened",
        "issue",
        "I1",
        "Opened issue",
        {"stage": "data"},
    )
    record_event(db, p.id, actor_for(ana), "issue.resolved", "issue", "I1", "Resolved issue")
    record_event(
        db, p.id, actor_for(ana), "task.moved", "task", "T1", "Moved task", {"stage": "code"}
    )
    db.commit()
    login(client, ana)
    base = "/api/projects/p1/events"
    assert client.get(base).json()["total"] == 5
    assert client.get(base + "?kind=issue.").json()["total"] == 2
    assert client.get(base + "?kind=issue.opened,task.moved").json()["total"] == 2
    assert client.get(base + "?entity_type=issue&entity_id=I1").json()["total"] == 2
    assert client.get(base + "?stage=data").json()["total"] == 2
    assert client.get(base + f"?actor={agent_id}").json()["total"] == 1
    assert (
        client.get(base + "?actor_kind=agent").json()["items"][0]["actor"]["agent"]["id"]
        == agent_id
    )
    assert client.get(base + "?q=era5").json()["total"] == 1
    asc = client.get(base + "?order=asc&limit=2").json()
    assert [e["seq"] for e in asc["items"]] == [1, 2] and asc["total"] == 5
    assert client.get(base + "?since=2000-01-01").json()["total"] == 5
    assert client.get(base + "?since=2999-01-01").json()["total"] == 0
    assert client.get(base + "?since=yesterday").status_code == 422
    assert client.get(base + "/verify").json()["ok"] is True


def test_notify_hook_is_called_and_failure_is_safe(
    db, make_user, make_project, actor_for, monkeypatch
):
    ana = make_user("ana@example.org")
    p = make_project(ana)
    seen = []

    def ok(db_, ev):
        seen.append(ev.kind)

    monkeypatch.setattr(notify, "on_event", ok)
    record_event(db, p.id, actor_for(ana), "idea.created", "idea", "X", "New idea")
    assert seen == ["idea.created"]

    def boom(db_, ev):
        db_.add(Event(project_id="nope"))  # would break the flush
        raise RuntimeError("bug in notify")

    monkeypatch.setattr(notify, "on_event", boom)
    ev = record_event(db, p.id, actor_for(ana), "idea.updated", "idea", "X", "Changed idea")
    db.commit()
    assert db.get(Event, ev.id) is not None
    assert verify_chain(db, p.id)["ok"] is True
