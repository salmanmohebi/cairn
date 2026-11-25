"""Plan section 4 B: daily record (scenarios 7-18), people in the web with their twins
(REST, MCP, CLI, project folder). The (new) parts (`cairn task`, `cairn search`) are not here."""

from __future__ import annotations

import re
import time
from typing import Any

import pytest

from conftest import (
    RUN,
    Api,
    Mcp,
    add_member,
    agent_token,
    cli,
    files_raw,
    new_project,
    person_token,
    wait_for,
    web_login,
)


class Team:
    owner: Api
    bob: Api
    carl: Api
    slug: str
    log_agent: dict[str, Any]
    log_token: str
    full_token: str
    cli_token: str
    log_mcp: Mcp
    full_mcp: Mcp

    def p(self, tail: str = "") -> str:
        return f"/api/projects/{self.slug}{tail}"


@pytest.fixture(scope="module")
def team(people) -> Team:
    t = Team()
    t.owner = people.get("owner")
    t.bob = people.get("bob")
    t.carl = people.get("carl")
    t.slug = new_project(t.owner, "daily")["slug"]
    add_member(t.owner, t.slug, t.bob, "editor")
    add_member(t.owner, t.slug, t.carl, "editor")
    t.log_agent, t.log_token = agent_token(t.owner, "logbot", ["log"], [t.slug])
    _a, t.full_token = agent_token(t.owner, "fullbot", ["read", "write"], [t.slug])
    t.cli_token = person_token(t.owner)
    t.log_mcp = Mcp(t.log_token)
    t.full_mcp = Mcp(t.full_token)
    return t


def unread_titles(api: Api) -> list[str]:
    return [
        f"{n.get('title', '')} | {(n.get('event') or {}).get('summary', '')}"
        for n in api.notifications()
    ]


# --------------------------------------------------------------------------- 7


def test_s07_log_step_in_web_with_inputs_outputs(team, browser):
    ds = team.owner.post(
        team.p("/datasets"), {"name": f"Snow maps {RUN}", "description": "input data"}
    )
    run = team.owner.post(team.p("/runs"), {"name": f"regrid-run-{RUN}", "status": "done"})
    title = f"Regrid snow maps to 1 km {RUN}"
    ctx, page = web_login(browser, team.owner.email)
    try:
        page.goto(f"/p/{team.slug}/steps")
        page.get_by_role("button", name="Log a step").first.click()
        dlg = page.get_by_role("dialog")
        dlg.get_by_label("What did you do?").fill(title)
        dlg.get_by_label("Why?").fill("The model needs a 1 km grid.")
        inp = dlg.get_by_label("Inputs")
        inp.fill("Snow maps")
        dlg.get_by_role("button").filter(has_text=f"Snow maps {RUN}").first.click()
        out = dlg.get_by_label("Outputs")
        out.fill(f"regrid-run-{RUN}")
        dlg.get_by_role("button").filter(has_text=f"regrid-run-{RUN}").first.click()
        dlg.get_by_role("button", name="Log step").click()
        page.wait_for_url(re.compile(r"/steps/[A-Z0-9]+"), timeout=15000)
        step_id = page.url.rstrip("/").split("/")[-1]
        # the Log page (Full row) shows it
        page.goto(f"/p/{team.slug}/timeline")
        page.get_by_text(title).first.wait_for(timeout=10000)
    finally:
        ctx.close()

    step = team.owner.get(team.p(f"/steps/{step_id}"))
    assert [i["id"] for i in step["inputs"]] == [ds["id"]], step["inputs"]
    assert [o["id"] for o in step["outputs"]] == [run["id"]], step["outputs"]
    # REST log
    tl = team.owner.get(team.p("/timeline"), params={"limit": 50})
    assert title in str(tl)
    # the project folder
    path = wait_for(
        lambda: team.owner.get(team.p("/files/entity"), params={"type": "step", "id": step_id}).get(
            "path"
        ),
        what="the step file",
    )
    text = files_raw(team.owner, team.slug, path)
    assert title in text and "1 km grid" in text, text
    assert f"[[snow-maps-{RUN}" in text, text  # the input as a wikilink (derived_from)
    # the output link lives in the run's file (links are kept in their source file)
    run_path = team.owner.get(team.p("/files/entity"), params={"type": "run", "id": run["id"]})[
        "path"
    ]
    run_text = files_raw(team.owner, team.slug, run_path)
    step_file = path.rsplit("/", 1)[-1].removesuffix(".md")
    assert f"[[{step_file}" in run_text, run_text
    # MCP get_entity
    e = team.full_mcp.call("get_entity", project=team.slug, ref=f"step:{step_id}")
    flat = str(e)
    assert title in flat and ds["id"] in flat and run["id"] in flat, flat[:2000]
    # CLI `cairn log`
    out = cli("log", "--limit", "20", token=team.cli_token, project=team.slug).stdout
    assert title in out, out


# --------------------------------------------------------------------------- 8


def test_s08_task_assign_claim_done_and_bell(team, browser):
    title = f"Check the snow mask {RUN}"
    # web: create the task on the board
    ctx, page = web_login(browser, team.owner.email)
    try:
        page.goto(f"/p/{team.slug}/tasks")
        page.get_by_role("button", name="Add a task").first.click()
        page.get_by_label("New task title").fill(title)
        page.keyboard.press("Enter")
        task = wait_for(
            lambda: next(
                (
                    t
                    for t in team.owner.get(team.p("/tasks"), params={"limit": 200})["items"]
                    if t["title"] == title
                ),
                None,
            ),
            what="the task made in the web",
        )
        page.locator("section").get_by_text(title).first.wait_for(timeout=10000)
    finally:
        ctx.close()
    q = team.owner.get(team.p("/tasks"), params={"q": title})["items"]
    assert any(t["id"] == task["id"] for t in q), (
        f"tasks ?q= does not find the task by its exact title: {[t['title'] for t in q]}"
    )
    key = task["number"]
    # assign to Bob -> Bob's bell
    team.owner.patch(team.p(f"/tasks/{key}"), {"assignee_user_id": team.bob.user["id"]})
    wait_for(
        lambda: any(title in x for x in unread_titles(team.bob)),
        what="Bob's bell for the assignment",
    )
    # Bob claims, moves to doing then done
    team.bob.post(team.p(f"/tasks/{key}/claim"), {"start": True})
    t = team.bob.get(team.p(f"/tasks/{key}"))
    assert t["status"] in ("doing", "in_progress"), t["status"]
    team.bob.post(team.p(f"/tasks/{key}/move"), {"status": "done"})
    assert team.bob.get(team.p(f"/tasks/{key}"))["status"] == "done"
    # the task file
    path = team.owner.get(team.p("/files/entity"), params={"type": "task", "id": task["id"]})[
        "path"
    ]
    assert "status: done" in files_raw(team.owner, team.slug, path)

    # MCP twin: create, claim, update to done
    m = team.full_mcp
    created = m.call(
        "create_task", project=team.slug, title=f"Agent task {RUN}", client_key=f"t8-{RUN}"
    )
    ref = str(created.get("number") or created.get("task", {}).get("number") or created.get("id"))
    m.call("claim_task", project=team.slug, task=ref)
    m.call("update_task", project=team.slug, task=ref, status="done", note="finished")
    rows = team.owner.get(team.p("/tasks"), params={"q": f"Agent task {RUN}"})
    rows = rows["items"] if isinstance(rows, dict) else rows
    at = next(x for x in rows if x["title"] == f"Agent task {RUN}")
    assert at["status"] == "done", at
    assert at.get("assignee_agent_id") or at.get("assignee"), at


# --------------------------------------------------------------------------- 9


def test_s09_meeting_action_items_and_open_from_last_time(team, browser):
    notes = (
        "## Notes\nWe looked at the snow mask.\n\n"
        f"## Action items\n- [ ] @{team.bob.user['name']} rerun the baseline {RUN}\n"
        f"- [ ] Write the data card {RUN}\n"
    )
    m1 = team.owner.post(
        team.p("/meetings"), {"title": f"Weekly 1 {RUN}", "notes": notes, "date": "2026-11-17"}
    )
    ex = team.owner.post(team.p(f"/meetings/{m1['id']}/extract"), {})
    flat = str(ex)
    tasks = team.owner.get(team.p("/tasks"), params={"q": RUN, "limit": 100})
    tasks = tasks["items"] if isinstance(tasks, dict) else tasks
    made = [
        t
        for t in tasks
        if f"rerun the baseline {RUN}" in t["title"].lower()
        or f"write the data card {RUN}" in t["title"].lower()
    ]
    assert len(made) == 2, (flat[:1500], [t["title"] for t in tasks])
    # extracting again makes no doubles
    team.owner.post(team.p(f"/meetings/{m1['id']}/extract"), {})
    tasks2 = team.owner.get(team.p("/tasks"), params={"q": RUN, "limit": 100})
    tasks2 = tasks2["items"] if isinstance(tasks2, dict) else tasks2
    assert len([t for t in tasks2 if f"Write the data card {RUN}" in t["title"]]) == 1
    # next meeting in the web: "…" > "New follow-up meeting" on meeting 1
    ctx, page = web_login(browser, team.owner.email)
    try:
        page.goto(f"/p/{team.slug}/meetings/{m1['id']}")
        page.get_by_role("button", name="More actions").first.click()
        page.get_by_role("menuitem", name="New follow-up meeting").click()
        dlg = page.get_by_role("dialog")
        dlg.get_by_label("Date").fill("2026-11-24")
        dlg.get_by_role("button", name=re.compile("^Create|^Start|^Save", re.I)).last.click()
        page.wait_for_url(lambda u: m1["id"] not in u and "/meetings/" in u, timeout=15000)
        page.get_by_text("Open from last time").first.wait_for(timeout=10000)
        page.get_by_text(re.compile(f"write the data card {RUN}", re.I)).first.wait_for(
            timeout=10000
        )
        m2_id = page.url.rstrip("/").split("/")[-1]
    finally:
        ctx.close()
    m2 = team.owner.get(team.p(f"/meetings/{m2_id}"))
    assert m2["follow_up_of_id"] == m1["id"], m2.get("follow_up_of_id")
    # MCP twin: follow_up_of="last" = the newest meeting with the same title
    r = team.full_mcp.call(
        "create_meeting_notes",
        project=team.slug,
        title=m1["title"],
        notes="",
        follow_up_of="last",
        client_key=f"m9-{RUN}",
    )
    assert "Open from last time" in str(r) or r.get("follow_up_of"), str(r)[:1500]
    rest = team.owner.post(
        team.p("/meetings"), {"title": m1["title"], "date": "2026-12-01", "follow_up_of": "last"}
    )
    assert rest["follow_up_of_id"], rest
    assert "Open from last time" in (rest.get("notes") or ""), rest.get("notes")


# --------------------------------------------------------------------------- 10


def test_s10_decisions_person_and_agent_to_approve(team, browser):
    d = team.owner.post(
        team.p("/decisions"),
        {"title": f"Use 1 km grid {RUN}", "decision": "We use 1 km.", "status": "accepted"},
    )
    assert d["status"] == "accepted"
    # a log token may not accept: a clear refusal, then the default (proposed) works
    bad = team.log_mcp.call_raw(
        "record_decision",
        project=team.slug,
        title=f"Drop March data {RUN}",
        decision="March has gaps.",
        status="accepted",
    )
    assert bad.get("isError") and "proposed" in bad["content"][0]["text"], bad
    r = team.log_mcp.call(
        "record_decision",
        project=team.slug,
        title=f"Drop March data {RUN}",
        decision="March has gaps.",
        client_key=f"d10-{RUN}",
    )
    num = r.get("number") or (r.get("decision") or {}).get("number")
    rows = team.owner.get(team.p("/decisions"), params={"q": f"Drop March data {RUN}"})
    rows = rows["items"] if isinstance(rows, dict) else rows
    ad = next(x for x in rows if x["title"] == f"Drop March data {RUN}")
    assert ad["status"] == "proposed", ad
    waiting = team.owner.get(team.p("/waiting"))
    assert f"Drop March data {RUN}" in str(waiting), str(waiting)[:1500]
    # owner accepts from To approve (Home)
    ctx, page = web_login(browser, team.owner.email)
    try:
        page.goto(f"/p/{team.slug}")
        row = (
            page.locator("li, article, div")
            .filter(has_text=f"Drop March data {RUN}")
            .filter(has=page.get_by_role("button", name=re.compile("^Accept", re.I)))
            .last
        )
        row.wait_for(timeout=15000)
        row.get_by_role("button", name=re.compile("^Accept", re.I)).first.click()
        wait_for(
            lambda: team.owner.get(team.p(f"/decisions/{ad['number']}"))["status"] == "accepted",
            what="the decision accepted",
        )
    finally:
        ctx.close()
    assert f"Drop March data {RUN}" not in str(team.owner.get(team.p("/waiting")))
    assert num is None or str(num) == str(ad["number"])


# --------------------------------------------------------------------------- 11 + 12


def _suspect(api: Api, slug: str) -> dict[str, str]:
    return api.get(f"/api/projects/{slug}/suspect")["items"]


def test_s11_s12_data_issue_needs_new_check_and_fix(team, browser):
    o, slug = team.owner, team.slug
    ds = o.post(team.p("/datasets"), {"name": f"Glacier outlines {RUN}"})
    run_a = o.post(
        team.p("/runs"),
        {
            "name": f"glacier-a-{RUN}",
            "status": "done",
            "inputs": [{"type": "dataset", "id": ds["id"]}],
            "metrics": {"rmse": 0.2},
        },
    )
    run_b = o.post(
        team.p("/runs"),
        {
            "name": f"glacier-b-{RUN}",
            "status": "done",
            "inputs": [{"type": "dataset", "id": ds["id"]}],
            "metrics": {"rmse": 0.3},
        },
    )
    res_a = o.post(
        team.p("/findings"),
        {
            "title": f"Glacier model A works {RUN}",
            "body": "rmse 0.2",
            "status": "published",
            "evidence": [{"type": "run", "id": run_a["id"]}],
        },
    )
    res_b = o.post(
        team.p("/findings"),
        {
            "title": f"Glacier model B works {RUN}",
            "body": "rmse 0.3",
            "status": "published",
            "evidence": [{"type": "run", "id": run_b["id"]}],
        },
    )
    # both results checked by Carl before the issue
    for r in (res_a, res_b):
        team.carl.patch(
            team.p(f"/findings/{r['id']}"), {"status": "checked", "check_note": "looked fine"}
        )
    issue = o.post(
        team.p("/issues"),
        {
            "title": f"Outlines shifted by 1 px {RUN}",
            "kind": "data_bug",
            "severity": "high",
            "affects": [{"type": "dataset", "id": ds["id"]}],
        },
    )
    sus = _suspect(o, slug)
    for key in (
        f"run:{run_a['id']}",
        f"run:{run_b['id']}",
        f"finding:{res_a['id']}",
        f"finding:{res_b['id']}",
    ):
        assert key in sus, (key, sus)
        assert f"#{issue['number']}" in sus[key], sus[key]
    # web: the result page shows "Needs a new check" with the cause
    ctx, page = web_login(browser, o.email)
    try:
        page.goto(f"/p/{slug}/results/{res_a['id']}")
        page.get_by_text(re.compile("Needs a new check")).first.wait_for(timeout=10000)
        assert f"#{issue['number']}" in page.inner_text("main") or "data issue" in page.inner_text(
            "main"
        )
    finally:
        ctx.close()
    trust = o.get(team.p(f"/findings/{res_a['id']}"))["trust"]
    assert trust["state"] == "needs_check", trust

    # 12: fix with the fixing step; then rerun A (new run, after the fix) and re-check result A
    fix = o.post(
        team.p("/steps"),
        {
            "title": f"Shift outlines back {RUN}",
            "why": "fix #{}".format(issue["number"]),
            "status": "done",
        },
    )
    o.patch(
        team.p(f"/issues/{issue['number']}"),
        {"status": "fixed", "fixed_by": [{"type": "step", "id": fix["id"]}]},
    )
    time.sleep(1.1)
    run_a2 = o.post(
        team.p("/runs"),
        {
            "name": f"glacier-a2-{RUN}",
            "status": "done",
            "inputs": [{"type": "dataset", "id": ds["id"]}],
            "metrics": {"rmse": 0.21},
        },
    )
    o.patch(
        team.p(f"/findings/{res_a['id']}"),
        {"evidence": [{"type": "run", "id": run_a2["id"]}], "amend_reason": "rerun after the fix"},
    )
    team.carl.patch(
        team.p(f"/findings/{res_a['id']}"),
        {"status": "checked", "check_note": "re-checked after fix"},
    )

    a = o.get(team.p(f"/findings/{res_a['id']}"))
    b = o.get(team.p(f"/findings/{res_b['id']}"))
    assert a["trust"]["state"] == "checked", a["trust"]
    assert b["trust"]["state"] == "needs_check", b["trust"]  # not re-checked: still flagged
    assert "data issue" in b["trust"]["label"], b["trust"]
    # runs: the old run lists the fixed issue (made before the fix), the new one does not
    ra = o.get(team.p(f"/runs/{run_a['id']}"))
    ra2 = o.get(team.p(f"/runs/{run_a2['id']}"))
    assert [i["issue"]["id"] for i in ra.get("fixed_issues", [])] == [issue["id"]], ra.get(
        "fixed_issues"
    )
    assert not ra2.get("fixed_issues") and not ra2.get("open_issues"), ra2
    # the fixing step is linked and not flagged itself
    st = o.get(team.p(f"/steps/{fix['id']}"))
    assert not st.get("fixed_issues"), st.get("fixed_issues")
    iss = o.get(team.p(f"/issues/{issue['number']}"))
    assert fix["id"] in str(iss.get("fixed_by")), iss.get("fixed_by")
    # the old open-issue spread is gone (the issue is not open)
    assert f"run:{run_a['id']}" not in _suspect(o, slug)
    # web: the old run warns "made before ... fixed", the new run does not; result A says Checked
    ctx, page = web_login(browser, o.email)
    try:
        page.goto(f"/p/{slug}/runs/{run_a['id']}")
        page.get_by_text("This run was made before an issue was fixed").first.wait_for(
            timeout=10000
        )
        page.goto(f"/p/{slug}/runs/{run_a2['id']}")
        page.get_by_text(f"glacier-a2-{RUN}").first.wait_for(timeout=10000)
        page.wait_for_timeout(800)
        assert "made before an issue was fixed" not in page.inner_text("main")
        page.goto(f"/p/{slug}/results/{res_a['id']}")
        page.get_by_text(f"Checked by {team.carl.user['name']}").first.wait_for(timeout=10000)
        page.goto(f"/p/{slug}/results/{res_b['id']}")
        page.get_by_text(re.compile("Needs a new check")).first.wait_for(timeout=10000)
    finally:
        ctx.close()
    # MCP twin of the fix
    i2 = team.full_mcp.call(
        "report_issue",
        project=slug,
        title=f"Second bug on outlines {RUN}",
        affects=[f"dataset:{ds['id']}"],
        allow_duplicate=True,
        client_key=f"i12-{RUN}",
    )
    n2 = i2.get("number") or (i2.get("issue") or {}).get("number")
    team.full_mcp.call(
        "update_issue", project=slug, issue=str(n2), status="fixed", fixed_by=[f"step:{fix['id']}"]
    )
    assert o.get(team.p(f"/issues/{n2}"))["status"] == "fixed"


# --------------------------------------------------------------------------- 13


def test_s13_check_flow_and_edit_after_check(team, browser):
    o = team.owner
    run = o.post(
        team.p("/runs"), {"name": f"check-run-{RUN}", "status": "done", "metrics": {"acc": 0.91}}
    )
    res = o.post(
        team.p("/findings"),
        {
            "title": f"Accuracy is 0.91 {RUN}",
            "body": "acc 0.91 on test",
            "status": "published",
            "evidence": [{"type": "run", "id": run["id"]}],
        },
    )
    assert res["trust"]["state"] == "unchecked", res["trust"]
    # author cannot check own result
    r = o.raw(
        "PATCH", team.p(f"/findings/{res['id']}"), json={"status": "checked", "check_note": "self"}
    )
    assert r.status_code in (400, 403, 422), r.text
    o.post(
        team.p(f"/findings/{res['id']}/request-check"),
        {"user_ids": [team.carl.user["id"]], "note": "please"},
    )
    wait_for(
        lambda: any(f"Accuracy is 0.91 {RUN}" in x for x in unread_titles(team.carl)),
        what="Carl's check request",
    )
    # Carl marks it checked in the web
    ctx, page = web_login(browser, team.carl.email)
    try:
        page.goto(f"/p/{team.slug}/results/{res['id']}")
        btn = page.get_by_role("button", name="Check this result")
        if not btn.count():
            page.get_by_role("button", name="More actions").first.click()
            btn = page.get_by_role("menuitem", name="Check this result")
        btn.first.click()
        dlg = page.get_by_role("dialog")
        dlg.get_by_label("Note").fill("Numbers re-read.")
        dlg.get_by_role("button", name="Mark checked").click()
        page.get_by_text(f"Checked by {team.carl.user['name']}").first.wait_for(timeout=10000)
    finally:
        ctx.close()
    f = o.get(team.p(f"/findings/{res['id']}"))
    assert (
        f["trust"]["state"] == "checked"
        and f["trust"]["label"] == f"Checked by {team.carl.user['name']}"
    ), f["trust"]
    # editing the claim after the check
    o.patch(
        team.p(f"/findings/{res['id']}"),
        {"title": f"Accuracy is 0.92 {RUN}", "amend_reason": "typo"},
    )
    f = o.get(team.p(f"/findings/{res['id']}"))
    assert f["trust"]["state"] == "needs_check" and "edited after check" in f["trust"]["label"], f[
        "trust"
    ]
    # MCP twin: get_trust
    tr = team.full_mcp.call("get_trust", project=team.slug, refs=[f"finding:{res['id']}"])
    assert "edited after check" in str(tr), tr
    # an agent cannot mark a result checked (REST with a full agent token)
    r = Api(team.full_token).raw(
        "PATCH",
        team.p(f"/findings/{res['id']}"),
        json={"status": "checked", "check_note": "agent says ok"},
    )
    assert r.status_code in (403, 422) and "agent" in r.text.lower(), r.text


# --------------------------------------------------------------------------- 14


def test_s14_negative_result_found_by_has_this_been_tried(team, browser):
    o = team.owner
    run = o.post(team.p("/runs"), {"name": f"dropout-run-{RUN}", "status": "done"})
    neg = o.post(
        team.p("/findings"),
        {
            "title": f"Dropout 0.5 on the snow encoder did not help {RUN}",
            "body": "No gain; worse by 0.01.",
            "outcome": "negative",
            "status": "published",
            "evidence": [{"type": "run", "id": run["id"]}],
        },
    )
    assert neg["outcome"] == "negative"
    q = "Dropout 0.5 on the snow encoder"
    hits = o.get(team.p("/similar"), params={"title": q, "kind": "step"})
    assert any(h.get("id") == neg["id"] for h in hits), hits
    mc = team.log_mcp.call(
        "similar_items", project=team.slug, title="Try dropout 0.5 on the snow encoder"
    )
    assert neg["id"] in str(mc), mc
    # web: typing a new result title shows "Has this been tried?" with the negative result
    ctx, page = web_login(browser, o.email)
    try:
        page.goto(f"/p/{team.slug}/results")
        page.get_by_role("button", name=re.compile("Share a result|New result", re.I)).first.click()
        page.get_by_role("dialog").get_by_role("textbox").first.fill(
            "Dropout 0.5 on the snow encoder"
        )
        sec = page.get_by_role("region", name="Has this been tried?")
        sec.wait_for(timeout=6000)
        assert "did not help" in sec.inner_text()
    finally:
        ctx.close()


def test_s14_log_step_form_shows_has_this_been_tried(team, browser):
    """The plan: "found by 'Has this been tried?' ... for a near-identical new step"."""
    o = team.owner
    run = o.post(team.p("/runs"), {"name": f"wd-run-{RUN}", "status": "done"})
    o.post(
        team.p("/findings"),
        {
            "title": f"Weight decay 0.1 on the glacier head did not help {RUN}",
            "outcome": "negative",
            "status": "published",
            "evidence": [{"type": "run", "id": run["id"]}],
        },
    )
    ctx, page = web_login(browser, o.email)
    try:
        page.goto(f"/p/{team.slug}/steps")
        page.get_by_role("button", name="Log a step").first.click()
        page.get_by_role("dialog").get_by_label("What did you do?").fill(
            "Weight decay 0.1 on the glacier head"
        )
        page.get_by_role("region", name="Has this been tried?").wait_for(timeout=6000)
    finally:
        ctx.close()


# --------------------------------------------------------------------------- 15


def test_s15_search_finds_body_word_within_a_second(team, browser):
    o = team.owner
    word = f"zyxquartz{RUN}"
    t0 = time.time()
    step = o.post(
        team.p("/steps"),
        {"title": f"Searchable step {RUN}", "why": f"the {word} check", "status": "done"},
    )
    hit = wait_for(
        lambda: [
            h
            for h in o.get(team.p("/search"), params={"q": word})["items"]
            if h.get("id") == step["id"]
        ],
        timeout=1.0,
        interval=0.05,
        what="search hit within 1 s",
    )
    assert time.time() - t0 < 1.5
    mc = team.log_mcp.call("search", query=word, project=team.slug)
    assert step["id"] in str(mc), mc
    g = o.get("/api/search", params={"q": word})
    assert step["id"] in str(g)
    ctx, page = web_login(browser, o.email)
    try:
        page.goto(f"/p/{team.slug}/search?q={word}")
        page.get_by_text(f"Searchable step {RUN}").first.wait_for(timeout=8000)
    finally:
        ctx.close()
    assert hit


# --------------------------------------------------------------------------- 16


def test_s16_connections_trace_and_stance(team, browser):
    o = team.owner
    ds = o.post(team.p("/datasets"), {"name": f"Trace data {RUN}"})
    run = o.post(
        team.p("/runs"),
        {
            "name": f"trace-run-{RUN}",
            "status": "done",
            "inputs": [{"type": "dataset", "id": ds["id"]}],
        },
    )
    idea = o.post(team.p("/ideas"), {"title": f"Bigger encoder helps {RUN}", "body": "maybe"})
    res = o.post(
        team.p("/findings"),
        {
            "title": f"Trace result {RUN}",
            "status": "published",
            "evidence": [{"type": "run", "id": run["id"]}],
        },
    )
    iss = o.post(
        team.p("/issues"),
        {
            "title": f"Trace data has holes {RUN}",
            "kind": "data_bug",
            "affects": [{"type": "dataset", "id": ds["id"]}],
        },
    )
    # stance: the result contradicts the idea
    o.post(
        team.p("/links"),
        {
            "src_type": "finding",
            "src_id": res["id"],
            "rel": "evidence",
            "dst_type": "idea",
            "dst_id": idea["id"],
        },
    )
    tr_mcp = team.full_mcp.call(
        "set_stance",
        project=team.slug,
        stance="opposes",
        src=f"finding:{res['id']}",
        dst=f"idea:{idea['id']}",
    )
    up = o.get(team.p(f"/trace/finding/{res['id']}"), params={"direction": "up"})
    flat = str(up)
    assert run["id"] in flat and ds["id"] in flat, flat[:2000]
    assert str(iss["number"]) in flat or iss["id"] in flat, "open issue not reached in the trace up"
    down = o.get(team.p(f"/trace/dataset/{ds['id']}"), params={"direction": "down"})
    assert res["id"] in str(down) and run["id"] in str(down)
    fa = o.get(team.p("/for-against"), params={"refs": f"idea:{idea['id']}"})
    assert res["id"] in str(fa) and "oppos" in str(fa), fa
    m = team.log_mcp.call("trace", project=team.slug, ref=f"finding:{res['id']}", direction="up")
    assert run["id"] in str(m) and ds["id"] in str(m), str(m)[:1500]
    # web: the Connections panel on the result
    ctx, page = web_login(browser, o.email)
    try:
        page.goto(f"/p/{team.slug}/results/{res['id']}")
        page.get_by_text("How we got here").first.wait_for(timeout=10000)
        main = page.locator("main")
        main.get_by_text(f"trace-run-{RUN}").first.wait_for(timeout=10000)
        main.get_by_text(f"Trace data {RUN}").first.wait_for(timeout=10000)
        page.goto(f"/p/{team.slug}/ideas/{idea['number']}")
        page.get_by_text("For and against").first.wait_for(timeout=10000)
        page.get_by_text(f"Trace result {RUN}").first.wait_for(timeout=10000)
    finally:
        ctx.close()
    assert tr_mcp is not None


# --------------------------------------------------------------------------- 17


def test_s17_mention_bell_and_resolve_clears(team, browser):
    o = team.owner
    d = o.post(team.p("/docs"), {"title": f"Plan doc {RUN}", "body": "Some plan text."})
    did = d.get("slug") or d["id"]
    bob = team.bob
    handle = None
    members = o.get(team.p("/members"))
    members = members.get("items", members) if isinstance(members, dict) else members
    for m in members:
        if m["user"]["id"] == bob.user["id"]:
            handle = m.get("handle")
    # web: comment with @Bob
    ctx, page = web_login(browser, o.email)
    try:
        page.goto(f"/p/{team.slug}/docs/{did}")
        page.get_by_role("button", name="Add a comment").click()
        box = page.get_by_role("textbox", name="New comment")
        box.click()
        box.type(f"@{bob.user['name'].split()[0]}")
        lb = page.get_by_role("listbox", name="Mention a member")
        lb.get_by_role("option").filter(has_text=bob.user["name"]).first.click()
        # human speed: right after picking a mention, keys typed before the next frame land in the
        # wrong place (MentionTextarea sets the caret in requestAnimationFrame); see dbg_s17.py
        page.wait_for_timeout(150)
        box.type(f" can you check this {RUN}?", delay=40)
        page.get_by_role("button", name="Comment", exact=True).click()
        page.wait_for_timeout(1500)
    finally:
        ctx.close()
    comments = wait_for(
        lambda: [
            x
            for x in o.get(
                team.p("/comments"), params={"target_type": "doc", "target_id": d["id"]}
            )["items"]
            if f"check this {RUN}" in x["body"]
        ],
        what="the comment saved",
    )
    c = comments[0]
    assert "@" in c["body"], c["body"]
    note = wait_for(
        lambda: [
            n
            for n in bob.notifications()
            if n.get("reason") == "mention"
            and n.get("read_at") is None
            and n.get("done_at") is None
            and RUN in str(n)
        ],
        what="Bob's mention",
    )
    assert note
    o.post(team.p(f"/comments/{c['id']}/resolve"), {})
    left = [
        n
        for n in bob.notifications()
        if n.get("reason") == "mention"
        and RUN in str(n)
        and n.get("read_at") is None
        and n.get("done_at") is None
    ]
    assert not left, f"mention still open in Bob's bell after the thread was resolved: {left}"


def test_s17_mcp_twin_mention(team):
    """MCP add_comment with @handle notifies; resolve_comment closes the thread."""
    o = team.owner
    d = o.post(team.p("/docs"), {"title": f"Agent doc {RUN}", "body": "text"})
    members = o.get(team.p("/members"))
    members = members.get("items", members) if isinstance(members, dict) else members
    handle = next(m.get("handle") for m in members if m["user"]["id"] == team.carl.user["id"])
    r = team.log_mcp.call(
        "add_comment",
        project=team.slug,
        target=f"doc:{d['id']}",
        body=f"@{handle} please look {RUN}-mcp",
        client_key=f"c17-{RUN}",
    )
    cid = r.get("id") or (r.get("comment") or {}).get("id")
    wait_for(
        lambda: [
            n
            for n in team.carl.notifications()
            if f"{RUN}-mcp" in str(n) and n.get("reason") == "mention"
        ],
        what="Carl's mention from the agent",
    )
    team.full_mcp.call("resolve_comment", project=team.slug, comment_id=cid)
    c = team.owner.get(team.p(f"/comments/{cid}"))
    assert c.get("resolved_at") or c.get("status") == "resolved" or c.get("resolved"), c


# --------------------------------------------------------------------------- 18


def test_s18_undo_last_own_change(team, browser):
    o = team.owner
    t = o.post(team.p("/tasks"), {"title": f"Undo me {RUN}", "status": "todo"})
    ctx, page = web_login(browser, o.email)
    try:
        page.goto(f"/p/{team.slug}/tasks")
        card = page.locator("section", has=page.get_by_text(f"Undo me {RUN}")).first
        page.get_by_role("button", name=f"Move “Undo me {RUN}”").click()
        page.get_by_role("menuitem", name="Done", exact=True).click()
        page.get_by_role("button", name=re.compile("^Undo")).first.wait_for(timeout=5000)
        wait_for(
            lambda: o.get(team.p(f"/tasks/{t['number']}"))["status"] == "done", what="status done"
        )
        page.get_by_role("button", name=re.compile("^Undo")).first.click()
        wait_for(
            lambda: o.get(team.p(f"/tasks/{t['number']}"))["status"] == "todo",
            what="status back to todo",
        )
    finally:
        ctx.close()
    ev = o.get(team.p("/events"), params={"limit": 50})
    ev = ev.get("items", ev) if isinstance(ev, dict) else ev
    mine = [e for e in ev if e.get("entity_id") == t["id"] or t["id"] in str(e.get("payload", ""))]
    kinds = [e.get("kind") for e in mine]
    assert len([k for k in kinds if k and k.startswith("task.")]) >= 3, (
        kinds
    )  # created, moved, moved back
