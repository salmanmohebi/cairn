"""Module F: agents and API tokens REST API, per-project agent list, connect info."""

from __future__ import annotations

from sqlalchemy import select

from cairn.models import Agent, ApiToken


def bearer(raw: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {raw}"}


def test_create_agent_returns_token_once_and_it_works(client, make_user, login):
    ann = make_user("ann@example.org", "Ann")
    login(client, ann)
    r = client.post(
        "/api/agents",
        json={"name": "  claude-code ", "kind": "claude-code", "description": "laptop"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    agent, token = body["agent"], body["token"]
    assert agent["name"] == "claude-code" and agent["owner"]["name"] == "Ann"
    assert agent["token_count"] == 1
    assert token["token"].startswith("cairn_") and token["token"].startswith(token["prefix"])
    # final round (D6): a new agent token can log work, not change others' work
    assert token["scopes"] == ["log", "read"] and token["agent"]["id"] == agent["id"]

    # the full token is never shown again
    listed = client.get("/api/tokens").json()
    assert len(listed) == 1 and "token" not in listed[0]
    assert listed[0]["prefix"] == token["prefix"]

    # it acts as the agent for Ann
    me = client.get("/api/me", headers=bearer(token["token"])).json()
    assert me["agent"]["name"] == "claude-code" and me["user"]["name"] == "Ann"
    agents = client.get("/api/agents").json()
    assert [a["name"] for a in agents] == ["claude-code"]
    assert agents[0]["last_used_at"] is not None  # touched by the /api/me call

    r = client.post("/api/agents", json={"name": "CLAUDE-CODE"})
    assert r.status_code == 409
    r = client.post("/api/agents", json={"name": "cursor", "kind": "cursor", "create_token": False})
    assert r.status_code == 201 and r.json()["token"] is None
    assert client.post("/api/agents", json={"name": "x", "kind": "robot"}).status_code == 422
    assert client.post("/api/agents", json={"name": "   "}).status_code == 422


def test_tokens_create_scopes_and_revoke(client, make_user, login):
    ann = make_user("ann@example.org", "Ann")
    login(client, ann)
    agent = client.post(
        "/api/agents", json={"name": "codex", "kind": "codex", "create_token": False}
    ).json()["agent"]
    r = client.post(
        "/api/tokens", json={"name": "read only", "agent_id": agent["id"], "scopes": ["read"]}
    )
    assert r.status_code == 201
    ro = r.json()
    assert ro["scopes"] == ["read"] and ro["agent"]["name"] == "codex"
    personal = client.post("/api/tokens", json={"name": "cli"}).json()
    assert personal["agent"] is None and personal["scopes"] == ["read", "write"]

    me = client.get("/api/me", headers=bearer(ro["token"])).json()
    assert me["scopes"] == ["read"]

    r = client.post(f"/api/tokens/{ro['id']}/revoke")
    assert r.status_code == 200 and r.json()["active"] is False and r.json()["revoked_at"]
    assert client.get("/api/me", headers=bearer(ro["token"])).status_code == 401
    assert [t["id"] for t in client.get("/api/tokens").json()] == [personal["id"]]
    all_tokens = client.get("/api/tokens", params={"include_revoked": True}).json()
    assert {t["id"] for t in all_tokens} == {ro["id"], personal["id"]}
    # revoking twice is fine
    assert client.post(f"/api/tokens/{ro['id']}/revoke").status_code == 200


def test_other_users_agents_and_tokens_are_404(client, new_client, make_user, login):
    ann = make_user("ann@example.org", "Ann")
    bob = make_user("bob@example.org", "Bob")
    login(client, ann)
    created = client.post("/api/agents", json={"name": "claude-code"}).json()
    agent_id, token_id = created["agent"]["id"], created["token"]["id"]
    bob_client = login(new_client(), bob)
    assert bob_client.get("/api/agents").json() == []
    assert bob_client.get("/api/tokens").json() == []
    assert bob_client.get(f"/api/agents/{agent_id}").status_code == 404
    assert bob_client.patch(f"/api/agents/{agent_id}", json={"name": "x"}).status_code == 404
    assert bob_client.delete(f"/api/agents/{agent_id}").status_code == 404
    assert bob_client.post(f"/api/tokens/{token_id}/revoke").status_code == 404
    r = bob_client.post("/api/tokens", json={"name": "steal", "agent_id": agent_id})
    assert r.status_code == 404


def test_agent_and_read_only_tokens_cannot_manage_agents(
    client, anon_client, make_user, make_agent_token, make_user_token
):
    ann = make_user("ann@example.org", "Ann")
    agent_tok = make_agent_token(ann)
    r = client.post("/api/tokens", json={"name": "more power"}, headers=agent_tok)
    assert r.status_code == 403 and "Agents cannot" in r.json()["detail"]
    assert client.post("/api/agents", json={"name": "clone"}, headers=agent_tok).status_code == 403
    ro = make_user_token(ann, scopes=("read",))
    assert client.post("/api/tokens", json={"name": "x"}, headers=ro).status_code == 403
    # a personal write token may manage (e.g. a script)
    rw = make_user_token(ann)
    assert client.post("/api/agents", json={"name": "bot"}, headers=rw).status_code == 201
    # agents can read their owner's agent list
    assert client.get("/api/agents", headers=agent_tok).status_code == 200
    # anonymous
    assert anon_client.get("/api/agents").status_code == 401
    assert anon_client.get("/api/tokens").status_code == 401
    assert anon_client.post("/api/agents", json={"name": "x"}).status_code == 401


def test_patch_agent(client, make_user, login):
    login(client, make_user("ann@example.org", "Ann"))
    a = client.post("/api/agents", json={"name": "one", "create_token": False}).json()["agent"]
    client.post("/api/agents", json={"name": "two", "create_token": False})
    r = client.patch(
        f"/api/agents/{a['id']}", json={"description": "on my laptop", "kind": "cursor"}
    )
    assert (
        r.status_code == 200
        and r.json()["kind"] == "cursor"
        and r.json()["description"] == "on my laptop"
    )
    assert client.patch(f"/api/agents/{a['id']}", json={"name": "Two"}).status_code == 409
    assert client.patch(f"/api/agents/{a['id']}", json={"name": "one-b"}).json()["name"] == "one-b"


def test_delete_agent_without_history_deletes_with_history_keeps(
    client, make_user, login, make_project, db
):
    ann = make_user("ann@example.org", "Ann")
    project = make_project(ann, slug="lab")
    login(client, ann)
    fresh = client.post("/api/agents", json={"name": "fresh"}).json()
    r = client.delete(f"/api/agents/{fresh['agent']['id']}")
    assert r.status_code == 200 and r.json() == {
        "deleted": True,
        "revoked_tokens": 1,
        "detail": "Agent deleted.",
    }
    assert client.get("/api/me", headers=bearer(fresh["token"]["token"])).status_code == 401
    db.rollback()
    assert db.get(Agent, fresh["agent"]["id"]) is None
    assert db.scalar(select(ApiToken).where(ApiToken.id == fresh["token"]["id"])) is None

    worker = client.post("/api/agents", json={"name": "worker"}).json()
    h = bearer(worker["token"]["token"])
    r = client.post(f"/api/projects/{project.slug}/follows", json={}, headers=h)  # no event
    r = client.post(
        f"/api/projects/{project.slug}/reactions",
        json={"target_type": "project", "target_id": project.id, "kind": "like"},
        headers=h,
    )
    assert r.status_code == 200, r.text
    r = client.delete(f"/api/agents/{worker['agent']['id']}")
    body = r.json()
    assert body["deleted"] is False and body["revoked_tokens"] == 1
    assert client.get("/api/me", headers=h).status_code == 401
    assert client.get(f"/api/agents/{worker['agent']['id']}").json()["token_count"] == 0
    # the log still names the agent and the chain is intact
    from cairn.events import verify_chain

    db.rollback()
    assert verify_chain(db, project.id)["ok"]


def test_project_agents_and_agent_detail(
    client, anon_client, new_client, make_user, login, make_project, add_member, make_agent_token
):
    ann = make_user("ann@example.org", "Ann")
    project = make_project(ann, slug="lab", visibility="private")
    tok = make_agent_token(ann)
    r = client.post(
        "/api/projects/lab/reactions",
        json={"target_type": "project", "target_id": project.id, "kind": "celebrate"},
        headers=tok,
    )
    assert r.status_code == 200
    login(client, ann)
    idle = client.post("/api/agents", json={"name": "idle", "create_token": False}).json()["agent"]

    rows = client.get("/api/projects/lab/agents").json()
    assert [r["agent"]["name"] for r in rows] == ["claude-code", "idle"]
    active = rows[0]
    assert active["event_count"] == 1 and active["is_mine"] is True
    assert active["owner"]["name"] == "Ann" and "celebrate" in active["last_summary"].lower()
    assert rows[1]["event_count"] == 0 and rows[1]["agent"]["id"] == idle["id"]

    # outsiders cannot see a private project's agents
    eve_client = login(new_client(), make_user("eve@example.org", "Eve"))
    assert eve_client.get("/api/projects/lab/agents").status_code == 404
    assert anon_client.get("/api/projects/lab/agents").status_code == 404

    # a member sees active agents, but not the owner's idle agents
    bob = make_user("bob@example.org", "Bob")
    add_member(project, bob, "viewer")
    bob_client = login(new_client(), bob)
    bob_rows = bob_client.get("/api/projects/lab/agents").json()
    assert [r["agent"]["name"] for r in bob_rows] == ["claude-code"]
    assert bob_rows[0]["is_mine"] is False

    # public project: anonymous readers see the active agents
    client.patch("/api/projects/lab", json={"visibility": "public"})
    anon_rows = anon_client.get("/api/projects/lab/agents").json()
    assert [r["agent"]["name"] for r in anon_rows] == ["claude-code"]

    detail = client.get(f"/api/agents/{tok.agent_id}").json()
    assert detail["event_count"] == 1
    assert [p["slug"] for p in detail["projects"]] == ["lab"]
    assert detail["recent_events"][0]["project_slug"] == "lab"
    assert detail["recent_events"][0]["kind"] == "reaction.added"


def test_connect_info_lists_mcp_tools(anon_client):
    info = anon_client.get("/api/agents/connect-info").json()
    assert info["mcp_url"] == "http://testserver/mcp" and info["server_name"] == "cairn"
    tools = {t["name"]: t for t in info["tools"]}
    assert tools["log_step"]["read_only"] is False and tools["search"]["read_only"] is True
    assert tools["log_step"]["description"].startswith("Log one finished piece of work")
    assert len(tools) >= 43
