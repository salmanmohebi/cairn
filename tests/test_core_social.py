import pytest
from sqlalchemy import select

from cairn.db import utcnow
from cairn.events import record_event
from cairn.models import Idea, Notification

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
SVG = (
    b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
)


@pytest.fixture
def setup(db, make_user, make_project, add_member, actor_for):
    ana = make_user("ana@example.org", "Ana")
    viewer = make_user("vic@example.org", "Vic")
    stranger = make_user("sam@example.org", "Sam")
    p = make_project(ana, "public", slug="pub")
    add_member(p, viewer, "viewer")
    idea = Idea(
        project_id=p.id, number=1, title="Add snow depth", **actor_for(ana).creator_fields()
    )
    db.add(idea)
    db.commit()
    return {"ana": ana, "viewer": viewer, "stranger": stranger, "p": p, "idea": idea}


def test_reactions_toggle_and_counts(
    client, new_client, anon_client, login, setup, make_agent_token
):
    idea = setup["idea"]
    login(client, setup["ana"])
    url = "/api/projects/pub/reactions"
    r = client.post(url, json={"target_type": "idea", "target_id": idea.id, "kind": "like"})
    assert r.status_code == 200, r.text
    assert r.json()["counts"] == [
        {
            "kind": "like",
            "count": 1,
            "mine": True,
            "actors": [{"user": {"id": setup["ana"].id, "name": "Ana"}, "agent": None}],
        }
    ]
    # viewers (members) can react; their agent reacts separately
    vc = login(new_client(), setup["viewer"])
    vc.post(url, json={"target_type": "idea", "target_id": "1", "kind": "like"})  # key = number
    h = make_agent_token(setup["viewer"])
    anon_client.post(
        url, headers=h, json={"target_type": "idea", "target_id": idea.id, "kind": "like"}
    )
    counts = client.get(f"{url}?target_type=idea&target_id={idea.id}").json()["counts"]
    assert counts[0]["count"] == 3 and counts[0]["mine"] is True
    # toggle off
    client.post(url, json={"target_type": "idea", "target_id": idea.id, "kind": "like"})
    counts = client.get(f"{url}?target_type=idea&target_id={idea.id}").json()["counts"]
    assert counts[0]["count"] == 2 and counts[0]["mine"] is False
    # anonymous can read but not react; non-members cannot react
    assert anon_client.get(f"{url}?target_type=idea&target_id={idea.id}").status_code == 200
    assert (
        anon_client.post(
            url, json={"target_type": "idea", "target_id": idea.id, "kind": "like"}
        ).status_code
        == 401
    )
    sc = login(new_client(), setup["stranger"])
    assert (
        sc.post(url, json={"target_type": "idea", "target_id": idea.id, "kind": "like"}).status_code
        == 403
    )
    assert (
        client.post(
            url, json={"target_type": "idea", "target_id": idea.id, "kind": "love"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            url, json={"target_type": "idea", "target_id": "zzz", "kind": "like"}
        ).status_code
        == 404
    )
    kinds = [
        e["kind"] for e in client.get("/api/projects/pub/events?kind=reaction.").json()["items"]
    ]
    assert kinds.count("reaction.added") == 3 and kinds.count("reaction.removed") == 1


def test_follows(client, new_client, anon_client, login, setup):
    idea = setup["idea"]
    sc = login(new_client(), setup["stranger"])  # may follow a public project
    url = "/api/projects/pub/follows"
    assert sc.post(url, json={}).json() == {"following": True, "followers": 1}
    assert (
        sc.post(url, json={"target_type": "idea", "target_id": idea.id}).json()["following"] is True
    )
    assert sc.get(f"{url}?target_type=idea&target_id={idea.id}").json() == {
        "following": True,
        "followers": 1,
    }
    assert client.get(url).json() == {"following": False, "followers": 1}
    mine = sc.get("/api/follows").json()
    assert {(f["target_type"], f["title"]) for f in mine} == {
        (None, "Project 1"),
        ("idea", "#1 Add snow depth"),
    }
    assert sc.post(url, json={}).json() == {"following": False, "followers": 0}
    assert anon_client.post(url, json={}).status_code == 401
    assert sc.post(url, json={"target_type": "idea"}).status_code == 422


def test_attachments(client, anon_client, new_client, login, setup, settings):
    idea = setup["idea"]
    login(client, setup["ana"])
    url = "/api/projects/pub/attachments"
    r = client.post(
        url,
        data={"target_type": "idea", "target_id": idea.id, "caption": "Figure 1"},
        files={"file": ("../../evil name.png", PNG, "image/png")},
    )
    assert r.status_code == 201, r.text
    att = r.json()
    assert (
        att["filename"] == "evil name.png"
        and att["content_type"] == "image/png"
        and att["size_bytes"] == len(PNG)
    )
    assert att["created_by"]["user"]["name"] == "Ana"
    d = anon_client.get(att["url"])
    assert d.status_code == 200 and d.content == PNG
    assert d.headers["content-type"] == "image/png"
    assert d.headers["content-disposition"].startswith("inline;")
    assert d.headers["x-content-type-options"] == "nosniff"
    # svg is always a download
    r = client.post(
        url,
        data={"target_type": "idea", "target_id": idea.id},
        files={"file": ("plot.svg", SVG, "image/svg+xml")},
    )
    assert r.status_code == 201
    d = anon_client.get(r.json()["url"])
    assert d.headers["content-disposition"].startswith("attachment;")
    assert "sandbox" in d.headers["content-security-policy"]
    # bad type, fake content, too large, viewer not allowed
    assert (
        client.post(
            url,
            data={"target_type": "idea", "target_id": idea.id},
            files={"file": ("x.html", b"<html>", "text/html")},
        ).status_code
        == 415
    )
    assert (
        client.post(
            url,
            data={"target_type": "idea", "target_id": idea.id},
            files={"file": ("x.png", b"GIF89a....", "image/png")},
        ).status_code
        == 415
    )
    big = PNG + b"\x00" * (1024 * 1024)
    assert (
        client.post(
            url,
            data={"target_type": "idea", "target_id": idea.id},
            files={"file": ("big.png", big, "image/png")},
        ).status_code
        == 413
    )
    vc = login(new_client(), setup["viewer"])
    assert (
        vc.post(
            url,
            data={"target_type": "idea", "target_id": idea.id},
            files={"file": ("x.png", PNG, "image/png")},
        ).status_code
        == 403
    )
    # list, patch, delete
    listed = client.get(f"{url}?target_type=idea&target_id={idea.id}").json()
    assert listed["total"] == 2
    assert (
        client.patch(f"{url}/{att['id']}", json={"caption": "Fig. 1"}).json()["caption"] == "Fig. 1"
    )
    assert client.delete(f"{url}/{att['id']}").status_code == 204
    assert anon_client.get(att["url"]).status_code == 404
    kinds = {
        e["kind"] for e in client.get("/api/projects/pub/events?kind=attachment.").json()["items"]
    }
    assert kinds == {"attachment.added", "attachment.updated", "attachment.removed"}
    assert client.get("/api/projects/pub/search?q=plot").json()["total"] == 1


def test_attachments_can_be_turned_off(client, login, setup, settings):
    settings.attachments_enabled = False
    login(client, setup["ana"])
    r = client.post(
        "/api/projects/pub/attachments",
        data={"target_type": "idea", "target_id": setup["idea"].id},
        files={"file": ("x.png", PNG, "image/png")},
    )
    assert r.status_code == 403


def test_notifications(client, new_client, db, login, setup, actor_for):
    ana, vic, idea = setup["ana"], setup["viewer"], setup["idea"]
    ev = record_event(
        db, setup["p"].id, actor_for(ana), "idea.updated", "idea", idea.id, "Changed idea"
    )
    ev2 = record_event(
        db, setup["p"].id, actor_for(ana), "comment.added", "project", setup["p"].id, "Said hi"
    )
    db.add_all(
        [
            Notification(user_id=vic.id, project_id=setup["p"].id, event_id=ev.id, reason="follow"),
            Notification(
                user_id=vic.id, project_id=setup["p"].id, event_id=ev2.id, reason="mention"
            ),
            Notification(
                user_id=ana.id,
                project_id=setup["p"].id,
                event_id=ev2.id,
                reason="mention",
                read_at=utcnow(),
            ),
        ]
    )
    db.commit()
    vc = login(new_client(), vic)
    assert vc.get("/api/notifications/unread_count").json() == {"count": 2}
    items = vc.get("/api/notifications").json()["items"]
    assert len(items) == 2
    by_reason = {n["reason"]: n for n in items}
    assert by_reason["follow"]["url"] == "/p/pub/ideas/1"
    assert by_reason["follow"]["title"] == "#1 Add snow depth"
    assert by_reason["follow"]["event"]["actor"]["user"]["name"] == "Ana"
    one = by_reason["follow"]["id"]
    assert vc.post(f"/api/notifications/{one}/read").json()["read_at"] is not None
    assert vc.get("/api/notifications?unread=true").json()["total"] == 1
    assert vc.post("/api/notifications/read", json={}).json() == {"marked": 1}
    assert vc.get("/api/notifications/unread_count").json() == {"count": 0}
    login(client, ana)
    assert client.post(f"/api/notifications/{one}/read").status_code == 404  # not yours
    assert new_client().get("/api/notifications").status_code == 401


def test_follows_and_notifications_hidden_after_access_is_lost(
    client, new_client, login, setup, db, actor_for
):
    """Regression: a former follower (project turned private) or an ex-member must not read live
    titles or names through /api/follows or /api/notifications."""
    idea, p = setup["idea"], setup["p"]
    login(client, setup["ana"])
    sc = login(new_client(), setup["stranger"])
    vc = login(new_client(), setup["viewer"])
    url = "/api/projects/pub/follows"
    sc.post(url, json={})
    sc.post(url, json={"target_type": "idea", "target_id": idea.id})
    vc.post(url, json={"target_type": "idea", "target_id": idea.id})
    # a notification for the viewer (a follower of the idea)
    record_event(db, p.id, actor_for(setup["ana"]), "idea.updated", "idea", idea.id, "Edited", {})
    db.commit()
    assert len(vc.get("/api/notifications").json()["items"]) == 1
    assert len(sc.get("/api/follows").json()) == 2

    assert client.patch("/api/projects/pub", json={"visibility": "private"}).status_code == 200
    r = client.patch(f"/api/projects/pub/ideas/{idea.number}", json={"title": "Secret plan"})
    assert r.status_code == 200, r.text

    assert sc.get("/api/projects/pub").status_code == 404
    assert sc.get("/api/follows").json() == []
    # the viewer is still a member: still sees it
    assert [f["title"] for f in vc.get("/api/follows").json()] == ["#1 Secret plan"]
    # remove the viewer from the project
    r = client.delete(f"/api/projects/pub/members/{setup['viewer'].id}")
    assert r.status_code == 204, r.text
    assert vc.get("/api/follows").json() == []
    notes = vc.get("/api/notifications").json()
    assert notes == {"items": [], "total": 0}
    assert vc.get("/api/notifications/unread_count").json() == {"count": 0}
    n = db.scalars(select(Notification).where(Notification.user_id == setup["viewer"].id)).first()
    assert vc.post(f"/api/notifications/{n.id}/read").status_code == 404
