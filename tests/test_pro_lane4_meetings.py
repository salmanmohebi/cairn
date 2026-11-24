"""M8 (pro round, lane 4): meetings that follow up.

A new meeting can follow up an earlier one: its notes start with "Open from last time" (tasks
from the earlier meeting that are not done) and "Since last time" (per attendee: results,
decisions, data issues and finished steps, as links). Ticking an open line closes the task.
The link to the earlier meeting is in the meeting file (`follow_up_of:`) and comes back in a
rebuild."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import select

from cairn.api.meetings import FOLLOW_OPEN, FOLLOW_SINCE, parse_minutes
from cairn.models import Project
from cairn.models.docs import Meeting
from cairn.models.tasks import Task
from cairn.vault import engine, reader
from cairn.vault.fmt import parse_file

M = "/api/projects/lab/meetings"

FIRST = """## Discussion

- The grid.

## Action items

- [ ] Ana: rerun the baseline
- [ ] Ben: check the snow mask
- [ ] Ben: write the intro
"""


@pytest.fixture
def lab(db, new_client, make_user, make_project, add_member, login):  # noqa: ANN001
    ana = make_user("ana@example.org", "Ana Rossi")
    ben = make_user("ben@example.org", "Ben Weber")
    p = make_project(ana, slug="lab", name="Lab")
    add_member(p, ben, "editor")
    return {
        "p": p,
        "db": db,
        "ana": login(new_client(), ana),
        "ben": login(new_client(), ben),
        "dir": engine.project_dir("lab"),
    }


def _first_meeting(lab) -> dict:  # noqa: ANN001
    r = lab["ana"].post(
        M,
        json={
            "title": "Weekly sync",
            "date": (dt.date.today() - dt.timedelta(days=7)).isoformat(),
            "attendees": ["Ana", "Ben"],
            "notes": FIRST,
        },
    )
    assert r.status_code == 201, r.text
    m = r.json()
    r = lab["ana"].post(f"{M}/{m['id']}/extract")
    assert r.status_code == 200 and len(r.json()["created"]) == 3
    return lab["ana"].get(f"{M}/{m['id']}").json()


def test_follow_up_prefills_open_items_and_since_last_time(lab) -> None:  # noqa: ANN001
    first = _first_meeting(lab)
    tasks = {t["title"]: t for t in first["tasks"]}
    # one task is done, so it is not "open from last time"
    done = tasks["Write the intro"]
    assert (
        lab["ben"]
        .patch(f"/api/projects/lab/tasks/{done['number']}", json={"status": "done"})
        .status_code
        == 200
    )
    # Ben records work since the last meeting
    ben = lab["ben"]
    assert (
        ben.post(
            "/api/projects/lab/findings", json={"title": "UNet beats the baseline"}
        ).status_code
        == 201
    )
    assert (
        ben.post(
            "/api/projects/lab/decisions", json={"title": "Use the 1 km grid", "decision": "Yes."}
        ).status_code
        == 201
    )
    assert (
        ben.post("/api/projects/lab/issues", json={"title": "NaN tiles in 2003"}).status_code == 201
    )
    assert (
        ben.post(
            "/api/projects/lab/steps", json={"title": "Regrid ERA5", "status": "done"}
        ).status_code
        == 201
    )
    assert (
        ben.post(
            "/api/projects/lab/steps", json={"title": "Still running", "status": "running"}
        ).status_code
        == 201
    )

    # the preview: default = the newest meeting with the same title
    pre = lab["ana"].get(f"{M}/follow-up", params={"title": "weekly  SYNC"}).json()
    assert pre["previous"]["id"] == first["id"]
    assert pre["attendees"] == ["Ana", "Ben"]
    assert {t["title"] for t in pre["open_tasks"]} == {"Rerun the baseline", "Check the snow mask"}
    # another title: nothing to follow up
    assert (
        lab["ana"].get(f"{M}/follow-up", params={"title": "Paper sync"}).json()["previous"] is None
    )

    r = lab["ana"].post(
        M, json={"title": "Weekly sync", "follow_up_of": "last", "from_template": True}
    )
    assert r.status_code == 201, r.text
    new = r.json()
    assert new["follow_up_of"]["id"] == first["id"]
    assert new["attendees"] == ["Ana", "Ben"]
    notes = new["notes"]
    assert (
        notes.index(f"## {FOLLOW_OPEN}")
        < notes.index(f"## {FOLLOW_SINCE}")
        < notes.index("## Action items")
    )
    open_part = notes.split(f"## {FOLLOW_SINCE}")[0]
    assert (
        "Rerun the baseline (Ana Rossi)" in open_part
        and "Check the snow mask (Ben Weber)" in open_part
    )
    assert "Write the intro" not in open_part
    since = notes.split(f"## {FOLLOW_SINCE}")[1].split("## Discussion")[0]
    assert "**Ben Weber**" in since and "**Ana Rossi**" in since
    assert "- Results: [[" in since and "UNet beats the baseline" in since
    assert "- Decisions: [[" in since and "Use the 1 km grid" in since
    assert "- Data issues: [[" in since and "NaN tiles in 2003" in since
    assert (
        "- Finished steps: [[" in since and "Regrid ERA5" in since and "Still running" not in since
    )
    assert "Nothing new in Cairn." in since  # Ana recorded nothing
    # the earlier meeting points to its follow-up
    assert lab["ana"].get(f"{M}/{first['id']}").json()["next_meeting"]["id"] == new["id"]

    # extracting the new notes makes no copies of the open tasks or decisions from "since"
    r = lab["ana"].post(f"{M}/{new['id']}/extract", params={"dry_run": True}).json()
    assert r["items"] == []
    assert parse_minutes(notes).items == []

    # ticking an open line closes the task it links to
    ticked = notes.replace("- [ ] ", "- [x] ", 1)
    r = lab["ana"].patch(f"{M}/{new['id']}", json={"notes": ticked})
    assert r.status_code == 200, r.text
    db = lab["db"]
    db.expire_all()
    t = db.scalars(select(Task).where(Task.title == "Rerun the baseline")).one()
    assert t.status == "done"

    # a third meeting still carries the task that is open (it came from the first meeting)
    third = lab["ana"].post(M, json={"title": "Weekly sync", "follow_up_of": new["id"]}).json()
    open3 = third["notes"].split(f"## {FOLLOW_SINCE}")[0]
    assert "Check the snow mask" in open3 and "Rerun the baseline" not in open3
    assert third["follow_up_of"]["id"] == new["id"]


def test_follow_up_is_in_the_file_and_survives_a_rebuild(lab) -> None:  # noqa: ANN001
    first = _first_meeting(lab)
    new = lab["ana"].post(M, json={"title": "Weekly sync", "follow_up_of": first["id"]}).json()
    db = lab["db"]
    db.expire_all()
    path = next((lab["dir"] / "meetings").glob("*.md"), None)
    assert path is not None
    files = {p.name: p for p in (lab["dir"] / "meetings").glob("*.md")}
    texts = [p.read_text() for p in files.values()]
    follow = [t for t in texts if "follow_up_of:" in t]
    assert len(follow) == 1, texts
    fm, body = parse_file(follow[0])
    assert str(fm["follow_up_of"]).startswith("[[")
    assert f"## {FOLLOW_OPEN}" in body
    # rebuild the database from the folder: the link comes back
    db.rollback()
    project = db.get(Project, lab["p"].id)
    reader.rebuild_project(db, lab["dir"], project)
    db.commit()
    db.expire_all()
    m = db.get(Meeting, new["id"])
    assert m is not None and m.follow_up_of_id == first["id"]


def test_follow_up_errors_and_permissions(lab, make_user, new_client, login, add_member) -> None:  # noqa: ANN001
    r = lab["ana"].post(M, json={"title": "X", "follow_up_of": "no-such-meeting"})
    assert r.status_code == 404
    # "last" without an earlier meeting with that title is a normal new meeting
    r = lab["ana"].post(
        M, json={"title": "Brand new", "follow_up_of": "last", "from_template": True}
    )
    assert r.status_code == 201 and r.json()["follow_up_of"] is None
    assert FOLLOW_OPEN not in r.json()["notes"]
    # viewers may preview, not create
    vic = make_user("vic@example.org", "Vic")
    add_member(lab["p"], vic, "viewer")
    v = login(new_client(), vic)
    assert v.get(f"{M}/follow-up", params={"title": "Brand new"}).status_code == 200
    assert v.post(M, json={"title": "Brand new", "follow_up_of": "last"}).status_code == 403
