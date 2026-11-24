"""Browser tests for the pro round (opt-in, like the other UI tests):

    npm --prefix web run build
    CAIRN_UI_TESTS=1 uv run pytest tests/test_ui_pro.py

They start the app on a free port with a small seeded project and drive it with Playwright:
compare runs, Doing now, accept a proposal in "Waiting for you", Inbox Done and Snooze, a
follow-up meeting, live numbers in a doc, and the trust chip after an edit ("Needs a new check").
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
PORT = int(os.environ.get("CAIRN_UI_PRO_PORT", "8919"))
BASE = f"http://127.0.0.1:{PORT}"
PASSWORD = "password123"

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
    project = make_project(owner, slug="pro", name="Pro")
    add_member(project, tom, "editor")
    login(client, owner)
    tom_client = login(new_client(), tom, PASSWORD)
    agent = make_agent_token(owner)
    p = f"/api/projects/{project.slug}"
    ds = client.post(f"{p}/datasets", json={"name": "Tiles", "slug": "tiles", "version": "v1"})
    assert ds.status_code == 201, ds.text
    runs = []
    for name, rmse in (("unet-a", 0.212), ("unet-b", 0.181)):
        r = client.post(
            f"{p}/runs",
            json={
                "name": name,
                "group": "unet",
                "intent": "Compare the two models.",
                "status": "done",
                "metrics": {"val_rmse": rmse},
                "config": {"lr": 0.001 if name == "unet-a" else 0.002},
                "inputs": [{"type": "dataset", "id": ds.json()["id"]}],
            },
        )
        assert r.status_code == 201, r.text
        runs.append(r.json())
    meeting = client.post(f"{p}/meetings", json={"title": "Weekly sync", "notes": MEETING_NOTES})
    assert meeting.status_code == 201, meeting.text
    assert client.post(f"{p}/meetings/{meeting.json()['id']}/extract").status_code < 300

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
            "p": p,
            "email": owner.email,
            "client": client,
            "tom": tom_client,
            "agent": agent,
            "new_client": new_client,
            "runs": runs,
            "dataset": ds.json(),
            "meeting": meeting.json(),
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


def _as_agent(server):
    c = server["new_client"]()
    c.headers.update(dict(server["agent"]))
    return c


def _poll(fn, ok, timeout: float = 8.0):
    end = time.monotonic() + timeout
    while True:
        value = fn()
        if ok(value) or time.monotonic() > end:
            return value
        time.sleep(0.1)


def test_compare_two_runs_from_experiments(server, browser):
    page = _page(browser, server)
    page.goto(f"{BASE}/p/{server['slug']}/experiments")
    _settle(page)
    for r in server["runs"]:
        page.get_by_label(f"Pick {r['name']} to compare").check()
    page.get_by_role("region", name="Runs to compare").get_by_role("button", name="Compare").click()
    page.wait_for_url("**/experiments/compare?**")
    _settle(page)
    body = page.locator("main").inner_text()
    assert "unet-a" in body and "unet-b" in body
    assert "val_rmse" in body
    assert page.errors == []


def test_doing_now_on_home_shows_an_agent_step(server, browser):
    bot = _as_agent(server)
    r = bot.post(
        f"{server['p']}/steps/start",
        json={"title": "Re-cut tiles with cloudy pixels as missing", "why": "Fixes the cloud bug."},
    )
    assert r.status_code == 201, r.text
    page = _page(browser, server)
    page.goto(f"{BASE}/p/{server['slug']}")
    _settle(page)
    section = page.locator('section[aria-labelledby="doing-now"]')
    assert section.count() == 1
    text = section.inner_text()
    assert "Re-cut tiles with cloudy pixels as missing" in text
    assert "claude-code" in text
    assert page.errors == []


def test_waiting_for_you_accept_a_proposed_decision(server, browser):
    bot = _as_agent(server)
    d = bot.post(
        f"{server['p']}/decisions",
        json={
            "title": "Drop 2015 from training",
            "decision": "Train on 2016-2020.",
            "status": "proposed",
        },
    )
    assert d.status_code == 201, d.text
    page = _page(browser, server)
    page.goto(f"{BASE}/p/{server['slug']}")
    _settle(page)
    page.get_by_role("button", name="Accept: Drop 2015 from training").click()
    got = _poll(
        lambda: server["client"].get(f"{server['p']}/decisions/{d.json()['number']}").json(),
        lambda j: j.get("status") == "accepted",
    )
    assert got["status"] == "accepted"
    assert page.errors == []


def test_inbox_done_and_snooze(server, browser):
    p = server["p"]
    task = server["client"].post(f"{p}/tasks", json={"title": "Check the cloud mask"}).json()
    for text in ("@lena can you look at this?", "@lena one more thing"):
        r = server["tom"].post(
            f"{p}/comments", json={"target_type": "task", "target_id": task["id"], "body": text}
        )
        assert r.status_code == 201, r.text
    page = _page(browser, server)
    page.goto(f"{BASE}/inbox")
    _settle(page)
    rows = page.locator("[data-inbox-id]")
    assert rows.count() >= 2
    first_id = rows.first.get_attribute("data-inbox-id")
    rows.first.hover()
    rows.first.get_by_role("button", name="Done (E)").click()
    page.get_by_text("Done", exact=True).first.wait_for()
    done = _poll(
        lambda: server["client"].get("/api/notifications", params={"view": "done"}).json(),
        lambda j: any(n["id"] == first_id for n in j["items"]),
    )
    assert any(n["id"] == first_id for n in done["items"])
    _settle(page)
    row = page.locator("[data-inbox-id]").first
    second_id = row.get_attribute("data-inbox-id")
    row.hover()
    row.get_by_role("button", name="Snooze (H)").click()
    page.get_by_role("menuitem", name="Tomorrow").click()
    snoozed = _poll(
        lambda: server["client"].get("/api/notifications", params={"view": "snoozed"}).json(),
        lambda j: any(n["id"] == second_id for n in j["items"]),
    )
    assert any(n["id"] == second_id for n in snoozed["items"])
    assert page.errors == []


def test_follow_up_meeting_starts_with_open_items(server, browser):
    page = _page(browser, server)
    page.goto(f"{BASE}/p/{server['slug']}/meetings/{server['meeting']['id']}")
    _settle(page)
    page.get_by_role("button", name="More actions").click()
    page.get_by_role("menuitem", name="New follow-up meeting").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("button", name="Create and write notes").click()
    page.wait_for_url("**/meetings/*?edit=1")
    new_id = page.url.split("/meetings/")[1].split("?")[0]
    assert new_id != server["meeting"]["id"]
    m = server["client"].get(f"{server['p']}/meetings/{new_id}").json()
    assert "Open from last time" in m["notes"]
    assert "check the cloud flag" in m["notes"].lower()
    assert page.errors == []


def test_live_numbers_in_a_doc(server, browser):
    a, b = server["runs"]
    body = (
        "# Results\n\n"
        f"The best RMSE is [[run:{b['id']}#val_rmse]].\n\n"
        f"```cairn-runs\nruns: {a['id']}, {b['id']}\nmetric: val_rmse\n```\n"
    )
    doc = server["client"].post(f"{server['p']}/docs", json={"title": "Results", "body": body})
    assert doc.status_code == 201, doc.text
    page = _page(browser, server)
    page.goto(f"{BASE}/p/{server['slug']}/docs/{doc.json()['slug']}")
    _settle(page)
    live = page.locator(".docview-live")
    live.first.wait_for(timeout=8000)
    text = page.locator("main").inner_text()
    assert "0.181" in text
    assert "unet-a" in text and "unet-b" in text
    assert page.errors == []


def test_trust_chip_says_needs_a_new_check_after_an_edit(server, browser):
    p = server["p"]
    run = server["runs"][1]
    f = server["client"].post(
        f"{p}/findings",
        json={
            "title": "The new model lowers the RMSE",
            "status": "published",
            "evidence": [{"type": "run", "id": run["id"]}],
        },
    )
    assert f.status_code == 201, f.text
    fid = f.json()["id"]
    r = server["tom"].patch(
        f"{p}/findings/{fid}",
        json={"status": "checked", "check_note": "Reran it.", "check_items": ["numbers"]},
    )
    assert r.status_code == 200, r.text
    page = _page(browser, server)
    page.goto(f"{BASE}/p/{server['slug']}/results/{fid}")
    _settle(page)
    assert page.locator('[data-trust="checked"]').count() >= 1
    r = server["client"].patch(f"{p}/findings/{fid}", json={"body": "The gain is smaller in June."})
    assert r.status_code == 200, r.text
    page.reload()
    _settle(page)
    chip = page.locator('[data-trust="needs_check"]').first
    chip.wait_for()
    assert "Needs a new check" in chip.inner_text()
    assert page.errors == []
