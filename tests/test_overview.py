"""Module G: project overview dashboard (GET /api/projects/{slug}/overview)."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from cairn.db import utcnow
from cairn.events import record_event
from cairn.models.core import Agent, Event
from cairn.models.data import Issue
from cairn.models.lit import Suggestion
from cairn.models.log import Step
from cairn.models.tasks import Decision, Task

STAGES = [
    "data",
    "design",
    "code",
    "train",
    "eval",
    "write",
    "submit",
    "review",
    "release",
    "other",
]


def _url(slug: str) -> str:
    return f"/api/projects/{slug}/overview"


def _seed(db, project, actor) -> None:
    """A small fictional project: steps, issues, tasks, decisions, suggestions (with events)."""
    pid = project.id
    steps = [
        ("data", "done", "Download snow cover tiles"),
        ("data", "done", "Clean cloud mask"),
        ("data", "failed", "Reproject to 1 km grid"),
        ("train", "running", "Train baseline U-Net"),
        ("eval", "planned", "Evaluate on 2020 winter"),
    ]
    for stage, status, title in steps:
        s = Step(project_id=pid, stage=stage, status=status, title=title, **actor.creator_fields())
        db.add(s)
        db.flush()
        record_event(
            db, pid, actor, "step.logged", "step", s.id, f"Logged step {title}", stage=stage
        )
    issues = [
        (1, "low", "open", "Typo in band names"),
        (2, "critical", "open", "Wrong time zone in tiles"),
        (3, "high", "confirmed", "Missing tiles in March"),
        (4, "critical", "fixed", "Old bug, now fixed"),
        (5, "medium", "open", "Unclear license"),
    ]
    for number, severity, status, title in issues:
        db.add(
            Issue(
                project_id=pid,
                number=number,
                title=title,
                severity=severity,
                status=status,
                **actor.creator_fields(),
            )
        )
    tasks = [
        (1, "todo", "normal"),
        (2, "doing", "low"),
        (3, "doing", "high"),
        (4, "review", "normal"),
        (5, "done", "normal"),
        (6, "backlog", "normal"),
    ]
    for number, status, priority in tasks:
        db.add(
            Task(
                project_id=pid,
                number=number,
                title=f"Task {number}",
                status=status,
                priority=priority,
                assignee_user_id=actor.user_id,
                due_date=date(2030, 1, number),
                **actor.creator_fields(),
            )
        )
    for number in (1, 2):
        db.add(
            Decision(
                project_id=pid,
                number=number,
                title=f"Decision {number}",
                status="accepted",
                **actor.creator_fields(),
            )
        )
    db.add(Suggestion(project_id=pid, title="Low score paper", score=0.2, source="radar"))
    db.add(Suggestion(project_id=pid, title="High score paper", score=0.9, source="agent"))
    db.add(Suggestion(project_id=pid, title="Old rejected paper", status="rejected"))
    db.commit()


def test_overview_empty_project(client, make_user, make_project, login):
    ana = make_user("ana@example.org", "Ana")
    project = make_project(ana, slug="empty")
    login(client, ana)
    r = client.get(_url("empty"))
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["slug"] == "empty" and data["start_here"] == ""
    assert [s["stage"] for s in data["stages"]] == STAGES
    assert all(s["steps"] == 0 and s["last_activity_at"] is None for s in data["stages"])
    assert data["issues"] == {
        "open_total": 0,
        "by_severity": {"critical": 0, "high": 0, "medium": 0, "low": 0},
        "items": [],
    }
    assert data["tasks"]["total"] == 0 and data["tasks"]["active"] == []
    assert data["latest_steps"] == [] and data["recent_decisions"] == []
    assert data["suggestions"] == {"pending_total": 0, "items": []}
    assert data["counts"]["members"] == 1 and data["counts"]["events"] == 1
    # the owner created the project just now, so the owner is "active now"
    assert [a["actor"]["user"]["name"] for a in data["active_now"]] == ["Ana"]
    assert data["active_now"][0]["last_url"] == f"/p/{project.slug}"
    assert data["last_event_at"] is not None


def test_overview_summarises_project(client, db, make_user, make_project, login, actor_for):
    ana = make_user("ana@example.org", "Ana")
    project = make_project(ana, slug="snow")
    _seed(db, project, actor_for(ana))
    login(client, ana)
    data = client.get(_url("snow")).json()

    stages = {s["stage"]: s for s in data["stages"]}
    assert stages["data"]["steps"] == 3
    assert stages["data"]["by_status"]["done"] == 2 and stages["data"]["by_status"]["failed"] == 1
    assert stages["train"]["by_status"]["running"] == 1
    assert stages["eval"]["steps"] == 1 and stages["write"]["steps"] == 0
    assert stages["data"]["last_activity_at"] is not None
    assert "Reproject" in stages["data"]["last_summary"]
    assert stages["write"]["last_activity_at"] is None

    issues = data["issues"]
    assert issues["open_total"] == 4  # fixed is not open
    assert issues["by_severity"] == {"critical": 1, "high": 1, "medium": 1, "low": 1}
    assert [i["number"] for i in issues["items"]] == [2, 3, 5, 1]  # most severe first
    assert issues["items"][0]["url"] == "/p/snow/issues/2"

    tasks = data["tasks"]
    assert tasks["by_status"] == {"backlog": 1, "todo": 1, "doing": 2, "review": 1, "done": 1}
    assert tasks["total"] == 6
    # doing before review; high priority first
    assert [t["number"] for t in tasks["active"]] == [3, 2, 4]
    assert tasks["active"][0]["assignee"]["user"]["name"] == "Ana"
    assert tasks["active"][0]["url"] == "/p/snow/tasks/3"

    assert len(data["latest_steps"]) == 5
    assert data["latest_steps"][0]["created_by"]["user"]["name"] == "Ana"
    assert data["latest_steps"][0]["url"].startswith("/p/snow/steps/")
    assert {d["number"] for d in data["recent_decisions"]} == {1, 2}
    assert data["recent_decisions"][0]["url"].startswith("/p/snow/decisions/")

    sugg = data["suggestions"]
    assert sugg["pending_total"] == 2
    assert [s["title"] for s in sugg["items"]] == ["High score paper", "Low score paper"]

    counts = data["counts"]
    assert counts["issues_open"] == 4 and counts["tasks_open"] == 5 and counts["steps"] == 5
    assert counts["decisions"] == 2

    # limit caps every list
    small = client.get(_url("snow"), params={"limit": 2}).json()
    assert len(small["latest_steps"]) == 2 and len(small["issues"]["items"]) == 2
    assert small["issues"]["open_total"] == 4


def test_active_now_shows_people_and_agents(
    client, db, make_user, make_project, login, make_agent_token, actor_for
):
    ana = make_user("ana@example.org", "Ana")
    bo = make_user("bo@example.org", "Bo")
    project = make_project(ana, slug="live")
    headers = make_agent_token(ana, agent_name="claude-code")
    agent = db.get(Agent, headers.agent_id)
    step = Step(project_id=project.id, stage="code", title="Write loader")
    db.add(step)
    db.flush()
    record_event(
        db,
        project.id,
        actor_for(ana, agent),
        "step.logged",
        "step",
        step.id,
        "Logged step Write loader",
        stage="code",
    )
    record_event(
        db, project.id, actor_for(ana, agent), "step.finished", "step", step.id, "Finished"
    )
    # Bo did something an hour ago: not active now
    old = record_event(db, project.id, actor_for(bo), "comment.added", "project", project.id, "x")
    old.ts = utcnow() - timedelta(hours=1)
    db.commit()

    login(client, ana)
    data = client.get(_url("live")).json()
    active = data["active_now"]
    assert len(active) == 2
    agent_row = next(a for a in active if a["actor"]["agent"])
    assert agent_row["actor"]["agent"]["name"] == "claude-code"
    assert agent_row["actor"]["user"]["name"] == "Ana"  # agent acts for Ana
    assert agent_row["events"] == 2
    assert agent_row["last_summary"] == "Finished"
    assert agent_row["last_url"] == f"/p/live/steps/{step.id}"
    human = next(a for a in active if not a["actor"]["agent"])
    assert human["actor"]["user"]["name"] == "Ana"
    assert all(a["actor"]["user"]["name"] != "Bo" for a in active)

    # a wider window includes Bo
    wide = client.get(_url("live"), params={"active_minutes": 120}).json()
    assert wide["active_minutes"] == 120
    assert any(a["actor"]["user"]["name"] == "Bo" for a in wide["active_now"])
    assert client.get(_url("live"), params={"active_minutes": 0}).status_code == 422

    # stage last activity comes from the event stage
    stages = {s["stage"]: s for s in data["stages"]}
    assert stages["code"]["last_summary"] == "Logged step Write loader"


def test_overview_permissions(
    client, anon_client, new_client, make_user, make_project, add_member, login, make_agent_token
):
    ana = make_user("ana@example.org")
    eve = make_user("eve@example.org")
    vic = make_user("vic@example.org")
    make_project(ana, "private", slug="secret")
    pub = make_project(ana, "public", slug="open")
    secret = make_project(ana, "private", slug="team")
    add_member(secret, vic, "viewer")

    # private: anonymous and outsiders get 404
    assert anon_client.get(_url("secret")).status_code == 404
    login(client, eve)
    assert client.get(_url("secret")).status_code == 404
    assert client.get(_url("nope")).status_code == 404
    # public: anyone can read, also anonymous
    r = anon_client.get(_url("open"))
    assert r.status_code == 200 and r.json()["project_id"] == pub.id
    assert client.get(_url("open")).status_code == 200
    # a viewer member can read a private project
    viewer = login(new_client(), vic)
    assert viewer.get(_url("team")).status_code == 200
    # an agent with a read-only token can read
    headers = make_agent_token(ana, scopes=("read",))
    assert anon_client.get(_url("team"), headers=headers).status_code == 200
    # a bad token is refused
    bad = {"Authorization": "Bearer cairn_not-a-token"}
    assert anon_client.get(_url("open"), headers=bad).status_code == 401


def test_start_here_edit_shows_in_overview(
    client, new_client, db, make_user, make_project, add_member, login, make_agent_token
):
    ana = make_user("ana@example.org", "Ana")
    vic = make_user("vic@example.org")
    project = make_project(ana, slug="intro")
    add_member(project, vic, "viewer")
    login(client, ana)
    r = client.patch(
        "/api/projects/intro", json={"start_here": "# Read this first\n\nSee [[issue:1]]."}
    )
    assert r.status_code == 200, r.text
    assert client.get(_url("intro")).json()["start_here"].startswith("# Read this first")
    # viewers cannot edit it
    viewer = login(new_client(), vic)
    assert viewer.patch("/api/projects/intro", json={"start_here": "x"}).status_code == 403
    # an agent with write scope can, and the event records the agent and the user
    headers = make_agent_token(ana)
    r = new_client().patch(
        "/api/projects/intro", json={"start_here": "agent text"}, headers=headers
    )
    assert r.status_code == 200, r.text
    ev = db.scalars(
        select(Event).where(Event.project_id == project.id).order_by(Event.seq.desc())
    ).first()
    assert ev.actor_agent_id == headers.agent_id and ev.actor_user_id == ana.id
    data = client.get(_url("intro")).json()
    assert data["start_here"] == "agent text"
    assert any(a["actor"]["agent"] for a in data["active_now"])
