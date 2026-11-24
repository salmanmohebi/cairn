"""Browser tests for Connections (the List | Graph panel of every item page), opt-in like the
other UI tests:

    npm --prefix web run build
    CAIRN_UI_TESTS=1 uv run pytest tests/test_ui_connections.py

A small project: dataset -> 6 runs (one made by an agent) -> a result that rests on them, an idea
the result tests (negative: "contradicts"), and an open issue on the dataset. The tests drive:
the graph and the list on a result, re-centre and Back, keyboard moves, a cluster, the stance
menu on the idea, the issue page's "What does this break?", the command palette's
"Connections of …", every item type page, and List as the default on a phone.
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
PORT = int(os.environ.get("CAIRN_UI_CONN_PORT", "8993"))
BASE = f"http://127.0.0.1:{PORT}"
PASSWORD = "password123"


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
    project = make_project(owner, slug="conn", name="Connections")
    login(client, owner)
    agent = new_client()
    agent.headers.update(dict(make_agent_token(owner)))
    p = f"/api/projects/{project.slug}"

    ds = client.post(f"{p}/datasets", json={"name": "Household energy", "slug": "household-energy"})
    assert ds.status_code == 201, ds.text
    runs = []
    for i in range(6):
        who = agent if i == 0 else client  # the first run is logged by an agent
        r = who.post(
            f"{p}/runs",
            json={
                "name": f"xgb-{i}",
                "group": "xgb",
                "status": "done",
                "metrics": {"rmse": 0.2 - i / 100},
                "inputs": [{"type": "dataset", "id": ds.json()["id"]}],
            },
        )
        assert r.status_code == 201, r.text
        runs.append(r.json())
    idea = client.post(f"{p}/ideas", json={"title": "Foundation models win on small tables"})
    assert idea.status_code == 201, idea.text
    result = client.post(
        f"{p}/findings",
        json={
            "title": "XGBoost beats the foundation model on wide tables",
            "outcome": "negative",
            "evidence": [{"type": "run", "id": r["id"]} for r in runs]
            + [{"type": "idea", "id": idea.json()["id"]}],
        },
    )
    assert result.status_code == 201, result.text
    issue = client.post(
        f"{p}/issues",
        json={
            "title": "Target encoding fitted before the split",
            "affects": [{"type": "dataset", "id": ds.json()["id"]}],
        },
    )
    assert issue.status_code == 201, issue.text

    # a second idea nobody tested for 20 days: a loose end on Home
    from datetime import timedelta

    from cairn.db import SessionLocal, utcnow
    from cairn.models.ideas import Idea

    old = client.post(f"{p}/ideas", json={"title": "Try a monotone constraint on age"})
    assert old.status_code == 201, old.text
    with SessionLocal() as s:
        row = s.get(Idea, old.json()["id"])
        row.created_at = utcnow() - timedelta(days=20)
        s.commit()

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
            "dataset": ds.json(),
            "runs": runs,
            "idea": idea.json(),
            "result": result.json(),
            "issue": issue.json(),
            "old_idea": old.json(),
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


def _page(browser, server, width: int = 1280, view: str | None = "graph"):
    ctx = browser.new_context(viewport={"width": width, "height": 900})
    page = ctx.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{BASE}/login")
    page.fill("input[type=email]", server["email"])
    page.fill("input[type=password]", PASSWORD)
    page.click("button[type=submit]")
    page.wait_for_url(f"{BASE}/")
    if view:
        page.evaluate(f"localStorage.setItem('cairn-connections-view', '{view}')")
    page.errors = errors  # type: ignore[attr-defined]
    return page


def _settle(page) -> None:
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(300)


def _panel(page, url: str):
    """The Connections section of an item page: open on the page (not inside "Details"); it loads
    when it comes near the screen."""
    page.goto(f"{BASE}{url}")
    _settle(page)
    sec = page.locator("section[aria-label=Connections]")
    sec.wait_for()
    sec.scroll_into_view_if_needed()
    sec.get_by_role("group", name="Show as").wait_for()
    _settle(page)
    return sec


def _click_box(page, loc, modifier: str | None = None) -> None:
    """A real mouse click in the middle of a graph box (scrolled into view first)."""
    loc.evaluate("el => el.scrollIntoView({block: 'center'})")
    page.wait_for_timeout(150)
    bb = loc.bounding_box()
    assert bb, "the box is not on screen"
    if modifier:
        page.keyboard.down(modifier)
    page.mouse.click(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
    if modifier:
        page.keyboard.up(modifier)


def _result_url(server) -> str:
    return f"/p/{server['slug']}/results/{server['result']['id']}"


def test_result_opens_on_how_we_got_here_with_a_cluster(server, browser):
    page = _page(browser, server)
    sec = _panel(page, _result_url(server))
    assert sec.get_by_role("button", name="How we got here", pressed=True).count() == 1
    boxes = sec.locator("[data-conn-ref]")
    boxes.first.wait_for()
    assert boxes.count() >= 2, sec.inner_text()
    # 5 or more runs of the same rel are one cluster box ("5 runs"); it opens a list of them
    cluster = sec.locator("[data-conn-ref^='cluster:']").first
    assert cluster.count() == 1
    _click_box(page, cluster)
    lst = page.get_by_role("dialog", name=re.compile(r"\d+ runs", re.I))
    lst.wait_for()
    assert lst.locator("li").count() >= 5
    assert not page.errors  # type: ignore[attr-defined]


def test_click_recentres_and_back_returns(server, browser):
    page = _page(browser, server)
    sec = _panel(page, f"/p/{server['slug']}/datasets/household-energy")
    sec.locator("[data-conn-ref]").first.wait_for()
    # the dataset opens on "What depends on this"
    assert sec.get_by_role("button", name="What depends on this", pressed=True).count() == 1
    target = sec.locator("[data-conn-ref^='issue:']").first
    if target.count() == 0:
        # a box (not a cluster: a cluster opens the list of its members)
        target = sec.locator(
            "[data-conn-ref]:not([data-conn-ref^='dataset:']):not([data-conn-ref^='cluster:'])"
        ).first
    _click_box(page, target)
    _settle(page)
    assert sec.get_by_role("button", name="Back").count() == 1
    assert sec.locator("[aria-current=location]").count() == 1
    sec.get_by_role("button", name="Back").click()
    _settle(page)
    assert sec.get_by_role("button", name="Back").count() == 0
    # Cmd/Ctrl-click opens the item page
    _click_box(page, sec.locator("[data-conn-ref^='finding:']").first, "ControlOrMeta")
    page.wait_for_url(re.compile(r"/results/"))


def test_keyboard_moves_between_boxes_and_enter_recentres(server, browser):
    page = _page(browser, server)
    sec = _panel(page, _result_url(server))
    sec.locator("[data-conn-ref^='finding:']").first.wait_for()
    sec.locator("[data-conn-ref^='finding:']").first.focus()
    page.keyboard.press("ArrowLeft")
    moved = page.evaluate("document.activeElement.dataset.connRef")
    assert moved and not moved.startswith("finding:")
    page.keyboard.press("ArrowRight")
    assert page.evaluate("document.activeElement.dataset.connRef").startswith("finding:")


def test_list_view_rows_in_trace_mode(server, browser):
    page = _page(browser, server, view="list")
    sec = _panel(page, _result_url(server))
    rows = sec.get_by_role("list", name="How we got here")
    assert rows.count() == 1
    # every run is a row (cluster members are listed one by one)
    body = rows.inner_text()
    for r in server["runs"]:
        assert r["name"] in body
    # an agent-made link names the agent; the cause of a needed re-check is in the row
    assert "claude-code" in body
    assert "Needs a new check: open data issue #" in body
    # stacked rows: nothing scrolls sideways, even at 390 px
    page.set_viewport_size({"width": 390, "height": 844})
    _settle(page)
    assert sec.evaluate("el => el.scrollWidth <= el.clientWidth + 1")


def test_connections_is_open_on_the_page(server, browser):
    page = _page(browser, server)
    page.goto(f"{BASE}/p/{server['slug']}/ideas/{server['idea']['number']}")
    _settle(page)
    # no "Details" click: the section is on the page and shows the stance
    sec = page.locator("section[aria-label=Connections]")
    sec.scroll_into_view_if_needed()
    sec.get_by_role("group", name="Show as").wait_for()
    _settle(page)
    assert "contradicts" in sec.inner_text()
    # the idea's own "Tests and evidence" block shows the stance too (not a bare "evidence")
    assert page.get_by_role("button", name=re.compile("Stance: contradicts")).count() >= 2


def test_stance_menu_works_in_the_graph(server, browser):
    page = _page(browser, server)
    sec = _panel(page, f"/p/{server['slug']}/ideas/{server['idea']['number']}")
    sec.get_by_role("button", name="Graph").click()  # 3 boxes or fewer open on the list
    sec.locator("path[data-conn-stance=opposes]").wait_for(state="attached")
    trig = sec.locator(".react-flow").get_by_role("button", name=re.compile("Stance: contradicts"))
    trig.first.scroll_into_view_if_needed()
    trig.first.click()
    # the menu is above the boxes: a real click reaches it
    page.get_by_role("menuitem", name=re.compile("Informs")).click(timeout=3000)
    _settle(page)
    sec.locator("path[data-conn-stance=informs]").wait_for(state="attached")
    assert not page.errors  # type: ignore[attr-defined]


def test_idea_for_and_against_and_stance_change(server, browser):
    page = _page(browser, server, view="list")
    sec = _panel(page, f"/p/{server['slug']}/ideas/{server['idea']['number']}")
    assert sec.get_by_role("button", name="For and against", pressed=True).count() == 1
    assert "Against (1)" in sec.inner_text()
    trig = sec.get_by_role("button", name=re.compile("Stance: contradicts"))
    trig.first.click()
    page.get_by_role("menuitem", name=re.compile("Supports")).click()
    _settle(page)
    assert "For (1)" in sec.inner_text()
    links = (
        server["client"]
        .get(f"{server['p']}/links", params={"type": "idea", "id": server["idea"]["id"]})
        .json()
    )
    ev = [lk for lk in links["incoming"] if lk["rel"] == "evidence"]
    assert ev and ev[0].get("stance", "supports") == "supports"
    # back to the result's outcome
    sec.get_by_role("button", name=re.compile("Stance: supports")).first.click()
    page.get_by_role("menuitem", name=re.compile("outcome")).click()
    _settle(page)
    assert "Against (1)" in sec.inner_text()


def test_idea_graph_shows_a_red_opposes_edge(server, browser):
    page = _page(browser, server)
    sec = _panel(page, f"/p/{server['slug']}/ideas/{server['idea']['number']}")
    sec.get_by_role("button", name="Graph").click()  # 3 boxes or fewer open on the list
    sec.locator("[data-conn-ref^='finding:']").first.wait_for()
    edge = sec.locator("path[data-conn-stance=opposes]")
    assert edge.count() == 1
    stroke = edge.evaluate("el => getComputedStyle(el).stroke")
    red = page.evaluate(
        "() => { const d = document.createElement('div');"
        " d.style.color = 'var(--g-opposes)'; document.body.append(d);"
        " const c = getComputedStyle(d).color; d.remove(); return c; }"
    )
    assert stroke == red, (stroke, red)
    # not by colour alone: the label says it
    assert "contradicts" in sec.inner_text()
    assert not page.errors  # type: ignore[attr-defined]


def test_issue_what_does_this_break(server, browser):
    page = _page(browser, server)
    page.goto(f"{BASE}/p/{server['slug']}/issues/{server['issue']['number']}")
    _settle(page)
    page.get_by_role("button", name="What does this break?").click()
    dlg = page.get_by_role("dialog", name="What does this break?")
    dlg.wait_for()
    _settle(page)
    assert dlg.get_by_role("button", name="What depends on this", pressed=True).count() == 1
    dlg.locator("[data-conn-ref^='dataset:']").first.wait_for()
    # it reaches the result that rests on the runs, not only the data
    assert dlg.locator("[data-conn-ref^='finding:']").count() >= 1
    page.keyboard.press("Escape")
    assert page.get_by_role("dialog").count() == 0


def test_palette_connections_of_this_item(server, browser):
    page = _page(browser, server)
    page.goto(f"{BASE}{_result_url(server)}")
    _settle(page)
    page.keyboard.press("ControlOrMeta+k")
    page.keyboard.type("connections")
    item = page.get_by_role("option", name=re.compile("Connections of"))
    item.first.wait_for()
    item.first.click()
    page.get_by_role("dialog", name=re.compile("Connections of")).wait_for()


def test_every_item_type_page_has_connections(server, browser):
    s = server["slug"]
    page = _page(browser, server)
    urls = [
        _result_url(server),
        f"/p/{s}/runs/{server['runs'][0]['id']}",
        f"/p/{s}/datasets/household-energy",
        f"/p/{s}/issues/{server['issue']['number']}",
        f"/p/{s}/ideas/{server['idea']['number']}",
    ]
    for lite in ("true", "false"):
        page.evaluate(f"localStorage.setItem('cairn-lite', '{lite}')")
        for view in ("graph", "list"):
            page.evaluate(f"localStorage.setItem('cairn-connections-view', '{view}')")
            for url in urls:
                sec = _panel(page, url)
                assert sec.get_by_role("group", name="Show as").count() == 1, url
    assert not page.errors  # type: ignore[attr-defined]


def test_phone_defaults_to_list(server, browser):
    page = _page(browser, server, width=390, view=None)
    page.evaluate("localStorage.removeItem('cairn-connections-view')")
    sec = _panel(page, _result_url(server))
    assert sec.get_by_role("button", name="List", pressed=True).count() == 1
    assert sec.locator("[data-conn-ref]").count() == 0
    # also when Graph was chosen on a bigger screen: a phone opens on the list
    page.evaluate("localStorage.setItem('cairn-connections-view', 'graph')")
    sec = _panel(page, _result_url(server))
    assert sec.get_by_role("button", name="List", pressed=True).count() == 1


def test_home_loose_ends_ignore_and_undo(server, browser):
    page = _page(browser, server, view=None)
    page.goto(f"{BASE}/p/{server['slug']}")
    _settle(page)
    block = page.locator("section#loose-ends")
    block.wait_for()
    title = server["old_idea"]["title"]
    row = block.locator("li", has_text=title)
    assert row.count() == 1, block.inner_text()
    assert "No run or result after 20 days" in row.inner_text()
    row.get_by_role("button", name="Ignore").click()
    _settle(page)
    assert block.locator("li", has_text=title).count() == 0
    out = server["client"].get(f"{server['p']}/loose-ends").json()
    assert all(i["title"] != title for i in out["items"])
    # Undo brings it back
    page.get_by_role("button", name="Undo").click()
    _settle(page)
    assert page.locator("section#loose-ends li", has_text=title).count() == 1
    assert not page.errors  # type: ignore[attr-defined]
