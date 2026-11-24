"""Pro round, lane 3: Doing now, Waiting for you (D1), Inbox Done/Snooze/Save (M7), e-mail
(M6), Since your last visit (P2), record health (P3) and day one (P1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from cairn.api import home as home_api
from cairn.db import utcnow
from cairn.models.core import Notification, NotifyPrefs


@pytest.fixture(autouse=True)
def _fresh_visits():
    home_api._VISIT_START.clear()


def _api(client, method, path, json=None, headers=None, status=None):
    r = client.request(method, path, json=json, headers=headers or {})
    if status is not None:
        assert r.status_code == status, r.text
    else:
        assert r.status_code < 400, r.text
    return r.json() if r.content else None


@pytest.fixture
def team(client, make_user, make_project, add_member, login, make_agent_token):
    """Owner Ana (logged in on `client`), editor Tom, Ana's agent (full token)."""
    ana = make_user("ana@example.org", "Ana Arts")
    tom = make_user("tom@example.org", "Tom Berg")
    p = make_project(ana, slug="river")
    add_member(p, tom, "editor")
    login(client, ana)
    bot = make_agent_token(ana, scopes=("read", "write"))
    return {"ana": ana, "tom": tom, "p": p, "bot": bot, "slug": p.slug}


def P(slug, path=""):
    return f"/api/projects/{slug}{path}"


# --------------------------------------------------------------------------- doing now


def test_doing_now_shows_running_steps_runs_tasks_and_agent_state(client, team):
    slug, bot = team["slug"], team["bot"]
    _api(
        client,
        "POST",
        P(slug, "/steps"),
        {"title": "Train the LSTM", "status": "running", "stage": "train"},
        bot,
    )
    _api(client, "POST", P(slug, "/runs"), {"name": "lstm-big", "status": "running"})
    task = _api(
        client,
        "POST",
        P(slug, "/tasks"),
        {"title": "Fix the units", "status": "doing", "assignee_agent_id": bot.agent_id},
    )
    _api(client, "POST", P(slug, "/tasks"), {"title": "Nobody on it", "status": "doing"})
    out = _api(client, "GET", P(slug, "/doing"))
    kinds = {r["kind"]: r for r in out["items"]}
    assert set(kinds) >= {"step", "run", "task"}
    assert kinds["step"]["who"]["agent"]["name"] == "claude-code"
    assert kinds["step"]["who"]["user"]["name"] == "Ana Arts"
    assert kinds["task"]["state"] == "working"
    assert all(r["what"] != "Nobody on it" for r in out["items"])
    assert out["task_states"][task["id"]]["label"] == "Agent working"

    # the agent says it waits for its person: state + a notification for Ana
    st = _api(
        client,
        "POST",
        P(slug, f"/task-agent-state/{task['number']}"),
        {"state": "waiting", "note": "Which units?"},
        bot,
    )
    assert st["state"] == "waiting" and st["note"] == "Which units?"
    notes = _api(client, "GET", "/api/notifications?view=needs")
    assert any(n["event"]["kind"] == "task.agent_state" for n in notes["items"])
    out = _api(client, "GET", P(slug, "/doing"))
    assert next(r for r in out["items"] if r["kind"] == "task")["state"] == "waiting"
    # bad state
    _api(
        client,
        "POST",
        P(slug, f"/task-agent-state/{task['number']}"),
        {"state": "sleeping"},
        bot,
        status=422,
    )


def test_doing_now_agent_session_and_empty(client, team):
    slug, bot = team["slug"], team["bot"]
    assert _api(client, "GET", P(slug, "/doing"))["items"] == []
    _api(client, "POST", P(slug, "/ideas"), {"title": "Try snow melt"}, bot)
    rows = _api(client, "GET", P(slug, "/doing"))["items"]
    assert [r["kind"] for r in rows] == ["session"]
    assert "snow melt" in rows[0]["what"]
    # Home has the same list
    summary = _api(client, "GET", P(slug, "/home-summary"))
    assert summary["doing_now"]["total"] == 1


# --------------------------------------------------------------------------- waiting for you (D1)


def test_waiting_for_you_accept_decline_and_agents_cannot(client, team, new_client, login):
    slug, bot = team["slug"], team["bot"]
    dec = _api(
        client,
        "POST",
        P(slug, "/decisions"),
        {"title": "Drop gappy stations", "decision": "Drop them.", "status": "proposed"},
        bot,
    )
    run = _api(client, "POST", P(slug, "/runs"), {"name": "flood-run"}, bot)
    draft = _api(
        client,
        "POST",
        P(slug, "/findings"),
        {"title": "Floods come late", "status": "draft", "evidence": [f"run:{run['id']}"]},
        bot,
    )
    w = _api(client, "GET", P(slug, "/waiting"))
    kinds = {i["kind"]: i for i in w["items"]}
    assert set(kinds) == {"decision", "result"}
    assert [a["key"] for a in kinds["result"]["actions"]] == ["share", "discard"]
    # Home: max 5 + total
    assert _api(client, "GET", P(slug, "/home-summary"))["waiting"]["total"] == 2
    # Inbox count and the cross-project list
    assert _api(client, "GET", "/api/notifications/counts")["to_approve"] == 2
    assert _api(client, "GET", "/api/waiting")["total"] == 2

    # an agent cannot accept
    r = client.post(
        P(slug, "/waiting/act"),
        json={"ref": f"decision:{dec['id']}", "action": "accept"},
        headers=bot,
    )
    assert r.status_code == 403
    _api(
        client,
        "POST",
        P(slug, "/waiting/act"),
        {"ref": f"decision:{dec['id']}", "action": "accept"},
    )
    assert _api(client, "GET", P(slug, f"/decisions/{dec['number']}"))["status"] == "accepted"
    _api(
        client,
        "POST",
        P(slug, "/waiting/act"),
        {"ref": f"finding:{draft['id']}", "action": "discard"},
    )
    assert _api(client, "GET", P(slug, f"/findings/{draft['id']}"))["status"] == "retracted"
    assert _api(client, "GET", P(slug, "/waiting"))["total"] == 0
    # gone: 404
    _api(
        client,
        "POST",
        P(slug, "/waiting/act"),
        {"ref": f"decision:{dec['id']}", "action": "accept"},
        status=404,
    )

    # Tom (editor) sees the agent's proposed decisions too, but not Ana's draft results
    d2 = _api(
        client, "POST", P(slug, "/decisions"), {"title": "Use NSE", "status": "proposed"}, bot
    )
    _api(client, "POST", P(slug, "/findings"), {"title": "Another draft", "status": "draft"}, bot)
    tom = login(new_client(), team["tom"])
    refs = {i["ref"] for i in _api(tom, "GET", P(slug, "/waiting"))["items"]}
    assert refs == {f"decision:{d2['id']}"}

    # briefing data: what happened to the agent's proposals
    from cairn.db import session_scope
    from cairn.models.core import Project
    from cairn.waiting import outcomes

    with session_scope() as db:
        p = db.scalar(select(Project).where(Project.slug == slug))
        got = {o.ref.split(":")[0]: o.outcome for o in outcomes(db, p, bot.agent_id)}
    assert got == {"decision": "accepted", "finding": "discarded"}


def test_waiting_suggested_edit_on_my_text(client, team):
    slug, bot = team["slug"], team["bot"]
    dec = _api(
        client,
        "POST",
        P(slug, "/decisions"),
        {"title": "Score with NSE", "decision": "Use NSE on 2024.", "status": "accepted"},
    )
    _api(
        client,
        "POST",
        P(slug, "/comments"),
        {
            "target_type": "decision",
            "target_id": dec["id"],
            "body": "Typo?",
            "anchor": {"quote": "NSE on 2024", "field": "decision"},
            "suggestion": "NSE on 2024 (test year)",
        },
        bot,
    )
    items = _api(client, "GET", P(slug, "/waiting"))["items"]
    assert [i["kind"] for i in items] == ["edit"]
    _api(client, "POST", P(slug, "/waiting/act"), {"ref": items[0]["ref"], "action": "decline"})
    assert _api(client, "GET", P(slug, "/waiting"))["total"] == 0


# --------------------------------------------------------------------------- inbox (M7)


def _make_notifications(client, team, new_client, login):
    """Tom mentions Ana twice and Ana follows the project (one follow notification)."""
    slug = team["slug"]
    _api(client, "POST", P(slug, "/follows"), {})
    tom = login(new_client(), team["tom"])
    _api(tom, "POST", P(slug, "/ideas"), {"title": "Idea A", "body": "@Ana Arts look"})
    _api(tom, "POST", P(slug, "/ideas"), {"title": "Idea B", "body": "@Ana Arts and this"})
    _api(tom, "POST", P(slug, "/tasks"), {"title": "Plain task"})
    return tom


def test_inbox_tabs_done_snooze_save(client, team, new_client, login, db):
    _make_notifications(client, team, new_client, login)
    needs = _api(client, "GET", "/api/notifications?view=needs")["items"]
    other = _api(client, "GET", "/api/notifications?view=other")["items"]
    assert len(needs) == 2 and all(n["needs_you"] for n in needs)
    assert len(other) >= 1 and not any(n["needs_you"] for n in other)
    counts = _api(client, "GET", "/api/notifications/counts")
    assert counts["needs"] == 2 and counts["other"] >= 1 and counts["saved"] == 0
    total_unread = _api(client, "GET", "/api/notifications/unread_count")["count"]

    a, b = needs
    # Done (E): leaves the tab, is read; Undo brings it back
    done = _api(client, "POST", f"/api/notifications/{a['id']}/done", {"done": True})
    assert done["done_at"] and done["read_at"]
    assert [n["id"] for n in _api(client, "GET", "/api/notifications?view=needs")["items"]] == [
        b["id"]
    ]
    assert [n["id"] for n in _api(client, "GET", "/api/notifications?view=done")["items"]] == [
        a["id"]
    ]
    assert _api(client, "GET", "/api/notifications/unread_count")["count"] == total_unread - 1
    _api(client, "POST", f"/api/notifications/{a['id']}/done", {"done": False})
    assert len(_api(client, "GET", "/api/notifications?view=needs")["items"]) == 2

    # Save (S)
    _api(client, "POST", f"/api/notifications/{a['id']}/save", {"saved": True})
    assert [n["id"] for n in _api(client, "GET", "/api/notifications?view=saved")["items"]] == [
        a["id"]
    ]
    _api(client, "POST", f"/api/notifications/{a['id']}/save", {"saved": False})
    assert _api(client, "GET", "/api/notifications?view=saved")["items"] == []

    # Snooze (H): read first, then snooze -> hidden; when the time passes it is back, unread
    _api(client, "POST", f"/api/notifications/{b['id']}/read")
    s = _api(client, "POST", f"/api/notifications/{b['id']}/snooze", {"preset": "tomorrow"})
    assert s["snooze_until"] and s["read_at"] is None
    assert s["snooze_until"] > utcnow().isoformat()
    assert b["id"] not in [
        n["id"] for n in _api(client, "GET", "/api/notifications?view=needs")["items"]
    ]
    assert [n["id"] for n in _api(client, "GET", "/api/notifications?view=snoozed")["items"]] == [
        b["id"]
    ]
    row = db.get(Notification, b["id"])
    row.snooze_until = utcnow() - timedelta(minutes=1)
    db.commit()
    back = next(
        n
        for n in _api(client, "GET", "/api/notifications?view=needs")["items"]
        if n["id"] == b["id"]
    )
    assert back["read_at"] is None
    # a time in the past is refused; no preset and no time = wake up now
    _api(
        client,
        "POST",
        f"/api/notifications/{b['id']}/snooze",
        {"until": "2001-01-01T00:00:00Z"},
        status=422,
    )
    assert _api(client, "POST", f"/api/notifications/{b['id']}/snooze", {})["snooze_until"] is None
    # someone else's notification: 404
    _api(client, "POST", "/api/notifications/nope/done", {}, status=404)


def test_snooze_presets():
    from cairn.api.social import snooze_time

    now = datetime(2026, 11, 24, 15, 0, tzinfo=UTC)  # a Tuesday
    assert snooze_time("later_today", now, UTC) == now + timedelta(hours=3)
    assert snooze_time("tomorrow", now, UTC) == datetime(2026, 11, 25, 8, 0, tzinfo=UTC)
    assert snooze_time("next_week", now, UTC) == datetime(2026, 11, 30, 8, 0, tzinfo=UTC)


# --------------------------------------------------------------------------- runs reach the bell


def test_failed_run_notifies_its_person_also_when_they_ran_it(client, team):
    slug, bot = team["slug"], team["bot"]
    mine = _api(client, "POST", P(slug, "/runs"), {"name": "by-me", "status": "running"})
    _api(client, "PATCH", P(slug, f"/runs/{mine['id']}"), {"status": "failed"})
    agents = _api(client, "POST", P(slug, "/runs"), {"name": "by-agent", "status": "running"}, bot)
    _api(client, "PATCH", P(slug, f"/runs/{agents['id']}"), {"status": "failed"}, bot)
    ok = _api(client, "POST", P(slug, "/runs"), {"name": "fine", "status": "running"})
    _api(client, "PATCH", P(slug, f"/runs/{ok['id']}"), {"status": "done"})
    runs = [
        n
        for n in _api(client, "GET", "/api/notifications?view=needs")["items"]
        if n["reason"] == "run"
    ]
    assert sorted(n["title"] for n in runs) == ["by-agent", "by-me"]
    # Home "For you" lists them
    assert _api(client, "GET", P(slug, "/home-summary"))["needs_you"]["runs_total"] == 2


# --------------------------------------------------------------------------- e-mail (M6)


def test_email_prefs_default_and_change(client, team, settings):
    out = _api(client, "GET", "/api/notifications/email")
    assert out == {"mode": "daily", "is_default": True, "available": False}
    out = _api(client, "PUT", "/api/notifications/email", {"mode": "now"})
    assert out["mode"] == "now" and out["is_default"] is False
    _api(client, "PUT", "/api/notifications/email", {"mode": "weekly"}, status=422)
    # agents cannot change it
    r = client.put("/api/notifications/email", json={"mode": "off"}, headers=team["bot"])
    assert r.status_code == 403


def test_email_send_due_now_and_daily(client, team, new_client, login, db):
    from cairn import mail

    _make_notifications(client, team, new_client, login)
    sent: list[tuple[str, str, str]] = []

    def fake(to, subject, text):
        sent.append((to, subject, text))

    ana = team["ana"]
    # Right away: in work hours, after the delay; read items are skipped; never twice
    _api(client, "PUT", "/api/notifications/email", {"mode": "now"})
    needs = _api(client, "GET", "/api/notifications?view=needs")["items"]
    _api(client, "POST", f"/api/notifications/{needs[0]['id']}/read")
    noon = datetime.now(UTC).replace(hour=12, minute=0) + timedelta(days=1)
    assert mail.send_due(now=noon, send=fake) == 1
    to, subject, text = sent[-1]
    assert to == ana.email and "Mentioned you" in text and "/inbox" in text
    assert "Idea B" in text or "Idea A" in text
    assert mail.send_due(now=noon, send=fake) == 0  # not twice
    # outside work hours nothing goes out
    db.rollback()  # a fresh snapshot (send_due wrote in its own session)
    for n in db.scalars(select(Notification).where(Notification.user_id == ana.id)):
        n.emailed_at = None
    db.commit()
    night = noon.replace(hour=23)
    assert mail.send_due(now=night, send=fake) == 0

    # Daily: one e-mail a day after 08:00
    _api(client, "PUT", "/api/notifications/email", {"mode": "daily"})
    sent.clear()
    assert mail.send_due(now=noon.replace(hour=7), send=fake) == 0
    assert mail.send_due(now=noon, send=fake) == 1
    assert "Still unread" in sent[-1][2]
    db.rollback()
    assert db.scalar(select(NotifyPrefs).where(NotifyPrefs.user_id == ana.id)).last_digest_at
    # Off: nothing
    _api(client, "PUT", "/api/notifications/email", {"mode": "off"})
    db.rollback()
    for n in db.scalars(select(Notification).where(Notification.user_id == ana.id)):
        n.emailed_at = None
    db.commit()
    assert mail.send_due(now=noon + timedelta(days=1), send=fake) == 0


def test_email_default_off_for_guests(db, make_user, make_project, add_member):
    from cairn.mail import email_mode

    owner = make_user("o@example.org")
    g = make_user("g@example.org")
    p = make_project(owner)
    add_member(p, g, "guest")
    assert email_mode(db, g.id) == ("off", True)
    assert email_mode(db, owner.id) == ("daily", True)


# --------------------------------------------------------------------------- since your last visit (P2)


def test_since_your_last_visit_summary_and_mark_all_seen(client, team, new_client, login, db):
    from cairn.models.core import Membership

    slug = team["slug"]
    ds = _api(client, "POST", P(slug, "/datasets"), {"name": "Gauges", "slug": "gauges"})
    _api(
        client,
        "POST",
        P(slug, "/runs"),
        {"name": "r1", "inputs": [{"type": "dataset", "id": ds["id"]}]},
    )
    _api(client, "POST", P(slug, "/home-summary/seen"))
    m = db.scalar(select(Membership).where(Membership.user_id == team["ana"].id))
    m.last_seen_at = utcnow() - timedelta(hours=2)
    db.commit()
    home_api._VISIT_START.clear()
    tom = login(new_client(), team["tom"])
    _api(tom, "POST", P(slug, "/findings"), {"title": "NSE 0.6", "status": "published"})
    _api(tom, "POST", P(slug, "/decisions"), {"title": "Use NSE", "status": "accepted"})
    _api(
        tom,
        "POST",
        P(slug, "/issues"),
        {"title": "Bad units", "affects": [{"type": "dataset", "id": ds["id"]}]},
    )
    _api(tom, "POST", P(slug, "/issues"), {"title": "Other bug"})
    since = _api(client, "GET", P(slug, "/home-summary"))["since"]
    assert since["summary"] == "1 result, 1 decision, 1 data issue on data you use, 1 issue"
    assert since["issues_on_your_data"] == 1
    assert since["items"][0]["title"].endswith("Bad units") and since["items"][0]["touches_you"]
    assert since["items"][0]["why"] == "on data you use"
    # Mark all seen: nothing is new any more
    _api(client, "POST", P(slug, "/home-summary/seen"), {"all": True})
    since = _api(client, "GET", P(slug, "/home-summary"))["since"]
    assert since["items"] == [] and since["summary"] == ""


# --------------------------------------------------------------------------- record health (P3)


def test_record_health_rules_and_fix_links(client, team):
    slug = team["slug"]
    ds = _api(client, "POST", P(slug, "/datasets"), {"name": "Stations", "slug": "stations"})
    h = _api(client, "GET", P(slug, "/missing?ref=dataset:stations"))
    assert [g["key"] for g in h["gaps"]] == ["license", "location"]
    assert h["gaps"][0]["fix"].endswith("?fix=license")
    _api(
        client,
        "PATCH",
        P(slug, f"/datasets/{ds['slug']}"),
        {"license": "CC-BY-4.0", "source_url": "https://example.org"},
    )
    assert _api(client, "GET", P(slug, "/missing?ref=dataset:stations"))["gaps"] == []

    run = _api(
        client,
        "POST",
        P(slug, "/runs"),
        {"name": "r1", "status": "done", "inputs": [{"type": "dataset", "id": ds["id"]}]},
    )
    keys = [g["key"] for g in _api(client, "GET", P(slug, f"/missing?ref=run:{run['id']}"))["gaps"]]
    assert keys == ["commit", "environment", "exit_code"]

    res = _api(client, "POST", P(slug, "/findings"), {"title": "Claim", "status": "draft"})
    assert [
        g["key"] for g in _api(client, "GET", P(slug, f"/missing?ref=result:{res['id']}"))["gaps"]
    ] == ["run"]
    _api(
        client, "POST", P(slug, f"/findings/{res['id']}/evidence"), {"type": "run", "id": run["id"]}
    )
    _api(
        client,
        "POST",
        P(slug, "/issues"),
        {"title": "Bad", "affects": [{"type": "dataset", "id": ds["id"]}]},
    )
    gaps = _api(client, "GET", P(slug, f"/missing?ref=result:{res['id']}"))["gaps"]
    assert [g["key"] for g in gaps] == ["open_issue"] and gaps[0]["kind"] == "warn"

    dec = _api(client, "POST", P(slug, "/decisions"), {"title": "D", "status": "accepted"})
    assert [
        g["key"]
        for g in _api(client, "GET", P(slug, f"/missing?ref=decision:{dec['number']}"))["gaps"]
    ] == ["alternatives"]

    meet = _api(
        client,
        "POST",
        P(slug, "/meetings"),
        {
            "title": "Sync",
            "date": "2026-11-20",
            "notes": "## Action items\n- [ ] Ask about units\n- [x] Done one\n",
        },
    )
    g = _api(client, "GET", P(slug, f"/missing?ref=meeting:{meet['id']}"))["gaps"]
    assert g[0]["key"] == "action_items" and g[0]["count"] == 1

    proj = _api(client, "GET", P(slug, "/missing"))
    assert proj["total"] == 4
    assert proj["counts"]["exit_code"] == 1 and proj["counts"]["alternatives"] == 1
    _api(client, "GET", P(slug, "/missing?ref=nonsense"), status=422)
    _api(client, "GET", P(slug, "/missing?ref=dataset:nope"), status=404)


def test_tidy_up_is_capped_at_three_and_personal(client, team, db):
    from cairn.models.log import Finding
    from cairn.models.tasks import Decision, Task

    slug = team["slug"]
    _api(client, "POST", P(slug, "/datasets"), {"name": "No location", "slug": "nl"})
    t = _api(
        client,
        "POST",
        P(slug, "/tasks"),
        {"title": "Old doing", "status": "doing", "assignee_user_id": team["ana"].id},
    )
    f = _api(client, "POST", P(slug, "/findings"), {"title": "Old draft", "status": "draft"})
    d = _api(client, "POST", P(slug, "/decisions"), {"title": "Old proposal", "status": "proposed"})
    long_ago = utcnow() - timedelta(days=30)
    db.get(Task, t["id"]).updated_at = long_ago
    db.get(Finding, f["id"]).created_at = long_ago
    db.get(Decision, d["id"]).created_at = long_ago
    db.commit()
    tidy = _api(client, "GET", P(slug, "/home-summary"))["tidy_up"]
    assert len(tidy) == 3
    assert len({i["key"] for i in tidy}) == 3
    # Tom has nothing to tidy
    from cairn.record_health import tidy_up

    assert tidy_up(db, team["p"], team["tom"].id) == []


# --------------------------------------------------------------------------- first week (P1)


def test_first_week_list_ticks_itself_off(client, team, new_client, login, make_agent_token, db):
    slug = team["slug"]
    _api(client, "PATCH", P(slug), {"start_here": "Read me."})
    _api(client, "POST", P(slug, "/decisions"), {"title": "D1", "status": "accepted"})
    _api(client, "POST", P(slug, "/datasets"), {"name": "Data", "slug": "data"})
    # the owner never gets it
    assert _api(client, "GET", P(slug, "/home-summary"))["first_week"]["show"] is False
    tom = login(new_client(), team["tom"])
    fw = _api(tom, "GET", P(slug, "/home-summary"))["first_week"]
    assert fw["show"] is True
    assert [i["key"] for i in fw["items"]] == ["start_here", "decisions", "data", "agent", "run"]
    assert fw["done"] == 0
    fw = _api(tom, "POST", P(slug, "/home-summary/first-week"), {"key": "start_here"})
    assert fw["done"] == 1
    make_agent_token(team["tom"])  # connecting an agent ticks "agent"
    _api(tom, "POST", P(slug, "/runs"), {"name": "rerun"})  # a run of mine ticks "run"
    fw = _api(tom, "GET", P(slug, "/home-summary"))["first_week"]
    assert fw["done"] == 3
    _api(tom, "POST", P(slug, "/home-summary/first-week"), {"key": "nope"}, status=422)
    _api(tom, "POST", P(slug, "/home-summary/first-week"), {"key": "dismissed"})
    assert _api(tom, "GET", P(slug, "/home-summary"))["first_week"]["show"] is False


def test_get_started_labels(client, team):
    cl = _api(client, "GET", P(team["slug"], "/home-summary"))["checklist"]
    labels = [i["label"] for i in cl["items"]]
    assert "Invite one teammate" in labels and "Connect your agent" in labels


# --------------------------------------------------------------------------- example project (P1)


def test_example_project_is_made_for_me_and_is_full(client, team, anon_client):
    out = _api(client, "POST", "/api/example-project", status=201)
    slug = out["slug"]
    assert slug.startswith("example-") and "fictional" in out["name"]
    proj = _api(client, "GET", P(slug))
    assert proj["my_role"] == "owner" and "fictional" in proj["start_here"]
    doing = _api(client, "GET", P(slug, "/doing"))
    assert {r["kind"] for r in doing["items"]} >= {"step", "task"}
    health = _api(client, "GET", P(slug, "/missing"))
    assert health["counts"].get("license") == 1 and health["counts"].get("run") == 1
    assert health["counts"].get("action_items") == 1
    # only for people who are logged in
    assert anon_client.post("/api/example-project").status_code == 401
    # it can be deleted like any project
    _api(client, "DELETE", P(slug), status=204)


# --------------------------------------------------------------------------- MCP twins


def test_mcp_tools(client, team):
    import cairn.mcp_tools.pro_lane3  # noqa: F401 - registers the tools
    from cairn.mcp_server import run_tool

    slug, bot = team["slug"], team["bot"]
    _api(client, "POST", P(slug, "/datasets"), {"name": "Stations", "slug": "stations"})
    _api(client, "POST", P(slug, "/decisions"), {"title": "Prop", "status": "proposed"}, bot)
    _api(client, "POST", P(slug, "/steps"), {"title": "Busy", "status": "running"}, bot)
    one = run_tool("whats_missing", bot.token, project=slug, ref="dataset:stations")
    assert [g["key"] for g in one["missing"]] == ["license", "location"] and one["ok"] is False
    assert one["missing"][0]["fix_url"].startswith("http")
    allp = run_tool("whats_missing", bot.token, project=slug)
    assert allp["items_with_gaps"] >= 2
    doing = run_tool("doing_now", bot.token, project=slug)
    assert doing["items"][0]["who"] == "claude-code (for Ana Arts)"
    waiting = run_tool("waiting_for_you", bot.token, project=slug)
    assert waiting["total"] == 1 and waiting["items"][0]["kind"] == "Proposed decision"
