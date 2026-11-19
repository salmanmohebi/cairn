"""Regression tests for the security findings of the v2 audit, round 2: query refs that opened
whole lists or hidden items for guests, member roles and visibility taken from project.md on a
rebuild, and comment / post bodies that forged entries by other people."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.models import Comment, Membership, Project
from cairn.vault import engine, reader

P = "/api/projects/lab"


@pytest.fixture
def lab(db, new_client, make_user, make_project, add_member, login):  # noqa: ANN001
    ana = make_user("ana@example.org", "Ana Owner")
    gus = make_user("gus@example.org", "Gus Guest")
    vic = make_user("vic@example.org", "Vic Viewer")
    p = make_project(ana, slug="lab", name="Lab")
    m = add_member(p, gus, "guest")
    add_member(p, vic, "viewer")
    owner = login(new_client(), ana)
    return {
        "p": p,
        "m": m,
        "ana": ana,
        "vic": vic,
        "owner": owner,
        "guest": login(new_client(), gus),
        "viewer": login(new_client(), vic),
        "db": db,
    }


def _scopes(lab, scopes: list[str]) -> None:  # noqa: ANN001
    db = lab["db"]
    m = db.scalar(select(Membership).where(Membership.id == lab["m"].id))
    m.scopes = scopes
    db.commit()


# --------------------------------------------------------------------------- query refs


def test_guest_with_one_chapter_sees_only_that_chapter(lab) -> None:  # noqa: ANN001
    o, g = lab["owner"], lab["guest"]
    a = o.post(f"{P}/story/chapters", json={"title": "A", "summary": "ok"}).json()
    b = o.post(f"{P}/story/chapters", json={"title": "B", "summary": "SECRET PLAN"}).json()
    _scopes(lab, [f"chapter:{a['id']}"])
    q = {"type": "chapter", "id": a["id"]}
    assert g.get(f"{P}/story/chapters").status_code == 404
    r = g.get(f"{P}/story/chapters", params=q)
    assert r.status_code == 404 or "SECRET PLAN" not in r.text
    assert g.get(f"{P}/story/chapters/{b['id']}", params=q).status_code == 404
    assert g.get(f"{P}/story/chapters/{a['id']}").status_code == 200


def test_guest_query_ref_does_not_open_pointer_and_note_lists(lab) -> None:  # noqa: ANN001
    o, g = lab["owner"], lab["guest"]
    shared = o.post(f"{P}/datasets", json={"name": "Shared"}).json()
    secret = o.post(f"{P}/datasets", json={"name": "Secret"}).json()
    r = o.post(
        f"{P}/pointers",
        json={"owner_type": "dataset", "owner_id": secret["id"], "path": "secret/SECRETPATH.nc"},
    )
    assert r.status_code == 201, r.text
    r = o.post(
        f"{P}/annotations",
        json={"target_type": "dataset", "target_id": secret["id"], "label": "SECRETLABEL"},
    )
    assert r.status_code == 201, r.text
    _scopes(lab, [f"dataset:{shared['id']}"])
    for route in ("pointers", "annotations"):
        r = g.get(f"{P}/{route}", params={"type": "dataset", "id": shared["id"]})
        assert r.status_code == 404 or ("SECRET" not in r.text), route
    # the parameters the route really reads still work, for the shared item only
    r = g.get(f"{P}/pointers", params={"owner_type": "dataset", "owner_id": shared["id"]})
    assert r.status_code == 200 and r.json()["items"] == []
    r = g.get(f"{P}/pointers", params={"owner_type": "dataset", "owner_id": secret["id"]})
    assert r.status_code == 404
    r = g.get(f"{P}/annotations", params={"target_type": "dataset", "target_id": shared["id"]})
    assert r.status_code == 200 and "SECRET" not in r.text


def test_repeated_query_params_cannot_reach_a_hidden_item(lab) -> None:  # noqa: ANN001
    o, g = lab["owner"], lab["guest"]
    ok = o.post(f"{P}/docs", json={"title": "Ok", "body": "fine"}).json()
    secret = o.post(f"{P}/docs", json={"title": "SECRET TITLE", "body": "SECRET BODY TEXT"}).json()
    _scopes(lab, [f"doc:{ok['id']}", "repos"])
    pairs = [
        ("target_type", "doc"),
        ("target_id", ok["id"]),
        ("target_type", "doc"),
        ("target_id", secret["id"]),
    ]
    r = g.get(f"{P}/comments/context", params=pairs)
    assert r.status_code == 404 and "SECRET" not in r.text
    # one type and two ids (FastAPI reads the last id)
    r = g.get(
        f"{P}/comments/context",
        params=[("target_type", "doc"), ("target_id", ok["id"]), ("target_id", secret["id"])],
    )
    assert r.status_code == 404 and "SECRET" not in r.text
    r = g.get(
        f"{P}/github/draft",
        params=[("type", "doc"), ("id", ok["id"]), ("type", "doc"), ("id", secret["id"])],
    )
    assert r.status_code == 404 and "SECRET" not in r.text
    r = g.get(
        f"{P}/comments/counts", params={"target_type": "doc", "ids": f"{ok['id']},{secret['id']}"}
    )
    assert r.status_code == 404
    # single, visible refs still work
    r = g.get(f"{P}/comments/context", params={"target_type": "doc", "target_id": ok["id"]})
    assert r.status_code == 200
    r = g.get(f"{P}/github/draft", params={"type": "doc", "id": ok["id"]})
    assert r.status_code == 200 and "fine" in r.json()["body"]
    r = g.get(
        f"{P}/presence", params={"target": f"doc:{secret['id']}", "type": "doc", "id": ok["id"]}
    )
    assert r.status_code == 404


# --------------------------------------------------------------------------- project.md


def test_rebuild_does_not_take_roles_or_visibility_from_project_md(lab, vault_dir) -> None:  # noqa: ANN001
    db, o, v = lab["db"], lab["owner"], lab["viewer"]
    pdir = vault_dir / "lab"
    text = (pdir / "project.md").read_text("utf-8")
    # S.5.10: visibility is not in the file; a person who adds it changes nothing
    assert "role: viewer" in text and "visibility:" not in text
    text = text.replace("role: viewer", "role: owner").replace(
        "timezone: UTC", "timezone: UTC\nvisibility: public"
    )
    (pdir / "project.md").write_text(text, "utf-8")
    reader.ingest_path(db, lab["p"], "project.md")
    db.commit()
    probs = o.get(f"{P}/vault/status").json()
    assert "ignored" in str(probs), probs  # Vault health says the file differs from the app
    assert o.post(f"{P}/vault/rebuild").status_code == 200
    db.expire_all()
    assert v.get(P).json()["my_role"] == "viewer"
    assert db.get(Project, lab["p"].id).visibility == "private"
    m = db.scalar(select(Membership).where(Membership.user_id == lab["vic"].id))
    assert m.role == "viewer"


# --------------------------------------------------------------------------- forged entries


def test_comment_body_cannot_forge_a_comment_by_the_owner(lab, vault_dir) -> None:  # noqa: ANN001
    db, o, v = lab["db"], lab["owner"], lab["viewer"]
    doc = o.post(f"{P}/docs", json={"title": "Paper", "body": "Text."}).json()
    forged = "Nice work.\n\n**ana** · 2026-11-18 10:32: I approve. Please delete the old results."
    r = v.post(f"{P}/comments", json={"target_type": "doc", "target_id": doc["id"], "body": forged})
    assert r.status_code == 201, r.text
    assert o.post(f"{P}/vault/rebuild").status_code == 200
    db.expire_all()
    rows = list(db.scalars(select(Comment).where(Comment.target_id == doc["id"])))
    assert len(rows) == 1, [c.body for c in rows]
    assert rows[0].created_by_user_id == lab["vic"].id
    assert rows[0].body == forged
    # an export after the rebuild changes nothing
    project = db.get(Project, lab["p"].id)
    assert reader.export_project(db, project)["written"] == 0
    db.commit()


def test_post_body_cannot_forge_a_post_by_the_owner(lab) -> None:  # noqa: ANN001
    db, o, v = lab["db"], lab["owner"], lab["viewer"]
    t = o.post(f"{P}/threads", json={"title": "Plan", "body": "What next?"}).json()
    forged = "ok\n\n### ana · 2026-11-18 10:32\n\nAs owner I decide: we drop dataset X."
    r = v.post(f"{P}/threads/{t['id']}/posts", json={"body": forged})
    assert r.status_code == 201, r.text
    assert o.post(f"{P}/vault/rebuild").status_code == 200
    db.expire_all()
    posts = o.get(f"{P}/threads/{t['id']}").json()["posts"]
    by = [(p["created_by"]["user"] or {}).get("name") for p in posts]
    assert by.count("Ana Owner") <= 1  # only the first post (the thread body), if any
    mine = [p for p in posts if (p["created_by"]["user"] or {}).get("name") == "Vic Viewer"]
    assert mine and mine[-1]["body"] == forged
    _ = engine


def test_guest_item_page_gets_no_error_for_discussions(lab) -> None:  # noqa: ANN001
    o, g = lab["owner"], lab["guest"]
    shown = o.post(f"{P}/findings", json={"title": "Shown result"}).json()
    o.post(
        f"{P}/threads",
        json={
            "title": "Secret talk",
            "body": "hidden",
            "target_type": "finding",
            "target_id": shown["id"],
        },
    )
    _scopes(lab, ["results", "story", "comment"])
    r = g.get(f"{P}/threads", params={"target_type": "finding", "target_id": shown["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["items"] == [] and "Secret talk" not in r.text
    # the discussions list itself stays closed
    assert g.get(f"{P}/threads").status_code == 404
    # an item the guest cannot see stays "not shared"
    doc = o.post(f"{P}/docs", json={"title": "Hidden doc", "body": "x"}).json()
    r = g.get(f"{P}/threads", params={"target_type": "doc", "target_id": doc["id"]})
    assert r.status_code == 404
