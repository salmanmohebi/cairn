"""Print a JSON snapshot of one project in a Cairn database (read only), for comparing a
database with the one `cairn vault rebuild` makes from the folder.

    PYTHONPATH=<cairn src> python vault_snapshot.py <database url> <vault dir> <slug>

Output: {"counts": {table: n}, "links": [...], "runs": {...}, "trust": {...}, "items": {...}}
"""

from __future__ import annotations

import json
import sys


def main() -> None:
    db_url, vault_dir, slug = sys.argv[1:4]
    from cairn.config import Settings, set_settings

    s = Settings(
        database_url=db_url,
        vault_dir=vault_dir,
        vault_watch=False,
        vault_git=False,
        background_jobs=False,
        db_init="none",
        attachments_dir=vault_dir + "/../attachments",
    )
    set_settings(s)
    from cairn.app import init_database

    init_database(s)
    from sqlalchemy import inspect, select, text

    from cairn import models as M  # noqa: N812
    from cairn import trust
    from cairn.db import SessionLocal

    db = SessionLocal()
    p = db.scalar(select(M.Project).where(M.Project.slug == slug))
    assert p is not None, f"no project {slug}"
    bind = db.get_bind()
    counts = {}
    for t in inspect(bind).get_table_names():
        cols = {c["name"] for c in inspect(bind).get_columns(t)}
        if "project_id" in cols:
            counts[t] = db.execute(
                text(f"SELECT count(*) FROM {t} WHERE project_id=:p"), {"p": p.id}
            ).scalar()
    ids = set()
    for model in (
        M.Step,
        M.Run,
        M.Finding,
        M.Dataset,
        M.Issue,
        M.Decision,
        M.Task,
        M.Idea,
        M.Doc,
        M.Comment,
        M.Meeting,
    ):
        ids |= {r.id for r in db.scalars(select(model).where(model.project_id == p.id))}
    links = sorted(
        (lk.src_type, lk.src_id, lk.rel, lk.dst_type, lk.dst_id, lk.stance)
        for lk in db.scalars(select(M.Link))
        if lk.src_id in ids or lk.dst_id in ids
    )
    runs = {
        r.id: {
            "name": r.name,
            "status": r.status,
            "group": r.group,
            "metrics": r.metrics,
            "config": r.config,
            # night build fields (None on older builds)
            "rerun_of": getattr(r, "rerun_of_id", None),
            "rerun_kind": getattr(r, "rerun_kind", None),
            "tracker_url": getattr(r, "tracker_url", None),
            "seed": getattr(r, "seed", None),
        }
        for r in db.scalars(select(M.Run).where(M.Run.project_id == p.id))
    }
    files = sorted(
        (
            a.target_type,
            a.target_id,
            a.filename,
            a.sha256,
            a.size_bytes,
            getattr(a, "produced_by_run_id", None),
            a.caption,
        )
        for a in db.scalars(select(M.Attachment).where(M.Attachment.project_id == p.id))
    )
    tr = {}
    for model, et in ((M.Finding, "finding"), (M.Run, "run")):
        for r in db.scalars(select(model).where(model.project_id == p.id)):
            st = trust.trust_state(db, p, et, r) or {}
            tr[f"{et}:{r.id}"] = {
                "state": st.get("state"),
                "label": st.get("label"),
                "reason": st.get("reason"),
            }
    items = {}
    for model, et, field in (
        (M.Step, "step", "title"),
        (M.Finding, "finding", "title"),
        (M.Issue, "issue", "status"),
        (M.Task, "task", "status"),
        (M.Decision, "decision", "status"),
        (M.Idea, "idea", "status"),
    ):
        for r in db.scalars(select(model).where(model.project_id == p.id)):
            items[f"{et}:{r.id}"] = getattr(r, field, None)
    sessions = None
    if "--sessions" in sys.argv:  # the Agents page way: build the index from the events
        from cairn import agent_sessions

        agent_sessions.ensure_index(db, p.id)
        db.commit()
        sessions = sorted(
            (r.id, r.note or "")
            for r in db.scalars(
                select(agent_sessions.AgentSession).where(
                    agent_sessions.AgentSession.project_id == p.id
                )
            )
        )
    print(
        json.dumps(
            {
                "project_id": p.id,
                "sessions": sessions,
                "counts": counts,
                "links": links,
                "runs": runs,
                "files": files,
                "trust": tr,
                "items": items,
            },
            default=str,
        )
    )


if __name__ == "__main__":
    main()
