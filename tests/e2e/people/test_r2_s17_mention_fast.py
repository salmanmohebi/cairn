"""Round 2, scenario 17: the round 1 finding "keys typed right after picking a @mention land in the
wrong place". Here nobody waits after the pick: keys come at once (delay 0) and at a human pace, by
mouse pick and by Enter. The saved comment must read "@<Name> can you check this <run>?" in order,
and the mentioned person gets a bell item."""

from __future__ import annotations

import pytest

from conftest import RUN, add_member, new_project, wait_for, web_login


@pytest.fixture(scope="module")
def setup(people):
    o, bob = people.get("owner"), people.get("bob")
    slug = new_project(o, "r2s17")["slug"]
    add_member(o, slug, bob, "editor")
    return o, bob, slug


@pytest.mark.parametrize("how,delay", [("click", 0), ("click", 30), ("enter", 0)])
def test_r2_s17_keys_right_after_pick(setup, browser, how, delay):
    o, bob, slug = setup
    d = o.post(f"/api/projects/{slug}/docs", {"title": f"Doc {how}{delay} {RUN}", "body": "Text."})
    did = d.get("slug") or d["id"]
    tag = f"{how}{delay}x{RUN}"
    ctx, page = web_login(browser, o.email)
    try:
        page.goto(f"/p/{slug}/docs/{did}")
        page.get_by_role("button", name="Add a comment").click()
        box = page.get_by_role("textbox", name="New comment")
        box.click()
        box.type(f"@{bob.user['name'].split()[0]}")
        lb = page.get_by_role("listbox", name="Mention a member")
        opt = lb.get_by_role("option").filter(has_text=bob.user["name"]).first
        opt.wait_for(timeout=10000)
        if how == "click":
            opt.click()
        else:
            box.press("Enter")
        box.type(f" can you check this {tag}?", delay=delay)  # no wait after the pick
        typed = box.input_value()
        page.get_by_role("button", name="Comment", exact=True).click()
        page.wait_for_timeout(1000)
    finally:
        ctx.close()
    got = wait_for(
        lambda: [
            x
            for x in o.get(
                f"/api/projects/{slug}/comments",
                params={"target_type": "doc", "target_id": d["id"]},
            )["items"]
            if tag in x["body"]
        ],
        what="the comment saved",
    )
    body = got[0]["body"]
    assert body.rstrip().endswith(f"can you check this {tag}?") and body.lstrip().startswith("@"), (
        f"box showed {typed!r}, saved {body!r}"
    )
    assert bob.user["name"].split()[0] in body.split("can you")[0], body
    wait_for(
        lambda: (
            [n for n in bob.notifications() if n.get("reason") == "mention" and tag in str(n)]
            or [
                n
                for n in bob.notifications()
                if n.get("reason") == "mention" and str(d["id"]) in str(n)
            ]
        ),
        what="Bob's mention bell",
    )
