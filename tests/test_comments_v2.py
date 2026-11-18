"""Module N (SPEC-V2 N): comments API v2: anchors with heading_path, suggested edits (accept
with the normal write path, reject), guest comments, commenter role, notifications, context."""

from __future__ import annotations

import hashlib

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from cairn.api.comments import add_guest_comment, thread_payload
from cairn.models import Event
from cairn.models.core import Notification, Project
from cairn.models.docs import Comment, Doc
from cairn.models.vault import VaultFile

URL = "/api/projects/lab/comments"
BODY = "# Method\n\nThe **snow line** moves up by 40 m per decade.\n\n## Data\n\nWe use ERA5.\n"


@pytest.fixture
def team(db, make_user, make_project, add_member, client, login, new_client):
    ana = make_user("ana@example.org", "Ana")  # owner
    ed = make_user("ed@example.org", "Ed")  # editor
    cid = make_user("cid@example.org", "Cid")  # commenter
    vic = make_user("vic@example.org", "Vic")  # viewer
    out = make_user("out@example.org", "Out")  # not a member
    p = make_project(ana, "private", slug="lab")
    make_project(ana, "public", slug="pub")
    add_member(p, ed, "editor")
    add_member(p, cid, "commenter")
    add_member(p, vic, "viewer")
    login(client, ana)
    doc = client.post("/api/projects/lab/docs", json={"title": "Method notes", "body": BODY})
    assert doc.status_code == 201, doc.text
    clients = {
        "ana": client,
        "ed": login(new_client(), ed),
        "cid": login(new_client(), cid),
        "vic": login(new_client(), vic),
        "out": login(new_client(), out),
        "anon": new_client(),
    }
    return {"p": p, "doc": doc.json(), "c": clients, "users": dict(ana=ana, ed=ed, cid=cid)}


def _anchor(quote: str, **extra) -> dict:
    return {"quote": quote, "prefix": "", "suffix": "", **extra}


def _suggest(c, target_type: str, target_id: str, quote: str, new: str, **anchor_extra):
    return c.post(
        URL,
        json={
            "target_type": target_type,
            "target_id": target_id,
            "body": "",
            "anchor": _anchor(quote, **anchor_extra),
            "suggestion": new,
        },
    )


def test_anchor_keeps_heading_path_and_v1_shape(team):
    doc = team["doc"]
    c = team["c"]["cid"]  # a commenter may comment
    r = c.post(
        URL,
        json={
            "target_type": "doc",
            "target_id": doc["id"],
            "body": "Source?",
            "anchor": _anchor("ERA5", heading_path=["Method", " Data "]),
        },
    )
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["anchor"]["heading_path"] == ["Method", "Data"]
    assert out["suggestion"] is None and out["external"] is False and out["reactions"] == []
    # a v1 anchor stays exactly {quote, prefix, suffix}
    r = c.post(
        URL,
        json={"target_type": "doc", "target_id": doc["id"], "body": "x", "anchor": _anchor("ERA5")},
    )
    assert set(r.json()["anchor"]) == {"quote", "prefix", "suffix"}
    # bad field name
    r = c.post(
        URL,
        json={
            "target_type": "doc",
            "target_id": doc["id"],
            "body": "x",
            "anchor": _anchor("ERA5", field="Bad Field"),
        },
    )
    assert r.status_code == 422


def test_suggestion_validation(team):
    doc, c = team["doc"], team["c"]["cid"]
    base = {"target_type": "doc", "target_id": doc["id"], "body": ""}
    assert c.post(URL, json={**base, "suggestion": "x"}).status_code == 422  # needs an anchor
    assert c.post(URL, json=base).status_code == 422  # empty comment
    r = c.post(URL, json={**base, "anchor": _anchor("ERA5"), "suggestion": "ERA5"})
    assert r.status_code == 422  # same text
    root = _suggest(c, "doc", doc["id"], "ERA5", "ERA5-Land").json()
    assert root["suggestion"] == "ERA5-Land" and root["suggestion_status"] == "open"
    r = c.post(URL, json={**base, "body": "ok", "parent_id": root["id"], "suggestion": "y"})
    assert r.status_code == 422  # a reply cannot suggest


def test_accept_doc_suggestion_uses_the_doc_write_path(team, db):
    doc = team["doc"]
    s = _suggest(
        team["c"]["cid"], "doc", doc["id"], "snow line moves up by 40 m", "snow line rises"
    )
    assert s.status_code == 201, s.text
    sid = s.json()["id"]
    # a commenter (or viewer) cannot accept
    assert team["c"]["cid"].post(f"{URL}/{sid}/accept").status_code == 403
    assert team["c"]["vic"].post(f"{URL}/{sid}/accept").status_code == 403
    # stale base_sha256 -> 409
    r = team["c"]["ed"].post(f"{URL}/{sid}/accept", json={"base_sha256": "0" * 64})
    assert r.status_code == 409
    sha = hashlib.sha256(BODY.encode()).hexdigest()
    r = team["c"]["ed"].post(f"{URL}/{sid}/accept", json={"base_sha256": sha})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["suggestion_status"] == "accepted" and out["resolved"] is True
    d = team["c"]["ana"].get(f"/api/projects/lab/docs/{doc['id']}").json()
    assert "The snow line rises per decade." in d["body"]  # partly bold span -> plain
    assert d["version"] == 2
    kinds = [e.kind for e in db.scalars(select(Event).order_by(Event.seq))]
    assert "doc.edited" in kinds and kinds[-1] == "doc.suggestion_accepted"
    ev = db.scalars(select(Event).where(Event.kind == "doc.suggestion_accepted")).one()
    assert ev.actor_user_id == team["users"]["ed"].id and ev.payload["comment_id"] == sid
    # the suggester is notified
    notes = db.scalars(
        select(Notification).where(
            Notification.event_id == ev.id, Notification.user_id == team["users"]["cid"].id
        )
    ).all()
    assert notes
    # twice -> 409
    assert team["c"]["ed"].post(f"{URL}/{sid}/accept").status_code == 409


def test_accept_conflicts_when_the_text_is_gone(team):
    doc = team["doc"]
    sid = _suggest(team["c"]["cid"], "doc", doc["id"], "We use ERA5", "We use ERA5-Land").json()[
        "id"
    ]
    r = team["c"]["ana"].put(
        f"/api/projects/lab/docs/{doc['id']}", json={"base_version": 1, "body": "All new."}
    )
    assert r.status_code == 200
    r = team["c"]["ed"].post(f"{URL}/{sid}/accept")
    assert r.status_code == 409
    assert "no longer" in r.json()["detail"]


def test_reject_by_author_or_editor_only(team, db):
    doc = team["doc"]
    a = _suggest(team["c"]["cid"], "doc", doc["id"], "ERA5", "ERA5-Land").json()
    b = _suggest(team["c"]["cid"], "doc", doc["id"], "Method", "Methods").json()
    assert team["c"]["vic"].post(f"{URL}/{a['id']}/reject").status_code == 403
    r = team["c"]["cid"].post(f"{URL}/{a['id']}/reject")
    assert r.status_code == 200 and r.json()["suggestion_status"] == "rejected"
    r = team["c"]["ed"].post(f"{URL}/{b['id']}/reject")
    assert r.json()["suggestion_status"] == "rejected" and r.json()["resolved"]
    assert team["c"]["ed"].post(f"{URL}/{b['id']}/accept").status_code == 409
    assert db.scalars(select(Event).where(Event.kind == "doc.suggestion_rejected")).all()
    doc_now = db.get(Doc, doc["id"])
    db.refresh(doc_now)
    assert doc_now.body == BODY


@pytest.mark.parametrize(
    "kind,create,field,quote,new,check",
    [
        (
            "meeting",
            ("/api/projects/lab/meetings", {"title": "Sync", "notes": "We agreed on ERA5."}),
            "notes",
            "agreed on",
            "picked",
            "We picked ERA5.",
        ),
        (
            "idea",
            ("/api/projects/lab/ideas", {"title": "Try UNet", "body": "Use a **small** UNet."}),
            "body",
            "small UNet",
            "tiny UNet",
            "Use a tiny UNet.",  # a partly bold span becomes plain
        ),
        (
            "decision",
            (
                "/api/projects/lab/decisions",
                {"title": "Grid", "decision": "Use the 0.25 deg grid."},
            ),
            "decision",
            "0.25 deg",
            "0.1 deg",
            "Use the 0.1 deg grid.",
        ),
        (
            "issue",
            ("/api/projects/lab/issues", {"title": "NaN tiles", "body": "Tiles 3 and 4 are NaN."}),
            "body",
            "3 and 4",
            "3, 4 and 9",
            "Tiles 3, 4 and 9 are NaN.",
        ),
        (
            "finding",
            ("/api/projects/lab/findings", {"title": "Skill up", "body": "RMSE drops by 10%."}),
            "body",
            "10%",
            "12%",
            "RMSE drops by 12%.",
        ),
    ],
)
def test_accept_on_entity_bodies(team, db, kind, create, field, quote, new, check):
    url, payload = create
    r = team["c"]["ana"].post(url, json=payload)
    assert r.status_code == 201, r.text
    row_id = r.json()["id"]
    s = _suggest(team["c"]["cid"], kind, row_id, quote, new)
    assert s.status_code == 201, s.text
    r = team["c"]["ed"].post(f"{URL}/{s.json()['id']}/accept")
    assert r.status_code == 200, r.text
    from cairn import entities

    row = entities.get_entity(db, team["p"].id, kind, row_id)
    db.refresh(row)
    assert getattr(row, field) == check
    kinds = [e.kind for e in db.scalars(select(Event).order_by(Event.seq))]
    assert kinds[-1] == "doc.suggestion_accepted"
    assert any(k.startswith(f"{kind}.") and k != f"{kind}.created" for k in kinds[-4:])


def test_accept_on_start_here_and_extra_field(team, db):
    p = team["p"]
    r = team["c"]["ana"].patch("/api/projects/lab", json={"start_here": "Read the method first."})
    assert r.status_code == 200, r.text
    s = _suggest(team["c"]["cid"], "project", p.id, "method", "plan")
    assert team["c"]["ed"].post(f"{URL}/{s.json()['id']}/accept").status_code == 200
    db.expire_all()
    assert db.get(Project, p.id).start_here == "Read the plan first."
    # a suggestion in another field of an idea (anchor.field)
    idea = (
        team["c"]["ana"]
        .post("/api/projects/lab/ideas", json={"title": "UNet", "motivation": "Fast to train."})
        .json()
    )
    s = _suggest(team["c"]["cid"], "idea", idea["id"], "Fast", "Cheap", field="motivation")
    assert team["c"]["ed"].post(f"{URL}/{s.json()['id']}/accept").status_code == 200
    got = team["c"]["ana"].get(f"/api/projects/lab/ideas/{idea['number']}").json()
    assert got["motivation"] == "Cheap to train."


def test_files_are_applied_by_the_client(team, db):
    p = team["p"]
    vf = VaultFile(project_id=p.id, path="notes/plan.md", sha256="x")
    db.add(vf)
    db.commit()
    s = _suggest(team["c"]["cid"], "file", "notes/plan.md", "old words", "new words")
    assert s.status_code == 201, s.text
    assert s.json()["target_id"] == vf.id
    sid = s.json()["id"]
    r = team["c"]["ed"].post(f"{URL}/{sid}/accept")
    assert r.status_code == 422  # Cairn does not write free files here
    r = team["c"]["ed"].post(f"{URL}/{sid}/accept", json={"applied": True})
    assert r.status_code == 200 and r.json()["suggestion_status"] == "accepted"
    # the list by path works
    r = team["c"]["vic"].get(URL, params={"target_type": "file", "target_id": "notes/plan.md"})
    assert r.json()["total"] == 1
    ctx = (
        team["c"]["vic"]
        .get(f"{URL}/context", params={"target_type": "file", "target_id": "notes/plan.md"})
        .json()
    )
    assert ctx["path"] == "notes/plan.md" and ctx["field"] is None


def test_context_flags_per_role(team, db):
    doc = team["doc"]
    params = {"target_type": "doc", "target_id": doc["slug"]}
    expect = {
        "ana": (True, True),
        "ed": (True, True),
        "cid": (True, False),
        "vic": (True, False),  # v1: every member may comment (COMMENT_ROLE = viewer)
    }
    for who, (can_comment, can_edit) in expect.items():
        r = team["c"][who].get(f"{URL}/context", params=params)
        assert r.status_code == 200, r.text
        ctx = r.json()
        assert ctx["target_id"] == doc["id"] and ctx["field"] == "body"
        assert ctx["sha256"] == hashlib.sha256(BODY.encode()).hexdigest()
        assert (ctx["can_comment"], ctx["can_edit"], ctx["can_accept"]) == (
            can_comment,
            can_edit,
            can_edit,
        )
    assert team["c"]["out"].get(f"{URL}/context", params=params).status_code == 404
    assert team["c"]["anon"].get(f"{URL}/context", params=params).status_code == 404
    # the path of the doc's file in the project folder (module S records it)
    db.rollback()
    row = db.scalar(
        select(VaultFile).where(VaultFile.entity_type == "doc", VaultFile.entity_id == doc["id"])
    )
    if row is None:
        row = VaultFile(
            project_id=team["p"].id,
            path="docs/method-notes.md",
            sha256="y",
            entity_type="doc",
            entity_id=doc["id"],
        )
        db.add(row)
        db.commit()
    assert team["c"]["vic"].get(f"{URL}/context", params=params).json()["path"] == row.path


def test_public_project_anonymous_reads_but_cannot_write(team):
    anon, ana = team["c"]["anon"], team["c"]["ana"]
    doc = ana.post("/api/projects/pub/docs", json={"title": "Open", "body": "Hello world"}).json()
    r = ana.post(
        "/api/projects/pub/comments",
        json={
            "target_type": "doc",
            "target_id": doc["id"],
            "body": "",
            "anchor": _anchor("world"),
            "suggestion": "there",
        },
    )
    assert r.status_code == 201
    got = anon.get(
        "/api/projects/pub/comments", params={"target_type": "doc", "target_id": doc["id"]}
    )
    assert got.status_code == 200 and got.json()["items"][0]["suggestion"] == "there"
    ctx = anon.get(
        "/api/projects/pub/comments/context",
        params={"target_type": "doc", "target_id": doc["id"]},
    ).json()
    assert ctx["can_comment"] is False and ctx["can_edit"] is False and ctx["role"] is None
    r = anon.post(
        "/api/projects/pub/comments",
        json={"target_type": "doc", "target_id": doc["id"], "body": "hi"},
    )
    assert r.status_code == 401
    cid = r = got.json()["items"][0]["id"]
    assert anon.post(f"/api/projects/pub/comments/{cid}/accept").status_code == 401
    # outsiders see nothing of private projects
    assert team["c"]["out"].get(URL).status_code == 404


def test_reply_notifies_everyone_in_the_thread(team, db):
    doc, c = team["doc"], team["c"]
    root = (
        c["cid"]
        .post(
            URL,
            json={
                "target_type": "doc",
                "target_id": doc["id"],
                "body": "Q?",
                "anchor": _anchor("ERA5"),
            },
        )
        .json()
    )
    c["vic"].post(
        URL,
        json={"target_type": "doc", "target_id": doc["id"], "body": "+1", "parent_id": root["id"]},
    )
    r = c["ed"].post(
        URL,
        json={
            "target_type": "doc",
            "target_id": doc["id"],
            "body": "Done",
            "parent_id": root["id"],
        },
    )
    ev = db.scalars(
        select(Event).where(Event.entity_id == r.json()["id"], Event.kind == "comment.added")
    ).one()
    got = {
        n.user_id: n.reason
        for n in db.scalars(select(Notification).where(Notification.event_id == ev.id))
    }
    users = team["users"]
    assert got.get(users["cid"].id) == "reply"
    vic_id = db.scalar(select(Comment.created_by_user_id).where(Comment.body == "+1"))
    assert got.get(vic_id) == "reply"
    assert users["ed"].id not in got
    # @mentions in a margin comment notify too
    r = c["cid"].post(
        URL,
        json={
            "target_type": "doc",
            "target_id": doc["id"],
            "body": "@Ed please check",
            "anchor": _anchor("Method"),
        },
    )
    db.rollback()  # end the test session's read snapshot
    ev = db.scalars(select(Event).where(Event.entity_id == r.json()["id"])).one()
    reasons = {
        n.user_id: n.reason
        for n in db.scalars(select(Notification).where(Notification.event_id == ev.id))
    }
    assert reasons.get(users["ed"].id) == "mention"


def test_guest_comments_helper_for_share_links(team, db):
    p, doc = team["p"], team["doc"]
    c = add_guest_comment(
        db,
        db.get(Project, p.id),
        share_id=None,
        guest_name="  Dr.  Reviewer ",
        target_type="doc",
        target_id=doc["id"],
        body="Nice work @Ana",
        anchor=_anchor("ERA5"),
    )
    db.commit()
    assert c.guest_name == "Dr. Reviewer" and c.created_by_user_id is None
    ev = db.scalars(select(Event).where(Event.entity_id == c.id)).one()
    assert ev.actor_user_id is None and ev.payload["external"] is True
    assert "Dr. Reviewer (external)" in ev.summary
    # @Ana is notified
    assert db.scalars(select(Notification).where(Notification.event_id == ev.id)).all()
    items = team["c"]["vic"].get(URL, params={"target_type": "doc", "target_id": doc["id"]}).json()
    guest = items["items"][0]
    assert guest["external"] is True and guest["guest_name"] == "Dr. Reviewer"
    assert guest["created_by"] == {"user": None, "agent": None}
    # external view hides ids
    team["c"]["ana"].post(
        URL, json={"target_type": "doc", "target_id": doc["id"], "body": "Thanks"}
    )
    db.rollback()
    rows = thread_payload(db, db.get(Project, p.id), "doc", doc["id"], external_view=True)
    assert len(rows) == 2
    assert rows[1]["created_by"]["user"] == {"id": None, "name": "Ana"}
    with pytest.raises(HTTPException, match="type your name"):
        add_guest_comment(
            db,
            db.get(Project, p.id),
            share_id=None,
            guest_name=" ",
            target_type="doc",
            target_id=doc["id"],
            body="x",
        )


def test_reactions_on_comments_are_listed(team):
    doc, c = team["doc"], team["c"]
    root = (
        c["cid"]
        .post(URL, json={"target_type": "doc", "target_id": doc["id"], "body": "Good"})
        .json()
    )
    r = c["vic"].post(
        "/api/projects/lab/reactions",
        json={"target_type": "comment", "target_id": root["id"], "kind": "agree"},
    )
    assert r.status_code == 200, r.text
    items = c["vic"].get(URL, params={"target_type": "doc", "target_id": doc["id"]}).json()["items"]
    [rx] = items[0]["reactions"]
    assert rx["kind"] == "agree" and rx["count"] == 1 and rx["mine"] is True
    items = c["ana"].get(URL, params={"target_type": "doc", "target_id": doc["id"]}).json()["items"]
    assert items[0]["reactions"][0]["mine"] is False


def test_agent_actor_is_recorded(team, make_agent_token, client):
    tok = make_agent_token(team["users"]["cid"])
    r = client.post(
        URL,
        headers=tok,
        json={
            "target_type": "doc",
            "target_id": team["doc"]["id"],
            "body": "Typo",
            "anchor": _anchor("ERA5"),
            "suggestion": "ERA-5",
        },
    )
    assert r.status_code == 201, r.text
    by = r.json()["created_by"]
    assert by["agent"]["name"] == "claude-code" and by["user"]["name"] == "Cid"


def test_archived_project_refuses_suggestions(team, db):
    p = db.get(Project, team["p"].id)
    sid = _suggest(team["c"]["cid"], "doc", team["doc"]["id"], "ERA5", "ERA5-Land").json()["id"]
    from cairn.db import utcnow

    p.archived_at = utcnow()
    db.commit()
    assert team["c"]["ed"].post(f"{URL}/{sid}/accept").status_code == 409
    r = _suggest(team["c"]["cid"], "doc", team["doc"]["id"], "Method", "Plan")
    assert r.status_code == 409
