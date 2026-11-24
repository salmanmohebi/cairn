"""The demo seed shows the pro-round features: agent sessions (with wrap-up notes, one working
now), the Demo User's own agent with proposals that wait, a follow-up meeting, a negative
result, three seeds of one run, a running run and a doc with live numbers."""

from __future__ import annotations

from sqlalchemy import select

from cairn import agent_sessions, demo
from cairn.config import Settings
from cairn.db import SessionLocal
from cairn.events import verify_chain
from cairn.models import Doc, Finding, Meeting, Project, Run


def test_demo_seed_shows_the_pro_round(settings: Settings, client, login) -> None:  # noqa: ANN001
    demo.seed(settings)
    db = SessionLocal()
    try:
        project = db.scalar(select(Project).where(Project.slug == demo.DEMO_SLUG))
        assert verify_chain(db, project.id)["ok"]
        items, total = agent_sessions.list_sessions(db, project.id, limit=50)
        who = {s["who"] for s in items}
        assert "claude-code (for Lena Novak)" in who and "codex (for Demo User)" in who
        assert total >= 4
        notes = [s for s in items if s["note"]]
        assert len(notes) >= 3
        # each session is one sitting (at most about 2 hours), not two weeks
        for s in items:
            assert (s["last_at"] - s["started_at"]).total_seconds() < 3 * 3600, s["who"]
        active = agent_sessions.active_sessions(db, project.id)
        assert any("claude-code" in s["who"] for s in active), [s["who"] for s in items]

        runs = list(db.scalars(select(Run).where(Run.project_id == project.id)))
        assert sum(1 for r in runs if r.name.startswith("unet-cloudmask-s")) == 3
        assert any(r.status == "running" for r in runs)
        results = list(db.scalars(select(Finding).where(Finding.project_id == project.id)))
        if hasattr(Finding, "outcome"):
            assert any(getattr(f, "outcome", "") == "negative" for f in results)
        meetings = list(db.scalars(select(Meeting).where(Meeting.project_id == project.id)))
        assert len(meetings) >= 2
        if hasattr(Meeting, "follow_up_of_id"):
            assert any(m.follow_up_of_id for m in meetings)
        docs = list(db.scalars(select(Doc).where(Doc.project_id == project.id)))
        assert any("```cairn-runs" in (d.body or "") for d in docs)
    finally:
        db.close()

    # the Agents page lists them for a member
    from cairn.models import User

    with SessionLocal() as s:
        me = s.scalar(select(User).where(User.email == demo.DEMO_EMAIL))
    c = login(client, me, demo.DEMO_PASSWORD)
    page = c.get(f"/api/projects/{demo.DEMO_SLUG}/agent-sessions", params={"unreviewed": True})
    assert page.status_code == 200 and page.json()["total"] >= 4
    st = c.get(f"/api/projects/{demo.DEMO_SLUG}/ai-use-statement")
    assert st.status_code == 200 and "codex" in st.json()["markdown"]
