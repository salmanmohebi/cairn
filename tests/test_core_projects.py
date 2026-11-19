def test_create_list_get_project(client, make_user, login):
    ana = make_user("ana@example.org", "Ana")
    login(client, ana)
    r = client.post("/api/projects", json={"name": "Snow Maps!", "description": "d"})
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["slug"] == "snow-maps"
    assert p["my_role"] == "owner" and p["can_write"] is True and p["visibility"] == "private"
    # second with same name gets a unique slug
    assert client.post("/api/projects", json={"name": "Snow maps"}).json()["slug"] == "snow-maps-2"
    assert client.post("/api/projects", json={"name": "X", "slug": "snow-maps"}).status_code == 409
    assert client.post("/api/projects", json={"name": "X", "slug": "Bad Slug"}).status_code == 422
    items = client.get("/api/projects").json()
    assert items["total"] == 2
    got = client.get("/api/projects/snow-maps").json()
    assert got["member_count"] == 1
    events = client.get("/api/projects/snow-maps/events").json()
    assert events["items"][0]["kind"] == "project.created"


def test_project_list_scopes(client, anon_client, make_user, make_project, login):
    ana = make_user("ana@example.org")
    bo = make_user("bo@example.org")
    make_project(ana, "private", slug="ana-private")
    make_project(ana, "public", slug="ana-public")
    make_project(bo, "public", slug="bo-public")
    make_project(bo, "private", slug="bo-private")
    login(client, ana)
    mine = {p["slug"] for p in client.get("/api/projects?scope=mine").json()["items"]}
    assert mine == {"ana-private", "ana-public"}
    allp = {p["slug"] for p in client.get("/api/projects?scope=all").json()["items"]}
    assert allp == {"ana-private", "ana-public", "bo-public"}
    public = {p["slug"] for p in anon_client.get("/api/projects").json()["items"]}
    assert public == {"ana-public", "bo-public"}
    assert {p["slug"] for p in anon_client.get("/api/projects?scope=all").json()["items"]} == public


def test_update_and_delete_project(client, make_user, make_project, add_member, login, new_client):
    ana = make_user("ana@example.org")
    ed = make_user("ed@example.org")
    p = make_project(ana, slug="p1")
    add_member(p, ed, "editor")
    ed_client = login(new_client(), ed)
    assert ed_client.patch("/api/projects/p1", json={"start_here": "# Hi"}).status_code == 200
    assert ed_client.patch("/api/projects/p1", json={"visibility": "public"}).status_code == 403
    assert ed_client.patch("/api/projects/p1", json={"name": "renamed"}).status_code == 403
    login(client, ana)
    r = client.patch("/api/projects/p1", json={"visibility": "public"})
    assert r.status_code == 200 and r.json()["visibility"] == "public"
    kinds = [e["kind"] for e in client.get("/api/projects/p1/events").json()["items"]]
    assert "project.visibility_changed" in kinds and "project.updated" in kinds
    assert client.patch("/api/projects/p1", json={"slug": "p2"}).json()["slug"] == "p2"
    assert ed_client.delete("/api/projects/p2").status_code == 403
    assert client.delete("/api/projects/p2").status_code == 204
    assert client.get("/api/projects/p2").status_code == 404


def test_members(client, make_user, make_project, login, new_client):
    ana = make_user("ana@example.org", "Ana")
    bo = make_user("bo@example.org", "Bo")
    p = make_project(ana, slug="p1")
    login(client, ana)
    # adding by email always makes an invite, with the same answer for unknown emails
    # (final round, PLAN A5: no account enumeration)
    unknown = client.post(
        "/api/projects/p1/members", json={"email": "nobody@example.org", "role": "viewer"}
    )
    r = client.post("/api/projects/p1/members", json={"email": "BO@example.org", "role": "viewer"})
    assert unknown.status_code == r.status_code == 201
    assert unknown.json()["message"].startswith("Invite created. Send this link: ")
    assert r.json()["email"] == "bo@example.org" and "user" not in r.json()
    assert set(unknown.json()) == set(r.json())
    assert (
        login(new_client(), bo).post(f"/api/invites/{r.json()['token']}/accept").status_code == 200
    )
    assert (
        client.post("/api/projects/p1/members", json={"email": "bo@example.org"}).status_code == 409
    )
    members = client.get("/api/projects/p1/members").json()
    assert {m["role"] for m in members} == {"owner", "viewer"}
    assert (
        client.patch(f"/api/projects/p1/members/{bo.id}", json={"role": "editor"}).json()["role"]
        == "editor"
    )
    # last owner cannot be demoted or removed
    assert (
        client.patch(f"/api/projects/p1/members/{ana.id}", json={"role": "editor"}).status_code
        == 400
    )
    assert client.delete(f"/api/projects/p1/members/{ana.id}").status_code == 400
    # bo (editor) cannot manage members but can leave
    bo_client = login(new_client(), bo)
    assert (
        bo_client.post("/api/projects/p1/members", json={"email": "ana@example.org"}).status_code
        == 403
    )
    assert bo_client.delete(f"/api/projects/p1/members/{bo.id}").status_code == 204
    assert bo_client.get("/api/projects/p1").status_code == 404
    kinds = [e["kind"] for e in client.get(f"/api/projects/{p.slug}/events").json()["items"]]
    assert {"invite.created", "member.joined", "member.role_changed", "member.removed"} <= set(
        kinds
    )
