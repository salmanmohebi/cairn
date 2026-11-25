"""0.1.1: a 403 for an agent token on an action only a person may do says so plainly and how to
make the right token (a personal token). The rules themselves do not change."""

from __future__ import annotations

HINT = "in the project: Agents & tokens → New personal token"


def test_agent_token_cannot_set_agent_rules_and_says_why(
    client, make_user, make_project, make_agent_token, make_user_token
):
    ann = make_user("ann@example.org")
    make_project(ann, slug="lab")
    agent = make_agent_token(ann, scopes=("read", "write"))
    r = client.put("/api/projects/lab/agent-rules", json={"agent_rules": "x"}, headers=agent)
    assert r.status_code == 403
    detail = r.json()["detail"]
    assert detail.startswith("Agent tokens cannot change the rules for agents.")
    assert "personal token" in detail and HINT in detail
    # unchanged rule: nothing was saved, and a personal token may do it
    assert client.get("/api/projects/lab/agent-rules", headers=agent).json()["agent_rules"] == ""
    me = make_user_token(ann)
    r = client.put("/api/projects/lab/agent-rules", json={"agent_rules": "Log runs."}, headers=me)
    assert r.status_code == 200 and r.json()["agent_rules"] == "Log runs."


def test_log_agent_token_accepted_decision_says_use_a_personal_token(
    client, make_user, make_project, make_agent_token, make_user_token
):
    ann = make_user("ann@example.org")
    make_project(ann, slug="lab")
    agent = make_agent_token(ann, scopes=("read", "log"))
    body = {"title": "Use 5-fold CV", "decision": "Stratified 5-fold", "status": "accepted"}
    r = client.post("/api/projects/lab/decisions", json=body, headers=agent)
    assert r.status_code == 403
    detail = r.json()["detail"]
    assert "can only propose a decision" in detail and HINT in detail
    # a proposal still works, and a personal "log" token keeps the old message
    r = client.post(
        "/api/projects/lab/decisions", json={**body, "status": "proposed"}, headers=agent
    )
    assert r.status_code == 201 and r.json()["status"] == "proposed"
    log_me = make_user_token(ann, scopes=("read", "log"))
    r = client.post("/api/projects/lab/decisions", json=body, headers=log_me)
    assert r.status_code == 403 and HINT not in r.json()["detail"]
    full_me = make_user_token(ann)
    r = client.post("/api/projects/lab/decisions", json=body, headers=full_me)
    assert r.status_code == 201 and r.json()["status"] == "accepted"


def test_agent_token_cannot_make_tokens_and_says_why(client, make_user, make_agent_token):
    ann = make_user("ann@example.org")
    agent = make_agent_token(ann, scopes=("read", "write"))
    r = client.post("/api/tokens", json={"name": "x", "scopes": ["read"]}, headers=agent)
    assert r.status_code == 403
    detail = r.json()["detail"]
    assert detail.startswith("Agent tokens cannot manage agents or tokens.") and HINT in detail
