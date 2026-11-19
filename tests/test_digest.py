"""Module O2: the weekly digest ("This week"), its Markdown, "Save as doc", e-mail opt-in and the
weekly e-mail round, plus the MCP tools get_digest and save_digest_as_doc."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from cairn.api import digest as digest_mod
from cairn.db import utcnow
from cairn.mcp_server import CairnToolError, run_tool
from cairn.models import Doc, Event, Membership

P = "/api/projects/lab"


@pytest.fixture
def team(db, make_user, make_project, add_member, make_agent_token):
    ana = make_user("ana@example.org", "Ana")
    eve = make_user("eve@example.org", "Eve")
    vic = make_user("vic@example.org", "Vic")
    out = make_user("out@example.org", "Out")
    p = make_project(ana, "private", slug="lab", name="Snow lab")
    add_member(p, eve, "editor")
    add_member(p, vic, "viewer")
    tok = make_agent_token(eve)
    vtok = make_agent_token(vic)
    otok = make_agent_token(out)
    return {"ana": ana, "eve": eve, "vic": vic, "out": out, "p": p, "tok": tok, "vtok": vtok,
            "otok": otok}  # fmt: skip


@pytest.fixture
def week(client, login, team):
    """A busy week: a result, a decision, an issue opened and fixed, an idea, steps, a task due
    soon and a submission deadline; two steps by an agent."""
    login(client, team["eve"])
    soon = (utcnow().date() + timedelta(days=3)).isoformat()
    assert client.post(f"{P}/findings", json={"title": "Masks help"}).status_code == 201
    d = client.post(f"{P}/decisions", json={"title": "Use 1 km grid", "status": "accepted"})
    assert d.status_code == 201
    i1 = client.post(f"{P}/issues", json={"title": "NaNs in tile 7"}).json()
    client.post(f"{P}/issues", json={"title": "Wrong units"})
    r = client.patch(f"{P}/issues/{i1['number']}", json={"status": "fixed"})
    assert r.status_code == 200, r.text
    assert client.post(f"{P}/ideas", json={"title": "Try a U-Net"}).status_code == 201
    client.post(f"{P}/steps", json={"title": "Download ERA5", "stage": "data"})
    client.post(f"{P}/steps", json={"title": "Regrid", "stage": "data", "status": "failed"})
    client.post(f"{P}/steps", json={"title": "Train baseline", "stage": "train"})
    client.post(f"{P}/tasks", json={"title": "Write methods", "due_date": soon})
    client.post(f"{P}/submissions", json={"title": "Paper", "deadline": soon, "venue": "Conf"})
    for title in ("Check tiles", "Fix tile 7"):
        run_tool("log_step", team["tok"].token, project="lab", title=title, why="QA",
                 stage="eval")  # fmt: skip
    return client


def test_digest_this_week(week, team):
    r = week.get(f"{P}/digest")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["days"] == 7 and d["until"] == utcnow().date().isoformat()
    assert d["project"] == {"slug": "lab", "name": "Snow lab"}
    c = d["counts"]
    assert (c["results"], c["decisions"], c["issues_opened"], c["issues_fixed"], c["ideas"]) == (
        1,
        1,
        2,
        1,
        1,
    )
    assert c["steps"] == 5 and c["people"] == 1 and c["agents"] == 1
    assert [x["title"] for x in d["results"]] == ["Masks help"]
    assert d["results"][0]["by"] == "Eve" and d["results"][0]["url"].startswith("/p/lab/")
    assert [x["title"] for x in d["issues_fixed"]] == ["#1 NaNs in tile 7"]
    assert d["issues_fixed"][0]["status"] == "fixed"
    assert [x["title"] for x in d["submissions"]] == ["Paper"]
    stages = {s["stage"]: (s["count"], s["failed"]) for s in d["steps_by_stage"]}
    assert stages == {"data": (2, 1), "train": (1, 0), "eval": (2, 0)}
    assert [s["stage"] for s in d["steps_by_stage"]] == ["data", "train", "eval"]
    people = {p["name"]: p for p in d["people"]}
    assert set(people) == {"Eve", "claude-code (for Eve)"}
    assert people["claude-code (for Eve)"]["is_agent"] is True
    assert people["claude-code (for Eve)"]["counts"] == {"steps": 2}
    assert people["claude-code (for Eve)"]["summary"] == "2 steps"
    assert people["Eve"]["counts"]["results"] == 1
    deadlines = [(x["type"], x["days_left"]) for x in d["deadlines"]]
    assert deadlines == [("submission", 3), ("task", 3)]
    assert d["summary"].startswith("1 new result, 1 decision, 2 issues opened")
    assert d["summary"].endswith("by 1 person and 1 agent.")
    assert d["empty"] is False
    # deterministic
    assert week.get(f"{P}/digest").json() == d


def test_digest_ranges(week, team, db):
    old = (utcnow().date() - timedelta(days=40)).isoformat()
    older = (utcnow().date() - timedelta(days=50)).isoformat()
    d = week.get(f"{P}/digest", params={"since": older, "until": old}).json()
    assert d["empty"] is True and d["summary"] == "Nothing happened in this period."
    assert d["results"] == [] and d["people"] == []
    # move the result into the past: it shows only in that range
    ev = db.scalar(select(Event).where(Event.kind == "finding.created"))
    ev.ts = utcnow() - timedelta(days=45)
    db.commit()
    d = week.get(f"{P}/digest", params={"since": older, "until": old}).json()
    assert [x["title"] for x in d["results"]] == ["Masks help"]
    assert week.get(f"{P}/digest").json()["counts"]["results"] == 0
    d = week.get(f"{P}/digest", params={"days": 60}).json()
    assert d["days"] == 60 and d["counts"]["results"] == 1
    r = week.get(f"{P}/digest", params={"since": old, "until": older})
    assert r.status_code == 422
    r = week.get(f"{P}/digest", params={"since": "2020-01-01", "until": "2026-01-01"})
    assert r.status_code == 422


def test_digest_markdown_and_save(week, team, db, new_client):
    r = week.get(f"{P}/digest/markdown")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/markdown")
    md = r.text
    assert md.startswith("# This week in Snow lab\n")
    assert "## New results\n\n- [Masks help](/p/lab/" in md
    assert "## Steps by stage" in md and "- **data**: 2 steps, 1 failed" in md
    assert "- claude-code (for Eve): 2 steps" in md
    assert "## Upcoming deadlines" in md and "(in 3 days): Task [#" in md

    r = week.post(f"{P}/digest/doc", json={})
    assert r.status_code == 201, r.text
    doc = db.get(Doc, r.json()["id"])
    assert doc.kind == "report" and doc.title.startswith("Digest ")
    assert doc.body == md
    r = week.post(f"{P}/digest/doc", json={"title": "Week 47", "body": "A calm week."})
    assert r.json()["title"] == "Week 47"
    db.rollback()
    assert db.get(Doc, r.json()["id"]).body == "A calm week."
    r = week.post(f"{P}/digest/doc", json={"title": "Week 47", "body": "Again."})
    assert r.json()["title"] == "Week 47 (2)"

    viewer = new_client()
    viewer.post("/api/auth/login", json={"email": "vic@example.org", "password": "password123"})
    assert viewer.get(f"{P}/digest").status_code == 200
    assert viewer.post(f"{P}/digest/doc", json={}).status_code == 403


def test_digest_privacy(week, team, anon_client, new_client, make_user, make_project, login):
    assert anon_client.get(f"{P}/digest").status_code == 404
    outsider = login(new_client(), team["out"])
    assert outsider.get(f"{P}/digest").status_code == 404
    assert outsider.get(f"{P}/digest/markdown").status_code == 404
    # a public project: anyone can read the digest
    ana = make_user("pub@example.org", "Pub")
    make_project(ana, "public", slug="open")
    r = anon_client.get("/api/projects/open/digest")
    assert r.status_code == 200 and r.json()["counts"]["events"] >= 0
    assert anon_client.post("/api/projects/open/digest/doc", json={}).status_code == 401


def test_digest_uses_can_for_sections(week, team, monkeypatch):
    """Items of sections the reader may not see (module L: guests) are left out."""
    real = digest_mod.can

    def fake(actor, project, action, ref_or_section=None, *, db=None):
        if ref_or_section in ("results", "steps"):
            return False
        return real(actor, project, action, ref_or_section, db=db)

    monkeypatch.setattr(digest_mod, "can", fake)
    d = week.get(f"{P}/digest").json()
    assert d["results"] == [] and d["steps_by_stage"] == []
    assert d["counts"]["steps"] == 0 and d["decisions"]
    assert all("steps" not in p["counts"] for p in d["people"])


def test_subscription(week, team, db, new_client, login, settings):
    r = week.get(f"{P}/digest/subscription")
    assert r.json() == {"email_enabled": False, "subscribed": False}
    r = week.put(f"{P}/digest/subscription", json={"subscribed": True})
    assert r.status_code == 200 and r.json()["subscribed"] is True
    m = db.scalar(select(Membership).where(Membership.user_id == team["eve"].id))
    db.refresh(m)
    assert m.prefs["digest_email"] is True
    r = week.put(f"{P}/digest/subscription", json={"subscribed": True}, headers=team["tok"])
    assert r.status_code == 403  # agents cannot
    outsider = login(new_client(), team["out"])
    assert outsider.put(f"{P}/digest/subscription", json={"subscribed": True}).status_code == 404
    settings.smtp_host = "smtp.example.org"
    assert week.get(f"{P}/digest/subscription").json()["email_enabled"] is True


def test_weekly_email_round(week, team, db, settings):
    week.put(f"{P}/digest/subscription", json={"subscribed": True})
    sent: list[tuple[str, str, str]] = []

    def sender(to, subject, text):
        sent.append((to, subject, text))

    now = utcnow() + timedelta(days=1)
    # off without SMTP
    assert digest_mod.send_weekly_digests(now, settings=settings, sender=sender, force=True) == 0
    settings.smtp_host = "smtp.example.org"
    # only on Mondays from 07:00 UTC unless forced
    tuesday = now + timedelta(days=(1 - now.weekday()) % 7)
    assert digest_mod.send_weekly_digests(tuesday, settings=settings, sender=sender) == 0
    assert digest_mod.send_weekly_digests(now, settings=settings, sender=sender, force=True) == 1
    to, subject, text = sent[0]
    assert to == "eve@example.org" and subject == "This week in Snow lab"
    assert "[Masks help](http://testserver/p/lab/" in text and "Turn it off" in text
    # once per week
    assert digest_mod.send_weekly_digests(now, settings=settings, sender=sender, force=True) == 0
    # a failing sender does not crash the round
    db.rollback()
    m = db.scalar(select(Membership).where(Membership.user_id == team["eve"].id))
    m.prefs = {"digest_email": True}
    db.commit()

    def broken(*_a):
        raise OSError("no mail server")

    assert digest_mod.send_weekly_digests(now, settings=settings, sender=broken, force=True) == 0


def test_send_email_uses_smtp(monkeypatch, settings):
    calls: list[str] = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            calls.append(f"connect {host}:{port}")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self):
            calls.append("tls")

        def login(self, user, password):
            calls.append(f"login {user}")

        def send_message(self, msg):
            calls.append(f"send {msg['To']} {msg['Subject']}")

    monkeypatch.setattr(digest_mod.smtplib, "SMTP", FakeSMTP)
    settings.smtp_host, settings.smtp_user, settings.smtp_from = "mx", "bot", "bot@example.org"
    digest_mod.send_email("a@example.org", "Hi", "Body", settings)
    assert calls == ["connect mx:587", "tls", "login bot", "send a@example.org Hi"]


def test_mcp_get_digest_and_save(week, team, db):
    out = run_tool("get_digest", team["tok"].token, project="lab")
    assert out["counts"]["results"] == 1
    assert out["results"][0]["url"].startswith("http://testserver/p/lab/")
    assert out["page_url"].startswith("http://testserver/p/lab/digest?since=")
    assert "markdown" not in out
    md = run_tool("get_digest", team["tok"].token, project="lab", format="markdown")["markdown"]
    assert md.startswith("# This week in Snow lab")
    with pytest.raises(CairnToolError, match="Bad since"):
        run_tool("get_digest", team["tok"].token, project="lab", since="last week")
    saved = run_tool(
        "save_digest_as_doc", team["tok"].token, project="lab", body="Narrative.", title="Wk"
    )
    assert saved["type"] == "doc" and saved["title"] == "Wk"
    db.rollback()
    doc = db.get(Doc, saved["id"])
    assert doc.body == "Narrative." and doc.created_by_agent_id == team["tok"].agent_id
    # a viewer's agent reads but cannot save; outsiders see nothing
    assert run_tool("get_digest", team["vtok"].token, project="lab")["counts"]
    with pytest.raises(CairnToolError):
        run_tool("save_digest_as_doc", team["vtok"].token, project="lab")
    with pytest.raises(CairnToolError, match="not found"):
        run_tool("get_digest", team["otok"].token, project="lab")


def test_resolve_range():
    today = date(2026, 11, 18)
    assert digest_mod.resolve_range(None, None, today=today) == (date(2026, 11, 12), today)
    assert digest_mod.resolve_range(None, None, 1, today=today) == (today, today)
    assert digest_mod.resolve_range(date(2026, 11, 1), None, 3, today=today) == (
        date(2026, 11, 1),
        date(2026, 11, 3),
    )
    assert digest_mod.resolve_range(date(2026, 11, 1), None, today=today) == (
        date(2026, 11, 1),
        today,
    )
    assert digest_mod.resolve_range(None, date(2026, 11, 10), 2, today=today) == (
        date(2026, 11, 9),
        date(2026, 11, 10),
    )
