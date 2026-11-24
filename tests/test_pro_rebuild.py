"""Pro round, gate: the demo (with every pro feature) rebuilt from its project folder keeps
everything the pro round added: pinned data versions, the run's end reason, output and patch,
result outcomes and pinned checks (and so the trust chips), meeting follow-ups, the marked
answer of a comment thread, and the agent work sessions (with wrap-up notes and reviews)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from cairn import agent_sessions, demo, experiments, trust
from cairn.config import Settings
from cairn.models import Comment, Finding, Meeting, Project, Run, Step
from cairn.vault import engine, reader


def _pro_state(db, project: Project) -> dict[str, Any]:  # noqa: ANN001
    pid = project.id
    runs = list(db.scalars(select(Run).where(Run.project_id == pid).order_by(Run.id)))
    steps = list(db.scalars(select(Step).where(Step.project_id == pid).order_by(Step.id)))
    results = list(
        db.scalars(select(Finding).where(Finding.project_id == pid).order_by(Finding.id))
    )
    meetings = list(db.scalars(select(Meeting).where(Meeting.project_id == pid)))
    answers = list(
        db.scalars(select(Comment).where(Comment.project_id == pid, Comment.is_answer.is_(True)))
    )
    sessions, _ = agent_sessions.list_sessions(db, pid, limit=100)
    uses = experiments.data_use_out(db, project, runs)
    return {
        "run_pins": {r.id: r.data_used for r in runs if r.data_used},
        "step_pins": {s.id: s.data_used for s in steps if s.data_used},
        "run_extras": {
            r.id: (r.end_reason, r.output_tail, r.patch)
            for r in runs
            if r.end_reason or r.output_tail or r.patch
        },
        "data_changed": sorted(rid for rid, items in uses.items() if any(u.changed for u in items)),
        "outcomes": {f.id: f.outcome for f in results},
        "pins": {
            f.id: (f.checked_sha, f.checked_evidence_sha, list(f.check_items or []))
            for f in results
            if f.checked_sha
        },
        "chips": {
            k: (v.state, v.label)
            for k, v in trust.finding_trust_states(db, project, results).items()
        },
        "run_chips": {
            k: (v.state, v.label) for k, v in trust.run_trust_states(db, project, runs).items()
        },
        "follow_ups": sorted((m.id, m.follow_up_of_id) for m in meetings if m.follow_up_of_id),
        "answers": sorted(c.id for c in answers),
        "sessions": sorted(
            (s["id"], s["who"], s["note"], bool(s["reviewed_at"]), s["n_events"]) for s in sessions
        ),
    }


def test_demo_pro_features_survive_a_rebuild(settings: Settings, client, db) -> None:  # noqa: ANN001
    demo.seed(settings)
    db.expire_all()
    project = db.scalar(select(Project).where(Project.slug == demo.DEMO_SLUG))
    pid = project.id
    pdir = engine.project_dir(project.slug)
    before = _pro_state(db, project)
    # the demo has every pro feature, so the check below means something
    assert before["run_pins"] and before["step_pins"] and before["run_extras"]
    assert before["data_changed"], "the station data changed since its evaluation run"
    assert "negative" in before["outcomes"].values()
    assert before["pins"]
    assert any(state == "needs_check" for state, _ in before["chips"].values())
    assert before["follow_ups"] and before["answers"]
    assert len(before["sessions"]) >= 4 and any(note for _i, _w, note, _r, _n in before["sessions"])

    with engine.mode(db, "off"):
        db.delete(db.get(Project, pid))
        db.commit()
    db.expire_all()
    report = reader.rebuild_project(db, pdir)
    db.commit()
    db.expire_all()
    assert report["problems"] == [], report["problems"]
    project = db.get(Project, pid)
    agent_sessions.reindex(db, pid)
    db.commit()
    after = _pro_state(db, project)
    for key in before:
        assert after[key] == before[key], key
