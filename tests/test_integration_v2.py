"""v2 integration: the glue between modules S, K, L, M, N and O.

- guests whose scopes name single items can comment and react on those items only (L + N)
- guests are not notified about items they cannot see (L + J)
- untyped [[file-name]] wikilinks resolve through the project folder (S.0.1)
- comment URLs open the thread (N), "Open file" lookups are soft (S), sign-up flag (U.2)
- the app installs the request-context middleware itself (L)
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.models.core import Membership, Notification


@pytest.fixture
def lab(db, client, new_client, login, make_user, make_project, add_member):
    users = {n: make_user(f"{n}@example.org", n.title()) for n in ("ana", "gil", "gus")}
    p = make_project(users["ana"], "private", slug="lab", name="Snow lab")
    login(client, users["ana"])
    shared = client.post("/api/projects/lab/docs", json={"title": "Field notes", "body": "Hi"})
    other = client.post("/api/projects/lab/docs", json={"title": "Plan B", "body": "Budget"})
    idea = client.post("/api/projects/lab/ideas", json={"title": "Hidden idea"}).json()
    add_member(p, users["gil"], "guest")
    add_member(p, users["gus"], "guest")
    shared, other = shared.json(), other.json()
    m = db.scalar(select(Membership).where(Membership.user_id == users["gil"].id))
    m.scopes = [f"doc:{shared['id']}", "comment"]
    m = db.scalar(select(Membership).where(Membership.user_id == users["gus"].id))
    m.scopes = ["docs", "comment"]
    db.commit()
    return {
        "p": p,
        "u": users,
        "ana": client,
        "gil": login(new_client(), users["gil"]),
        "gus": login(new_client(), users["gus"]),
        "shared": shared,
        "other": other,
        "idea": idea,
    }


def test_item_scoped_guest_comments_and_reacts_on_its_item_only(lab) -> None:
    gil = lab["gil"]
    # the app installs the request-context middleware: the single item opens
    assert gil.get(f"/api/projects/lab/docs/{lab['shared']['id']}").status_code == 200
    body = {"target_type": "doc", "target_id": lab["shared"]["id"], "body": "Nice notes"}
    r = gil.post("/api/projects/lab/comments", json=body)
    assert r.status_code == 201, r.text
    r = gil.post(
        "/api/projects/lab/reactions",
        json={"target_type": "doc", "target_id": lab["shared"]["id"], "kind": "like"},
    )
    assert r.status_code == 200, r.text
    # not on another doc, and not on an idea: 404 (no leak that it exists)
    r = gil.post("/api/projects/lab/comments", json={**body, "target_id": lab["other"]["id"]})
    assert r.status_code == 404
    r = gil.post(
        "/api/projects/lab/reactions",
        json={"target_type": "idea", "target_id": lab["idea"]["id"], "kind": "like"},
    )
    assert r.status_code == 404
    # a guest with the whole "docs" section comments on any doc, but not on ideas
    gus = lab["gus"]
    assert (
        gus.post(
            "/api/projects/lab/comments", json={**body, "target_id": lab["other"]["id"]}
        ).status_code
        == 201
    )
    r = gus.post(
        "/api/projects/lab/comments",
        json={"target_type": "idea", "target_id": lab["idea"]["id"], "body": "x"},
    )
    assert r.status_code == 404


def test_guests_are_not_notified_about_items_they_cannot_see(lab, db) -> None:
    ana = lab["ana"]
    # @mention of the guest on an idea (hidden from gil) and on the shared doc
    ana.post(
        "/api/projects/lab/comments",
        json={"target_type": "idea", "target_id": lab["idea"]["id"], "body": "@Gil look"},
    )
    ana.post(
        "/api/projects/lab/comments",
        json={"target_type": "doc", "target_id": lab["shared"]["id"], "body": "@Gil see this"},
    )
    db.expire_all()
    rows = list(db.scalars(select(Notification).where(Notification.user_id == lab["u"]["gil"].id)))
    assert len(rows) == 1
    assert rows[0].event.entity_type == "comment"
    notes = lab["gil"].get("/api/notifications").json()["items"]
    assert len(notes) == 1 and "Hidden idea" not in str(notes)


def test_file_name_wikilinks_resolve(lab, db) -> None:
    ana = lab["ana"]
    tree = ana.get("/api/projects/lab/files/tree").json()["items"]
    idea_file = next(i["path"] for i in tree if i["path"].startswith("ideas/"))
    stem = idea_file.rsplit("/", 1)[1].removesuffix(".md")
    # the Markdown renderer sends untyped [[...]] as "doc"
    for key in (stem, idea_file.removesuffix(".md")):
        r = ana.get(f"/api/projects/lab/entities/doc/{key}", params={"soft": "true"})
        assert r.status_code == 200, r.text
        info = r.json()
        assert info["type"] == "idea" and info["id"] == lab["idea"]["id"], info
    # a doc that mentions the idea file gets a mentions link
    doc = ana.post(
        "/api/projects/lab/docs", json={"title": "Links", "body": f"See [[{stem}]]."}
    ).json()
    links = ana.get("/api/projects/lab/links", params={"type": "doc", "id": doc["id"]}).json()
    assert any(
        x["dst"]["type"] == "idea" and x["dst"]["id"] == lab["idea"]["id"]
        for x in links["outgoing"]
    ), links


def test_comment_url_opens_the_thread(lab) -> None:
    ana = lab["ana"]
    root = ana.post(
        "/api/projects/lab/comments",
        json={"target_type": "doc", "target_id": lab["shared"]["id"], "body": "Root"},
    ).json()
    reply = ana.post(
        "/api/projects/lab/comments",
        json={
            "target_type": "doc",
            "target_id": lab["shared"]["id"],
            "body": "Reply",
            "parent_id": root["id"],
        },
    ).json()
    info = ana.get(f"/api/projects/lab/entities/comment/{reply['id']}").json()
    assert info["url"] == f"/p/lab/docs/{lab['shared']['id']}?tab=comments&comment={root['id']}"


def test_open_file_lookup_is_soft(lab) -> None:
    ana = lab["ana"]
    r = ana.get(
        "/api/projects/lab/files/entity",
        params={"type": "doc", "id": lab["shared"]["id"], "soft": "true"},
    )
    assert r.status_code == 200 and r.json()["path"].startswith("docs/")
    r = ana.get(
        "/api/projects/lab/files/entity", params={"type": "doc", "id": "nope", "soft": "true"}
    )
    assert r.status_code == 200 and r.json()["path"] is None


def test_auth_options(client, settings, make_user) -> None:
    assert client.get("/api/auth/options").json() == {"signup_open": True}
    settings.allow_signup = False
    # the first account can always be made
    assert client.get("/api/auth/options").json() == {"signup_open": True}
    make_user("first@example.org")
    assert client.get("/api/auth/options").json() == {"signup_open": False}


def test_project_md_edits_never_change_permissions(
    lab, db, add_member, make_user, login, new_client
) -> None:  # noqa: E501
    """SPEC-V2 L / S.5.10: members, roles and visibility come from the app, never from a file."""
    from cairn.vault import engine

    ana = lab["ana"]
    eve = make_user("eve@example.org", "Eve")
    add_member(lab["p"], eve, "editor")
    eve_c = login(new_client(), eve)
    raw = ana.get("/api/projects/lab/files/raw", params={"path": "project.md"}).json()
    # an editor may not edit project.md through the app
    r = eve_c.put(
        "/api/projects/lab/files/raw",
        json={"path": "project.md", "content": raw["content"], "base_sha": raw["sha256"]},
    )
    assert r.status_code == 403
    # an edit on disk (Obsidian) that makes the guest an owner and the project public is ignored
    path = engine.project_dir("lab") / "project.md"
    text = path.read_text()
    # S.5.10: visibility is not written; a person who adds it changes nothing
    assert "visibility:" not in text and "role: guest" in text
    path.write_text(
        text.replace("timezone: UTC", "timezone: UTC\nvisibility: public")
        .replace("role: guest", "role: owner")
        .replace("Snow lab", "Snow lab 2")
    )
    from cairn.models.core import Project
    from cairn.vault import reader

    project = db.get(Project, lab["p"].id)
    reader.ingest_path(db, project, "project.md")
    db.commit()
    db.expire_all()
    project = db.get(Project, lab["p"].id)
    assert project.name == "Snow lab 2"  # plain fields are taken
    assert project.visibility == "private"
    roles = {
        m.role for m in db.scalars(select(Membership).where(Membership.project_id == project.id))
    }
    assert roles == {"owner", "guest", "editor"}
    gil = db.scalar(select(Membership).where(Membership.user_id == lab["u"]["gil"].id))
    assert gil.role == "guest"
