"""Module J: @mention parser and notification fan-out (cairn.notify)."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.events import record_event
from cairn.models import Agent, Follow, Idea, Notification
from cairn.notify import Member, parse_mentions

MEMBERS = [
    Member("u1", "Sara Ali", "sara.ali@example.org"),
    Member("u2", "Tom", "tom@lab.example"),
    Member("u3", "Sam Lee", "slee@example.org"),
    Member("u4", "Sam Ray", "sray@example.org"),
    Member("u5", "Ana", "ana@example.org"),
]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Hi @Sara Ali, see this", {"u1"}),
        ("hi @sara please", {"u1"}),  # unique first name
        ("@SaraAli and @TOM.", {"u1", "u2"}),
        ("cc @sara.ali@example.org", {"u1"}),
        ("cc @sara.ali", {"u1"}),  # email local part
        ("@Sam is ambiguous but @Sam Lee is not", {"u3"}),
        ("mail tom@lab.example or sara@x", set()),  # not a mention inside an email
        ("@Tommy is someone else", set()),
        ("`@Tom` in code and\n```\n@Ana\n```\n", set()),
        ("(@ana)", {"u5"}),
        ("no mentions here", set()),
    ],
)
def test_parse_mentions(text, expected):
    assert parse_mentions([text], MEMBERS) == expected


@pytest.fixture
def world(db, make_user, make_project, add_member, actor_for):
    ana = make_user("ana@example.org", "Ana")
    bob = make_user("bob@example.org", "Bob")
    cid = make_user("cid@example.org", "Cid")
    out = make_user("out@example.org", "Out")
    p = make_project(ana, "private", slug="priv")
    add_member(p, bob, "editor")
    add_member(p, cid, "viewer")
    idea = Idea(project_id=p.id, number=1, title="Idea", **actor_for(ana).creator_fields())
    db.add(idea)
    db.commit()
    return {"ana": ana, "bob": bob, "cid": cid, "out": out, "p": p, "idea": idea}


def notes(db, event=None):
    stmt = select(Notification)
    if event is not None:
        stmt = stmt.where(Notification.event_id == event.id)
    return {(n.user_id, n.reason) for n in db.scalars(stmt)}


def test_fanout_rules(db, world, actor_for):
    ana, bob, cid, out, p, idea = (world[k] for k in ("ana", "bob", "cid", "out", "p", "idea"))
    # followers: bob follows the idea, cid follows the project, out follows (not a member)
    db.add_all(
        [
            Follow(user_id=bob.id, project_id=p.id, target_type="idea", target_id=idea.id),
            Follow(user_id=cid.id, project_id=p.id),
            Follow(user_id=out.id, project_id=p.id),
            Follow(user_id=ana.id, project_id=p.id),
        ]
    )
    db.commit()
    ev = record_event(
        db, p.id, actor_for(ana), "idea.updated", "idea", idea.id, "Updated", {"body": "x"}
    )
    db.commit()
    # never the actor; outsiders of a private project are skipped
    assert notes(db, ev) == {(bob.id, "follow"), (cid.id, "follow")}

    # mention beats follow; one row per user
    ev = record_event(
        db,
        p.id,
        actor_for(ana),
        "comment.added",
        "comment",
        "c1",
        "Commented",
        {"target_type": "idea", "target_id": idea.id, "body": "@bob look", "parent_id": None},
    )
    db.commit()
    assert notes(db, ev) == {(bob.id, "mention"), (cid.id, "follow")}

    # reply: comment on ana's idea by bob notifies ana (author of the target)
    ev = record_event(
        db,
        p.id,
        actor_for(bob),
        "comment.added",
        "comment",
        "c2",
        "Commented",
        {"target_type": "idea", "target_id": idea.id, "body": "nice"},
    )
    db.commit()
    assert (ana.id, "reply") in notes(db, ev)

    # assignment
    ev = record_event(
        db,
        p.id,
        actor_for(ana),
        "task.assigned",
        "task",
        "t1",
        "Assigned",
        {"assignee_user_id": cid.id},
    )
    db.commit()
    assert (cid.id, "assigned") in notes(db, ev)
    # assigning to someone's agent notifies the agent's owner
    agent = Agent(owner_user_id=bob.id, name="codex", kind="codex")
    db.add(agent)
    db.flush()
    ev = record_event(
        db,
        p.id,
        actor_for(ana),
        "task.created",
        "task",
        "t2",
        "Created",
        {"assignee_user_id": None, "assignee_agent_id": agent.id},
    )
    db.commit()
    assert (bob.id, "assigned") in notes(db, ev)

    # review requested
    ev = record_event(
        db,
        p.id,
        actor_for(bob),
        "doc.review_requested",
        "doc",
        "d1",
        "Review",
        {"reviewer_user_ids": [ana.id, cid.id]},
    )
    db.commit()
    assert notes(db, ev) == {(ana.id, "review_requested"), (cid.id, "review_requested")}

    # reactions and links never notify followers
    ev = record_event(
        db, p.id, actor_for(bob), "reaction.added", "idea", idea.id, "Reacted", {"kind": "like"}
    )
    db.commit()
    assert notes(db, ev) == set()

    # an agent acting for ana: ana is the actor, so she is not notified
    ev = record_event(
        db,
        p.id,
        actor_for(ana, agent),
        "idea.updated",
        "idea",
        idea.id,
        "Updated",
        {"body": "@Ana note to self"},
    )
    db.commit()
    assert ana.id not in {u for u, _ in notes(db, ev)}


def test_public_project_followers_and_dedupe(db, make_user, make_project, actor_for):
    ana = make_user("ana@example.org", "Ana")
    fan = make_user("fan@example.org", "Fan")
    p = make_project(ana, "public", slug="pub")
    db.add(Follow(user_id=fan.id, project_id=p.id))
    db.commit()
    ev = record_event(db, p.id, actor_for(ana), "finding.created", "finding", "f1", "Shared", {})
    db.commit()
    assert notes(db, ev) == {(fan.id, "follow")}
    # fan is not a member: cannot be mentioned
    ev = record_event(
        db, p.id, actor_for(ana), "post.added", "post", "p1", "Posted", {"body": "@Fan hi"}
    )
    db.commit()
    assert notes(db, ev) == {(fan.id, "follow")}


def test_mention_dedupe_per_entity(db, world, actor_for):
    ana, bob, p = world["ana"], world["bob"], world["p"]
    for _ in range(2):
        record_event(
            db, p.id, actor_for(ana), "doc.edited", "doc", "d1", "Edited", {"body": "@Bob hi"}
        )
    record_event(db, p.id, actor_for(ana), "doc.edited", "doc", "d2", "Edited", {"body": "@Bob hi"})
    db.commit()
    rows = list(db.scalars(select(Notification).where(Notification.user_id == bob.id)))
    assert len(rows) == 2


def test_notify_failure_does_not_break_writes(db, world, actor_for, monkeypatch):
    from cairn import notify

    def boom(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(notify, "recipients", boom)
    ev = record_event(
        db, world["p"].id, actor_for(world["ana"]), "idea.updated", "idea", "x", "Updated", {}
    )
    db.commit()
    assert ev.id


def test_notifications_api_with_threads(client, new_client, login, world, db):
    """End to end: mention in a discussion -> bell count -> inbox -> mark read."""
    login(client, world["ana"])
    r = client.post(
        "/api/projects/priv/threads",
        json={"title": "Plan", "body": "@Bob what do you think?", "category": "proposal"},
    )
    assert r.status_code == 201
    bc = login(new_client(), world["bob"])
    assert bc.get("/api/notifications/unread_count").json() == {"count": 1}
    items = bc.get("/api/notifications").json()["items"]
    assert items[0]["reason"] == "mention" and items[0]["url"] == "/p/priv/discussions/1"
    assert bc.post(f"/api/notifications/{items[0]['id']}/read").status_code == 200
    assert bc.get("/api/notifications/unread_count").json() == {"count": 0}


def test_rest_issue_idea_and_step_text_mentions_notify(client, login, world, db):
    """Regression: @mentions in REST issue bodies, idea bodies and step why/how notify."""
    login(client, world["ana"])

    def mentions_of(user) -> int:
        db.rollback()
        return len(
            db.scalars(
                select(Notification).where(
                    Notification.user_id == user.id, Notification.reason == "mention"
                )
            ).all()
        )

    r = client.post("/api/projects/priv/issues", json={"title": "Bad", "body": "@Bob look"})
    assert r.status_code == 201, r.text
    assert mentions_of(world["bob"]) == 1
    r = client.post("/api/projects/priv/ideas", json={"title": "DEM", "body": "@Bob thoughts?"})
    assert r.status_code == 201, r.text
    assert mentions_of(world["bob"]) == 2
    r = client.post("/api/projects/priv/steps", json={"title": "Regrid", "how": "with @Cid"})
    assert r.status_code == 201, r.text
    assert mentions_of(world["cid"]) == 1
    r = client.patch("/api/projects/priv/ideas/1", json={"motivation": "ask @Cid"})
    assert r.status_code == 200, r.text
    assert mentions_of(world["cid"]) == 2
