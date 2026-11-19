"""Browser checks of the app shell (PLAN A5, A12, A13, B1, U.1) with Playwright.

They need a built frontend and a Chromium for Playwright, so they run only when asked:

    npm --prefix web run build
    CAIRN_UI_TESTS=1 uv run pytest tests/test_ui_shell.py

Optional: CAIRN_UI_DIST=<folder with index.html> (default web/dist), CAIRN_UI_PORT (default 8906).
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
PORT = int(os.environ.get("CAIRN_UI_PORT", "8906"))
BASE = f"http://127.0.0.1:{PORT}"
PASSWORD = "password123"

# project pages (relative to /p/<slug>) that must not scroll sideways on a phone
PHONE_ROUTES = [
    "",
    "digest",
    "status",
    "story",
    "graph",
    "overview",
    "results",
    "ideas",
    "boards",
    "discussions",
    "literature",
    "tasks",
    "meetings",
    "decisions",
    "docs",
    "files",
    "presentations",
    "submissions",
    "datasets",
    "issues",
    "runs",
    "steps",
    "timeline",
    "activity",
    "repos",
    "settings",
    "agents",
]

# old URL -> (sidebar row, active tab) it must land on (SPEC-V2 U.3)
OLD_URLS = {
    "overview": ("Story", "Numbers"),
    "graph": ("Story", "Map"),
    "digest": ("Home", "This week"),
    "boards": ("Ideas", "Boards"),
    "files": ("Docs", "All files"),
    "presentations": ("Docs", "Presentations"),
    "steps": ("Runs", "Steps"),
    "timeline": ("Log", "By day"),
    "activity": ("Log", "Live"),
    "timeline?view=lifecycle": ("Log", "Stages"),
}


@pytest.fixture
def server(settings, make_user, make_project, monkeypatch) -> Iterator[dict]:
    if not (DIST / "index.html").exists():
        pytest.skip(f"no built frontend in {DIST}")
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            pytest.skip(f"port {PORT} is in use")
    import uvicorn

    import cairn.app as cairn_app
    from cairn.app import create_app

    home = ("cairn.api.home", "/api/projects/{slug}")
    if home not in cairn_app.ROUTERS:  # until the integration step registers it
        monkeypatch.setattr(cairn_app, "ROUTERS", [*cairn_app.ROUTERS, home])

    settings.web_dist = str(DIST)
    settings.signup_mode = "closed"
    settings.allow_signup = False
    settings.base_url = BASE
    app = create_app(settings)
    owner = make_user("lena@example.org", name="Lena Example", password=PASSWORD)
    project = make_project(owner, slug="demo-shell", name="A project with a rather long name")
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    try:
        yield {"slug": project.slug, "email": owner.email}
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


def _login(page, email: str) -> None:
    page.goto(f"{BASE}/login")
    page.fill("input[type=email]", email)
    page.fill("input[type=password]", PASSWORD)
    page.click("button[type=submit]")
    page.wait_for_url(f"{BASE}/")


def _settle(page) -> None:
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(150)


def test_closed_signup_hides_sign_up(server, browser):
    page = browser.new_page()
    page.goto(f"{BASE}/login")
    _settle(page)
    text = page.inner_text("body")
    assert "Sign up" not in text
    assert "Have an invite link? Open it to join." in text
    assert "Ask an admin to reset it" in text
    assert page.locator("main#main").count() == 1
    page.goto(f"{BASE}/register")
    _settle(page)
    assert "invite-only" in page.inner_text("body")
    assert page.locator("form").count() == 0


def test_phone_width_has_no_sideways_scroll(server, browser):
    ctx = browser.new_context(viewport={"width": 390, "height": 844})
    page = ctx.new_page()
    _login(page, server["email"])
    bad = {}
    for rel in PHONE_ROUTES:
        page.goto(f"{BASE}/p/{server['slug']}/{rel}")
        _settle(page)
        width = page.evaluate("document.documentElement.scrollWidth")
        inner = page.evaluate("window.innerWidth")
        if width > inner:
            bad[rel or "home"] = width
    assert bad == {}, f"pages wider than 390 px: {bad}"


def test_sidebar_footer_visible_and_old_urls_land_on_tabs(server, browser):
    ctx = browser.new_context(viewport={"width": 1280, "height": 860})
    page = ctx.new_page()
    _login(page, server["email"])
    base = f"{BASE}/p/{server['slug']}"
    page.goto(base)
    _settle(page)
    for label in ("Settings", "Agents"):
        link = page.locator(f'aside[aria-label="Project navigation"] a[aria-label="{label}"]')
        assert link.count() == 1
        box = link.bounding_box()
        assert box is not None and box["y"] + box["height"] <= 860, f"{label} is below the fold"
    for old, (row, tab) in OLD_URLS.items():
        page.goto(f"{base}/{old}")
        _settle(page)
        tabs = page.locator(f'main nav[aria-label="{row}"] a[aria-current="page"]')
        assert tabs.count() == 1, f"/{old}: no tabs of {row}"
        assert tabs.inner_text().strip() == tab, f"/{old} landed on {tabs.inner_text()}"


def test_nav_collapses_with_bracket_key_and_skip_link(server, browser):
    ctx = browser.new_context(viewport={"width": 1280, "height": 860})
    page = ctx.new_page()
    _login(page, server["email"])
    page.goto(f"{BASE}/p/{server['slug']}")
    _settle(page)
    toggle = page.locator(
        'aside[aria-label="Project navigation"] button[aria-controls="project-nav"]'
    )
    assert toggle.get_attribute("aria-expanded") == "true"
    page.keyboard.press("[")
    page.wait_for_timeout(100)
    assert toggle.get_attribute("aria-expanded") == "false"
    # remembered after a reload
    page.reload()
    _settle(page)
    assert toggle.get_attribute("aria-expanded") == "false"
    page.keyboard.press("[")
    # the first Tab reaches "Skip to content"
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.textContent") == "Skip to content"


def test_empty_home_shows_checklist(server, browser):
    ctx = browser.new_context(viewport={"width": 1280, "height": 860})
    page = ctx.new_page()
    _login(page, server["email"])
    page.goto(f"{BASE}/p/{server['slug']}")
    _settle(page)
    text = page.inner_text("main")
    assert "Get the project going" in text
    assert "Write the Start here" in text
    assert "Nothing here yet" in text
    tabs = page.locator('[role="tablist"] [role="tab"]')
    assert tabs.count() >= 1
