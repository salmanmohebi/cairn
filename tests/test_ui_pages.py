"""Browser checks of the list and entity pages (PLAN B3, B4, B5, A6, A13 Kanban, SPEC-V2 U.2).

They need a built frontend and a Chromium for Playwright, so they run only when asked:

    npm --prefix web run build
    CAIRN_UI_TESTS=1 uv run pytest tests/test_ui_pages.py

Optional: CAIRN_UI_DIST=<folder with index.html> (default web/dist), CAIRN_UI_PAGES_PORT (default 8908).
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
PORT = int(os.environ.get("CAIRN_UI_PAGES_PORT", "8908"))
BASE = f"http://127.0.0.1:{PORT}"
PASSWORD = "password123"

# list pages that use the one FilterBar (B3)
FILTER_PAGES = ["tasks", "issues", "ideas", "docs", "results", "discussions", "decisions", "runs"]


@pytest.fixture
def server(settings, client, login, make_user, make_project, monkeypatch) -> Iterator[dict]:
    if not (DIST / "index.html").exists():
        pytest.skip(f"no built frontend in {DIST}")
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            pytest.skip(f"port {PORT} is in use")
    import uvicorn

    from cairn.app import create_app

    settings.web_dist = str(DIST)
    settings.base_url = BASE
    owner = make_user("lena@example.org", name="Lena Example", password=PASSWORD)
    project = make_project(owner, slug="demo-pages", name="Pages demo")
    login(client, owner)
    p = f"/api/projects/{project.slug}"
    # a few items of each kind, so lists and entity pages have content
    for i in range(6):
        r = client.post(
            f"{p}/tasks",
            json={
                "title": f"Task number {i} with a longer title to wrap",
                "status": ["todo", "doing", "done"][i % 3],
            },
        )
        assert r.status_code == 201, r.text
    for i in range(3):
        assert (
            client.post(f"{p}/issues", json={"title": f"Issue {i}", "severity": "high"}).status_code
            == 201
        )
    assert client.post(f"{p}/ideas", json={"title": "Try a smaller grid"}).status_code == 201
    assert client.post(f"{p}/decisions", json={"title": "Use 0.25 degree grid"}).status_code == 201
    ds = client.post(f"{p}/datasets", json={"name": "Snow maps", "slug": "snow-maps"})
    assert ds.status_code == 201, ds.text

    app = create_app(settings)
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    try:
        yield {"slug": project.slug, "email": owner.email, "dataset": ds.json()["id"]}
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


def _page(browser, server, width: int, height: int = 860):
    ctx = browser.new_context(viewport={"width": width, "height": height})
    page = ctx.new_page()
    page.goto(f"{BASE}/login")
    page.fill("input[type=email]", server["email"])
    page.fill("input[type=password]", PASSWORD)
    page.click("button[type=submit]")
    page.wait_for_url(f"{BASE}/")
    return page


def _settle(page) -> None:
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(150)


def test_filter_bar_labels_fit_at_1280(server, browser):
    page = _page(browser, server, 1280)
    for rel in FILTER_PAGES:
        page.goto(f"{BASE}/p/{server['slug']}/{rel}")
        _settle(page)
        bar = page.locator("[data-filterbar]")
        assert bar.count() == 1, f"/{rel}: no FilterBar"
        # no control in the bar has text cut off
        cut = page.evaluate(
            """() => [...document.querySelectorAll('[data-filterbar] button, [data-filterbar] select, [data-filterbar] label')]
                 .filter((el) => el.offsetParent !== null && el.scrollWidth > el.clientWidth + 1)
                 .map((el) => el.textContent.trim())"""
        )
        assert cut == [], f"/{rel}: cut-off labels {cut}"
        # filters are never underline tabs (tabs are only for sub-pages)
        assert page.locator('main [role="tablist"]').count() == 0, f"/{rel}: filter tabs"


def test_content_starts_high_on_phones(server, browser):
    page = _page(browser, server, 390, 844)
    for rel in ("tasks", "issues"):
        page.goto(f"{BASE}/p/{server['slug']}/{rel}")
        _settle(page)
        top = page.evaluate(
            "() => { const bar = document.querySelector('[data-filterbar]'); const next = bar && bar.nextElementSibling; return next ? next.getBoundingClientRect().top + window.scrollY : 9999; }"
        )
        assert top < 250, f"/{rel}: content starts at y={top}"
        width = page.evaluate("document.documentElement.scrollWidth")
        assert width <= 390, f"/{rel}: page is {width} px wide"


def test_filter_popover_sets_a_filter_and_shows_a_chip(server, browser):
    page = _page(browser, server, 1280)
    page.goto(f"{BASE}/p/{server['slug']}/issues")
    _settle(page)
    page.click("[data-filterbar] button[aria-haspopup=dialog]")
    dialog = page.locator('[data-filterbar] [role="dialog"]')
    assert dialog.count() == 1
    dialog.locator("button", has_text="critical").click()
    page.wait_for_timeout(100)
    assert "severity=critical" in page.url
    page.keyboard.press("Escape")
    assert page.locator('[data-filterbar] [role="dialog"]').count() == 0
    assert (
        page.locator('[data-filterbar] button[aria-label^="Remove filter Severity"]').count() == 1
    )
    page.click('[data-filterbar] button[aria-label^="Remove filter Severity"]')
    page.wait_for_timeout(100)
    assert "severity" not in page.url


def test_entity_pages_share_the_properties_panel(server, browser):
    page = _page(browser, server, 1280)
    base = f"{BASE}/p/{server['slug']}"
    for rel in ("tasks/1", "issues/1", "ideas/1", "decisions/1", f"datasets/{server['dataset']}"):
        page.goto(f"{base}/{rel}")
        _settle(page)
        panel = page.locator("[data-properties-panel]")
        assert panel.count() == 1, f"/{rel}: no properties panel"
        rows = panel.locator("dl > div")
        assert rows.count() >= 2
        h = rows.first.bounding_box()["height"]
        assert 30 <= h <= 40, f"/{rel}: row height {h}"
    # inline edit with a dropdown: change the task priority from the panel
    page.goto(f"{base}/tasks/1")
    _settle(page)
    page.select_option('[data-properties-panel] select[aria-label="Priority"]', "high")
    _settle(page)
    page.reload()
    _settle(page)
    assert (
        page.locator('[data-properties-panel] select[aria-label="Priority"]').input_value()
        == "high"
    )


def test_issue_form_hides_rare_fields(server, browser):
    page = _page(browser, server, 1280)
    page.goto(f"{BASE}/p/{server['slug']}/issues")
    _settle(page)
    page.click("main header button:has-text('Report an issue')")
    dialog = page.locator('[role="dialog"]')
    details = dialog.locator("details")
    assert details.count() == 1 and details.get_attribute("open") is None
    assert dialog.get_by_label("Workaround").is_visible() is False
    assert dialog.get_by_label("Severity").is_visible()
    assert "Ctrl/⌘ + Enter" in dialog.inner_text()
    dialog.get_by_label("Title").fill("Snow depth is in m, not cm")
    dialog.get_by_label("Title").press("Control+Enter")
    page.wait_for_url(f"{BASE}/p/{server['slug']}/issues/4")


def test_kanban_moves_without_dragging(server, browser):
    page = _page(browser, server, 1280)
    page.goto(f"{BASE}/p/{server['slug']}/tasks")
    _settle(page)
    # the card has a drag handle and one link (no nested controls)
    card = page.locator('section[aria-label="To do"] article').first
    assert card.locator('button[aria-label^="Drag"]').count() == 1
    assert card.locator("a").count() == 1
    title = card.locator("a").inner_text().strip()
    # "Move" menu
    card.locator('button[aria-label^="Move"]').click()
    page.locator('[role="menuitem"]', has_text="Doing").click()
    _settle(page)
    assert page.locator('section[aria-label="Doing"] article a', has_text=title).count() == 1
    # "]" on a focused card moves it one column right
    moved = page.locator('section[aria-label="Doing"] article a', has_text=title)
    moved.focus()
    page.keyboard.press("]")
    _settle(page)
    in_review = page.locator('section[aria-label="Review"] article a', has_text=title)
    assert in_review.count() == 1
    # done cards show a check icon, not faded
    done = page.locator('section[aria-label="Done"] article').first
    assert done.locator('[aria-label="Done"]').count() == 1
    assert "opacity-80" not in (done.get_attribute("class") or "")


def test_settings_show_storage_and_no_duplicate_data_links(server, browser):
    page = _page(browser, server, 1280)
    base = f"{BASE}/p/{server['slug']}"
    page.goto(f"{base}/settings")
    _settle(page)
    assert "Storage:" in page.locator("[data-storage-line]").inner_text()
    page.goto(f"{base}/datasets")
    _settle(page)
    # Locations is a sub-page tab of Data, not a header button (U.2)
    assert page.locator("main header a[href$='/locations']").count() == 0
    assert page.locator("main a[href$='/locations']").count() == 1
    page.goto(f"{base}/search?q=snow")
    _settle(page)
    chips = page.locator('[aria-label="Filter by type"] button').all_inner_texts()
    assert "Result" in chips and "finding" not in chips
