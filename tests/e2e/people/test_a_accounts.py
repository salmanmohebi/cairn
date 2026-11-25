"""Plan section 4 A: install, first use, accounts (scenarios 2-6). Scenario 1 (docker) is in
test_s01_docker.py."""

from __future__ import annotations

import email
import re
import sqlite3
import time
from email import policy
from pathlib import Path

import pytest

from conftest import (
    MAILDIR,
    PASSWORD,
    RUN,
    URL,
    Api,
    add_member,
    manage,
    new_project,
    server_env,
    wait_for,
    web_login,
)

# --------------------------------------------------------------------------- 2


def test_s02_fresh_server_health_and_example_project(people):
    """A fresh server answers /api/health, and a new person can make the example project."""
    h = Api().get("/api/health")
    assert h["status"] == "ok" and all(h["checks"].values()), h
    owner = people.get("owner")
    ex = owner.post("/api/example-project", {})
    slug = ex.get("slug") or ex["url"].rstrip("/").split("/")[-1]
    p = owner.get(f"/api/projects/{slug}")
    assert p["my_role"] == "owner"
    # the example has content: runs, results, a data issue
    assert owner.get(f"/api/projects/{slug}/runs")["total"] > 0
    assert owner.get(f"/api/projects/{slug}/findings")["total"] > 0
    assert owner.get(f"/api/projects/{slug}/issues")["total"] > 0
    # its folder has project.md
    tree = owner.get(f"/api/projects/{slug}/files/tree")
    assert "project.md" in str(tree)


def test_s02_fresh_dev_install_with_demo(tmp_path):
    """Empty data dir: `python -m cairn.demo` (make demo) twice, then `cairn serve` starts on it
    (here on a unix socket, so no port is used) and the demo person can log in."""
    import subprocess

    from fresh_server import FreshServer

    from conftest import PY, py_env

    data = tmp_path / "data"
    data.mkdir()
    env = py_env(FreshServer.settings(data))
    for i in range(2):
        p = subprocess.run(
            [PY, "-m", "cairn.demo"], capture_output=True, text=True, env=env, timeout=300, cwd=data
        )
        assert p.returncode == 0, p.stderr[-2000:]
        assert "Demo project: /p/" in p.stdout, p.stdout
        assert ("already exists" in p.stdout) == (i == 1), p.stdout
    with FreshServer(data) as srv:
        assert srv.get("/api/health").json()["status"] == "ok"
        r = srv.post(
            "/api/auth/login", json={"email": "demo@example.org", "password": "demo-password"}
        )
        assert r.status_code == 200, r.text
        projects = srv.get("/api/projects").json()
        items = projects["items"] if isinstance(projects, dict) else projects
        assert any(x["slug"] == "demo" for x in items) or items, items
        slug = items[0]["slug"]
        assert srv.get(f"/api/projects/{slug}/runs").json()["total"] > 0
        assert "project.md" in srv.get(f"/api/projects/{slug}/files/tree").text


# --------------------------------------------------------------------------- 3


def test_s03_project_folder_and_git(people):
    owner = people.get("owner")
    p = new_project(owner, "s03")
    slug = p["slug"]
    tree = owner.get(f"/api/projects/{slug}/files/tree")
    assert "project.md" in str(tree), tree
    raw = owner.get(f"/api/projects/{slug}/files/raw", params={"path": "project.md"})
    text = raw["content"] if isinstance(raw, dict) else raw
    assert p["name"] in text
    hist = wait_for(
        lambda: owner.get(f"/api/projects/{slug}/files/history", params={"path": "project.md"}).get(
            "items"
        ),
        timeout=20,
        what="a git commit of project.md",
    )
    assert len(hist) >= 1
    vs = owner.get(f"/api/projects/{slug}/vault/status")
    assert vs.get("git") is not False, vs


def test_s03_lite_and_full_sidebar(people, browser):
    """Cairn Lite shows 8 rows; Full shows 12 (Literature, Submissions, Log, Code more)."""
    owner = people.get("owner")
    slug = new_project(owner, "s03web")["slug"]
    ctx, page = web_login(browser, owner.email)
    try:
        page.goto(f"/p/{slug}")
        nav = page.get_by_role("navigation", name="Project")
        nav.wait_for()
        rows = nav.locator("ul").first.get_by_role("link")
        rows.first.wait_for()
        lite = [t.strip() for t in rows.all_inner_texts()]
        assert lite == [
            "Home",
            "Ideas",
            "Tasks",
            "Meetings",
            "Decisions",
            "Data",
            "Experiments",
            "Docs",
        ], lite
        switch = page.get_by_role("switch", name=re.compile("Cairn Lite"))
        assert switch.get_attribute("aria-checked") == "true"
        switch.click()
        page.wait_for_timeout(300)
        full = [t.strip() for t in rows.all_inner_texts()]
        assert full[-4:] == ["Literature", "Submissions", "Log", "Code"], full
        assert len(full) == 12
        # saved in this browser
        page.reload()
        nav.wait_for()
        assert len(nav.locator("ul").first.get_by_role("link").all_inner_texts()) == 12
        # the Full pages also open by URL in Lite
        page.get_by_role("switch", name=re.compile("Cairn Lite")).click()
        page.goto(f"/p/{slug}/timeline")
        page.wait_for_load_state("networkidle")
        assert "Page not found" not in page.content()
    finally:
        ctx.close()


def test_s03_new_project_in_web(people, browser):
    owner = people.get("owner")
    ctx, page = web_login(browser, owner.email)
    try:
        page.goto("/new")
        page.get_by_label("Name").first.fill(f"Web made {RUN}")
        page.get_by_role("button", name=re.compile("Create", re.I)).first.click()
        page.wait_for_url(re.compile(r"/p/[^/]+$"), timeout=15000)
        slug = page.url.rstrip("/").split("/p/")[1]
        assert owner.get(f"/api/projects/{slug}")["my_role"] == "owner"
        assert "project.md" in str(owner.get(f"/api/projects/{slug}/files/tree"))
    finally:
        ctx.close()


# --------------------------------------------------------------------------- 4


def test_s04_invite_link_signup_in_web(people, browser):
    owner = people.get("owner")
    slug = new_project(owner, "s04")["slug"]
    inv = owner.post(f"/api/projects/{slug}/invites", {"role": "commenter", "max_uses": 1})
    token = inv["url"].rstrip("/").split("/")[-1]
    info = Api().get(f"/api/invites/{token}")
    assert info["valid"] and info["role"] == "commenter"

    em = people.email("newbie")
    ctx = browser.new_context(base_url=URL)
    page = ctx.new_page()
    try:
        page.goto(f"/invite/{token}")
        page.get_by_label("Your name").fill(f"Newbie {RUN}")
        page.get_by_label("Email").fill(em)
        page.get_by_label("Password").fill(PASSWORD)
        page.get_by_role("button", name="Make account and join").click()
        try:
            page.wait_for_url(re.compile(rf"/p/{slug}"), timeout=15000)
        except Exception:
            body = page.inner_text("body")
            if "Too many requests" in body:
                pytest.xfail(
                    "register-invite shares the register rate limit (5 per hour per IP); "
                    "rerun after an hour or on a fresh server: " + body[:200]
                )
            raise
    finally:
        ctx.close()
    members = owner.get(f"/api/projects/{slug}/members")
    members = members.get("items", members) if isinstance(members, dict) else members
    roles = {
        m["user"]["email"] if "email" in m["user"] else m["user"]["name"]: m["role"]
        for m in members
    }
    assert roles.get(em, roles.get(f"Newbie {RUN}")) == "commenter", roles
    # single use: a second person cannot use it
    other = people.get("late")
    r = other.raw("POST", f"/api/invites/{token}/accept", json={})
    assert r.status_code in (400, 409, 410), r.text
    assert Api().get(f"/api/invites/{token}")["valid"] is False


def test_s04_invite_revoked_and_expired(people):
    owner = people.get("owner")
    slug = new_project(owner, "s04b")["slug"]
    inv = owner.post(f"/api/projects/{slug}/invites", {"role": "editor", "expires_in_days": 1})
    token = inv["url"].rstrip("/").split("/")[-1]
    assert inv["expires_at"]
    owner.delete(f"/api/projects/{slug}/invites/{inv['id']}")
    joiner = people.get("joiner")
    r = joiner.raw("POST", f"/api/invites/{token}/accept", json={})
    assert r.status_code == 410, r.text

    env = server_env()
    if not env.get("CAIRN_DATABASE_URL", "").startswith("sqlite:///"):
        pytest.skip("expiry check needs the server's sqlite file (CAIRN_E2E_SERVER_ENV)")
    inv2 = owner.post(f"/api/projects/{slug}/invites", {"role": "editor", "expires_in_days": 1})
    tok2 = inv2["url"].rstrip("/").split("/")[-1]
    db = sqlite3.connect(env["CAIRN_DATABASE_URL"].removeprefix("sqlite:///"))
    db.execute("update invites set expires_at = '2020-01-01 00:00:00' where id = ?", (inv2["id"],))
    db.commit()
    db.close()
    r = joiner.raw("POST", f"/api/invites/{tok2}/accept", json={})
    assert r.status_code == 410, r.text
    assert "expire" in r.text.lower(), r.text


# --------------------------------------------------------------------------- 5


def _last_mail_to(addr: str, after: float) -> str:
    def find():  # noqa: ANN202
        for f in sorted(Path(MAILDIR).glob("*.eml"), reverse=True):
            if f.stat().st_mtime < after:
                continue
            msg = email.message_from_bytes(f.read_bytes(), policy=policy.default)
            if addr in str(msg["To"]):
                return msg.get_body(("plain",)).get_content()
        return None

    return wait_for(find, timeout=15, what=f"a mail to {addr}")


def test_s05_password_reset_logs_out_old_session(people):
    if not MAILDIR:
        pytest.skip("CAIRN_E2E_MAILDIR not set (server without SMTP sink)")
    eve = people.get("eve")
    old = Api().login(eve.email)
    assert old.get("/api/me")["user"]["email"] == eve.email
    t0 = time.time() - 1
    Api().req("POST", "/api/auth/forgot", ok=(200, 202), json={"email": eve.email})
    body = _last_mail_to(eve.email, t0)
    m = re.search(r"/reset[?/](?:token=)?([A-Za-z0-9._~-]+)", body)
    assert m, body
    new_pw = "e2e-New-Password-987!"
    Api().post("/api/auth/reset", {"token": m.group(1), "password": new_pw})
    assert old.get("/api/me")["user"] is None
    # the link works once
    r = Api().raw(
        "POST", "/api/auth/reset", json={"token": m.group(1), "password": "another-Pass-55!"}
    )
    assert r.status_code == 400
    Api().login(eve.email, new_pw)
    r = Api().raw("POST", "/api/auth/login", json={"email": eve.email, "password": PASSWORD})
    assert r.status_code in (400, 401)


def test_s05_revoke_sessions_logs_out_browser(people, browser):
    fred = people.get("fred")
    slug = new_project(fred, "s05")["slug"]
    ctx, page = web_login(browser, fred.email)
    try:
        page.goto(f"/p/{slug}")
        page.get_by_role("navigation", name="Project").wait_for()
        p = manage("revoke-sessions", fred.email)
        assert p.returncode == 0, p.stderr
        assert "Ended" in p.stdout
        page.goto(f"/p/{slug}/tasks")
        page.wait_for_timeout(2500)
        page.screenshot(path="/tmp/claude-501/s05_after_revoke.png")
        assert (
            "/login" in page.url
            or page.get_by_role("link", name=re.compile("log in", re.I)).count() > 0
        ), page.url
        assert page.get_by_role("navigation", name="Project").count() == 0
    finally:
        ctx.close()


def test_s05_end_all_sessions_from_account(people):
    """Account › Sessions › end all: other sessions are logged out (self-service twin)."""
    gus = people.get("gus")
    other = Api().login(gus.email)
    sessions = gus.get("/api/me/sessions")
    sessions = sessions.get("items", sessions) if isinstance(sessions, dict) else sessions
    assert len(sessions) >= 2
    gus.post("/api/me/sessions/revoke-all", {})
    assert other.get("/api/me")["user"] is None
    assert gus.get("/api/me")["user"]["email"] == gus.email  # this browser stays


# --------------------------------------------------------------------------- 6


def test_s06_leave_and_last_owner(people, browser):
    owner = people.get("owner")
    slug = new_project(owner, "s06")["slug"]
    bob = people.get("bob")
    add_member(owner, slug, bob, "editor")
    # the last owner cannot leave, cannot be removed, cannot be demoted
    for r in (
        owner.raw("DELETE", f"/api/projects/{slug}/members/{owner.user['id']}"),
        owner.raw(
            "PATCH", f"/api/projects/{slug}/members/{owner.user['id']}", json={"role": "editor"}
        ),
    ):
        assert r.status_code == 400, r.text
        assert r.json()["detail"] == "A project needs at least one owner"

    # bob leaves himself, in the web
    ctx, page = web_login(browser, bob.email)
    try:
        page.goto(f"/p/{slug}/settings/sharing")
        page.get_by_role("button", name="Leave the project").click()
        page.get_by_role("dialog").get_by_role("button", name="Leave").click()
        page.wait_for_timeout(1500)
    finally:
        ctx.close()
    members = owner.get(f"/api/projects/{slug}/members")
    members = members.get("items", members) if isinstance(members, dict) else members
    assert bob.user["id"] not in [m["user"]["id"] for m in members]
    assert bob.raw("GET", f"/api/projects/{slug}").status_code == 404

    # the owner tries to leave in the web: a clear message
    ctx, page = web_login(browser, owner.email)
    try:
        page.goto(f"/p/{slug}/settings/sharing")
        page.get_by_role("button", name="Leave the project").click()
        page.get_by_role("dialog").get_by_role("button", name="Leave").click()
        page.get_by_text("A project needs at least one owner").wait_for(timeout=5000)
    finally:
        ctx.close()
