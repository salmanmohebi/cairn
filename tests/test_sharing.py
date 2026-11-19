"""Module L: invites, share links, the shared view, project list, vault file, MCP (SPEC-V2 L)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from cairn.api import share_public
from cairn.db import utcnow
from cairn.mcp_server import CairnToolError, run_tool
from cairn.models.core import Membership
from cairn.models.docs import Comment
from cairn.models.sharing import Invite, Share


@pytest.fixture(autouse=True)
def _fresh_limits():
    share_public.comment_limiter.reset()
    yield
    share_public.comment_limiter.reset()


@pytest.fixture
def lab(db, client, new_client, login, make_user, make_project, add_member):
    ana = make_user("ana@example.org", "Ana")
    eve = make_user("eve@example.org", "Eve")
    vic = make_user("vic@example.org", "Vic")
    p = make_project(ana, "private", slug="lab", name="Snow lab")
    add_member(p, eve, "editor")
    add_member(p, vic, "viewer")
    login(client, ana)
    secret = client.post(
        "/api/projects/lab/docs", json={"title": "Plan B", "body": "Budget is hidden."}
    ).json()
    doc = client.post(
        "/api/projects/lab/docs",
        json={
            "title": "Field notes",
            "body": "Open notes.\n\nSee [[Plan B]] and [[Field notes]].\n\n```\n[[Plan B]]\n```\n",
        },
    ).json()
    finding = client.post(
        "/api/projects/lab/findings",
        json={"title": "Snow masks help", "body": f"Read [[doc:{doc['id']}]]."},
    ).json()
    return {
        "p": p,
        "ana": ana,
        "eve": eve,
        "vic": vic,
        "owner": client,
        "editor": login(new_client(), eve),
        "viewer": login(new_client(), vic),
        "doc": doc,
        "secret": secret,
        "finding": finding,
    }


def _share(c, **target_and_opts):
    body = {"target": target_and_opts.pop("target"), **target_and_opts}
    r = c.post("/api/projects/lab/shares", json=body)
    assert r.status_code == 201, r.text
    return r.json()


# --------------------------------------------------------------------------- invites


def test_invite_flow_existing_user(lab, new_client, make_user, login) -> None:
    r = lab["owner"].post("/api/projects/lab/invites", json={"role": "commenter"})
    assert r.status_code == 201, r.text
    inv = r.json()
    assert inv["token"] and inv["url"].endswith(f"/invite/{inv['token']}")
    assert inv["status"] == "pending" and inv["max_uses"] == 1
    # anyone with the link can see what it is for (no emails, no members)
    anon = new_client()
    info = anon.get(f"/api/invites/{inv['token']}").json()
    assert info["project_name"] == "Snow lab" and info["role"] == "commenter" and info["valid"]
    assert info["logged_in"] is False
    assert anon.post(f"/api/invites/{inv['token']}/accept").status_code == 401
    bob = make_user("bob@example.org", "Bob")
    c = login(new_client(), bob)
    r = c.post(f"/api/invites/{inv['token']}/accept")
    assert r.status_code == 200, r.text
    assert r.json() == {"project_slug": "lab", "role": "commenter", "already_member": False}
    assert c.get("/api/projects/lab").json()["my_role"] == "commenter"
    # one use only
    carl = login(new_client(), make_user("carl@example.org"))
    assert carl.post(f"/api/invites/{inv['token']}/accept").status_code == 410
    assert anon.get(f"/api/invites/{inv['token']}").json()["status"] == "used"
    events = lab["owner"].get("/api/projects/lab/events", params={"kind": "member."}).json()
    assert any(e["kind"] == "member.joined" for e in events["items"])


def test_invite_hashed_revoke_and_expiry(lab, db, new_client, make_user, login) -> None:
    inv = lab["owner"].post("/api/projects/lab/invites", json={"role": "viewer"}).json()
    row = db.scalar(select(Invite).where(Invite.id == inv["id"]))
    assert inv["token"] not in row.token_hash and len(row.token_hash) == 64
    db.commit()  # end the read (SQLite)
    pending = lab["owner"].get("/api/projects/lab/invites").json()
    assert [i["id"] for i in pending] == [inv["id"]] and "token" not in pending[0]
    assert lab["owner"].delete(f"/api/projects/lab/invites/{inv['id']}").status_code == 204
    assert lab["owner"].get("/api/projects/lab/invites").json() == []
    bob = login(new_client(), make_user("bob@example.org"))
    assert bob.post(f"/api/invites/{inv['token']}/accept").status_code == 410
    # expired
    inv2 = lab["owner"].post("/api/projects/lab/invites", json={"role": "viewer"}).json()
    row2 = db.scalar(select(Invite).where(Invite.id == inv2["id"]))
    row2.expires_at = utcnow() - timedelta(days=1)
    db.commit()
    assert bob.post(f"/api/invites/{inv2['token']}/accept").status_code == 410
    assert bob.get("/api/invites/nope-nope-nope").status_code == 404


def test_who_may_invite(lab) -> None:
    ed, vi = lab["editor"], lab["viewer"]
    assert ed.post("/api/projects/lab/invites", json={"role": "viewer"}).status_code == 403
    assert vi.post("/api/projects/lab/invites", json={"role": "viewer"}).status_code == 403
    assert (
        ed.patch("/api/projects/lab/sharing", json={"editors_can_invite": True}).status_code == 403
    )
    st = lab["owner"].patch("/api/projects/lab/sharing", json={"editors_can_invite": True}).json()
    assert st["editors_can_invite"] and st["can_invite"]
    assert ed.get("/api/projects/lab/sharing").json()["roles_i_can_invite"] == [
        "editor",
        "commenter",
        "viewer",
        "guest",
    ]
    assert ed.post("/api/projects/lab/invites", json={"role": "editor"}).status_code == 201
    assert ed.post("/api/projects/lab/invites", json={"role": "owner"}).status_code == 403


def test_guest_invite_scopes(lab, new_client, make_user, login) -> None:
    o = lab["owner"]
    bad = o.post("/api/projects/lab/invites", json={"role": "guest", "scopes": ["comment"]})
    assert bad.status_code == 422
    assert (
        o.post("/api/projects/lab/invites", json={"role": "guest", "scopes": ["nope"]}).status_code
        == 422
    )
    r = o.post(
        "/api/projects/lab/invites",
        json={"role": "guest", "scopes": ["results", f"doc:{lab['doc']['slug']}", "comment"]},
    )
    assert r.status_code == 201, r.text
    inv = r.json()
    assert inv["scopes"] == ["results", f"doc:{lab['doc']['id']}", "comment"]
    gus = login(new_client(), make_user("gus@example.org"))
    assert gus.post(f"/api/invites/{inv['token']}/accept").json()["role"] == "guest"
    me = gus.get("/api/projects/lab").json()
    assert me["my_role"] == "guest" and me["my_scopes"] == inv["scopes"]
    assert gus.get("/api/projects/lab/findings").status_code == 200
    assert gus.get("/api/projects/lab/ideas").status_code == 404


def test_register_with_invite_when_signup_is_off(lab, settings, new_client) -> None:
    settings.allow_signup = False
    anon = new_client()
    r = anon.post(
        "/api/auth/register",
        json={"email": "new@example.org", "name": "New", "password": "snowy-river-42"},
    )
    assert r.status_code == 403
    inv = (
        lab["owner"]
        .post("/api/projects/lab/invites", json={"role": "viewer", "email": "new@example.org"})
        .json()
    )
    assert inv["emailed"] is False  # no SMTP in tests: copy the link
    info = anon.get(f"/api/invites/{inv['token']}").json()
    assert info["email_hint"] == "n***@example.org" and info["signup_open"] is False
    wrong = anon.post(
        "/api/auth/register-invite",
        json={
            "token": inv["token"],
            "email": "other@example.org",
            "name": "Other",
            "password": "snowy-river-42",
        },
    )
    assert wrong.status_code == 403
    r = anon.post(
        "/api/auth/register-invite",
        json={
            "token": inv["token"],
            "email": "new@example.org",
            "name": "New",
            "password": "snowy-river-42",
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["user"]["email"] == "new@example.org"
    assert anon.get("/api/projects/lab").json()["my_role"] == "viewer"


def test_members_scopes_and_emails(lab, make_user, login, new_client) -> None:
    gus = make_user("gus@example.org", "Gus")
    o = lab["owner"]
    # "add a member" makes an invite for the email (final round, PLAN A5); Gus opens it
    r = o.post(
        "/api/projects/lab/members",
        json={"email": "gus@example.org", "role": "guest", "scopes": ["story"]},
    )
    assert r.status_code == 201, r.text
    assert r.json()["scopes"] == ["story"]
    gus_client = login(new_client(), gus)
    assert gus_client.post(f"/api/invites/{r.json()['token']}/accept").status_code == 200
    r = o.patch(f"/api/projects/lab/members/{gus.id}", json={"scopes": ["results", "comment"]})
    assert r.status_code == 200 and r.json()["scopes"] == ["results", "comment"]
    r = o.patch(f"/api/projects/lab/members/{gus.id}", json={"role": "viewer"})
    assert r.json()["role"] == "viewer" and r.json()["scopes"] == []
    assert (
        lab["editor"]
        .patch(f"/api/projects/lab/members/{gus.id}", json={"role": "owner"})
        .status_code
        == 403
    )


# --------------------------------------------------------------------------- share links


def test_share_one_doc(lab, anon_client, db) -> None:
    doc = lab["doc"]
    s = _share(lab["owner"], target={"kind": "entity", "refs": [f"doc:{doc['slug']}"]})
    assert s["title"] == "Field notes" and s["status"] == "active"
    assert s["target"] == {"kind": "entity", "refs": [f"doc:{doc['id']}"]}
    assert s["url"].endswith(f"/s/{s['token']}")
    row = db.get(Share, s["id"])
    assert row.token_hash != s["token"]
    db.commit()
    view = anon_client.get(f"/api/share/{s['token']}").json()
    assert view["project_name"] == "Snow lab" and not view["locked"]
    assert [i["type"] for i in view["items"]] == ["doc"]
    item = anon_client.get(f"/api/share/{s['token']}/items/doc/{doc['id']}").json()
    md = item["markdown"]
    # P9: the link to the doc that is not shared is "private item", no title
    assert "Plan B" not in md.split("```")[0] and "*private item*" in md
    assert f"/s/{s['token']}/i/doc/{doc['id']}" in md  # a link to itself stays a link
    assert "```\n[[Plan B]]\n```" in md  # code is left as is
    # other items: 404
    for path in (
        f"items/doc/{lab['secret']['id']}",
        f"items/finding/{lab['finding']['id']}",
        "items/doc/nope",
    ):
        assert anon_client.get(f"/api/share/{s['token']}/{path}").status_code == 404
    look = anon_client.get(f"/api/share/{s['token']}/entities/doc/Plan B").json()
    assert look["found"] is False and look["title"] == "private item"
    # views are counted; a refetch of the same open page (count=false) is not a new view
    assert lab["owner"].get(f"/api/projects/lab/shares/{s['id']}").json()["views"] == 1
    assert anon_client.get(f"/api/share/{s['token']}?count=false").status_code == 200
    assert lab["owner"].get(f"/api/projects/lab/shares/{s['id']}").json()["views"] == 1
    # the project API is still closed to this visitor
    assert anon_client.get("/api/projects/lab/docs").status_code == 404


def test_share_section_and_collection(lab, anon_client) -> None:
    s = _share(lab["owner"], target={"kind": "section", "section": "results"})
    view = anon_client.get(f"/api/share/{s['token']}").json()
    assert view["kind"] == "section" and [i["title"] for i in view["items"]] == ["Snow masks help"]
    item = anon_client.get(f"/api/share/{s['token']}/items/finding/{lab['finding']['id']}").json()
    assert "*private item*" in item["markdown"] and "Field notes" not in item["markdown"]
    # a collection: the finding links to the doc, and the doc is in it too
    col = _share(
        lab["owner"],
        title="For the panel",
        target={
            "kind": "collection",
            "refs": [f"finding:{lab['finding']['id']}", f"doc:{lab['doc']['id']}"],
        },
    )
    item = anon_client.get(f"/api/share/{col['token']}/items/finding/{lab['finding']['id']}").json()
    assert f"[Field notes](/s/{col['token']}/i/doc/{lab['doc']['id']})" in item["markdown"]
    listed = (
        lab["owner"]
        .get(
            "/api/projects/lab/shares", params={"target_type": "doc", "target_id": lab["doc"]["id"]}
        )
        .json()
    )
    assert [x["id"] for x in listed] == [col["id"]]


def test_share_bad_targets_and_roles(lab) -> None:
    o = lab["owner"]
    for target in (
        {"kind": "section", "section": "nope"},
        {"kind": "entity", "refs": []},
        {"kind": "entity", "refs": ["doc:missing"]},
        {"kind": "entity", "refs": ["comment:x"]},
        {"kind": "entity", "refs": [f"doc:{lab['doc']['id']}", f"doc:{lab['secret']['id']}"]},
    ):
        assert o.post("/api/projects/lab/shares", json={"target": target}).status_code == 422
    sec = {"target": {"kind": "section", "section": "docs"}}
    assert lab["viewer"].post("/api/projects/lab/shares", json=sec).status_code == 403
    assert lab["viewer"].get("/api/projects/lab/shares").status_code == 403
    assert lab["editor"].post("/api/projects/lab/shares", json=sec).status_code == 201
    o.patch("/api/projects/lab/sharing", json={"editors_can_share": False})
    assert lab["editor"].post("/api/projects/lab/shares", json=sec).status_code == 403


def test_share_revoke_expire_delete(lab, anon_client, db) -> None:
    s = _share(lab["owner"], target={"kind": "section", "section": "results"})
    tok = s["token"]
    r = lab["owner"].post(f"/api/projects/lab/shares/{s['id']}/revoke")
    assert r.json()["status"] == "revoked"
    assert anon_client.get(f"/api/share/{tok}").status_code == 404
    s2 = _share(lab["owner"], target={"kind": "section", "section": "results"}, expires_in_days=3)
    assert s2["expires_at"]
    row = db.get(Share, s2["id"])
    row.expires_at = utcnow() - timedelta(minutes=1)
    db.commit()
    assert anon_client.get(f"/api/share/{s2['token']}").status_code == 410
    assert lab["owner"].get(f"/api/projects/lab/shares/{s2['id']}").json()["status"] == "expired"
    # renew: expiry 0 = never
    r = lab["owner"].patch(f"/api/projects/lab/shares/{s2['id']}", json={"expires_in_days": 0})
    assert r.json()["status"] == "active" and r.json()["expires_at"] is None
    assert anon_client.get(f"/api/share/{s2['token']}").status_code == 200
    assert lab["editor"].delete(f"/api/projects/lab/shares/{s2['id']}").status_code == 403
    assert lab["owner"].delete(f"/api/projects/lab/shares/{s2['id']}").status_code == 204
    assert anon_client.get(f"/api/share/{s2['token']}").status_code == 404


def test_share_password(lab, anon_client) -> None:
    s = _share(lab["owner"], target={"kind": "section", "section": "results"}, password="snowy-day")
    assert s["has_password"]
    tok = s["token"]
    locked = anon_client.get(f"/api/share/{tok}").json()
    assert locked["locked"] and locked["title"] == "" and locked["items"] == []
    fid = lab["finding"]["id"]
    assert anon_client.get(f"/api/share/{tok}/items/finding/{fid}").status_code == 401
    assert (
        anon_client.post(f"/api/share/{tok}/unlock", json={"password": "nope"}).status_code == 403
    )
    key = anon_client.post(f"/api/share/{tok}/unlock", json={"password": "snowy-day"}).json()["key"]
    h = {"X-Share-Key": key}
    assert anon_client.get(f"/api/share/{tok}", headers=h).json()["items"]
    assert anon_client.get(f"/api/share/{tok}/items/finding/{fid}", headers=h).status_code == 200
    assert anon_client.get(f"/api/share/{tok}/items/finding/{fid}?k={key}").status_code == 200
    assert (
        anon_client.get(
            f"/api/share/{tok}/items/finding/{fid}", headers={"X-Share-Key": "1.x"}
        ).status_code
        == 401
    )
    # a new password makes old keys stop working
    lab["owner"].patch(f"/api/projects/lab/shares/{s['id']}", json={"password": "other-pass"})
    assert anon_client.get(f"/api/share/{tok}/items/finding/{fid}", headers=h).status_code == 401
    # removing the password opens the link
    lab["owner"].patch(f"/api/projects/lab/shares/{s['id']}", json={"password": ""})
    assert anon_client.get(f"/api/share/{tok}/items/finding/{fid}").status_code == 200


def test_share_comments(lab, anon_client, db) -> None:
    fid = lab["finding"]["id"]
    closed = _share(lab["owner"], target={"kind": "entity", "refs": [f"finding:{fid}"]})
    body = {"target_type": "finding", "target_id": fid, "body": "Nice", "guest_name": "Rita"}
    assert anon_client.post(f"/api/share/{closed['token']}/comments", json=body).status_code == 403
    s = _share(
        lab["owner"], target={"kind": "entity", "refs": [f"finding:{fid}"]}, allow_comments=True
    )
    tok = s["token"]
    r = anon_client.post(f"/api/share/{tok}/comments", json=body)
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["author"] == {"name": "Rita", "kind": "external"}
    row = db.get(Comment, c["id"])
    assert row.guest_name == "Rita" and row.share_id == s["id"] and row.created_by_user_id is None
    db.commit()
    # members see it in the app as a normal comment on the result
    app_comments = (
        lab["owner"]
        .get("/api/projects/lab/comments", params={"target_type": "finding", "target_id": fid})
        .json()
    )
    assert "Nice" in str(app_comments)
    # a member reply shows to the visitor with the member's name, never an email
    lab["owner"].post(
        "/api/projects/lab/comments",
        json={"target_type": "finding", "target_id": fid, "body": "Thanks!", "parent_id": c["id"]},
    )
    listed = anon_client.get(
        f"/api/share/{tok}/comments", params={"target_type": "finding", "target_id": fid}
    ).json()
    assert [x["author"]["name"] for x in listed] == ["Rita", "Ana"]
    assert "ana@example.org" not in str(listed)
    # limits: length, empty name, a not shared target, rate
    assert (
        anon_client.post(
            f"/api/share/{tok}/comments", json={**body, "body": "x" * 2001}
        ).status_code
        == 422
    )
    assert (
        anon_client.post(
            f"/api/share/{tok}/comments", json={**body, "guest_name": "   "}
        ).status_code
        == 422
    )
    other = {**body, "target_type": "doc", "target_id": lab["secret"]["id"]}
    assert anon_client.post(f"/api/share/{tok}/comments", json=other).status_code == 404
    codes = [
        anon_client.post(f"/api/share/{tok}/comments", json=body).status_code for _ in range(6)
    ]
    assert 429 in codes
    events = lab["owner"].get("/api/projects/lab/events", params={"kind": "comment."}).json()
    assert any("Rita (external)" in e["summary"] for e in events["items"])


def test_share_session_cookie_gives_nothing_extra(lab) -> None:
    """The owner's browser opening a share link sees only the share (no extra rights)."""
    s = _share(lab["owner"], target={"kind": "entity", "refs": [f"doc:{lab['doc']['id']}"]})
    r = lab["owner"].get(f"/api/share/{s['token']}/items/doc/{lab['secret']['id']}")
    assert r.status_code == 404


def test_share_home_section_and_story(lab, anon_client) -> None:
    lab["owner"].patch("/api/projects/lab", json={"start_here": "Welcome. See [[Plan B]]."})
    s = _share(lab["owner"], target={"kind": "section", "section": "home"})
    view = anon_client.get(f"/api/share/{s['token']}").json()
    assert [i["type"] for i in view["items"]] == ["project"]
    pid = view["items"][0]["id"]
    item = anon_client.get(f"/api/share/{s['token']}/items/project/{pid}").json()
    assert item["markdown"] == "Welcome. See *private item*."


# --------------------------------------------------------------------------- project list


def test_project_list_pins_archived_roles(lab, make_project) -> None:
    o = lab["owner"]
    make_project(lab["ana"], "private", slug="old", name="Old work")
    o.post("/api/projects/old/archive")
    items = o.get("/api/projects").json()["items"]
    assert {p["slug"]: p["my_role"] for p in items} == {"lab": "owner", "old": "owner"}
    assert [p["slug"] for p in o.get("/api/projects?archived=active").json()["items"]] == ["lab"]
    assert [p["slug"] for p in o.get("/api/projects?archived=archived").json()["items"]] == ["old"]
    assert o.put("/api/projects/old/pin").json()["pinned"] is True
    items = o.get("/api/projects").json()["items"]
    assert items[0]["slug"] == "old" and items[0]["pinned"] is True
    assert [p["slug"] for p in o.get("/api/projects?scope=pinned").json()["items"]] == ["old"]
    assert o.delete("/api/projects/old/pin").json()["pinned"] is False
    assert o.get("/api/projects?q=snow").json()["total"] == 1
    assert lab["viewer"].get("/api/projects").json()["items"][0]["my_role"] == "viewer"
    assert lab["viewer"].get("/api/projects/lab").json()["can_comment"] is True


# --------------------------------------------------------------------------- vault file


def test_share_links_are_not_in_files(lab, db, vault_dir) -> None:
    """S.5.10: share links live only in the database (no shares/ folder)."""
    from cairn.vault import registry

    registry.load_serializers()
    assert registry.get_serializer("share") is None
    s = _share(
        lab["owner"],
        title="Panel",
        target={"kind": "section", "section": "results"},
        password="pass-word",
    )
    assert not (vault_dir / "lab" / "shares").exists()
    assert s["token"] not in "".join(
        p.read_text("utf-8", "ignore") for p in (vault_dir / "lab").rglob("*.md")
    )


def test_old_share_file_cannot_reopen_a_link(lab, db, vault_dir, anon_client) -> None:
    """Regression: editing shares/<id>.md (in-app editor, Obsidian, git) re-enabled a revoked
    link, widened its target and removed its password and expiry."""
    from cairn.vault import reader

    o = lab["owner"]
    assert (
        o.patch("/api/projects/lab/sharing", json={"editors_can_share": False}).status_code == 200
    )
    s = _share(
        o,
        target={"kind": "entity", "refs": [f"doc:{lab['doc']['id']}"]},
        expires_in_days=1,
        password="pass-word",
    )
    assert o.post(f"/api/projects/lab/shares/{s['id']}/revoke").status_code == 200
    assert anon_client.get(f"/api/share/{s['token']}").status_code == 404
    forged = (
        "---\n"
        f"id: {s['id']}\n"
        "allow_comments: true\npassword: false\nexpires: null\nrevoked: null\n"
        "target:\n  kind: section\n  section: docs\ncairn_type: share\n---\n"
    )
    ed = lab["editor"]
    # the Files API neither serves nor saves the old shares/ folder
    r = ed.put(
        "/api/projects/lab/files/raw",
        json={"path": f"shares/{s['id']}.md", "content": forged},
    )
    assert r.status_code in (400, 403, 404), r.text
    assert o.get(f"/api/projects/lab/files/raw?path=shares/{s['id']}.md").status_code in (400, 404)
    # a file written on disk (Obsidian, git pull) is ignored by the watcher and by a rebuild
    (vault_dir / "lab" / "shares").mkdir(parents=True, exist_ok=True)
    (vault_dir / "lab" / "shares" / f"{s['id']}.md").write_text(forged, "utf-8")
    assert reader.ingest_path(db, lab["p"], f"shares/{s['id']}.md") is None
    db.commit()
    reader.rebuild_project(db, vault_dir / "lab", lab["p"])
    db.commit()
    db.expire_all()
    row = db.get(Share, s["id"])
    assert row is not None and row.revoked_at is not None and row.password_hash is not None
    assert row.target["kind"] == "entity"
    assert anon_client.get(f"/api/share/{s['token']}").status_code == 404
    tree = o.get("/api/projects/lab/files/tree").json()["items"]
    assert not any(it["path"].startswith("shares") for it in tree)


# --------------------------------------------------------------------------- MCP


def test_mcp_tools(lab, make_agent_token) -> None:
    owner = make_agent_token(lab["ana"])
    viewer = make_agent_token(lab["vic"])
    out = run_tool("list_members", owner.token, project="lab")
    assert {m["name"]: m["role"] for m in out["members"]} == {
        "Ana": "owner",
        "Eve": "editor",
        "Vic": "viewer",
    }
    assert "email" not in str(out)
    _share(lab["owner"], target={"kind": "section", "section": "results"})
    links = run_tool("list_share_links", owner.token, project="lab")
    assert links["total"] == 1 and "token" not in str(links)
    with pytest.raises(CairnToolError):
        run_tool("list_share_links", viewer.token, project="lab")
    inv = run_tool("create_invite", owner.token, project="lab", role="guest", scopes=["story"])
    assert inv["url"].startswith("http") and inv["scopes"] == ["story"]
    assert run_tool("list_invites", owner.token, project="lab")["total"] == 1
    with pytest.raises(CairnToolError):
        run_tool("create_invite", viewer.token, project="lab", role="viewer")
    events = lab["owner"].get("/api/projects/lab/events", params={"kind": "invite."}).json()
    assert events["items"][0]["actor"]["agent"]["name"] == "claude-code"


def test_membership_scopes_are_kept_after_accept(lab, db, new_client, make_user, login) -> None:
    inv = (
        lab["owner"]
        .post("/api/projects/lab/invites", json={"role": "guest", "scopes": ["story", "comment"]})
        .json()
    )
    gus = make_user("gus@example.org")
    login(new_client(), gus).post(f"/api/invites/{inv['token']}/accept")
    m = db.scalar(select(Membership).where(Membership.user_id == gus.id))
    assert m.role == "guest" and m.scopes == ["story", "comment"]


def test_share_secrets_are_never_written(lab, db, vault_dir) -> None:
    """Share links are not in files (S.5.10); their secrets never reach the folder."""
    s = _share(lab["owner"], target={"kind": "section", "section": "results"}, password="pass-word")
    row = db.get(Share, s["id"])
    assert not (vault_dir / "lab" / "shares").exists()
    lab["viewer"].get(f"/api/share/{s['token']}")
    for path in (vault_dir / "lab").rglob("*"):
        if path.is_file() and ".git" not in path.parts:
            text = path.read_text("utf-8", "ignore")
            assert s["token"] not in text and row.token_hash not in text
            assert row.password_hash not in text


def test_can_contribute_flag(lab, make_user, add_member, new_client, login) -> None:
    """can_contribute: commenter or higher, write session, not archived (the UI uses it for
    idea votes and brainstorm notes); viewers can comment but not contribute."""
    carl = make_user("carl@example.org", "Carl")
    add_member(lab["p"], carl, "commenter")
    commenter = login(new_client(), carl)
    assert lab["owner"].get("/api/projects/lab").json()["can_contribute"] is True
    assert lab["editor"].get("/api/projects/lab").json()["can_contribute"] is True
    assert commenter.get("/api/projects/lab").json()["can_contribute"] is True
    viewer = lab["viewer"].get("/api/projects/lab").json()
    assert viewer["can_comment"] is True and viewer["can_contribute"] is False
    lab["owner"].post("/api/projects/lab/archive")
    assert commenter.get("/api/projects/lab").json()["can_contribute"] is False
