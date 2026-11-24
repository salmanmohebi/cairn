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
            "attachment",
        ):
            assert counts[t] >= 1, t
        for t in ("annotation", "board", "note", "chapter"):  # removed features: not seeded
            assert counts[t] == 0, t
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


def test_demo_seed_has_v2_content(settings: Settings, client) -> None:  # noqa: ANN001
    """SPEC-V2 quality bar: a submission with review points, a share link, a fictional repo (no
    network), margin comments with a suggestion, a free file, guests, "Where we stand"."""
    from pathlib import Path

    info = demo.seed(settings)
    assert info["share_path"].startswith("/s/")
    slug = demo.DEMO_SLUG
    share = client.get(f"/api{info['share_path'].replace('/s/', '/share/', 1)}").json()
    assert share["kind"] == "section" and share["items"]
    sub = client.get(f"/api/projects/{slug}/submissions").json()["items"][0]
    detail = client.get(f"/api/projects/{slug}/submissions/{sub['id']}").json()
    points = [p for g in detail["reviewers"] for p in g["points"]]
    assert {p["reviewer"] for p in points} == {"R1", "R2"}
    assert {p["status"] for p in points} == {"todo", "drafted", "done", "wont_address"}
    repo = client.get(f"/api/projects/{slug}/repos/example-lab/snow-model").json()
    assert repo["counts"]["open_issues"] >= 1 and repo["counts"]["commits"] == 3
    commits = client.get(f"/api/projects/{slug}/repos/example-lab/snow-model/commits").json()
    assert any(c.get("steps") for c in commits)
    docs = client.get(f"/api/projects/{slug}/docs").json()["items"]
    plan = next(d for d in docs if d["title"] == "Evaluation plan")
    comments = client.get(
        f"/api/projects/{slug}/comments", params={"target_type": "doc", "target_id": plan["id"]}
    ).json()["items"]
    assert any(c["anchor"] for c in comments)
    assert any(c.get("suggestion_status") == "open" for c in comments)
    roles = {m["role"] for m in client.get(f"/api/projects/{slug}/members").json()}
    assert {"owner", "editor", "commenter", "guest"} <= roles
    status = client.get(f"/api/projects/{slug}/status").json()
    assert status["summary"] and status["models"]["groups"] and status["questions"]["items"]
    assert {i["type"] for i in status["questions"]["items"]} == {"thread"}
    folder = Path(settings.vault_dir) / slug
    assert (folder / "notes" / "reading-group.md").is_file()
    assert any((folder / "submissions").glob("*.md")) and (folder / "status.md").is_file()
    assert (folder / "repos" / "example-lab__snow-model.md").is_file()
