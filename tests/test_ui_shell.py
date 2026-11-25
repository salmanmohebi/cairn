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

# project pages (relative to /p/<slug>) that must not scroll sideways on a phone: the 8 rows,
# the 4 Full rows and the "All ..." lists
PHONE_ROUTES = [
    "",
    "ideas",
    "tasks",
    "meetings",
    "decisions",
    "datasets",
    "issues",
    "locations",
    "experiments",
    "results",
    "runs",
    "steps",
    "docs",
    "files",
    "literature",
    "submissions",
    "timeline",
    "repos",
    "settings",
    "agents",
]

# old URL of a removed or merged page -> the path it must land on (routes.tsx redirects)
OLD_URLS = {
    "overview": "",
    "graph": "",
    "digest": "",
    "status": "",
    "story": "",
    "boards": "/ideas",
    "discussions": "/ideas?show=questions",
    "literature/suggestions": "/literature?show=suggested",
    "literature/radar": "/literature",
    "activity": "/timeline",
    "presentations": "/files/presentations",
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


def test_sidebar_footer_visible_and_old_urls_redirect(server, browser):
    ctx = browser.new_context(viewport={"width": 1280, "height": 860})
    page = ctx.new_page()
    _login(page, server["email"])
    base = f"{BASE}/p/{server['slug']}"
    page.goto(base)
    _settle(page)
    for label in ("Settings", "Agents & tokens"):
        link = page.locator(f'aside[aria-label="Project navigation"] a[aria-label="{label}"]')
        assert link.count() == 1
        box = link.bounding_box()
        assert box is not None and box["y"] + box["height"] <= 860, f"{label} is below the fold"
    for old, target in OLD_URLS.items():
        page.goto(f"{base}/{old}")
        _settle(page)
        assert page.url == f"{base}{target}", f"/{old} landed on {page.url}"
        # no page of a removed part: no tabs, no "Page not found"
        assert page.locator('main [role="tablist"]').count() == 0, f"/{old}: tabs"
        # (presentations/ exists only in projects that made decks: this one has none)
        if old != "presentations":
            assert "not found" not in page.inner_text("main").lower(), f"/{old}: not found"


def test_full_rows_open_by_url_in_lite_with_a_note(server, browser):
    ctx = browser.new_context(viewport={"width": 1280, "height": 860})
    page = ctx.new_page()
    _login(page, server["email"])
    base = f"{BASE}/p/{server['slug']}"
    nav = 'aside[aria-label="Project navigation"]'
    for rel, title in (
        ("literature", "Literature"),
        ("submissions", "Submissions"),
        ("timeline", "Log"),
        ("repos", "Code"),
    ):
        page.goto(f"{base}/{rel}")
        _settle(page)
        assert page.locator("h1").inner_text().strip() == title
        assert (
            "Part of Full Cairn. Turn off Cairn Lite in the sidebar to see it in the menu."
            in page.inner_text("main")
        )
        # Lite: the row is not in the menu
        assert page.locator(f'{nav} a:has-text("{title}")').count() == 0, title
    # Full: the 4 rows are in the menu and the note is gone
    page.evaluate("localStorage.setItem('cairn-lite', '0')")
    page.goto(f"{base}/literature")
    _settle(page)
    for title in ("Literature", "Submissions", "Log", "Code"):
        assert page.locator(f'{nav} a:has-text("{title}")').count() == 1, title
    assert "Part of Full Cairn" not in page.inner_text("main")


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
    assert "Get started" in text
