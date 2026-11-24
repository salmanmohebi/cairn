"""Browser flow tests for the one design (plan section 6). Opt-in, like the other UI tests:

    npm --prefix web run build
    CAIRN_UI_TESTS=1 uv run pytest tests/test_ui_flows.py

They start the app on a free port with a small seeded project and drive it with Playwright:
the Lite/Full sidebar, "+ New" for every type, meeting extract, margin comments, the Data
issue flow, `cairn run` in Experiments, search, notification wording, a share link and the
/steps list at 1280 px.
"""

from __future__ import annotations

import os
import re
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
PORT = int(os.environ.get("CAIRN_UI_FLOWS_PORT", "8909"))
BASE = f"http://127.0.0.1:{PORT}"
PASSWORD = "password123"
NAV = 'aside[aria-label="Project navigation"]'
LITE_ROWS = ["Home", "Ideas", "Tasks", "Meetings", "Decisions", "Data", "Experiments", "Docs"]
FULL_ROWS = [*LITE_ROWS, "Literature", "Submissions", "Log", "Code"]

DOC_BODY = "The snow line moves up in spring.\n\nWe train on the winters of 2015 to 2022.\n"
MEETING_NOTES = """## Action items
- [ ] Lena Example: check the cloud flag

## Decisions
- Use the 1 km grid for all inputs
"""


@pytest.fixture
def server(
    settings, client, new_client, login, make_user, make_project, add_member, make_agent_token
) -> Iterator[dict]:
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
    tom = make_user("tom@example.org", name="Tom Berger", password=PASSWORD)
    project = make_project(owner, slug="flows", name="Flows")
    add_member(project, tom, "editor")
    login(client, owner)
    p = f"/api/projects/{project.slug}"
    doc = client.post(f"{p}/docs", json={"title": "Plan", "body": DOC_BODY})
    assert doc.status_code == 201, doc.text
    meeting = client.post(f"{p}/meetings", json={"title": "Weekly sync", "notes": MEETING_NOTES})
    assert meeting.status_code == 201, meeting.text
    run = client.post(f"{p}/runs", json={"name": "unet", "intent": "Baseline.", "status": "done"})
    assert run.status_code == 201, run.text
    # a result without evidence stays a draft (pro round, trust): give it its run
    result = client.post(
        f"{p}/findings",
        json={
            "title": "RMSE drops by 17%",
            "status": "published",
            "evidence": [{"type": "run", "id": run.json()["id"]}],
        },
    )
    assert result.status_code == 201, result.text
    tom_client = login(new_client(), tom, PASSWORD)
    agent = make_agent_token(owner)

    app = create_app(settings)
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    try:
        yield {
            "slug": project.slug,
            "email": owner.email,
            "client": client,
            "tom": tom_client,
            "doc": doc.json(),
            "meeting": meeting.json(),
            "result": result.json(),
            "agent_token": agent.token,
            "vault": Path(settings.vault_dir),
        }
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


def _page(browser, server, width: int = 1280):
    ctx = browser.new_context(viewport={"width": width, "height": 900})
    page = ctx.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{BASE}/login")
    page.fill("input[type=email]", server["email"])
    page.fill("input[type=password]", PASSWORD)
    page.click("button[type=submit]")
    page.wait_for_url(f"{BASE}/")
    page.errors = errors  # type: ignore[attr-defined]
    return page


def _settle(page) -> None:
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(200)


def _rows(page) -> list[str]:
    texts = page.locator(f"{NAV} nav a").all_inner_texts()
    return [t.strip().split("\n")[0] for t in texts if t.strip() in FULL_ROWS]


def _items(server, path: str) -> list[dict]:
    r = server["client"].get(f"/api/projects/{server['slug']}/{path}")
    assert r.status_code == 200, r.text
    j = r.json()
    return j["items"] if isinstance(j, dict) else j


def _wait_items(server, path: str, ok, timeout: float = 8.0) -> list[dict]:
    """The list once `ok(items)` is true. A click starts a request, and "networkidle" is a
    one-time page event, so poll the API instead of waiting on the page."""
    end = time.monotonic() + timeout
    while True:
        items = _items(server, path)
        if ok(items) or time.monotonic() > end:
            return items
        time.sleep(0.1)


def test_lite_has_8_rows_full_12_and_the_switch_is_only_in_the_sidebar(server, browser):
    page = _page(browser, server)
    page.goto(f"{BASE}/p/{server['slug']}")
    _settle(page)
    assert _rows(page) == LITE_ROWS
    switch = page.locator('button[role="switch"]')
    assert switch.count() == 1
    assert page.locator(f'{NAV} button[role="switch"]').count() == 1
    # not in the account menu
    page.locator("header button[aria-haspopup]").last.click()
    assert page.locator('[role="menu"] button[role="switch"]').count() == 0
    page.keyboard.press("Escape")
    # Full: the same 8 rows, then the 4 Full rows; remembered after a reload
    switch.click()
    _settle(page)
    assert _rows(page) == FULL_ROWS
    page.reload()
    _settle(page)
    assert _rows(page) == FULL_ROWS
    assert page.errors == []


NEW_ITEMS = [
    # (menu item, field label, value, submit button, api list, title key)
    ("Idea", "Idea in one line", "Try a smaller grid", "Add idea", "ideas", "title"),
    ("Question", "Title", "Why is April worse?", "Ask", "threads", "title"),
    ("Task", "Title", "Check the cloud mask", "Create task", "tasks", "title"),
    ("Meeting notes", "Title", "Kick-off", "Create and write notes", "meetings", "title"),
    ("Decision", "Title", "Use daily data", "Record decision", "decisions", "title"),
    ("Dataset", "Name", "Station data", "Add dataset", "datasets", "name"),
    ("Data issue", "Title", "Station 12 has gaps", "Report issue", "issues", "title"),
    # without evidence a new result is saved as a draft (pro round, trust)
    ("Result", "Claim", "Elevation helps a little", "Save draft", "findings", "title"),
    ("Doc", "Title", "Reading list", "Create and edit", "docs", "title"),
]


def test_new_menu_creates_every_type(server, browser):
    page = _page(browser, server)
    home = f"{BASE}/p/{server['slug']}"
    page.goto(home)
    _settle(page)
    page.get_by_role("button", name="New", exact=True).click()
    labels = [t.strip() for t in page.locator('[role="menuitem"]').all_inner_texts()]
    assert labels == [n[0] for n in NEW_ITEMS]
    page.keyboard.press("Escape")
    for item, field, value, submit, path, key in NEW_ITEMS:
        page.goto(home)
        _settle(page)
        page.get_by_role("button", name="New", exact=True).click()
        page.locator('[role="menuitem"]', has_text=item).first.click()
        dialog = page.locator('[role="dialog"]')
        dialog.get_by_label(field, exact=True).fill(value)
        if item == "Question":
            dialog.get_by_label("Message").fill("Clouds?")
        dialog.get_by_role("button", name=submit, exact=True).click()
        items = _wait_items(server, path, lambda xs, k=key, v=value: any(x.get(k) == v for x in xs))
        made = [x for x in items if x.get(key) == value]
        assert len(made) == 1, f"{item}: not created"
        if item == "Result":
            # a person's result is published by default (bug 12), but a claim without evidence
            # stays a draft until it has a run or dataset behind it (pro round, trust)
            assert made[0]["status"] == "draft"
    assert page.errors == []


def test_meeting_extract_makes_items_once(server, browser):
    page = _page(browser, server)
    page.goto(f"{BASE}/p/{server['slug']}/meetings/{server['meeting']['id']}")
    _settle(page)
    tasks0, decisions0 = len(_items(server, "tasks")), len(_items(server, "decisions"))
    page.get_by_role("button", name="Extract tasks and decisions").click()
    dialog = page.get_by_role("dialog")
    # wait until the lines are found: "Create 1 task and 1 decision"
    create = dialog.get_by_role("button", name=re.compile(r"^Create \d"))
    create.wait_for()
    assert "Check the cloud flag" in dialog.inner_text()
    create.click()
    assert len(_wait_items(server, "tasks", lambda xs: len(xs) > tasks0)) == tasks0 + 1
    assert len(_wait_items(server, "decisions", lambda xs: len(xs) > decisions0)) == decisions0 + 1
    page.keyboard.press("Escape")
    # after an extraction "Edit" is the main button; "Extract again" (in "…") finds nothing new
    page.get_by_role("button", name="Edit", exact=True).wait_for()
    page.get_by_role("button", name="More actions").click()
    page.get_by_role("menuitem", name="Extract again").click()
    again = page.get_by_role("dialog").get_by_role(
        "button", name=re.compile("^(Create|Nothing new)")
    )
    again.wait_for()
    assert again.inner_text().startswith("Nothing new") or not again.is_enabled()
    page.keyboard.press("Escape")
    assert len(_items(server, "tasks")) == tasks0 + 1
    assert len(_items(server, "decisions")) == decisions0 + 1


SELECT = """(needle) => {
  const w = document.createTreeWalker(document.querySelector('main'), NodeFilter.SHOW_TEXT);
  let n;
  while ((n = w.nextNode())) {
    const i = n.data.indexOf(needle);
    if (i >= 0) {
      const r = document.createRange(); r.setStart(n, i); r.setEnd(n, i + needle.length);
      const s = getSelection(); s.removeAllRanges(); s.addRange(r);
      document.dispatchEvent(new Event('selectionchange'));
      return true;
    }
  }
  return false;
}"""


def test_margin_comments_anchor_reply_resolve_and_sidecar(server, browser):
    page = _page(browser, server)
    doc = server["doc"]
    page.goto(f"{BASE}/p/{server['slug']}/docs/{doc['id']}")
    _settle(page)
    # a comment on selected text
    assert page.evaluate(SELECT, "snow line moves up")
    page.wait_for_timeout(400)
    page.get_by_role("toolbar", name="Selected text").get_by_role("button", name="Comment").click()
    page.locator("textarea:visible").first.fill("Which years?")
    page.get_by_role("button", name="Comment", exact=True).last.click()
    target = f"comments?target_type=doc&target_id={doc['id']}"
    _wait_items(server, target, lambda xs: any(c["body"] == "Which years?" for c in xs))
    # a comment on the whole page
    page.evaluate("() => getSelection().removeAllRanges()")
    page.locator("aside").get_by_role("button", name="Add a comment").first.click()
    page.locator("textarea:visible").first.fill("Looks good overall")
    page.get_by_role("button", name="Comment", exact=True).last.click()
    comments = _wait_items(
        server, target, lambda xs: any(c["body"] == "Looks good overall" for c in xs)
    )
    anchored = [c for c in comments if c["body"] == "Which years?"]
    assert anchored and (anchored[0].get("anchor") or {}).get("quote") == "snow line moves up"
    assert any(c["body"] == "Looks good overall" for c in comments)
    # reply and resolve the whole-page comment
    card = page.locator("[data-thread]", has_text="Looks good overall").first
    card.click()
    card.get_by_role("button", name="Reply").click()
    page.locator("textarea:visible").last.fill("Thanks")
    card.get_by_role("button", name=re.compile("^(Reply|Send)$")).last.click()
    _wait_items(server, target, lambda xs: any(c["body"] == "Thanks" for c in xs))
    page.locator("[data-thread]", has_text="Looks good overall").first.get_by_role(
        "button", name="Resolve"
    ).click()

    def resolved(xs: list[dict]) -> bool:
        return any(c["body"] == "Looks good overall" and c.get("resolved") for c in xs)

    assert resolved(_wait_items(server, target, resolved))
    page.reload()
    _settle(page)
    assert "Which years?" in page.inner_text("main")
    # the comments are also in a sidecar file next to the doc
    from cairn.vault import flush_commits

    flush_commits()
    sidecars = list((server["vault"]).rglob("*.comments.md"))
    assert any("Which years?" in f.read_text(encoding="utf-8") for f in sidecars)
    assert page.errors == []


def test_data_issue_shows_under_open_issues(server, browser):
    page = _page(browser, server)
    page.goto(f"{BASE}/p/{server['slug']}/datasets")
    _settle(page)
    page.get_by_role("button", name="New", exact=True).click()
    page.locator('[role="menuitem"]', has_text="Issue").first.click()
    dialog = page.locator('[role="dialog"]')
    dialog.get_by_label("Title", exact=True).fill("Snow maps miss March 2019")
    dialog.get_by_role("button", name="Report issue").click()
    _wait_items(
        server, "issues", lambda xs: any(x["title"] == "Snow maps miss March 2019" for x in xs)
    )
    page.goto(f"{BASE}/p/{server['slug']}/datasets")
    _settle(page)
    section = page.locator("main section", has_text="Open issues").first
    assert "Snow maps miss March 2019" in section.inner_text()
    assert page.locator("main a[href$='/locations']").count() == 1


def test_cairn_run_creates_a_run_in_experiments(server, browser, tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from cairn import cli

    monkeypatch.setenv("CAIRN_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setenv("CAIRN_URL", BASE)
    monkeypatch.setenv("CAIRN_TOKEN", server["agent_token"])
    monkeypatch.setenv("CAIRN_PROJECT", server["slug"])
    res = CliRunner().invoke(
        cli.app,
        ["run", "--title", "flow-train", "-m", "check the CLI", "--", "python3", "-c", "print(1)"],
    )
    assert res.exit_code == 0, res.output
    assert "/runs/" in res.output
    page = _page(browser, server)
    page.goto(f"{BASE}/p/{server['slug']}/experiments")
    _settle(page)
    runs = page.locator("main section#runs, main section:has(h2:has-text('Runs'))").first
    assert "flow-train" in runs.inner_text()
    steps = page.locator("main section", has_text="Recent steps").first
    assert "flow-train" in steps.inner_text() or "check the CLI" in steps.inner_text()


def test_search_finds_a_new_item(server, browser):
    server["client"].post(
        f"/api/projects/{server['slug']}/ideas", json={"title": "Glacier albedo feature"}
    )
    page = _page(browser, server)
    page.goto(f"{BASE}/p/{server['slug']}/search?q=albedo")
    _settle(page)
    assert "Glacier albedo feature" in page.inner_text("main")
    chips = page.locator('[aria-label="Filter by type"] button').all_inner_texts()
    for gone in ("Board", "Sticky note", "Chapter"):
        assert gone not in chips


def test_comment_notification_says_result(server, browser):
    r = server["tom"].post(
        f"/api/projects/{server['slug']}/comments",
        json={"target_type": "finding", "target_id": server["result"]["id"], "body": "Nice"},
    )
    assert r.status_code == 201, r.text
    page = _page(browser, server)
    page.goto(f"{BASE}/inbox")
    _settle(page)
    text = page.inner_text("main")
    assert "result" in text.lower() and "finding" not in text.lower()


def test_share_link_works_logged_out(server, browser):
    r = server["client"].post(
        f"/api/projects/{server['slug']}/shares",
        json={"target": {"kind": "entity", "refs": [f"finding:{server['result']['id']}"]}},
    )
    assert r.status_code == 201, r.text
    ctx = browser.new_context(viewport={"width": 390, "height": 844})
    page = ctx.new_page()
    page.goto(f"{BASE}/s/{r.json()['token']}")
    _settle(page)
    text = page.inner_text("body")
    assert "RMSE drops by 17%" in text
    assert "draft" not in text.lower()
    assert page.evaluate("document.documentElement.scrollWidth") <= 390


def test_steps_list_has_no_inner_scroll_at_1280(server, browser):
    c = server["client"]
    for i in range(3):
        c.post(
            f"/api/projects/{server['slug']}/steps",
            json={"title": f"Step {i} with a long title to check the width", "status": "done"},
        )
    page = _page(browser, server)
    page.goto(f"{BASE}/p/{server['slug']}/steps")
    _settle(page)
    inner = page.evaluate(
        """() => [...document.querySelectorAll('main *')].filter(e => {
            const s = getComputedStyle(e);
            return /(auto|scroll)/.test(s.overflowX) && e.scrollWidth > e.clientWidth + 1;
        }).length"""
    )
    assert inner == 0
    assert page.evaluate("document.documentElement.scrollWidth") <= 1280
