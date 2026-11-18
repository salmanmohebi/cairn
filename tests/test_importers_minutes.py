"""Module H: minutes importer (parser + idempotent import). All names here are fictional."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from cairn import search
from cairn.importers import run_import
from cairn.importers.minutes import parse_action, parse_date, parse_minutes
from cairn.models.core import Event
from cairn.models.docs import Meeting
from cairn.models.tasks import Decision, Task

MINUTES = """Meeting notes template
Date
[Date]
Attendees
[Name], [Name]
Notes
Action items
[Task] - [Owner]

# Weekly sync
Date
Nov 3, 2026
Attendees
Ada Lovelace, Ben, Cleo
Notes
- We looked at the new loss.
### Snow mask
- Decision: use the 2020 split for validation.
Action Items
- Re-run the baseline - Ben
- [x] Fix the loader - Ada
- Cleo: check the snow mask
- Write the summary (done)
- Make sure the eval is done by Friday
- [Task] - [Owner]

**Date:** 2026-11-10
**Attendees:** Ada and Ben
**Notes**
Short meeting.
**Action items**
* @ben upload the checkpoints
"""


def test_parse_dates():
    assert parse_date("Nov 3, 2026") == date(2026, 11, 3)
    assert parse_date("Monday, 3rd November 2026") == date(2026, 11, 3)
    assert parse_date("2026-11-03") == date(2026, 11, 3)
    assert parse_date("03.11.2026") == date(2026, 11, 3)
    assert parse_date("11/13/2026") == date(2026, 11, 13)
    assert parse_date("Sept 9, 2026") == date(2026, 9, 9)
    assert parse_date("[Date]") is None


def test_parse_actions():
    a = parse_action("- Re-run the baseline - Ben")
    assert (a.title, a.owner, a.done) == ("Re-run the baseline", "Ben", False)
    a = parse_action("- [x] Train model (Lea)")
    assert (a.title, a.owner, a.done) == ("Train model", "Lea", True)
    a = parse_action("Fix loader - Sara - done")
    assert (a.title, a.owner, a.done) == ("Fix loader", "Sara", True)
    assert parse_action("The split was done.").done is True
    assert parse_action("Make sure the eval is done by Friday").done is False
    assert parse_action("Fix the loader - by Friday").owner == ""
    assert parse_action("[Task] - [Owner]") is None
    assert parse_action("Note: something", {"sara"}).owner == ""
    assert parse_action("Sara: check data", {"sara"}).owner == "Sara"


def test_parse_minutes_blocks():
    blocks, _ = parse_minutes(MINUTES)
    assert [b.date for b in blocks] == [None, date(2026, 11, 3), date(2026, 11, 10)]
    weekly = blocks[1]
    assert weekly.title == "Weekly sync"
    assert weekly.attendees == ["Ada Lovelace", "Ben", "Cleo"]
    assert "### Snow mask" in weekly.notes  # a heading inside notes stays in the notes
    assert weekly.decisions == ["use the 2020 split for validation."]
    assert [(a.title, a.owner, a.done) for a in weekly.actions] == [
        ("Re-run the baseline", "Ben", False),
        ("Fix the loader", "Ada", True),
        ("check the snow mask", "Cleo", False),
        ("Write the summary", "", True),
        ("Make sure the eval is done by Friday", "", False),
    ]
    assert weekly.raw.startswith("# Weekly sync\nDate\nNov 3, 2026")
    short = blocks[2]
    assert short.attendees == ["Ada", "Ben"]
    assert short.notes == "Short meeting."
    assert short.actions[0].owner == "ben"


def test_import_minutes_creates_and_is_idempotent(
    db, make_user, make_project, add_member, actor_for
):
    ada = make_user("ada@example.org", "Ada Lovelace")
    ben = make_user("ben@example.org", "Ben Example")
    p = make_project(ada)
    add_member(p, ben, "editor")
    actor = actor_for(ada)

    res = run_import(db, p, actor, "minutes", MINUTES)
    db.commit()
    assert res.created == 2 + 6 + 1  # 2 meetings, 6 tasks, 1 decision
    # the template block is skipped quietly; Cleo is not a member
    assert res.warnings == ['No project member matches the owner "Cleo" of "check the snow mask".']
    meetings = list(db.scalars(select(Meeting).where(Meeting.project_id == p.id)))
    assert {m.date for m in meetings} == {date(2026, 11, 3), date(2026, 11, 10)}
    tasks = {t.title: t for t in db.scalars(select(Task).where(Task.project_id == p.id))}
    assert tasks["Re-run the baseline"].assignee_user_id == ben.id
    assert tasks["Re-run the baseline"].status == "todo"
    assert tasks["Fix the loader"].assignee_user_id == ada.id
    assert tasks["Fix the loader"].status == "done"
    assert tasks["@ben upload the checkpoints"].assignee_user_id == ben.id
    assert tasks["check the snow mask"].assignee_user_id is None
    assert "Owner: Cleo" in tasks["check the snow mask"].body
    assert {t.number for t in tasks.values()} == set(range(1, 7))
    weekly = next(m for m in meetings if m.title == "Weekly sync")
    assert all(
        t.source_meeting_id == weekly.id
        for t in tasks.values()
        if t.title in ("Re-run the baseline", "Fix the loader")
    )
    d = db.scalar(select(Decision).where(Decision.project_id == p.id))
    assert d.status == "accepted" and d.decided_on == date(2026, 11, 3)

    # events carry source "import" and the actor
    ev = list(
        db.scalars(select(Event).where(Event.project_id == p.id, Event.kind == "task.created"))
    )
    assert len(ev) == 6
    assert all(e.payload["source"] == "import" and e.actor_user_id == ada.id for e in ev)
    assert db.scalar(select(Event).where(Event.kind == "import.completed")) is not None
    hits, total = search.search(db, p.id, "baseline")
    assert total >= 1

    # re-import: nothing new
    again = run_import(db, p, actor, "minutes", MINUTES)
    db.commit()
    assert (again.created, again.updated) == (0, 0)
    assert again.skipped == 9
    assert db.scalar(select(Event).where(Event.kind == "import.completed").offset(1)) is None


def test_reimport_updates_meeting_and_marks_task_done(db, make_user, make_project, actor_for):
    ada = make_user("ada@example.org", "Ada Lovelace")
    p = make_project(ada)
    actor = actor_for(ada)
    first = "Date\nNov 3, 2026\nNotes\nOne\nAction items\n- Clean the data\n"
    run_import(db, p, actor, "minutes", first)
    db.commit()
    second = (
        "Date\nNov 3, 2026\nNotes\nOne, edited\nAction items\n- [x] Clean the data\n- New task\n"
    )
    res = run_import(db, p, actor, "minutes", second)
    db.commit()
    actions = {
        (i.type, i.title.split(" ", 1)[-1] if i.type == "task" else "", i.action) for i in res.items
    }
    assert ("meeting", "", "updated") in actions
    assert ("task", "Clean the data", "updated") in actions
    assert ("task", "New task", "created") in actions
    t = db.scalar(select(Task).where(Task.title == "Clean the data"))
    assert t.status == "done"
    m = db.scalar(select(Meeting).where(Meeting.project_id == p.id))
    assert m.notes == "One, edited"
    moved = db.scalar(select(Event).where(Event.kind == "task.moved"))
    assert moved.payload == {
        "from": "todo",
        "to": "done",
        "number": t.number,
        "source": "import",
        "importer": "minutes",
    }


def test_bad_date_warns_and_no_meetings_errors(db, make_user, make_project, actor_for):
    import pytest

    from cairn.importers import ImportFormatError

    ada = make_user("ada@example.org")
    p = make_project(ada)
    res = run_import(db, p, actor_for(ada), "minutes", "Date\nsometime soon\nNotes\nx\n")
    assert res.created == 0 and "could not read the date" in res.warnings[0]
    with pytest.raises(ImportFormatError):
        run_import(db, p, actor_for(ada), "minutes", "just some text\nwithout dates\n")


def test_parse_actions_email_and_full_name_owners():
    a = parse_action("ada@example.org: Build the global store")
    assert (a.title, a.owner) == ("Build the global store", "ada@example.org")
    a = parse_action("Run inference on the test region - ben.example@example.org")
    assert (a.title, a.owner) == ("Run inference on the test region", "ben.example@example.org")
    a = parse_action("ada@example.org Write the report")
    assert (a.title, a.owner) == ("Write the report", "ada@example.org")
    a = parse_action("Ada Lovelace Finish the evaluation", {"ada lovelace", "ada"})
    assert (a.title, a.owner) == ("Finish the evaluation", "Ada Lovelace")
    # a first name alone at the start is not taken as the owner (too ambiguous)
    assert parse_action("Ada checks the data", {"ada"}).owner == ""
    # stray fragments are skipped
    assert parse_action("S") is None
    assert parse_action("- x") is None


def test_import_minutes_matches_owner_by_email_and_full_name(
    db, make_user, make_project, add_member, actor_for
):
    ada = make_user("ada@example.org", "Ada Lovelace")
    ben = make_user("ben@example.org", "Ben Example")
    p = make_project(ada)
    add_member(p, ben, "editor")
    text = (
        "Date\nNov 3, 2026\nAttendees\nAda, Ben\nNotes\nx\nAction items\n"
        "ada@example.org: Build the global store\n"
        "Check the gauges - ben.example@other.org\n"
        "Ada Lovelace Finish the evaluation\n"
        "S\n"
    )
    res = run_import(db, p, actor_for(ada), "minutes", text)
    db.commit()
    assert res.warnings == []
    tasks = {t.title: t for t in db.scalars(select(Task).where(Task.project_id == p.id))}
    assert set(tasks) == {"Build the global store", "Check the gauges", "Finish the evaluation"}
    assert tasks["Build the global store"].assignee_user_id == ada.id
    assert tasks["Check the gauges"].assignee_user_id == ben.id  # name from the email
    assert tasks["Finish the evaluation"].assignee_user_id == ada.id
