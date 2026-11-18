from cairn.config import get_settings


def test_register_first_user_is_admin(client, new_client):
    r = client.post(
        "/api/auth/register",
        json={"email": "Ana@Example.org", "name": "Ana", "password": "secret-pass"},
    )
    assert r.status_code == 201, r.text
    assert r.json()["user"]["is_admin"] is True
    assert r.json()["user"]["email"] == "ana@example.org"
    assert "cairn_session" in client.cookies

    other = new_client()
    r = other.post(
        "/api/auth/register",
        json={"email": "bo@example.org", "name": "Bo", "password": "secret-pass"},
    )
    assert r.status_code == 201
    assert r.json()["user"]["is_admin"] is False


def test_register_duplicate_and_validation(client):
    body = {"email": "ana@example.org", "name": "Ana", "password": "secret-pass"}
    assert client.post("/api/auth/register", json=body).status_code == 201
    assert client.post("/api/auth/register", json=body).status_code == 409
    r = client.post("/api/auth/register", json={**body, "email": "not-an-email"})
    assert r.status_code == 422
    assert "detail" in r.json()
    assert (
        client.post(
            "/api/auth/register", json={**body, "email": "x@y.org", "password": "short"}
        ).status_code
        == 422
    )


def test_signup_can_be_turned_off(client, make_user):
    make_user("first@example.org")
    get_settings().allow_signup = False
    r = client.post(
        "/api/auth/register",
        json={"email": "new@example.org", "name": "New", "password": "secret-pass"},
    )
    assert r.status_code == 403


def test_login_me_logout(client, make_user):
    user = make_user("ana@example.org", "Ana")
    assert client.get("/api/me").json()["user"] is None
    r = client.post("/api/auth/login", json={"email": "ana@example.org", "password": "wrong-pass"})
    assert r.status_code == 401
    r = client.post("/api/auth/login", json={"email": "ANA@example.org", "password": "password123"})
    assert r.status_code == 200
    me = client.get("/api/me").json()
    assert me["user"]["id"] == user.id
    assert me["scopes"] == ["read", "write"]
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/me").json()["user"] is None


def test_update_me(client, make_user, login):
    user = make_user("ana@example.org", "Ana")
    login(client, user)
    assert client.patch("/api/me", json={"name": "Ana B"}).json()["user"]["name"] == "Ana B"
    assert (
        client.patch(
            "/api/me", json={"password": "new-password", "current_password": "bad"}
        ).status_code
        == 400
    )
    assert (
        client.patch(
            "/api/me", json={"password": "new-password", "current_password": "password123"}
        ).status_code
        == 200
    )
    client.post("/api/auth/logout")
    assert (
        client.post(
            "/api/auth/login", json={"email": "ana@example.org", "password": "new-password"}
        ).status_code
        == 200
    )


def test_bearer_tokens(client, anon_client, make_user, make_agent_token, make_user_token):
    user = make_user("ana@example.org", "Ana")
    h = make_agent_token(user)
    assert h.token.startswith("cairn_")
    me = anon_client.get("/api/me", headers=h).json()
    assert me["user"]["id"] == user.id
    assert me["agent"]["name"] == "claude-code"
    assert (
        anon_client.get("/api/me", headers={"Authorization": "Bearer cairn_nope"}).status_code
        == 401
    )
    ro = make_user_token(user, scopes=["read"])
    me = anon_client.get("/api/me", headers=ro).json()
    assert me["agent"] is None and me["scopes"] == ["read"]
    # agents cannot change the user's account
    assert anon_client.patch("/api/me", headers=h, json={"name": "x"}).status_code == 403


def test_revoked_token(client, db, make_user, make_agent_token):
    from cairn.db import utcnow
    from cairn.models.core import ApiToken

    user = make_user("ana@example.org")
    h = make_agent_token(user)
    tok = db.query(ApiToken).one()
    tok.revoked_at = utcnow()
    db.commit()
    assert client.get("/api/me", headers=h).status_code == 401


def test_cross_site_cookie_write_refused(client, make_user, login):
    user = make_user("ana@example.org")
    login(client, user)
    r = client.post("/api/projects", json={"name": "X"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    r = client.post("/api/projects", json={"name": "X"}, headers={"Origin": "http://testserver"})
    assert r.status_code == 201


def test_health_and_unknown_api(client):
    assert client.get("/api/health").json()["status"] == "ok"
    assert client.get("/api/does-not-exist").status_code == 404


def test_token_last_used_is_recorded_on_get(client, db, make_user, make_agent_token):
    from cairn.models.core import ApiToken

    user = make_user("ana@example.org")
    h = make_agent_token(user)
    assert client.get("/api/me", headers=h).status_code == 200
    db.expire_all()
    assert db.query(ApiToken).one().last_used_at is not None


def test_token_write_request_does_not_block(client, db, make_user, make_agent_token):
    import time

    from cairn.models.core import ApiToken

    user = make_user("ana@example.org")
    h = make_agent_token(user)
    t0 = time.monotonic()
    assert (
        client.post("/api/projects", headers=h, json={"name": "Agent project"}).status_code == 201
    )
    assert time.monotonic() - t0 < 5
    db.expire_all()
    assert db.query(ApiToken).one().last_used_at is not None


def test_read_token_cannot_change_account_and_password_change_ends_other_logins(
    client, new_client, anon_client, make_user, login, make_user_token
):
    """Regression: a read-only personal token cannot PATCH /api/me; a password change logs out
    the other browser sessions (and can revoke tokens)."""
    ana = make_user("ana@example.org", "Ana")
    ro = make_user_token(ana, ["read"])
    rw = make_user_token(ana, ["read", "write"])
    r = anon_client.patch("/api/me", headers=ro, json={"name": "Renamed by RO token"})
    assert r.status_code == 403
    pw = {"password": "newpassword123!", "current_password": "password123"}
    assert anon_client.patch("/api/me", headers=ro, json=pw).status_code == 403
    # a write token may rename, but not change the password
    assert anon_client.patch("/api/me", headers=rw, json={"name": "Ana B"}).status_code == 200
    assert anon_client.patch("/api/me", headers=rw, json=pw).status_code == 403

    login(client, ana)
    other = login(new_client(), ana)  # e.g. an attacker's old session
    assert other.get("/api/me").json()["user"]["id"] == ana.id
    r = client.patch("/api/me", json={**pw, "revoke_tokens": True})
    assert r.status_code == 200, r.text
    assert client.get("/api/me").json()["user"]["id"] == ana.id  # this session stays
    assert other.get("/api/me").json()["user"] is None  # the other one is gone
    assert anon_client.get("/api/me", headers=rw).status_code == 401  # tokens revoked
