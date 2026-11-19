"""Lane L8 (final round): plain text for wikilinks (B4), reaction words (B4), BibTeX export and
citekeys (C5), calendar feed (C5), account self-service and password reset (C6)."""

from __future__ import annotations

import json
import re
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from cairn.api import account as account_api
from cairn.models.account import CalendarFeed
from cairn.models.core import ApiToken, Event, Membership, User, UserSession
from cairn.wikilinks import to_plain_text

# --------------------------------------------------------------------------- helpers


@pytest.fixture
def lab(make_user, make_project, add_member, login, client):
    ann = make_user("ann@example.org", "Ann Lee")
    bob = make_user("bob@example.org", "Bob Ray")
    project = make_project(ann, slug="lab", name="Cloud Lab")
    add_member(project, bob, "editor")
    login(client, ann)
    return {"ann": ann, "bob": bob, "project": project, "client": client}


def parse_bib(text: str) -> list[dict[str, str]]:
    """A small BibTeX reader: entries with balanced braces; values in {...} or bare."""
    entries = []
    for m in re.finditer(r"@(\w+)\{([^,\s]+),", text):
        i = m.end()
        depth = 1
        while depth and i < len(text):
            if text[i] == "{" and text[i - 1] != "\\":
                depth += 1
            elif text[i] == "}" and text[i - 1] != "\\":
                depth -= 1
            i += 1
        assert depth == 0, f"unbalanced braces in {m.group(2)}"
        body = text[m.end() : i - 1]
        fields = {"ENTRYTYPE": m.group(1), "ID": m.group(2)}
        for f in re.finditer(r"(\w+)\s*=\s*\{((?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*)\}", body):
            fields[f.group(1).lower()] = f.group(2)
        entries.append(fields)
    return entries


def parse_ics(text: str) -> list[dict[str, str]]:
    """Unfold lines (RFC 5545 3.1) and read the VEVENT properties."""
    assert text.startswith("BEGIN:VCALENDAR\r\n") and text.endswith("END:VCALENDAR\r\n")
    for line in text.split("\r\n"):
        assert len(line.encode()) <= 75, line
    lines = re.sub(r"\r\n[ \t]", "", text).split("\r\n")
    events, cur = [], None
    for line in lines:
        if line == "BEGIN:VEVENT":
            cur = {}
        elif line == "END:VEVENT":
            events.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            name, value = line.split(":", 1)
            cur[name] = value
    return events


# --------------------------------------------------------------------------- B4 plain text


def test_to_plain_text_without_db():
    md = "# Plan\n\nSee [[issue:12]], [[run:base|the baseline]] and **[[dataset:era5]]**.\n\n```\n[[x]]\n```"
    out = to_plain_text(md)
    assert out == "Plan See #12, the baseline and era5."
    assert (
        to_plain_text("A [[ideas/0003-masks]] and [link](http://x.org)") == "A 0003-masks and link"
    )
    assert to_plain_text("x" * 50, limit=10) == "x" * 9 + "…"
    assert to_plain_text("keep snake_case and 2 * 3") == "keep snake_case and 2 * 3"


def test_docs_list_excerpt_shows_titles_not_refs(lab):
    c, slug = lab["client"], "lab"
    r = c.post(f"/api/projects/{slug}/datasets", json={"name": "ERA5 hourly", "slug": "era5"})
    assert r.status_code == 201, r.text
    body = "We use [[dataset:era5]] and [[dataset:era5|the reanalysis]]; see [[issue:99]]."
    r = c.post(f"/api/projects/{slug}/docs", json={"title": "Data plan", "body": body})
    assert r.status_code == 201, r.text
    item = c.get(f"/api/projects/{slug}/docs").json()["items"][0]
    assert "dataset:" not in item["excerpt"] and "[[" not in item["excerpt"]
    assert item["excerpt"] == "We use ERA5 hourly and the reanalysis; see #99."


def test_thread_excerpt_and_search_snippet_are_plain(lab):
    c, slug = lab["client"], "lab"
    c.post(f"/api/projects/{slug}/datasets", json={"name": "ERA5 hourly", "slug": "era5"})
    r = c.post(
        f"/api/projects/{slug}/threads",
        json={"title": "Which loss?", "body": "Should we use MAE on [[dataset:era5]] **now**?"},
    )
    assert r.status_code == 201, r.text
    item = c.get(f"/api/projects/{slug}/threads").json()["items"][0]
    assert item["excerpt"] == "Should we use MAE on ERA5 hourly now?"
    hits = c.get(f"/api/projects/{slug}/search", params={"q": "MAE"}).json()
    items = hits["items"] if isinstance(hits, dict) else hits
    snippets = [h.get("snippet", "") for h in items]
    assert snippets and all("[[" not in s and "dataset:" not in s for s in snippets)


def test_reaction_event_uses_ui_words(lab, db):
    c, slug = lab["client"], "lab"
    r = c.post(f"/api/projects/{slug}/findings", json={"title": "Masks help"})
    assert r.status_code == 201, r.text
    fid = r.json()["id"]
    r = c.post(
        f"/api/projects/{slug}/reactions",
        json={"target_type": "finding", "target_id": fid, "kind": "question"},
    )
    assert r.status_code == 200, r.text
    ev = db.scalar(select(Event).where(Event.kind == "reaction.added"))
    assert ev.summary.startswith("Has a question about Result")
    from cairn.api.social import reaction_summary

    assert reaction_summary("like", "thread", "Which loss?") == 'Liked Discussion "Which loss?"'
    assert reaction_summary("agree", "finding", "x") == 'Agreed with Result "x"'
    assert reaction_summary("celebrate", "idea", "x").startswith("Celebrated ")
    assert reaction_summary("idea", "doc", "x").startswith("Got an idea from ")


# --------------------------------------------------------------------------- C5 BibTeX


def _paper(c, slug, **kw):
    r = c.post(f"/api/projects/{slug}/papers", json=kw)
    assert r.status_code == 201, r.text
    return r.json()


def test_citekeys_are_generated_unique_and_editable(lab):
    c, slug = lab["client"], "lab"
    a = _paper(
        c, slug, title="Deep Learning for Clouds", authors=["Jane Smith", "Tom Ray"], year=2024
    )
    b = _paper(c, slug, title="The deep sea of data", authors=["Smith, Ann"], year=2024)
    n = _paper(c, slug, title="On Über-Models", authors=["José Núñez"])
    assert a["citekey"] == "smith2024deep"
    assert b["citekey"] == "smith2024deepb"
    assert n["citekey"] == "nunezuber"
    r = c.patch(f"/api/projects/{slug}/papers/{b['id']}", json={"citekey": "SMITH2024DEEP"})
    assert r.status_code == 409 and "already used" in r.json()["detail"]
    r = c.patch(f"/api/projects/{slug}/papers/{b['id']}", json={"citekey": "smith24sea"})
    assert r.status_code == 200 and r.json()["citekey"] == "smith24sea"
    r = c.patch(f"/api/projects/{slug}/papers/{b['id']}", json={"citekey": "bad key"})
    assert r.status_code == 422


def test_export_bib_parses_and_escapes(lab):
    c, slug = lab["client"], "lab"
    _paper(
        c,
        slug,
        title="Fast {curly} 100% R&D_test",
        authors=["Jane Smith", "Tom Ray"],
        year=2024,
        venue="NeurIPS",
        doi="10.1000/xyz_1",
        tags=["clouds"],
    )
    _paper(c, slug, title="A journal paper", authors=["Lee"], year=2020, venue="Nature")
    _paper(c, slug, title="Preprint only", arxiv_id="2401.01234", status="read")
    r = c.get(f"/api/projects/{slug}/papers/export.bib")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/x-bibtex")
    assert 'filename="lab.bib"' in r.headers["content-disposition"]
    entries = {e["ID"]: e for e in parse_bib(r.text)}
    assert set(entries) == {"smith2024fast", "lee2020journal", "preprint"}
    fast = entries["smith2024fast"]
    assert fast["ENTRYTYPE"] == "inproceedings" and fast["booktitle"] == "NeurIPS"
    assert fast["author"] == "Jane Smith and Tom Ray" and fast["year"] == "2024"
    assert fast["title"] == r"{Fast \{curly\} 100\% R\&D\_test}"
    assert fast["doi"] == "10.1000/xyz_1"
    assert entries["lee2020journal"]["ENTRYTYPE"] == "article"
    pre = entries["preprint"]
    assert pre["ENTRYTYPE"] == "misc" and pre["eprint"] == "2401.01234"
    # filters work like the list
    only_read = parse_bib(c.get(f"/api/projects/{slug}/papers/export.bib?status=read").text)
    assert [e["ID"] for e in only_read] == ["preprint"]
    tagged = parse_bib(c.get(f"/api/projects/{slug}/papers/export.bib?tag=clouds").text)
    assert [e["ID"] for e in tagged] == ["smith2024fast"]


def test_export_bib_fills_missing_keys(lab, db):
    from cairn.models.lit import Paper

    c, slug = lab["client"], "lab"
    p = _paper(c, slug, title="Old paper", authors=["Kim"], year=2001)
    row = db.get(Paper, p["id"])
    row.citekey = None
    db.commit()
    entries = parse_bib(c.get(f"/api/projects/{slug}/papers/export.bib").text)
    assert [e["ID"] for e in entries] == ["kim2001old"]


def test_export_bib_needs_access(lab, anon_client):
    assert anon_client.get("/api/projects/lab/papers/export.bib").status_code in (401, 403, 404)


# --------------------------------------------------------------------------- C5 calendar


def test_calendar_feed(lab, anon_client, db):
    c, slug = lab["client"], "lab"
    ann, bob = lab["ann"], lab["bob"]
    due = date.today() + timedelta(days=5)
    r = c.post(
        f"/api/projects/{slug}/tasks",
        json={
            "title": "Fix the loader; then, rerun",
            "due_date": due.isoformat(),
            "assignee_user_id": ann.id,
        },
    )
    assert r.status_code == 201, r.text
    c.post(
        f"/api/projects/{slug}/tasks",
        json={"title": "Bob's task", "due_date": due.isoformat(), "assignee_user_id": bob.id},
    )
    c.post(
        f"/api/projects/{slug}/tasks",
        json={
            "title": "Done task",
            "due_date": due.isoformat(),
            "assignee_user_id": ann.id,
            "status": "done",
        },
    )
    r = c.post(
        f"/api/projects/{slug}/submissions",
        json={"title": "Cloud paper", "venue": "ICLR", "deadline": due.isoformat()},
    )
    assert r.status_code == 201, r.text
    r = c.post(f"/api/projects/{slug}/meetings", json={"title": "Weekly", "date": due.isoformat()})
    assert r.status_code == 201, r.text

    r = c.post("/api/me/calendar-feeds", json={"project": None})
    assert r.status_code == 201, r.text
    feed = r.json()
    assert feed["url"].startswith("http://testserver/api/calendar/") and feed["url"].endswith(
        ".ics"
    )
    assert feed["webcal_url"].startswith("webcal://testserver/")
    path = feed["url"].removeprefix("http://testserver")

    r = anon_client.get(path)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/calendar")
    assert r.headers["cache-control"] == "no-store"
    events = parse_ics(r.text)
    summaries = sorted(e["SUMMARY"] for e in events)
    assert summaries == [
        "Deadline: Cloud paper (ICLR)",
        "Due: #1 Fix the loader\\; then\\, rerun",
        "Meeting: Weekly",
    ]
    for e in events:
        assert e["DTSTART;VALUE=DATE"] == due.strftime("%Y%m%d")
        assert e["URL"].startswith("http://testserver/p/lab/")

    # the secret is stored only as a hash; the list never shows the URL again
    secret = path.rsplit("/", 1)[1].removesuffix(".ics")
    assert db.scalar(select(CalendarFeed.secret_hash)) != secret
    listed = c.get("/api/me/calendar-feeds").json()
    assert len(listed) == 1 and listed[0]["url"] is None

    # a new link replaces the old one; revoke turns it off
    r2 = c.post("/api/me/calendar-feeds", json={"project": None}).json()
    assert anon_client.get(path).status_code == 404
    path2 = r2["url"].removeprefix("http://testserver")
    assert anon_client.get(path2).status_code == 200
    assert c.delete(f"/api/me/calendar-feeds/{r2['id']}").status_code == 204
    r = anon_client.get(path2)
    assert r.status_code == 404 and r.headers["cache-control"] == "no-store"
    assert anon_client.get("/api/calendar/not-a-real-secret.ics").status_code == 404


def test_calendar_feed_for_one_project_and_access(lab, make_project, anon_client):
    c = lab["client"]
    make_project(lab["ann"], slug="other", name="Other")
    assert c.post("/api/me/calendar-feeds", json={"project": "nope"}).status_code == 404
    r = c.post("/api/me/calendar-feeds", json={"project": "other"})
    assert r.status_code == 201 and r.json()["project"] == "other"
    text = anon_client.get(r.json()["url"].removeprefix("http://testserver")).text
    assert "X-WR-CALNAME:Cairn: Other" in text
    assert anon_client.post("/api/me/calendar-feeds", json={}).status_code == 401


def test_calendar_feed_rate_limit(lab, app, anon_client):
    c = lab["client"]
    url = c.post("/api/me/calendar-feeds", json={}).json()["url"].removeprefix("http://testserver")
    app.state.rate_limiter.set_limit("calendar_feed", 2, 3600)
    assert anon_client.get(url).status_code == 200
    assert anon_client.get(url).status_code == 200
    assert anon_client.get(url).status_code == 429


def test_ics_folding_of_long_lines():
    from cairn.api.calendar import fold

    line = "SUMMARY:" + "é" * 80
    folded = fold(line)
    assert all(len(part.encode()) <= 75 for part in folded.split("\r\n"))
    assert folded.replace("\r\n ", "") == line


# --------------------------------------------------------------------------- C6 account


def test_sessions_list_and_log_out_everywhere(lab, new_client, login, db):
    c, ann = lab["client"], lab["ann"]
    other = login(new_client(), ann)
    sessions = c.get("/api/me/sessions").json()
    assert len(sessions) == 2 and sum(s["current"] for s in sessions) == 1
    r = c.post("/api/me/sessions/revoke-all")
    assert r.status_code == 200 and r.json() == {"ended": 1}
    assert other.get("/api/me").json()["user"] is None
    assert c.get("/api/me").json()["user"]["id"] == ann.id
    # end one session by id (this one): logged out here
    sid = c.get("/api/me/sessions").json()[0]["id"]
    assert c.delete(f"/api/me/sessions/{sid}").status_code == 204
    assert c.get("/api/me").json()["user"] is None


def test_account_routes_refuse_tokens(lab, make_agent_token, make_user_token, client):
    ann = lab["ann"]
    for headers in (make_agent_token(ann), make_user_token(ann)):
        assert client.get("/api/me/sessions", headers=headers).status_code == 403
        assert client.get("/api/me/export", headers=headers).status_code == 403


def test_export_my_data(lab):
    c, slug = lab["client"], "lab"
    c.post(f"/api/projects/{slug}/findings", json={"title": "Masks help"})
    c.post(f"/api/projects/{slug}/docs", json={"title": "My notes", "body": "hello"})
    r = c.get("/api/me/export")
    assert r.status_code == 200, r.text
    assert "attachment" in r.headers["content-disposition"]
    data = json.loads(r.text)
    assert data["profile"]["email"] == "ann@example.org"
    assert [m["project"] for m in data["memberships"]] == ["lab"]
    assert [f["title"] for f in data["items"]["findings"]] == ["Masks help"]
    assert data["items"]["docs"][0]["title"] == "My notes"
    assert any(e["kind"] == "finding.created" or "finding" in e["kind"] for e in data["events"])
    text = r.text.lower()
    assert "password_hash" not in text and "token_hash" not in text and "secret_hash" not in text


def test_delete_account_blocked_as_only_owner(lab):
    c = lab["client"]
    r = c.request("DELETE", "/api/me", json={"password": "password123"})
    assert r.status_code == 409 and "only owner" in r.json()["detail"]
    assert '"Cloud Lab"' in r.json()["detail"]


def test_delete_account(lab, new_client, login, make_user_token, client, db):
    bob = lab["bob"]
    bc = login(new_client(), bob)
    bc.post("/api/projects/lab/findings", json={"title": "Bob's result"})
    token = make_user_token(bob)
    feed = bc.post("/api/me/calendar-feeds", json={}).json()
    # wrong password
    r = bc.post("/api/me/delete", json={"password": "wrong-password"})
    assert r.status_code == 400
    r = bc.request("DELETE", "/api/me", json={"password": "password123"})
    assert r.status_code == 204, r.text
    db.expire_all()
    user = db.get(User, bob.id)
    assert user.name == "Former member" and user.email.endswith("@invalid")
    assert user.disabled_at is not None
    assert db.scalar(select(UserSession).where(UserSession.user_id == bob.id)) is None
    assert db.scalar(select(Membership).where(Membership.user_id == bob.id)) is None
    assert all(t.revoked_at for t in db.scalars(select(ApiToken).where(ApiToken.user_id == bob.id)))
    # login fails, the token fails, the calendar link is gone
    r = new_client().post(
        "/api/auth/login", json={"email": "bob@example.org", "password": "password123"}
    )
    assert r.status_code == 401
    assert client.get("/api/me", headers=token).status_code == 401
    assert new_client().get(feed["url"].removeprefix("http://testserver")).status_code == 404
    # the past work stays, under "Former member"; the event chain stays valid
    items = lab["client"].get("/api/projects/lab/findings").json()["items"]
    mine = [f for f in items if f["title"] == "Bob's result"]
    assert mine and mine[0]["created_by"]["user"]["name"] == "Former member"
    ev = db.scalar(
        select(Event).where(Event.kind == "member.removed").order_by(Event.seq.desc()).limit(1)
    )
    assert "bob" not in ev.summary.lower()


# --------------------------------------------------------------------------- C6 password reset


@pytest.fixture
def mail(settings, monkeypatch):
    sent: list[tuple[str, str, str]] = []
    settings.smtp_host = "smtp.example.org"
    monkeypatch.setattr(
        "cairn.api.digest.send_email",
        lambda to, subject, text, settings=None: sent.append((to, subject, text)),
    )
    return sent


def test_forgot_needs_email_setup(lab, anon_client):
    r = anon_client.post("/api/auth/forgot", json={"email": "ann@example.org"})
    assert r.status_code == 400 and "Ask an admin" in r.json()["detail"]


def test_password_reset_flow(lab, mail, anon_client, new_client, login):
    ann_session = lab["client"]
    r1 = anon_client.post("/api/auth/forgot", json={"email": "ANN@example.org"})
    r2 = anon_client.post("/api/auth/forgot", json={"email": "nobody@example.org"})
    assert r1.status_code == r2.status_code == 202
    assert r1.json() == r2.json()
    assert len(mail) == 1 and mail[0][0] == "ann@example.org"
    token = re.search(r"/reset\?token=(\S+)", mail[0][2]).group(1)

    r = anon_client.post("/api/auth/reset", json={"token": token, "password": "short"})
    assert r.status_code == 422
    r = anon_client.post("/api/auth/reset", json={"token": token, "password": "a-new-long-pass"})
    assert r.status_code == 200, r.text
    # all sessions ended; the old password fails; the new one works
    assert ann_session.get("/api/me").json()["user"] is None
    bad = new_client().post(
        "/api/auth/login", json={"email": "ann@example.org", "password": "password123"}
    )
    assert bad.status_code == 401
    good = new_client().post(
        "/api/auth/login", json={"email": "ann@example.org", "password": "a-new-long-pass"}
    )
    assert good.status_code == 200
    # single use
    r = anon_client.post("/api/auth/reset", json={"token": token, "password": "another-long-pass"})
    assert r.status_code == 400


def test_reset_token_expires_and_is_tied_to_user(lab, db):
    ann = db.get(User, lab["ann"].id)
    token = account_api.make_reset_token(ann, now=1_000_000)
    assert account_api.user_for_reset_token(db, token, now=1_000_000 + 60).id == ann.id
    assert account_api.user_for_reset_token(db, token, now=1_000_000 + 31 * 60) is None
    assert account_api.user_for_reset_token(db, token[:-2] + "xx", now=1_000_060) is None
    assert account_api.user_for_reset_token(db, "garbage.token.here", now=1_000_060) is None


def test_forgot_is_rate_limited_per_email(lab, mail, anon_client):
    for _ in range(5):
        r = anon_client.post("/api/auth/forgot", json={"email": "ann@example.org"})
        assert r.status_code == 202
    assert len(mail) == 3  # the answer stays the same; only 3 e-mails per hour go out


# --------------------------------------------------------------------------- C6 legal pages


def test_legal_pages_default_and_custom(client, settings, tmp_path):
    settings.admin_email = "admin@example.org"
    r = client.get("/api/legal/privacy")
    assert r.status_code == 200
    data = r.json()
    assert data["is_default"] and "admin@example.org" in data["markdown"]
    assert "14 days" in data["markdown"] and "testserver" in data["markdown"]
    assert client.get("/api/legal/terms").json()["title"] == "Terms of use"
    assert client.get("/api/legal/other").status_code == 404
    settings.terms_md = "# Our terms\n\nBe nice."
    assert client.get("/api/legal/terms").json() == {
        "page": "terms",
        "title": "Terms of use",
        "markdown": "# Our terms\n\nBe nice.",
        "is_default": False,
    }
    f = tmp_path / "privacy.md"
    f.write_text("# Privacy here\n", encoding="utf-8")
    settings.privacy_md = str(f)
    assert client.get("/api/legal/privacy").json()["markdown"] == "# Privacy here"
