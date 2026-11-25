"""Plan section 4 A, scenario 2 in the web: a brand-new person on an empty account makes the example
project from the first screen (Projects, empty state) and from New project, and lands in it."""

from __future__ import annotations

import re

from conftest import web_login


def _lands_in_example(page, api) -> str:  # noqa: ANN001
    page.wait_for_url(re.compile(r"/p/[^/]+"), timeout=30000)
    slug = page.url.split("/p/")[1].split("/")[0].split("?")[0]
    page.get_by_role("navigation", name="Project").wait_for(timeout=15000)
    assert api.get(f"/api/projects/{slug}")["my_role"] == "owner"
    assert api.get(f"/api/projects/{slug}/runs")["total"] > 0
    return slug


def test_s02_new_project_page_example_opens_it(people, browser):
    newbie = people.get("fresh2")
    ctx, page = web_login(browser, newbie.email)
    try:
        page.goto("/new")
        page.get_by_role("button", name="Start from the example project").click()
        _lands_in_example(page, newbie)
    finally:
        ctx.close()


def test_s02_first_screen_example_link_opens_it(people, browser):
    """Projects page, no projects yet: "Or look around in a fictional example project first."."""
    newbie = people.get("fresh")
    ctx, page = web_login(browser, newbie.email)
    try:
        page.goto("/")
        btn = page.get_by_role("button", name=re.compile("example project", re.I))
        btn.first.click()
        try:
            _lands_in_example(page, newbie)
        except Exception as e:  # noqa: BLE001
            made = newbie.get("/api/projects", params={"scope": "mine"})
            raise AssertionError(
                f"stayed on {page.url} (project made: {bool(made)}): {e}"
            ) from None
    finally:
        ctx.close()
