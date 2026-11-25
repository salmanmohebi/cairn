"""Browser check (0.2.0 lane A): the project "Agents & tokens" page is the one place for a
project (connect, personal token, "Your tokens for this project" with Revoke, sessions); the
account page is "Agents and tokens (all projects)"; the "New here?" card on Home.

    npm --prefix web run build
    CAIRN_UI_TESTS=1 uv run pytest tests/test_ui_v020_agents.py

Optional: CAIRN_UI_DIST=<folder with index.html> (default web/dist), CAIRN_UI_V020_AGENTS_PORT
(default 9301).
"""

from __future__ import annotations

import os
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("CAIRN_UI_TESTS") != "1", reason="browser tests: set CAIRN_UI_TESTS=1"
)

ROOT = Path(__file__).resolve().parents[1]
DIST = Path(os.environ.get("CAIRN_UI_DIST", ROOT / "web" / "dist"))
PORT = int(os.environ.get("CAIRN_UI_V020_AGENTS_PORT", "9301"))
BASE = f"http://127.0.0.1:{PORT}"
PASSWORD = "password123"
SLUG = "v020-agents"


@pytest.fixture
def server(settings, client, db, make_user, make_project, add_member) -> Iterator[dict]:
    if not (DIST / "index.html").exists():
        pytest.skip(f"no built frontend in {DIST}")
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            pytest.skip(f"port {PORT} is in use")
    import uvicorn

    from cairn.app import create_app
    from cairn.auth import create_api_token
    from cairn.models.core import Agent

    settings.web_dist = str(DIST)
    settings.base_url = BASE
    owner = make_user("lena@example.org", name="Lena Example", password=PASSWORD)
    newbie = make_user("nina@example.org", name="Nina New", password=PASSWORD)
    p = make_project(owner, slug=SLUG, name="Agents demo")
    other = make_project(newbie, slug="nina-other", name="Nina other")
    add_member(p, newbie, "editor")
    # Nina: a personal token for all projects, an agent token for this project, one elsewhere
    agent = Agent(owner_user_id=newbie.id, name="nina-laptop", kind="claude-code")
    db.add(agent)
    db.flush()
    create_api_token(db, newbie, "laptop CLI", ["read", "write"])
    tok, _ = create_api_token(db, newbie, "nina-laptop token", ["read", "write"], agent=agent)
    tok.scopes, tok.project_ids = ["read", "log"], [p.id]
    tok, _ = create_api_token(db, newbie, "other project only", ["read", "write"])
    tok.project_ids = [other.id]
    db.commit()
    app = create_app(settings)
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    try:
        yield {"owner": owner.email, "newbie": newbie.email}
    finally:
        srv.should_exit = True
        th.join(timeout=10)


@pytest.fixture
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except Exception as exc:  # noqa: BLE001 - no browser installed
            pytest.skip(f"no Chromium for Playwright: {exc}")
        yield b
        b.close()


def _page(browser, email: str, width: int = 1280, scheme: str = "light"):
    context = browser.new_context(viewport={"width": width, "height": 860}, color_scheme=scheme)
    page = context.new_page()
    r = page.request.post(f"{BASE}/api/auth/login", data={"email": email, "password": PASSWORD})
    assert r.ok, r.text()
    return page


def _no_sideways_scroll(page) -> None:
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


@pytest.mark.parametrize("width,scheme", [(1280, "light"), (390, "dark")])
def test_project_page_lists_my_tokens_for_this_project(server, browser, width, scheme):
    page = _page(browser, server["newbie"], width, scheme)
    page.goto(f"{BASE}/p/{SLUG}/agents")
    page.get_by_role("heading", name="Agents & tokens", level=1).wait_for()
    section = page.locator('section[aria-label="Your tokens for this project"]')
    section.get_by_text("laptop CLI").wait_for()
    text = section.inner_text()
    assert "Personal (acts as you)" in text
    assert "nina-laptop (agent, for you)" in text
    assert "other project only" not in text  # limited to another project
    assert page.get_by_role("button", name="New personal token").count() == 1
    assert page.get_by_role("link", name="Connect your agent").count() == 1
    _no_sideways_scroll(page)

    # Revoke: the dialog says who the token acts as, and the row goes away
    section.get_by_role("button", name="Revoke nina-laptop token").click()
    dialog = page.get_by_role("dialog")
    assert "nina-laptop (agent, for you)" in dialog.inner_text()
    dialog.get_by_role("button", name="Revoke").click()
    dialog.wait_for(state="hidden")
    page.wait_for_timeout(300)
    assert "nina-laptop token" not in section.inner_text()


def test_account_page_menu_and_sidebar_names(server, browser):
    page = _page(browser, server["newbie"])
    page.goto(f"{BASE}/p/{SLUG}")
    footer = page.locator('aside[aria-label="Project navigation"] a[aria-label="Agents & tokens"]')
    footer.wait_for()
    page.get_by_role("button", name="Account menu").click()
    page.get_by_role("menuitem", name="Agents and tokens (all projects)").click()
    page.get_by_role("heading", name="Agents and tokens (all projects)", level=1).wait_for()
    assert "other project only" in page.locator("main").inner_text()  # every project here


def test_new_here_card_on_home(server, browser):
    home = (ROOT / "web" / "src" / "pages" / "home" / "HomePage.tsx").read_text(encoding="utf-8")
    if "NewHereCard" not in home:
        pytest.skip("HomePage does not mount NewHereCard yet (lane D)")
    page = _page(browser, server["newbie"])
    page.goto(f"{BASE}/p/{SLUG}")
    page.get_by_role("heading", name="New here?").wait_for()
    page.get_by_role("button", name="Close “New here?”").click()
    page.reload()
    page.wait_for_load_state("networkidle")
    assert page.get_by_role("heading", name="New here?").count() == 0
    # the owner made the project: never new
    owner = _page(browser, server["owner"])
    owner.goto(f"{BASE}/p/{SLUG}")
    owner.wait_for_load_state("networkidle")
    assert owner.get_by_role("heading", name="New here?").count() == 0
