"""Browser check (0.1.1): the project Agents page has "New personal token" next to "Connect your
agent" (and in the empty state). It opens the token form with "Used by: Me" and the project
preselected. Members only.

    npm --prefix web run build
    CAIRN_UI_TESTS=1 uv run pytest tests/test_ui_agent_tokens.py

Optional: CAIRN_UI_DIST=<folder with index.html> (default web/dist), CAIRN_UI_TOKENS_PORT
(default 8921).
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
PORT = int(os.environ.get("CAIRN_UI_TOKENS_PORT", "8921"))
BASE = f"http://127.0.0.1:{PORT}"
PASSWORD = "password123"
SLUG = "demo-tokens"


@pytest.fixture
def server(settings, client, make_user, make_project, make_agent_token) -> Iterator[dict]:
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
    other = make_user("omar@example.org", name="Omar Example", password=PASSWORD)
    make_project(owner, visibility="public", slug=SLUG, name="Tokens demo")
    app = create_app(settings)
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)

    def agent_works() -> None:
        """One step by Lena's agent, so the page shows agents (and the buttons in the header)."""
        tok = make_agent_token(owner, scopes=("read", "log"))
        r = client.post(f"/api/projects/{SLUG}/steps", json={"title": "Train"}, headers=tok)
        assert r.status_code == 201, r.text

    try:
        yield {"owner": owner.email, "other": other.email, "agent_works": agent_works}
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


def _page(browser, email: str):
    context = browser.new_context(viewport={"width": 1280, "height": 860})
    page = context.new_page()
    page.goto(f"{BASE}/login")
    page.fill("input[type=email]", email)
    page.fill("input[type=password]", PASSWORD)
    page.click("button[type=submit]")
    page.wait_for_url(f"{BASE}/")
    return page


def _tokens(page) -> list[dict]:
    return page.evaluate("async () => (await fetch('/api/tokens')).json()")


def _check_form(page) -> None:
    dialog = page.get_by_role("dialog")
    dialog.get_by_text("New token").first.wait_for()
    used_by = dialog.get_by_label("Used by")
    assert used_by.input_value() == ""  # Me
    assert "Me (personal token" in used_by.locator("option:checked").inner_text()
    assert dialog.get_by_label("Projects").input_value() == SLUG
    assert dialog.get_by_text("Acts as you").is_visible()


def test_personal_token_from_the_project_agents_page(server, browser):
    page = _page(browser, server["owner"])
    page.goto(f"{BASE}/p/{SLUG}/agents")
    page.get_by_text("No agents have worked here yet").wait_for()

    # empty state: the button opens the token form with Me and this project
    page.get_by_role("button", name="New personal token").click()
    _check_form(page)
    page.get_by_role("dialog").get_by_role("button", name="Create token").click()
    page.get_by_text("Your new token").wait_for()
    assert page.get_by_text("Personal token").first.is_visible()
    page.get_by_role("button", name="I saved it").click()
    [tok] = _tokens(page)
    assert tok["agent"] is None and tok["projects"] == [SLUG] and "write" in tok["scopes"]

    # with an agent at work: the button sits next to "Connect your agent" in the header
    server["agent_works"]()
    page.reload()
    page.get_by_role("heading", name="Agents in this project").wait_for()
    assert page.get_by_role("link", name="Connect your agent").first.is_visible()
    page.get_by_role("button", name="New personal token").click()
    _check_form(page)
    # picking an agent changes the hint to the agent one
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Used by").select_option(index=1)
    assert dialog.get_by_text("(for you)").first.is_visible()


def test_no_personal_token_button_for_non_members(server, browser):
    page = _page(browser, server["other"])
    page.goto(f"{BASE}/p/{SLUG}/agents")
    page.get_by_text("No agents have worked here yet").wait_for()
    page.wait_for_load_state("networkidle")
    assert page.get_by_role("link", name="Connect your agent").is_visible()
    assert page.get_by_role("button", name="New personal token").count() == 0
