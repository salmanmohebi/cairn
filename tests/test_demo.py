"""The fictional demo seed (cairn.demo) shows every module and can run twice."""

from __future__ import annotations

from sqlalchemy import func, select

from cairn import demo, entities
from cairn.config import Settings
from cairn.db import SessionLocal
from cairn.events import verify_chain
from cairn.links import Ref, impact
from cairn.models.core import Notification, Project, User


def test_demo_seed_covers_every_module(settings: Settings, client) -> None:  # noqa: ANN001
    info = demo.seed(settings)
    assert info["created"] is True
    assert demo.seed(settings)["created"] is False  # second run: no duplicates

    db = SessionLocal()
    try:
        project = db.scalar(select(Project).where(Project.slug == demo.DEMO_SLUG))
        assert project is not None and project.visibility == "public"
        assert verify_chain(db, project.id)["ok"]
        counts = {
            t: db.scalar(
                select(func.count()).select_from(k.model).where(k.model.project_id == project.id)
            )
            for t, k in entities.REGISTRY.items()
            if t != "project"
        }
        for t in (
            "location",
            "pointer",
            "issue",
            "annotation",
            "step",
            "finding",
            "decision",
            "task",
            "meeting",
            "doc",
            "comment",
            "paper",
            "suggestion",
            "idea",
            "board",
            "note",
            "attachment",
        ):
            assert counts[t] >= 1, t
        assert counts["dataset"] == 3 and counts["run"] >= 2 and counts["thread"] >= 2
        from cairn.models.data import Issue

        issue = db.scalar(select(Issue).where(Issue.project_id == project.id))
        hit = {i.ref.type for i in impact(db, Ref("issue", issue.id))}
        assert {"dataset", "run", "finding"} <= hit
        me = db.scalar(select(User).where(User.email == demo.DEMO_EMAIL))
        assert db.scalar(select(func.count()).where(Notification.user_id == me.id)) > 0
    finally:
        db.close()

    feed = client.get(f"/api/projects/{demo.DEMO_SLUG}/feed").json()
    kinds = {i["type"] for i in feed["items"]}
    assert {"idea", "finding", "thread", "decision", "issue"} <= kinds
