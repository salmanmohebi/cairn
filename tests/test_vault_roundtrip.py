"""Module S round-trip guarantee (SPEC-V2 S.3, S.5.12): export(demo) -> delete the project from
the DB -> rebuild from the folder -> export again gives byte-identical files, and every content
row is equal (ids, numbers, links, votes, comments, events and hashes). Instance state that is
not in files (S.5.10, S.5.11) is left out: member scopes and preferences, pointer check status,
radar run results."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from cairn import demo
from cairn.config import Settings
from cairn.events import verify_chain
from cairn.models import (
    Attachment,
    Comment,
    DocVersion,
    Event,
    IdeaVote,
    Link,
    Membership,
    Pointer,
    Post,
    Project,
    RadarQuery,
    Reaction,
    Step,
)
from cairn.vault import engine, reader, registry
from cairn.vault.fmt import trunc_seconds


def _files(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
        and ".git" not in p.relative_to(root).parts
        and not p.relative_to(root).as_posix().startswith(".cairn/cache/")
    }


def _norm(v: Any) -> Any:
    if isinstance(v, datetime):
        return trunc_seconds(v)
    return v


def _row(row: Any, skip: tuple[str, ...] = ()) -> dict[str, Any]:
    cols = [c.key for c in type(row).__mapper__.column_attrs]
    out = {c: _norm(getattr(row, c)) for c in cols if c not in ("updated_at", *skip)}
    if isinstance(row, Pointer) and isinstance(out.get("meta"), dict):
        out["meta"] = {k: v for k, v in out["meta"].items() if k not in META_CHURN}
    return out


# Columns that are instance state or a cache, never in files (SPEC-V2 S.1): the GitHub cache of
# a repo (module K) and the secrets and view counts of a share link (module L).
INSTANCE_COLUMNS: dict[str, tuple[str, ...]] = {
    "repo": ("last_synced_at", "etag", "last_error", "cache"),
    "share": ("token_hash", "password_hash", "views", "last_viewed_at"),
    # churn fields, never in files (S.5.11)
    "pointers": ("status", "last_checked_at"),
    "radar_queries": ("last_run_at", "last_result"),
    # the pasted minutes: the meeting file holds the notes made from them, not a second copy
    # (final review: one copy of the action items in the file)
    "meeting": ("raw",),
}
# pointer `meta` keys that change on every check: in the database only (S.5.11)
META_CHURN = ("checked_on", "mtime")


def snapshot(db, project_id: str) -> dict[str, Any]:  # noqa: ANN001
    snap: dict[str, Any] = {}
    p = db.get(Project, project_id)
    # visibility is a permission: never in files (S.5.10); a restore starts private
    snap["project"] = _row(p, ("settings", "visibility")) | {
        "settings": {k: v for k, v in (p.settings or {}).items()}
    }
    for ser in registry.all_serializers():
        if ser.model is None or not hasattr(ser.model, "project_id"):
            continue
        rows = db.scalars(select(ser.model).where(ser.model.project_id == project_id))
        skip = INSTANCE_COLUMNS.get(ser.entity_type, ())
        snap[ser.entity_type] = sorted((_row(r, skip) for r in rows), key=lambda d: d["id"])
    for model in (Pointer, Post, Comment, RadarQuery, Attachment):
        rows = db.scalars(select(model).where(model.project_id == project_id))
        skip = INSTANCE_COLUMNS.get(model.__tablename__, ())
        snap[model.__tablename__] = sorted((_row(r, skip) for r in rows), key=lambda d: d["id"])
    from cairn.models import BoardNote

    snap["notes"] = sorted(
        (_row(r) for r in db.scalars(select(BoardNote).where(BoardNote.project_id == project_id))),
        key=lambda d: d["id"],
    )
    snap["links"] = sorted(
        (r.src_type, r.src_id, r.rel, r.dst_type, r.dst_id, r.note)
        for r in db.scalars(select(Link).where(Link.project_id == project_id))
    )
    snap["reactions"] = sorted(
        (r.target_type, r.target_id, r.kind, r.user_id, r.agent_id or "")
        for r in db.scalars(select(Reaction).where(Reaction.project_id == project_id))
    )
    snap["votes"] = sorted(
        (v.idea_id, v.user_id, v.value)
        for v in db.scalars(
            select(IdeaVote).where(IdeaVote.idea_id.in_([i["id"] for i in snap["idea"]]))
        )
    )
    # project.md holds a read-only copy of the members (handle, name, role; S.5.10)
    snap["members"] = sorted(
        (m.user_id, m.role, m.handle)
        for m in db.scalars(select(Membership).where(Membership.project_id == project_id))
    )
    # events are exact: every column (the hash chain must still verify)
    snap["events"] = [
        {
            c: getattr(e, c)
            for c in (
                "id",
                "seq",
                "ts",
                "actor_user_id",
                "actor_agent_id",
                "kind",
                "entity_type",
                "entity_id",
                "stage",
                "summary",
                "payload",
                "prev_hash",
                "hash",
                "created_at",
            )
        }
        for e in db.scalars(select(Event).where(Event.project_id == project_id).order_by(Event.seq))
    ]
    doc_ids = [d["id"] for d in snap["doc"]]
    snap["doc_versions"] = sorted(
        (_row(v) for v in db.scalars(select(DocVersion).where(DocVersion.doc_id.in_(doc_ids)))),
        key=lambda d: (d["doc_id"], d["version"]),
    )
    return snap


def test_demo_round_trip(settings: Settings, client, db, tmp_path) -> None:  # noqa: ANN001
    demo.seed(settings)
    db.expire_all()
    project = db.scalar(select(Project).where(Project.slug == demo.DEMO_SLUG))
    pid = project.id
    pdir = engine.project_dir(project.slug)
    # the folder was written while the demo was created; a full export changes nothing
    first = _files(pdir)
    assert "project.md" in first
    assert any(p.startswith(".cairn/events/") and p.endswith(".jsonl") for p in first)
    assert ".cairn/events.jsonl" not in first and ".cairn/links.yaml" not in first
    reader.export_project(db, project)
    db.commit()
    assert _files(pdir) == first, "export after incremental writes must be a no-op"
    assert any(p.startswith("ideas/") for p in first)
    assert any(p.endswith(".canvas") for p in first)
    assert any(p.startswith("comments/") for p in first)
    assert any(p.startswith("attachments/") for p in first)
    before = snapshot(db, pid)
    assert before["links"] and before["votes"] and before["comments"] and before["events"]

    # delete the project and everything in it from the DB (the folder stays)
    with engine.mode(db, "off"):
        db.delete(db.get(Project, pid))
        db.commit()
    db.expire_all()
    assert db.get(Project, pid) is None
    assert pdir.is_dir()

    report = reader.rebuild_project(db, pdir)
    db.commit()
    db.expire_all()
    assert report["problems"] == [], report["problems"]
    assert report["events"]["ok"], report["events"]
    after = snapshot(db, pid)
    for key in before:
        assert after[key] == before[key], key
    assert verify_chain(db, pid)["ok"]

    # export again into an empty folder: byte-identical
    settings.vault_dir = str(tmp_path / "second")
    project = db.get(Project, pid)
    reader.export_project(db, project)
    db.commit()
    second = _files(engine.project_dir(project.slug))
    assert sorted(second) == sorted(first)
    for path in first:
        assert second[path] == first[path], path


def test_export_2000_steps_is_fast(client, db, make_user, make_project) -> None:  # noqa: ANN001
    owner = make_user("perf@example.org", "Perf Owner")
    project = make_project(owner, slug="perf")
    with engine.mode(db, "off"):
        for i in range(2000):
            db.add(
                Step(
                    project_id=project.id,
                    title=f"Step number {i}",
                    stage="train",
                    why=f"Because {i}.",
                    how="python train.py\n\nwith a second line",
                    command=f"python train.py --seed {i}",
                    created_by_user_id=owner.id,
                )
            )
        db.commit()
    t0 = time.perf_counter()
    out = reader.export_project(db, project)
    db.commit()
    took = time.perf_counter() - t0
    assert out["written"] >= 2000
    assert took < 8.0, f"export of 2000 steps took {took:.1f}s"
    # a second export is a no-op and faster
    t0 = time.perf_counter()
    out = reader.export_project(db, project)
    db.commit()
    assert out["written"] == 0
    assert time.perf_counter() - t0 < took + 1
    # and the rebuild reads them back
    t0 = time.perf_counter()
    report = reader.rebuild_project(db, engine.project_dir("perf"), project)
    db.commit()
    assert report["entities"] == 2000
    assert time.perf_counter() - t0 < 30
    _ = datetime.now(UTC)
