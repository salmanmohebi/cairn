"""Regression tests (audit round 2): the Story path does not jump when unrelated items are
added, paper submissions put the project in Submit / Review, and the demo's decisions keep their
(back-dated) dates."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from cairn import demo
from cairn.db import SessionLocal, utcnow
from cairn.models import Decision, Project, Step


def _ago(days: float):  # noqa: ANN202
    return utcnow() - timedelta(days=days)


def _story(c, slug: str) -> dict:  # noqa: ANN001
    r = c.get(f"/api/projects/{slug}/story")
    assert r.status_code == 200, r.text
    out = r.json()
    out["by"] = {s["stage"]: s for s in out["stages"]}
    return out


def test_unrelated_items_do_not_move_you_are_here(
    db, client, login, make_user, make_project, actor_for
) -> None:  # noqa: ANN001
    ana = make_user("ana@example.org", "Ana")
    p = make_project(ana, "private", slug="lab", name="Lab")
    who = actor_for(ana).creator_fields()
    for title, stage, days in (
        ("Download", "data", 60),
        ("Regrid", "data", 58),
        ("Write loader", "code", 4),
    ):
        db.add(
            Step(
                project_id=p.id,
                title=title,
                stage=stage,
                status="done",
                started_at=_ago(days),
                **who,
            )
        )
    db.add(
        Decision(
            project_id=p.id,
            number=1,
            title="Use 1 km",
            status="accepted",
            decided_on=_ago(59).date(),
            **who,
        )
    )
    db.commit()
    c = login(client, ana)
    before = _story(c, "lab")
    assert before["here"] == "code"
    assert before["by"]["data"]["counts"]["by_type"]["decision"] == 1
    # a task with another stage, and an accepted decision made today, change nothing
    assert (
        c.post(
            "/api/projects/lab/tasks", json={"title": "Train later", "stage": "train"}
        ).status_code
        == 201
    )
    r = c.post(
        "/api/projects/lab/decisions", json={"title": "Keep the split", "status": "accepted"}
    )
    assert r.status_code == 201, r.text
    after = _story(c, "lab")
    assert after["here"] == "code"
    assert after["by"]["data"]["counts"]["by_type"]["decision"] == 1
    assert after["by"]["train"]["status"] == "not_started"


def test_demo_story_is_in_review_with_the_paper(settings, client) -> None:  # noqa: ANN001
    demo.seed(settings)
    with SessionLocal() as db:
        pid = db.scalar(select(Project.id).where(Project.slug == demo.DEMO_SLUG))
        decided = [
            (d.number, d.decided_on)
            for d in db.scalars(select(Decision).where(Decision.project_id == pid))
            if d.decided_on is not None
        ]
    # decisions keep the day they were made in the demo's history, not the seed day
    assert decided and all(day < date.today() for _n, day in decided if _n > 1), decided
    story = _story(client, demo.DEMO_SLUG)
    assert story["here"] == "review", [(s["stage"], s["status"]) for s in story["stages"]]
    assert story["by"]["submit"]["status"] == "done"
    assert story["by"]["review"]["counts"]["by_type"].get("decision", 0) == 0
