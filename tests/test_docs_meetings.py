"""Module C: meetings, minutes parser and extraction of tasks and decisions."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import select

from cairn.api.meetings import TEMPLATE, guess_owner, match_member, parse_minutes
from cairn.models import Event
from cairn.models.tasks import Decision, Task

MINUTES = """# Weekly sync
Date: 2026-11-03
Attendees: Ana, Ben and Chen

## Notes
- Talked about the grid. See [[Methods]].
Decision: we use the 2 km grid
- **Decision:** keep the hourly input

## Action items
- [ ] Ana: rerun the baseline by 2026-11-10
- Ben - check the snow mask
- Fix the loader (Chen)
- [x] send the slides
- Data to be checked again
"""


@pytest.fixture
def setup(make_user, make_project, add_member):
    ana = make_user("ana@example.org", "Ana Rossi")
    ben = make_user("ben@example.org", "Ben Weber")
    vic = make_user("vic@example.org", "Vic")
    sam = make_user("sam@example.org", "Sam")
    priv = make_project(ana, "private", slug="priv")
    pub = make_project(ana, "public", slug="pub")
    add_member(priv, ben, "editor")
    add_member(priv, vic, "viewer")
    return {"ana": ana, "ben": ben, "vic": vic, "sam": sam, "priv": priv, "pub": pub}


def test_parse_minutes():
    p = parse_minutes(MINUTES)
    assert p.date == dt.date(2026, 11, 3)
    assert p.title == "Weekly sync"
    assert p.attendees == ["Ana", "Ben", "Chen"]
    assert "Date:" not in p.notes and "## Action items" in p.notes
    tasks = [i for i in p.items if i.type == "task"]
    decisions = [i for i in p.items if i.type == "decision"]
    assert [d.title for d in decisions] == ["We use the 2 km grid", "Keep the hourly input"]
    assert [(t.title, t.owner_guess) for t in tasks] == [
        ("Rerun the baseline", "Ana"),  # the date is in due_date (final review)
        ("Check the snow mask", "Ben"),
        ("Fix the loader", "Chen"),
        ("Send the slides", None),
        ("Data to be checked again", None),  # "Data" is not a person
    ]
    assert tasks[0].due_date == dt.date(2026, 11, 10)
    assert tasks[3].done is True
    # the template has no real items
    assert parse_minutes(TEMPLATE).items == []
    # date as a heading, other formats
    p2 = parse_minutes(
        "## 3 November 2026\n\n### Action items\n1. Ana to write the intro\n", ["Ana Rossi"]
    )
    assert p2.date == dt.date(2026, 11, 3)
    assert [(i.title, i.owner_guess) for i in p2.items] == [("Write the intro", "Ana")]


def test_guess_owner_and_match_member(setup):
    assert guess_owner("@ben fix it")[0] == "ben"
    assert guess_owner("Check: the loader")[0] is None
    assert guess_owner("Sara to look at it")[0] is None  # weak pattern, unknown name
    assert guess_owner("Sara to look at it", ["Sara"])[0] == "Sara"
    members = [setup["ana"], setup["ben"]]
    assert match_member("Ana", members) is setup["ana"]
    assert match_member("ben weber", members) is setup["ben"]
    assert match_member("@ben", members) is setup["ben"]
    assert match_member("Chen", members) is None


def test_create_from_template_and_raw(client, login, setup, db):
    login(client, setup["ana"])
    r = client.post(
        "/api/projects/priv/meetings",
        json={
            "title": "Kickoff",
            "date": "2026-11-01",
            "attendees": ["Ana"],
            "from_template": True,
        },
    )
    assert r.status_code == 201, r.text
    m = r.json()
    assert m["notes"] == TEMPLATE and m["title"] == "Kickoff"
    assert m["url"] == f"/p/priv/meetings/{m['id']}"
    assert client.get("/api/projects/priv/meetings/template").json()["notes"] == TEMPLATE
    # paste raw minutes: date, title and attendees come from the text
    r = client.post("/api/projects/priv/meetings", json={"raw": MINUTES})
    m2 = r.json()
    assert m2["date"] == "2026-11-03" and m2["title"] == "Weekly sync"
    assert m2["attendees"] == ["Ana", "Ben", "Chen"] and m2["raw"] == MINUTES
    assert m2["has_raw"] is True
    lst = client.get("/api/projects/priv/meetings").json()
    assert lst["total"] == 2 and lst["items"][0]["id"] == m2["id"]  # newest date first
    assert client.get("/api/projects/priv/meetings?q=snow").json()["total"] == 1
    # parse preview, no write
    prev = client.post("/api/projects/priv/meetings/parse", json={"raw": MINUTES}).json()
    assert prev["title"] == "Weekly sync" and len(prev["items"]) == 7
    assert prev["items"][2]["assignee"]["name"] == "Ana Rossi"
    ev = db.scalar(
        select(Event).where(Event.kind == "meeting.created", Event.entity_id == m2["id"])
    )
    assert ev.payload["from_raw"] is True
    # patch
    r = client.patch(
        f"/api/projects/priv/meetings/{m['id']}",
        json={"title": "Kick-off", "attendees": ["Ana", " "]},
    )
    assert r.json()["title"] == "Kick-off" and r.json()["attendees"] == ["Ana"]
    db.rollback()
    assert db.scalar(select(Event).where(Event.kind == "meeting.edited")) is not None


def test_extract_creates_tasks_and_decisions_once(client, login, setup, db):
    login(client, setup["ana"])
    m = client.post("/api/projects/priv/meetings", json={"raw": MINUTES}).json()
    url = f"/api/projects/priv/meetings/{m['id']}/extract"
    dry = client.post(url, params={"dry_run": True}).json()
    assert dry["dry_run"] and dry["created"] == [] and len(dry["items"]) == 7
    assert db.scalar(select(Task)) is None

    r = client.post(url)
    assert r.status_code == 200, r.text
    res = r.json()
    assert len(res["created"]) == 7 and res["skipped"] == 0
    db.rollback()
    tasks = list(db.scalars(select(Task).order_by(Task.number)))
    assert [t.number for t in tasks] == [1, 2, 3, 4, 5]
    assert all(t.source_meeting_id == m["id"] for t in tasks)
    # "Ana" matches exactly one member -> assigned; "Ben" too; "Chen" is not a member -> text only
    assert tasks[0].assignee_user_id == setup["ana"].id
    assert tasks[0].due_date == dt.date(2026, 11, 10)
    assert tasks[1].assignee_user_id == setup["ben"].id
    assert tasks[2].assignee_user_id is None and "**Chen**" in tasks[2].body
    assert tasks[3].status == "done"
    decisions = list(db.scalars(select(Decision).order_by(Decision.number)))
    assert [d.title for d in decisions] == ["We use the 2 km grid", "Keep the hourly input"]
    assert decisions[0].decided_on == dt.date(2026, 11, 3) and decisions[0].status == "accepted"
    assert decisions[0].source_meeting_id == m["id"]
    kinds = [e.kind for e in db.scalars(select(Event).order_by(Event.seq))]
    assert kinds.count("task.created") == 5 and kinds.count("decision.created") == 2
    assert "meeting.extracted" in kinds
    # shown on the meeting page
    page = client.get(f"/api/projects/priv/meetings/{m['id']}").json()
    assert len(page["tasks"]) == 5 and len(page["decisions"]) == 2
    assert page["tasks"][2]["owner_guess"] == "Chen"
    assert page["tasks"][0]["assignee"]["name"] == "Ana Rossi"
    assert page["tasks"][0]["url"] == "/p/priv/tasks/1"
    # running again creates nothing
    again = client.post(url).json()
    assert again["created"] == [] and again["skipped"] == 7
    assert all(i["exists"] for i in again["items"])
    # search finds the new task
    hits = client.get("/api/projects/priv/search?q=snow mask").json()["items"]
    assert any(h["type"] == "task" for h in hits)
    # deleting the meeting keeps the tasks
    assert client.delete(f"/api/projects/priv/meetings/{m['id']}").status_code == 204
    db.rollback()
    assert db.scalar(select(Task).where(Task.number == 1)).source_meeting_id is None


def test_permissions_private_public_and_agent(
    client, anon_client, new_client, login, setup, make_agent_token, db
):
    login(client, setup["ana"])
    m = client.post("/api/projects/priv/meetings", json={"raw": MINUTES}).json()
    murl = f"/api/projects/priv/meetings/{m['id']}"
    sam = login(new_client(), setup["sam"])
    assert sam.get("/api/projects/priv/meetings").status_code == 404
    assert sam.get(murl).status_code == 404
    assert anon_client.get(murl).status_code == 404
    vic = login(new_client(), setup["vic"])
    assert vic.get(murl).status_code == 200
    assert vic.post(f"{murl}/extract").status_code == 403
    assert vic.post(f"{murl}/extract", params={"dry_run": True}).status_code == 200
    assert vic.patch(murl, json={"title": "x"}).status_code == 403
    assert vic.post("/api/projects/priv/meetings", json={"title": "x"}).status_code == 403
    assert vic.delete(murl).status_code == 403
    # public project
    pm = client.post("/api/projects/pub/meetings", json={"title": "Open sync"}).json()
    assert anon_client.get(f"/api/projects/pub/meetings/{pm['id']}").status_code == 200
    assert anon_client.post("/api/projects/pub/meetings", json={"title": "x"}).status_code == 401
    # agent extracts: actor recorded on the new rows and events
    h = make_agent_token(setup["ana"])
    r = anon_client.post(f"{murl}/extract", headers=h)
    assert r.status_code == 200 and len(r.json()["created"]) == 7
    db.rollback()
    t = db.scalar(select(Task).where(Task.number == 1))
    assert t.created_by_agent_id == h.agent_id and t.created_by_user_id == setup["ana"].id
    ev = db.scalar(select(Event).where(Event.kind == "meeting.extracted"))
    assert ev.actor_agent_id == h.agent_id


def test_extract_matches_a_lowercase_handle(client, login, setup):
    """People are written by handle in the project files ("ben: ..."); that is an owner too."""
    login(client, setup["ana"])
    notes = "## Action items\n- ben: rerun eval\n- note: this is not a person\n"
    m = client.post("/api/projects/priv/meetings", json={"notes": notes}).json()
    dry = client.post(
        f"/api/projects/priv/meetings/{m['id']}/extract", params={"dry_run": True}
    ).json()
    by_title = {i["title"]: i for i in dry["items"]}
    assert by_title["Rerun eval"]["assignee"]["name"] == "Ben Weber"
    assert by_title["Note: this is not a person"]["assignee"] is None


def test_template_heading_is_discussion_not_notes() -> None:
    """Lite review: the minutes heading "Notes" clashed with the notes in the margin."""
    assert TEMPLATE.startswith("## Discussion\n")
    assert "## Notes" not in TEMPLATE
    assert parse_minutes(TEMPLATE).items == []


def test_task_body_from_meeting_has_no_repeated_owner_or_checkbox(client, login, setup, db):
    """Lite review: the task body repeated the assignee and quoted a "[ ]" that looked clickable."""
    login(client, setup["ana"])
    m = client.post("/api/projects/priv/meetings", json={"raw": MINUTES}).json()
    assert client.post(f"/api/projects/priv/meetings/{m['id']}/extract").status_code == 200
    db.rollback()
    tasks = list(db.scalars(select(Task).order_by(Task.number)))
    ana_task = tasks[0]
    assert ana_task.assignee_user_id == setup["ana"].id
    assert "Owner named in the notes" not in ana_task.body
    assert "> Ana: rerun the baseline by 2026-11-10" in ana_task.body
    assert "[ ]" not in ana_task.body and "[x]" not in tasks[3].body
    # no member matched: the name stays in the body (and on the meeting page)
    assert "Owner named in the notes: **Chen**" in tasks[2].body
