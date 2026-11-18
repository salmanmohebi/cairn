"""Module L: the role ladder and guest scopes, enforced everywhere (SPEC-V2 L, P9).

Team in a private project "lab":
  ana owner, eve editor, cid commenter, vic viewer,
  gus guest with scopes [results, comment], gil guest with one doc only, oli not a member.
"""

from __future__ import annotations

import pytest

from cairn.app import create_app
from cairn.mcp_server import CairnToolError, run_tool
from cairn.models.core import Membership
from cairn.permissions import (
    GuestScope,
    can,
    install_request_context,
    visibility_for,
)


@pytest.fixture
def app(settings):
    # the request-context middleware lets guests open single items they were given
    return install_request_context(create_app(settings))


@pytest.fixture
def lab(db, client, new_client, login, make_user, make_project, add_member):
    users = {
        n: make_user(f"{n}@example.org", n.title())
        for n in ("ana", "eve", "cid", "vic", "gus", "gil", "oli")
    }
    p = make_project(users["ana"], "private", slug="lab", name="Snow lab")
    for name, role in (("eve", "editor"), ("cid", "commenter"), ("vic", "viewer")):
        add_member(p, users[name], role)
    login(client, users["ana"])
    r = client.patch("/api/projects/lab", json={"start_here": "Secret plan for the lab"})
    assert r.status_code == 200, r.text
    doc_open = client.post(
        "/api/projects/lab/docs", json={"title": "Field notes", "body": "Open notes. [[Plan B]]"}
    ).json()
    doc_secret = client.post(
        "/api/projects/lab/docs", json={"title": "Plan B", "body": "Budget is hidden."}
    ).json()
    finding = client.post(
        "/api/projects/lab/findings",
        json={
            "title": "Snow masks help",
            "body": f"Masks reduce error by 10%. See [[doc:{doc_secret['id']}]].",
            "evidence": [{"type": "doc", "id": doc_secret["id"]}],
        },
    ).json()
    idea = client.post("/api/projects/lab/ideas", json={"title": "Hidden idea"}).json()
    issue = client.post("/api/projects/lab/issues", json={"title": "Hidden bug"}).json()
    client.post(
        "/api/projects/lab/comments",
        json={"target_type": "doc", "target_id": doc_secret["id"], "body": "Secret remark"},
    )
    add_member(p, users["gus"], "guest")
    add_member(p, users["gil"], "guest")
    m_gus = db.query(Membership).filter_by(user_id=users["gus"].id).one()
    m_gus.scopes = ["results", "comment"]
    m_gil = db.query(Membership).filter_by(user_id=users["gil"].id).one()
    m_gil.scopes = [f"doc:{doc_open['id']}"]
    db.commit()
    clients = {"ana": client}
    for name in ("eve", "cid", "vic", "gus", "gil", "oli"):
        clients[name] = login(new_client(), users[name])
    return {
        "p": p,
        "u": users,
        "c": clients,
        "doc_open": doc_open,
        "doc_secret": doc_secret,
        "finding": finding,
        "idea": idea,
        "issue": issue,
    }


def test_guest_scope_parse() -> None:
    s = GuestScope.parse(["results", "doc:1", "comment", "nonsense", "x:"])
    assert s.sections == {"results"} and s.refs == {("doc", "1")} and s.comment
    assert s.as_list() == ["results", "doc:1", "comment"]


def test_role_matrix_writes(lab) -> None:
    c, f = lab["c"], lab["finding"]
    new_idea = {"title": "A new idea"}
    # create: editor and owner only
    assert c["ana"].post("/api/projects/lab/ideas", json=new_idea).status_code == 201
    assert c["eve"].post("/api/projects/lab/ideas", json=new_idea).status_code == 201
    for who in ("cid", "vic", "gus", "gil"):
        r = c[who].post("/api/projects/lab/ideas", json=new_idea)
        assert r.status_code in (403, 404), (who, r.status_code)
    assert c["oli"].post("/api/projects/lab/ideas", json=new_idea).status_code == 404
    # idea votes: commenter and up
    assert c["cid"].post("/api/projects/lab/ideas/1/vote", json={"value": 1}).status_code == 200
    assert c["vic"].post("/api/projects/lab/ideas/1/vote", json={"value": 1}).status_code == 403
    # settings: owner only
    assert c["eve"].patch("/api/projects/lab", json={"name": "X"}).status_code == 403
    # comments on a result: members (v1: viewers too) and guests with "comment"
    body = {"target_type": "finding", "target_id": f["id"], "body": "Nice"}
    for who in ("ana", "eve", "cid", "vic", "gus"):
        r = c[who].post("/api/projects/lab/comments", json=body)
        assert r.status_code == 201, (who, r.text)
    assert c["gil"].post("/api/projects/lab/comments", json=body).status_code == 404
    assert c["oli"].post("/api/projects/lab/comments", json=body).status_code == 404


def test_guest_reads_only_scoped_sections(lab) -> None:
    gus, f = lab["c"]["gus"], lab["finding"]
    assert gus.get("/api/projects/lab").status_code == 200
    assert gus.get("/api/projects/lab/findings").status_code == 200
    assert gus.get(f"/api/projects/lab/findings/{f['id']}").status_code == 200
    for path in ("docs", "ideas", "issues", "steps", f"docs/{lab['doc_secret']['id']}"):
        r = gus.get(f"/api/projects/lab/{path}")
        assert r.status_code == 404, (path, r.status_code)
    # comments on a doc are as hidden as the doc
    r = gus.get(
        "/api/projects/lab/comments",
        params={"target_type": "doc", "target_id": lab["doc_secret"]["id"]},
    )
    assert r.status_code == 404
    # no Start here (part of "home"), no emails of members
    assert gus.get("/api/projects/lab").json()["start_here"] == ""
    assert gus.get("/api/projects/lab").json()["my_scopes"] == ["results", "comment"]
    members = gus.get("/api/projects/lab/members").json()
    assert members and all(m["email"] == "" for m in members)
    assert any(m["email"] for m in lab["c"]["vic"].get("/api/projects/lab/members").json())


def test_guest_with_one_item(lab) -> None:
    gil = lab["c"]["gil"]
    assert gil.get(f"/api/projects/lab/docs/{lab['doc_open']['id']}").status_code == 200
    assert gil.get(f"/api/projects/lab/docs/{lab['doc_secret']['id']}").status_code == 404
    assert gil.get("/api/projects/lab/docs").status_code == 404
    assert gil.get("/api/projects/lab/findings").status_code == 404
    # read-only guest (no "comment" scope); the target is in the body, so the comments router
    # sees only the "docs" section: refused either way
    r = gil.post(
        "/api/projects/lab/comments",
        json={"target_type": "doc", "target_id": lab["doc_open"]["id"], "body": "hi"},
    )
    assert r.status_code in (403, 404)


def test_no_leaks_in_mixed_views(lab) -> None:
    gus, slug = lab["c"]["gus"], "lab"
    secret_words = ("Plan B", "Hidden idea", "Hidden bug", "Budget", "Secret")

    def clean(data) -> None:
        text = str(data)
        for word in secret_words:
            assert word not in text, word

    # search
    hits = gus.get(f"/api/projects/{slug}/search", params={"q": "snow"}).json()
    assert [h["type"] for h in hits["items"]] == ["finding"]
    clean(gus.get(f"/api/projects/{slug}/search", params={"q": "plan"}).json())
    clean(gus.get("/api/search", params={"q": "hidden"}).json())
    # graph: the finding -> doc evidence link must not show the doc
    graph = gus.get(f"/api/projects/{slug}/graph").json()
    assert {n["type"] for n in graph["nodes"]} <= {"finding"}
    clean(graph)
    # events, timeline, activity, lifecycle
    events = gus.get(f"/api/projects/{slug}/events").json()
    assert events["items"] and all(
        e["entity_type"] in ("finding", "comment") for e in events["items"]
    )
    clean(events)
    clean(gus.get(f"/api/projects/{slug}/timeline").json())
    clean(gus.get(f"/api/projects/{slug}/activity").json())
    assert gus.get(f"/api/projects/{slug}/timeline/stages").status_code == 200
    # links of the finding: the doc end is hidden
    links = gus.get(
        f"/api/projects/{slug}/links", params={"type": "finding", "id": lab["finding"]["id"]}
    ).json()
    assert links["outgoing"] == [] and links["incoming"] == []
    # impact
    r = gus.get(f"/api/projects/{slug}/impact/finding/{lab['finding']['id']}")
    assert r.status_code == 200
    clean(r.json())
    # entity resolver: a doc is a "private item"
    r = gus.get(f"/api/projects/{slug}/entities/doc/Plan B", params={"soft": "true"})
    assert r.status_code == 200 and r.json() == {
        "type": "doc",
        "id": "",
        "title": "private item",
        "url": "",
        "status": None,
        "number": None,
        "stage": None,
        "found": False,
    }
    assert gus.get(f"/api/projects/{slug}/entities/doc/Plan B").status_code == 404
    ok = gus.get(f"/api/projects/{slug}/entities/finding/{lab['finding']['id']}")
    assert ok.status_code == 200 and ok.json()["title"] == "Snow masks help"
    refs = f"doc:{lab['doc_secret']['id']},finding:{lab['finding']['id']}"
    many = gus.get(f"/api/projects/{slug}/entities", params={"refs": refs}).json()
    assert [i["type"] for i in many] == ["finding"]


def test_guest_feed_and_overview(lab, db) -> None:
    gus = lab["c"]["gus"]
    # the feed is part of "home": refused without it
    assert gus.get("/api/projects/lab/feed").status_code == 404
    m = db.query(Membership).filter_by(user_id=lab["u"]["gus"].id).one()
    m.scopes = ["home", "results"]
    db.commit()
    feed = gus.get("/api/projects/lab/feed").json()
    assert {i["type"] for i in feed["items"]} == {"finding"}
    ov = gus.get("/api/projects/lab/overview").json()
    assert ov["start_here"] == "Secret plan for the lab"  # "home" is shared now
    assert ov["issues"]["items"] == [] and ov["recent_decisions"] == []
    assert ov["active_now"] == [] and ov["stages"] == []
    assert "Hidden" not in str(ov)


def test_guest_attachment_and_comment_by_id_are_checked(lab, db) -> None:
    gus = lab["c"]["gus"]
    secret_comment = (
        lab["c"]["ana"]
        .get(
            "/api/projects/lab/comments",
            params={"target_type": "doc", "target_id": lab["doc_secret"]["id"]},
        )
        .json()
    )
    cid = (secret_comment.get("items") or secret_comment)[0]["id"]
    assert lab["c"]["vic"].get(f"/api/projects/lab/comments/{cid}").status_code == 200
    assert gus.get(f"/api/projects/lab/comments/{cid}").status_code == 404


def test_can_helper(lab, db, actor_for) -> None:
    p, u, f = lab["p"], lab["u"], lab["finding"]
    db.refresh(p)
    gus, gil = actor_for(u["gus"]), actor_for(u["gil"])
    assert can(gus, p, "read", "results", db=db)
    assert can(gus, p, "read", ("finding", f["id"]), db=db)
    assert not can(gus, p, "read", "docs", db=db)
    assert can(gus, p, "comment", ("finding", f["id"]), db=db)
    assert not can(gus, p, "write", "results", db=db)
    assert can(gil, p, "read", f"doc:{lab['doc_open']['id']}", db=db)
    assert not can(gil, p, "read", f"doc:{lab['doc_secret']['id']}", db=db)
    assert not can(gil, p, "comment", f"doc:{lab['doc_open']['id']}", db=db)
    assert can(actor_for(u["cid"]), p, "comment", "ideas", db=db)
    assert not can(actor_for(u["vic"]), p, "write", "ideas", db=db)
    assert can(actor_for(u["ana"]), p, "manage", "project", db=db)
    vis = visibility_for(db, p, gus)
    assert not vis.full and vis.allows("finding", f["id"]) and not vis.allows("idea", "x")


def test_guest_in_public_project_reads_everything(
    db, make_user, make_project, add_member, login, new_client
) -> None:
    ana, gus = make_user("ana2@example.org"), make_user("gus2@example.org")
    p = make_project(ana, "public", slug="open-lab")
    add_member(p, gus, "guest")
    c = login(new_client(), gus)
    assert c.get("/api/projects/open-lab/docs").status_code == 200
    anon = new_client()
    assert anon.get("/api/projects/open-lab/docs").status_code == 200


def test_anonymous_and_outsider_get_404(lab, anon_client) -> None:
    for path in ("", "/findings", "/members", "/search?q=snow", "/graph"):
        assert anon_client.get(f"/api/projects/lab{path}").status_code == 404
        assert lab["c"]["oli"].get(f"/api/projects/lab{path}").status_code == 404


def test_read_only_token_cannot_write(lab, make_user_token) -> None:
    from fastapi.testclient import TestClient  # noqa: F401

    h = make_user_token(lab["u"]["ana"], scopes=("read",))
    r = lab["c"]["oli"].post("/api/projects/lab/ideas", json={"title": "x"}, headers=h)
    assert r.status_code == 403


def test_guest_agent_cannot_use_v1_tools(lab, make_agent_token) -> None:
    """v1 MCP tools do not name a section: guests' agents are refused there (no leaks)."""
    tok = make_agent_token(lab["u"]["gus"])
    with pytest.raises(CairnToolError):
        run_tool("search", tok.token, query="plan", project="lab")
    with pytest.raises(CairnToolError):
        run_tool("get_project_state", tok.token, project="lab")
    # the members list of module L works for them, without emails
    out = run_tool("list_members", tok.token, project="lab")
    assert out["my_role"] == "guest" and "email" not in str(out)
