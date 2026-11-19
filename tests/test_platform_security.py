"""Final round, lane L1 (platform security): PLAN A1, A3, A4, A5, A6, A9 (REST part), E18.

Production config checks, security headers, login limits, disabled users, sessions, sign-up
modes, invites instead of direct member adds, rate limits, stream caps, storage quotas and
token limits (projects, expiry, the "log" scope).
"""

from __future__ import annotations

import logging
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from cairn.app import ConfigError, create_app, mask_secrets
from cairn.auth import SECURE_SESSION_COOKIE, create_api_token, sha256_hex
from cairn.config import Settings
from cairn.db import utcnow
from cairn.models.core import ApiToken, User, UserSession

GOOD_KEY = "k" * 48


def _prod_settings(tmp_path: Path, **over) -> Settings:
    base = {
        "database_url": f"sqlite:///{tmp_path / 'prod.db'}",
        "env": "production",
        "secret_key": GOOD_KEY,
        "base_url": "https://cairn.example.org",
        "db_init": "migrate",
        "web_dist": str(tmp_path / "no-web-dist"),
        "background_jobs": False,
        "attachments_dir": str(tmp_path / "attachments"),
        "vault_dir": str(tmp_path / "vault"),
        "vault_watch": False,
        "vault_git": False,
        "github_sync_minutes": 0,
    }
    base.update(over)
    return Settings(**base)


# --------------------------------------------------------------------------- A1 config


def test_production_refuses_unsafe_config(tmp_path: Path) -> None:
    s = _prod_settings(
        tmp_path, secret_key="dev-secret-change-me", base_url="http://x", db_init="create_all"
    )
    with pytest.raises(ConfigError) as err:
        create_app(s)
    text = str(err.value)
    assert "CAIRN_SECRET_KEY is a known default" in text
    assert "CAIRN_BASE_URL must start with https://" in text
    assert "CAIRN_DB_INIT" in text
    short = _prod_settings(tmp_path, secret_key="short-but-not-default", cors="*")
    with pytest.raises(ConfigError) as err:
        create_app(short)
    assert "too short" in str(err.value) and "CAIRN_CORS contains '*'" in str(err.value)
    with pytest.raises(ConfigError, match="CAIRN_BASE_URL is empty"):
        create_app(_prod_settings(tmp_path, base_url=""))


def test_production_app_safe_defaults(tmp_path: Path) -> None:
    from cairn.config import set_settings

    app = create_app(_prod_settings(tmp_path))
    try:
        with TestClient(app, base_url="https://cairn.example.org") as c:
            assert c.get("/api/docs").status_code == 404
            assert c.get("/api/openapi.json").status_code == 404
            r = c.get("/api/health")
            assert r.status_code == 200
            assert r.headers["strict-transport-security"].startswith("max-age=31536000")
            inst = c.get("/api/instance").json()
            assert inst["signup_mode"] == "closed" and inst["signup_open"] is False
            # production without CAIRN_ADMIN_EMAIL: the first admin comes from the CLI
            r = c.post(
                "/api/auth/register",
                json={"email": "a@example.org", "name": "A", "password": "snowy-river-42"},
            )
            assert r.status_code == 403 and "add-user" in r.json()["detail"]
    finally:
        set_settings(None)


def test_cors_star_is_ignored_in_dev(settings) -> None:
    settings.cors = "*, https://ok.example.org"
    app = create_app(settings)
    with TestClient(app) as c:
        r = c.get("/api/health", headers={"Origin": "https://evil.example.org"})
        assert r.headers.get("access-control-allow-origin") != "*"
        r = c.get("/api/health", headers={"Origin": "https://ok.example.org"})
        assert r.headers.get("access-control-allow-origin") == "https://ok.example.org"


def test_secret_key_rotation(settings, db, make_user) -> None:
    from typer.testing import CliRunner

    from cairn import manage
    from cairn.models.github import UserSecret
    from cairn.secrets import decrypt, encrypt

    u = make_user("ana@example.org")
    settings.secret_key = "old-key-" + "x" * 40
    row = UserSecret(user_id=u.id, kind="github", ciphertext=encrypt("ghp_secret"), meta={})
    db.add(row)
    db.commit()
    settings.secret_key, settings.secret_key_previous = "new-key-" + "y" * 40, settings.secret_key
    assert decrypt(row.ciphertext) == "ghp_secret"  # read with the previous key
    res = CliRunner().invoke(manage.app, ["rotate-secrets"])
    assert res.exit_code == 0, res.output
    assert "Re-encrypted 1 secret" in res.output
    db.expire_all()
    fresh = db.get(UserSecret, row.id)
    assert decrypt(fresh.ciphertext, secret_key=settings.secret_key) == "ghp_secret"


# --------------------------------------------------------------------------- A3 headers


def _upload(c, slug: str, finding_id: str):
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 100
    return c.post(
        f"/api/projects/{slug}/attachments",
        data={"target_type": "finding", "target_id": finding_id},
        files={"file": ("fig.png", png, "image/png")},
    )


def test_security_headers(client, make_user, make_project, login) -> None:
    ana = make_user("ana@example.org")
    make_project(ana, slug="lab")
    login(client, ana)
    for path in ("/", "/api/health", "/s/abc", "/invite/abc", "/api/me"):
        r = client.get(path)
        h = r.headers
        assert h["x-content-type-options"] == "nosniff", path
        assert h["x-frame-options"] == "DENY"
        assert h["x-robots-tag"] == "noindex, nofollow"
        assert h["cross-origin-opener-policy"] == "same-origin"
        assert "camera=()" in h["permissions-policy"]
        assert "frame-ancestors 'none'" in h["content-security-policy"]
        assert "script-src 'self';" in h["content-security-policy"]
        assert "strict-transport-security" not in h  # http in tests
    for path in ("/s/abc", "/invite/abc", "/api/share/abc", "/api/invites/abc"):
        r = client.get(path)
        assert r.headers["referrer-policy"] == "no-referrer", path
        assert r.headers["cache-control"] == "no-store", path
    assert client.get("/").headers["referrer-policy"] == "strict-origin-when-cross-origin"
    # an attachment keeps its own stricter CSP
    f = client.post("/api/projects/lab/findings", json={"title": "R"}).json()
    att = _upload(client, "lab", f["id"]).json()
    r = client.get(att["url"])
    assert r.status_code == 200
    assert r.headers["content-security-policy"].startswith("default-src 'none'")
    assert r.headers["x-frame-options"] == "DENY"


def test_health_get_head_and_failure(client, settings, tmp_path) -> None:
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    assert r.json()["checks"] == {"database": True, "attachments": True, "files": True}
    assert client.head("/api/health").status_code == 200
    blocker = tmp_path / "a-file"
    blocker.write_text("x")
    settings.vault_dir = str(blocker)  # a file, not a folder
    r = client.get("/api/health")
    assert r.status_code == 503 and r.json()["checks"]["files"] is False


def test_static_assets_and_robots(tmp_path: Path, settings) -> None:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html></html>")
    (dist / "robots.txt").write_text("User-agent: *\nDisallow: /\n")
    (dist / "assets" / "app-123.js").write_text("console.log(1)")
    settings.web_dist = str(dist)
    with TestClient(create_app(settings)) as c:
        r = c.get("/assets/app-123.js")
        assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert "Disallow: /" in c.get("/robots.txt").text
        assert c.get("/p/x").headers["cache-control"] == "no-cache"
        assert c.head("/p/x").status_code == 200  # monitors may use HEAD
        assert c.head("/api/nothing-here").status_code == 404
    root = Path(__file__).resolve().parents[1]
    assert (root / "web/public/robots.txt").read_text().splitlines() == [
        "User-agent: *",
        "Disallow: /",
    ]
    index = (root / "web/index.html").read_text()
    assert '<script src="/theme.js"></script>' in index and "localStorage" not in index


def test_tokens_are_masked_in_access_log() -> None:
    from cairn.app import SecretMaskFilter

    assert mask_secrets("GET /s/abcDEF123/i/doc/1?k=999.sig") == "GET /s/***/i/doc/1?k=***"
    assert mask_secrets("/invite/tok_en-1") == "/invite/***"
    assert mask_secrets("/api/share/tok/comments") == "/api/share/***/comments"
    assert mask_secrets("/api/projects/lab/docs") == "/api/projects/lab/docs"
    rec = logging.LogRecord(
        "uvicorn.access", logging.INFO, "", 0, '%s - "%s %s"', ("1.2.3.4", "GET", "/s/x1"), None
    )
    SecretMaskFilter().filter(rec)
    assert rec.getMessage() == '1.2.3.4 - "GET /s/***"'


# --------------------------------------------------------------------------- A4 login


def test_login_limit_is_per_email_and_ip(app, make_user) -> None:
    make_user("ana@example.org")
    a = TestClient(app, client=("10.0.0.1", 1000))
    b = TestClient(app, client=("10.0.0.2", 1000))
    wrong = {"email": "ana@example.org", "password": "wrong-pass"}
    for _ in range(10):
        assert a.post("/api/auth/login", json=wrong).status_code == 401
    assert a.post("/api/auth/login", json=wrong).status_code == 429
    good = {"email": "ana@example.org", "password": "password123"}
    assert a.post("/api/auth/login", json=good).status_code == 429  # A is blocked for ana
    assert b.post("/api/auth/login", json=good).status_code == 200  # B is not


def test_login_limit_per_ip_and_slowdown() -> None:
    from cairn.auth import LoginLimiter

    lim = LoginLimiter(per_pair=100, per_address=3, per_email=2, slow_s=(0.01, 0.01))
    assert [lim.start(f"u{i}@x.org", "1.1.1.1") for i in range(3)] == [0.0, 0.0, 0.0]
    assert lim.start("u9@x.org", "1.1.1.1") is None  # this IP tried too many emails
    # many IPs try one email: never blocked, only slowed down
    assert lim.start("ana@x.org", "2.0.0.1") == 0.0
    assert lim.start("ana@x.org", "2.0.0.2") == 0.0
    assert lim.start("ana@x.org", "2.0.0.3") == pytest.approx(0.01)


def _disable(db, user: User) -> None:
    db.get(User, user.id).disabled_at = utcnow()
    db.commit()


def test_disabled_user_is_refused_everywhere(
    client, db, make_user, make_project, login, make_agent_token, new_client
) -> None:
    ana = make_user("ana@example.org")
    make_project(ana, slug="lab")
    login(client, ana)
    tok = make_agent_token(ana)
    anon = new_client()
    _disable(db, ana)
    assert client.get("/api/projects/lab").status_code == 401  # cookie
    assert anon.get("/api/projects/lab", headers=tok).status_code == 401  # token
    mcp = anon.post(
        "/mcp",
        headers={**tok, "Accept": "application/json, text/event-stream"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert mcp.status_code == 401  # MCP
    r = anon.post("/api/auth/login", json={"email": "ana@example.org", "password": "password123"})
    assert r.status_code == 403 and "turned off" in r.json()["detail"]
    # a wrong password says nothing about the account
    r = anon.post("/api/auth/login", json={"email": "ana@example.org", "password": "nope-nope"})
    assert r.status_code == 401


def test_manage_user_commands(client, db, make_user, login, make_user_token) -> None:
    from typer.testing import CliRunner

    from cairn import manage

    ana = make_user("ana@example.org", "Ana")
    login(client, ana)
    tok = make_user_token(ana)
    run = CliRunner().invoke
    res = run(manage.app, ["list-users"])
    assert res.exit_code == 0 and "ana@example.org" in res.output
    # set-password ends every session and revokes tokens
    res = run(
        manage.app, ["set-password", "ana@example.org", "--password-stdin"], input="snowy-day-77\n"
    )
    assert res.exit_code == 0, res.output
    assert "Ended 1 session" in res.output and "revoked 1 API token" in res.output
    assert client.get("/api/me").json()["user"] is None
    assert client.get("/api/me", headers=tok).status_code == 401
    # --keep-tokens
    tok2 = make_user_token(ana)
    res = run(
        manage.app,
        ["set-password", "ana@example.org", "--password-stdin", "--keep-tokens"],
        input="snowy-day-78\n",
    )
    assert res.exit_code == 0 and client.get("/api/me", headers=tok2).status_code == 200
    # weak passwords are refused
    res = run(
        manage.app, ["set-password", "ana@example.org", "--password-stdin"], input="password\n"
    )
    assert res.exit_code == 1
    # disable / enable
    login(client, ana, "snowy-day-78")
    assert run(manage.app, ["disable-user", "ana@example.org"]).exit_code == 0
    assert client.get("/api/me").json()["user"] is None  # session deleted
    assert client.get("/api/me", headers=tok2).status_code == 401
    assert "turned off" in run(manage.app, ["list-users"]).output
    assert run(manage.app, ["enable-user", "ana@example.org"]).exit_code == 0
    assert client.get("/api/me", headers=tok2).status_code == 200
    login(client, ana, "snowy-day-78")
    res = run(manage.app, ["revoke-sessions", "ana@example.org", "--tokens"])
    assert res.exit_code == 0 and "Ended 1 session" in res.output
    assert client.get("/api/me").json()["user"] is None
    assert run(manage.app, ["revoke-sessions", "nobody@example.org"]).exit_code == 1


def test_manage_backup_calls_backup_run(monkeypatch, tmp_path) -> None:
    from typer.testing import CliRunner

    from cairn import backup, manage

    calls = []
    monkeypatch.setattr(backup, "run", lambda dest, keep=14: calls.append((dest, keep)) or dest)
    res = CliRunner().invoke(manage.app, ["backup", str(tmp_path), "--keep", "3"])
    assert res.exit_code == 0, res.output
    assert calls == [(str(tmp_path), 3)]


def test_sessions_slide_and_expired_are_purged(client, db, make_user, login) -> None:
    from cairn.app import purge_sessions

    ana = make_user("ana@example.org")
    login(client, ana)
    row = db.scalar(select(UserSession).where(UserSession.user_id == ana.id))
    row.expires_at = utcnow() + timedelta(days=2)  # old session, about to end
    db.commit()
    r = client.get("/api/me")
    assert r.json()["user"]["id"] == ana.id
    assert "cairn_session=" in r.headers.get("set-cookie", "")  # cookie sent again
    db.expire_all()
    renewed = db.get(UserSession, row.id).expires_at
    assert renewed > utcnow() + timedelta(days=5)
    # no renewal right after a renewal
    assert "set-cookie" not in client.get("/api/me").headers
    # expired sessions are deleted
    db.get(UserSession, row.id).expires_at = utcnow() - timedelta(minutes=1)
    db.commit()
    assert purge_sessions() == 1
    assert db.scalar(select(UserSession).where(UserSession.user_id == ana.id)) is None


def test_host_cookie_with_https(tmp_path: Path, settings) -> None:
    settings.base_url = "https://cairn.example.org"
    app = create_app(settings)
    with TestClient(app, base_url="https://cairn.example.org") as c:
        r = c.post(
            "/api/auth/register",
            json={"email": "ana@example.org", "name": "Ana", "password": "snowy-river-42"},
        )
        assert r.status_code == 201, r.text
        cookie = r.headers["set-cookie"]
        assert cookie.startswith(SECURE_SESSION_COOKIE + "=")
        assert "Secure" in cookie and "Path=/" in cookie and "Domain" not in cookie
        assert c.get("/api/me").json()["user"]["email"] == "ana@example.org"
        # a write with the cookie passes the CSRF check (same origin)
        r = c.post(
            "/api/projects",
            json={"name": "Lab"},
            headers={"Origin": "https://cairn.example.org"},
        )
        assert r.status_code == 201
        # presence reads the plain cookie name: the alias makes the session visible there too
        assert c.post("/api/auth/logout").status_code == 204
        assert c.get("/api/me").json()["user"] is None


# --------------------------------------------------------------------------- A5 sign-up


def test_closed_signup_needs_invite(client, settings, make_user, make_project, login, new_client):
    ana = make_user("ana@example.org")
    make_project(ana, slug="lab")
    settings.signup_mode, settings.allow_signup = "closed", False
    anon = new_client()
    body = {"email": "new@example.org", "name": "New", "password": "snowy-river-42"}
    r = anon.post("/api/auth/register", json=body)
    assert r.status_code == 403 and "invite-only" in r.json()["detail"]
    assert anon.get("/api/instance").json()["signup_mode"] == "closed"
    login(client, ana)
    inv = client.post("/api/projects/lab/invites", json={"role": "viewer"}).json()
    r = anon.post("/api/auth/register-invite", json={**body, "token": inv["token"]})
    assert r.status_code == 201, r.text
    assert anon.get("/api/projects/lab").json()["my_role"] == "viewer"


def test_admin_email_bootstrap(client, settings, new_client) -> None:
    settings.signup_mode, settings.allow_signup = "closed", False
    settings.admin_email = "Boss@Example.org"
    other = {"email": "x@example.org", "name": "X", "password": "snowy-river-42"}
    r = new_client().post("/api/auth/register", json=other)
    assert r.status_code == 403
    assert client.get("/api/auth/options").json() == {"signup_open": True}
    r = client.post("/api/auth/register", json={**other, "email": "boss@example.org"})
    assert r.status_code == 201 and r.json()["user"]["is_admin"] is True
    # after the first user, the admin email is nothing special and sign-up is closed
    assert new_client().post("/api/auth/register", json=other).status_code == 403
    assert client.get("/api/auth/options").json() == {"signup_open": False}


def test_register_messages_and_password_rules(app, client, new_client) -> None:
    app.state.rate_limiter.enabled = False  # many sign-ups from one test IP
    body = {"email": "ana@example.org", "name": "Ana", "password": "snowy-river-42"}
    assert client.post("/api/auth/register", json=body).status_code == 201
    r = new_client().post("/api/auth/register", json=body)
    assert r.status_code == 409
    assert "already exists" not in r.json()["detail"] and "log in" in r.json()["detail"]
    for pw in ("password123", "12345678", "aaaaaaaa", "bo@example.org"):
        r = new_client().post(
            "/api/auth/register", json={**body, "email": "bo@example.org", "password": pw}
        )
        assert r.status_code == 422, pw
    # validation errors never echo the typed password
    r = new_client().post(
        "/api/auth/register", json={**body, "email": "c@example.org", "password": "short1"}
    )
    assert r.status_code == 422 and "short1" not in r.text


def test_instance_endpoint(client, settings) -> None:
    r = client.get("/api/instance")
    assert r.status_code == 200
    data = r.json()
    assert set(data) >= {"signup_mode", "instance_name", "version", "smtp_enabled"}
    assert data["signup_mode"] == "open" and data["smtp_enabled"] is False


def test_add_member_same_answer(client, make_user, make_project, login) -> None:
    ana = make_user("ana@example.org")
    make_user("bo@example.org")
    make_project(ana, slug="lab")
    login(client, ana)
    known = client.post("/api/projects/lab/members", json={"email": "bo@example.org"})
    unknown = client.post("/api/projects/lab/members", json={"email": "zed@example.org"})
    assert known.status_code == unknown.status_code == 201
    k, u = known.json(), unknown.json()
    assert set(k) == set(u)
    assert k["message"].replace(k["url"], "") == u["message"].replace(u["url"], "")
    assert k["email"] == "bo@example.org" and k["max_uses"] == 1


def test_events_verify_needs_editor(client, make_user, make_project, add_member, login, new_client):
    ana = make_user("ana@example.org")
    vic = make_user("vic@example.org")
    p = make_project(ana, slug="lab")
    add_member(p, vic, "viewer")
    login(client, ana)
    r = client.get("/api/projects/lab/events/verify")
    assert r.status_code == 200 and r.json()["ok"] is True
    assert client.get("/api/projects/lab/events/verify").json() == r.json()  # cached
    client.post("/api/projects/lab/docs", json={"title": "D"})
    assert client.get("/api/projects/lab/events/verify").json()["count"] > r.json()["count"]
    assert login(new_client(), vic).get("/api/projects/lab/events/verify").status_code == 403


# --------------------------------------------------------------------------- A6 limits


def test_rate_limits_per_class(app, client, make_user, make_project, login, new_client) -> None:
    lim = app.state.rate_limiter
    for kind in ("register", "project_create", "search", "comment", "upload", "export"):
        lim.set_limit(kind, 2, 3600)
    lim.set_limit("token_create", 1, 3600)
    lim.set_limit("fetch", 1, 3600)
    lim.set_limit("share_password", 2, 900)
    # register: per IP
    anon = new_client()
    codes = [
        anon.post(
            "/api/auth/register",
            json={"email": f"u{i}@example.org", "name": "U", "password": "snowy-river-42"},
        ).status_code
        for i in range(3)
    ]
    assert codes == [201, 201, 429]
    r = anon.post("/api/auth/register", json={})
    assert r.status_code == 429 and r.json()["detail"].startswith("Too many requests. Try again in")
    assert int(r.headers["retry-after"]) > 0
    ana = make_user("ana@example.org")
    login(client, ana)
    # create project: per user
    codes = [client.post("/api/projects", json={"name": f"P {i}"}).status_code for i in range(3)]
    assert codes == [201, 201, 429]
    slug = client.get("/api/projects").json()["items"][0]["slug"]
    # search
    codes = [client.get(f"/api/projects/{slug}/search?q=x").status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    # comments and posts
    codes = [
        client.post(
            f"/api/projects/{slug}/threads", json={"title": f"T{i}", "body": "b"}
        ).status_code
        for i in range(3)
    ]
    assert codes[:2] == [201, 201] and codes[2] == 429
    # uploads
    f = client.post(f"/api/projects/{slug}/findings", json={"title": "R"}).json()
    codes = [_upload(client, slug, f["id"]).status_code for _ in range(3)]
    assert codes == [201, 201, 429]
    # tokens and agents
    assert client.post("/api/tokens", json={"name": "t1"}).status_code == 201
    assert client.post("/api/tokens", json={"name": "t2"}).status_code == 429
    # metadata fetch
    assert client.get(f"/api/projects/{slug}/papers/lookup?q=").status_code != 429
    assert client.get(f"/api/projects/{slug}/papers/lookup?q=").status_code == 429
    # export.zip
    codes = [client.get(f"/api/projects/{slug}/export.zip").status_code for _ in range(3)]
    assert codes[2] == 429
    # share-link password: per (link, IP)
    other = new_client()
    codes = [
        other.post("/api/share/tok-1/unlock", json={"password": "x"}).status_code for _ in range(3)
    ]
    assert codes[2] == 429 and codes[0] != 429
    assert other.post("/api/share/tok-2/unlock", json={"password": "x"}).status_code != 429
    # another person is not limited by ana's buckets
    bo = make_user("bo@example.org")
    bo_c = login(new_client(), bo)
    assert bo_c.post("/api/projects", json={"name": "Bo P"}).status_code == 201


def test_live_stream_cap(app, client, make_user, make_project, login) -> None:
    from contextlib import ExitStack

    from cairn.api import activity

    ana = make_user("ana@example.org")
    make_project(ana, slug="lab")
    login(client, ana)
    url = "/api/projects/lab/activity/stream?max_s=5"
    with ExitStack() as stack:
        for _ in range(activity.MAX_STREAMS):
            r = stack.enter_context(client.stream("GET", url))
            assert r.status_code == 200
            next(r.iter_lines())  # the stream has started
        assert client.get(url).status_code == 429
    assert app.state.open_streams == {}


def test_storage_quota_and_endpoint(client, settings, make_user, make_project, login) -> None:
    ana = make_user("ana@example.org")
    make_project(ana, slug="lab")
    login(client, ana)
    f = client.post("/api/projects/lab/findings", json={"title": "R"}).json()
    assert _upload(client, "lab", f["id"]).status_code == 201
    st = client.get("/api/projects/lab/storage").json()
    assert st["attachments_bytes"] == 108 and st["my_bytes"] == 108
    assert st["max_project_mb"] == 500.0
    settings.max_user_storage_mb = 150 / (1024 * 1024)
    r = _upload(client, "lab", f["id"])
    assert r.status_code == 413 and "used your space" in r.json()["detail"]
    settings.max_user_storage_mb = 0
    settings.max_project_storage_mb = 150 / (1024 * 1024)
    r = _upload(client, "lab", f["id"])
    assert r.status_code == 413 and "project is full" in r.json()["detail"]


# --------------------------------------------------------------------------- A9 tokens


def _token(db, user, scopes, *, projects=None, expires=None, agent_name="claude-code"):
    from cairn.models.core import Agent

    agent = db.scalar(select(Agent).where(Agent.owner_user_id == user.id, Agent.name == agent_name))
    if agent is None:
        agent = Agent(owner_user_id=user.id, name=agent_name, kind="claude-code")
        db.add(agent)
        db.flush()
    row, raw = create_api_token(
        db, user, "t", scopes, agent, project_ids=projects, expires_at=expires
    )
    db.commit()
    return {"Authorization": f"Bearer {raw}"}, row


def test_project_limited_token(client, db, make_user, make_project) -> None:
    ana = make_user("ana@example.org")
    a = make_project(ana, slug="pa")
    make_project(ana, slug="pb")
    make_project(ana, slug="pub", visibility="public")
    h, _row = _token(db, ana, ["read", "write"], projects=[a.id])
    assert client.get("/api/projects/pa", headers=h).status_code == 200
    assert client.get("/api/projects/pb", headers=h).status_code == 404
    assert client.get("/api/projects/pub", headers=h).status_code == 404
    assert client.post("/api/projects/pb/docs", json={"title": "x"}, headers=h).status_code == 404
    slugs = {p["slug"] for p in client.get("/api/projects", headers=h).json()["items"]}
    assert slugs == {"pa"}
    assert client.post("/api/projects", json={"name": "New"}, headers=h).status_code == 403


def test_expired_token_is_refused(client, db, make_user, make_project) -> None:
    ana = make_user("ana@example.org")
    make_project(ana, slug="pa")
    h, row = _token(db, ana, ["read"], expires=utcnow() - timedelta(seconds=1))
    r = client.get("/api/projects/pa", headers=h)
    assert r.status_code == 401 and "expired" in r.json()["detail"]
    db.get(ApiToken, row.id).expires_at = utcnow() + timedelta(days=1)
    db.commit()
    assert client.get("/api/projects/pa", headers=h).status_code == 200


def test_log_token_rules(client, db, make_user, make_project, login) -> None:
    ana = make_user("ana@example.org")
    make_project(ana, slug="pa")
    login(client, ana)
    h, row = _token(db, ana, ["log"])
    assert row.scopes == ["log", "read"]
    assert client.get("/api/me", headers=h).json()["scopes"] == ["log", "read"]
    # may add work
    step = client.post("/api/projects/pa/steps", json={"title": "Regrid", "why": "test"}, headers=h)
    assert step.status_code == 201, step.text
    sid = step.json()["id"]
    assert (
        client.patch(f"/api/projects/pa/steps/{sid}", json={"why": "x"}, headers=h).status_code
        == 200
    )
    issue = client.post("/api/projects/pa/issues", json={"title": "Bug"}, headers=h)
    assert issue.status_code == 201, issue.text
    num = issue.json()["number"]
    assert (
        client.post("/api/projects/pa/ideas", json={"title": "Idea"}, headers=h).status_code == 201
    )
    assert (
        client.post("/api/projects/pa/findings", json={"title": "R"}, headers=h).status_code == 201
    )
    # may not close, accept or change other people's work
    r = client.patch(f"/api/projects/pa/issues/{num}", json={"status": "fixed"}, headers=h)
    assert r.status_code == 403 and "can only log work" in r.json()["detail"]
    r = client.post(
        "/api/projects/pa/decisions", json={"title": "D", "status": "accepted"}, headers=h
    )
    assert r.status_code == 403
    mine = client.post("/api/projects/pa/steps", json={"title": "By Ana", "why": "w"}).json()
    r = client.patch(f"/api/projects/pa/steps/{mine['id']}", json={"why": "y"}, headers=h)
    assert r.status_code == 403
    assert client.delete(f"/api/projects/pa/steps/{sid}", headers=h).status_code == 403
    assert client.post("/api/projects/pa/docs", json={"title": "Doc"}, headers=h).status_code == 403


def test_paused_agent_cannot_write(client, db, make_user, make_project) -> None:
    from cairn.models.core import Agent

    ana = make_user("ana@example.org")
    make_project(ana, slug="pa")
    h, row = _token(db, ana, ["read", "write"])
    db.get(Agent, row.agent_id).paused_at = utcnow()
    db.commit()
    assert client.get("/api/projects/pa", headers=h).status_code == 200
    r = client.post("/api/projects/pa/steps", json={"title": "S", "why": "w"}, headers=h)
    assert r.status_code == 403 and "paused" in r.json()["detail"]


def test_token_scopes_are_normalized(db, make_user) -> None:
    from cairn.auth import normalize_token_scopes

    assert normalize_token_scopes(["write"]) == ["read", "write"]
    assert normalize_token_scopes(["log", "write"]) == ["read", "write"]
    assert normalize_token_scopes(["log"]) == ["log", "read"]
    assert normalize_token_scopes(["admin"]) == ["read"]
    u = make_user("ana@example.org")
    _row, raw = create_api_token(db, u, "x", ["read"])
    assert db.scalar(select(ApiToken).where(ApiToken.token_hash == sha256_hex(raw))) is not None
