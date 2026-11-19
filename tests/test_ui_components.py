"""Browser checks of the shared components (PLAN A13, A14, B2, B4; SPEC-V2 U.1) with Playwright.

They need a built frontend and a Chromium for Playwright, so they run only when asked:

    npm --prefix web run build
    CAIRN_UI_TESTS=1 uv run pytest tests/test_ui_components.py

Optional: CAIRN_UI_DIST=<folder with index.html> (default web/dist), CAIRN_UI_COMPONENTS_PORT
(default 8907).
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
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
PORT = int(os.environ.get("CAIRN_UI_COMPONENTS_PORT", "8907"))
BASE = f"http://127.0.0.1:{PORT}"
PASSWORD = "password123"

DOC_BODY = """# Plan A

Some text with a formula $E = mc^2$ in it.

```python
print("hello")
```

More words after the code.
"""


@pytest.fixture
def server(settings, make_user, make_project) -> Iterator[dict]:
    if not (DIST / "index.html").exists():
        pytest.skip(f"no built frontend in {DIST}")
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            pytest.skip(f"port {PORT} is in use")
    import uvicorn

    from cairn.app import create_app

    settings.web_dist = str(DIST)
    settings.base_url = BASE
    app = create_app(settings)
    owner = make_user("lena@example.org", name="Lena Example", password=PASSWORD)
    project = make_project(owner, slug="demo-components", name="Components")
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


def _page(browser, server, **ctx):
    context = browser.new_context(viewport={"width": 1280, "height": 860}, **ctx)
    page = context.new_page()
    page.goto(f"{BASE}/login")
    page.fill("input[type=email]", server["email"])
    page.fill("input[type=password]", PASSWORD)
    page.click("button[type=submit]")
    page.wait_for_url(f"{BASE}/")
    return page


def _settle(page) -> None:
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(150)


def _api(page, method: str, path: str, body: dict | None = None) -> dict:
    return page.evaluate(
        """async ([method, path, body]) => {
            const r = await fetch('/api' + path, {method, headers: {'Content-Type': 'application/json'},
                                                  body: body ? JSON.stringify(body) : undefined});
            if (!r.ok) throw new Error(r.status + ' ' + await r.text());
            return r.json();
        }""",
        [method, path, body],
    )


def _active_inside_dialog(page) -> bool:
    return page.evaluate(
        "!!document.activeElement && !!document.activeElement.closest('[role=dialog]')"
    )


def test_modal_traps_focus_and_gives_it_back(server, browser):
    page = _page(browser, server)
    page.goto(f"{BASE}/p/{server['slug']}/docs")
    _settle(page)
    opener = page.get_by_role("button", name="New doc").first
    opener.focus()
    page.keyboard.press("Enter")
    dialog = page.locator("[role=dialog]")
    dialog.wait_for()
    # named by its title, first focus on the first field (not the close button)
    labelled = dialog.get_attribute("aria-labelledby")
    assert labelled and page.locator(f"[id='{labelled}']").inner_text().strip() == "New doc"
    assert page.evaluate("document.activeElement.tagName") in {"INPUT", "TEXTAREA", "SELECT"}
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") != "Close"
    for _ in range(12):
        page.keyboard.press("Tab")
        assert _active_inside_dialog(page)
    for _ in range(12):
        page.keyboard.press("Shift+Tab")
        assert _active_inside_dialog(page)
    page.keyboard.press("Escape")
    dialog.wait_for(state="detached")
    assert page.evaluate("document.activeElement.textContent").strip().endswith("New doc")


def test_command_palette_traps_focus_and_escape_closes(server, browser):
    page = _page(browser, server)
    page.goto(f"{BASE}/p/{server['slug']}/docs")
    _settle(page)
    page.get_by_role("button", name="New doc").first.focus()
    page.keyboard.press("Control+k")
    dialog = page.locator("[role=dialog][aria-label='Search and jump']")
    dialog.wait_for()
    assert page.evaluate("document.activeElement.tagName") == "INPUT"
    for _ in range(8):
        page.keyboard.press("Tab")
        assert _active_inside_dialog(page)
    # Escape works even when the focus is on a button of the palette, not in the input
    page.keyboard.press("Escape")
    dialog.wait_for(state="detached")
    assert page.evaluate("document.activeElement.textContent").strip().endswith("New doc")


def test_doc_read_view_is_light_and_margin_collapses(server, browser):
    page = _page(browser, server)
    slug = server["slug"]
    doc = _api(page, "POST", f"/projects/{slug}/docs", {"title": "Plan A", "body": DOC_BODY})
    _api(
        page,
        "POST",
        f"/projects/{slug}/comments",
        {
            "target_type": "doc",
            "target_id": doc["id"],
            "body": "Is this right?",
            "anchor": {"quote": "Some text"},
        },
    )
    loaded: list[str] = []
    page.on("request", lambda r: loaded.append(r.url))
    page.goto(f"{BASE}/p/{slug}/docs/{doc['id']}")
    _settle(page)
    page.wait_for_selector(".docview .katex", timeout=10_000)  # KaTeX came in lazily
    page.wait_for_selector(".docview code.hljs", timeout=10_000)  # and highlight.js
    # read mode loads no editor code
    assert not [u for u in loaded if "MarkdownEditor" in u or "LiveEditor" in u or "DocEditor" in u]
    assert page.locator(".cm-editor").count() == 0
    # the first "# Plan A" repeats the page title: hidden in the text (B4), only in print
    visible_h1 = page.locator(".docview-page h1:visible")
    assert visible_h1.count() == 0
    # comment margin collapses to a thin bar with the count, and stays so after a reload (U.1)
    page.get_by_role("button", name="Hide comments").click()
    bar = page.get_by_role("button", name="Show comments (1 open)")
    bar.wait_for()
    page.reload()
    _settle(page)
    bar = page.get_by_role("button", name="Show comments (1 open)")
    bar.wait_for()
    bar.click()
    page.get_by_role("button", name="Hide comments").wait_for()
    # Edit loads the editor on demand
    page.get_by_role("button", name="Edit", exact=True).click()
    page.wait_for_selector(".cm-editor", timeout=10_000)
    assert [u for u in loaded if "MarkdownEditor" in u or "LiveEditor" in u]


def test_menu_escape_closes_only_the_menu(server, browser):
    page = _page(browser, server)
    slug = server["slug"]
    doc = _api(page, "POST", f"/projects/{slug}/docs", {"title": "Menu doc", "body": "Text."})
    page.goto(f"{BASE}/p/{slug}/docs/{doc['id']}")
    _settle(page)
    trigger = page.get_by_role("button", name="More actions")
    trigger.focus()
    page.keyboard.press("ArrowDown")
    page.locator("[role=menu]").wait_for()
    assert page.evaluate("document.activeElement.getAttribute('role')") == "menuitem"
    page.keyboard.press("ArrowDown")
    assert page.evaluate("document.activeElement.getAttribute('role')") == "menuitem"
    page.keyboard.press("Escape")
    page.locator("[role=menu]").wait_for(state="detached")
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "More actions"


def test_reduced_motion_turns_off_animations(server, browser):
    page = _page(browser, server, reduced_motion="reduce")
    page.goto(f"{BASE}/p/{server['slug']}/docs")
    _settle(page)
    assert page.evaluate("window.matchMedia('(prefers-reduced-motion: reduce)').matches")
    duration = page.evaluate(
        "(() => { const b = document.querySelector('button'); return getComputedStyle(b).transitionDuration; })()"
    )

    def seconds(d: str) -> float:
        d = d.strip()
        return float(d[:-2]) / 1000 if d.endswith("ms") else float(d.rstrip("s") or 0)

    assert all(seconds(d) <= 0.001 for d in duration.split(","))


def test_design_and_bundle_checks_pass_on_the_build():
    node = shutil.which("node")
    if not node:
        pytest.skip("no node")
    if not (DIST / "index.html").exists():
        pytest.skip(f"no built frontend in {DIST}")
    design = subprocess.run(
        [node, str(ROOT / "web/scripts/check-design.mjs")], capture_output=True, text=True
    )
    # font sizes must pass now; raw note colors wait for the pages/ideas swap (see test_design_system)
    assert "below 12 px" not in design.stdout, design.stdout
    bundle = subprocess.run(
        [node, str(ROOT / "web/scripts/check-bundle.mjs"), str(DIST)],
        capture_output=True,
        text=True,
    )
    assert bundle.returncode == 0, bundle.stdout + bundle.stderr
