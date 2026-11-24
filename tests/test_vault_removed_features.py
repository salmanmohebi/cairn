"""Features without pages any more (story chapters, idea boards, presentations, annotations):
their files stay in the project folder, show under All files, and a rebuild reads them without
an error and without losing a row."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import func, select

from cairn.db import next_number
from cairn.models import Annotation, Board, BoardNote, Chapter, Project
from cairn.vault import engine, reader

DECK = """---
marp: true
title: Group meeting
---

# Where we stand

---

## Results

- RMSE 0.81
"""


@pytest.fixture
def lab(db, new_client, make_user, make_project, login):  # noqa: ANN001
    lena = make_user("lena@example.org", "Lena Novak")
    p = make_project(lena, slug="lab", name="Lab")
    return {"p": p, "lena": lena, "c": login(new_client(), lena), "dir": engine.project_dir("lab")}


def _count(db, model) -> int:  # noqa: ANN001
    return db.scalar(select(func.count()).select_from(model)) or 0


def test_old_feature_files_survive_a_rebuild(lab, db) -> None:  # noqa: ANN001
    c = lab["c"]
    ds = c.post("/api/projects/lab/datasets", json={"name": "Snow daily"})
    assert ds.status_code == 201, ds.text
    pid, uid = lab["p"].id, lab["lena"].id
    db.rollback()
    who = {"created_by_user_id": uid}
    db.add(
        Chapter(
            project_id=pid,
            number=next_number(db, Chapter, pid),
            title="Data cleaning",
            stage="data",
            summary="We clean the masks.",
            status="done",
            start_date=date(2026, 10, 1),
            **who,
        )
    )
    board = Board(project_id=pid, title="Cloud gaps", prompt="What can we do?", **who)
    db.add(board)
    db.flush()
    db.add(BoardNote(project_id=pid, board_id=board.id, text="Mask cloudy pixels", **who))
    db.add(
        Annotation(
            project_id=pid,
            target_type="dataset",
            target_id=ds.json()["id"],
            label="Cloudy spring",
            body="Half cloudy in March.",
            **who,
        )
    )
    db.commit()
    deck = lab["dir"] / "presentations" / "group-meeting.md"
    deck.parent.mkdir(parents=True, exist_ok=True)
    deck.write_text(DECK)

    files = {p.relative_to(lab["dir"]).as_posix() for p in lab["dir"].rglob("*.md")}
    assert any(f.startswith("story/") for f in files), files
    assert any(f.startswith("boards/") for f in files), files
    assert any(f.startswith("annotations/") for f in files), files
    before = {m: _count(db, m) for m in (Chapter, Board, BoardNote, Annotation)}
    assert all(before.values()), before

    # the rows are gone from the index (a new server, a restore ...): the rebuild reads the files
    with engine.mode(db, "off"):
        for model in (BoardNote, Board, Chapter, Annotation):
            for row in db.scalars(select(model)):
                db.delete(row)
        db.commit()
    assert all(_count(db, m) == 0 for m in before)
    report = reader.rebuild_project(db, lab["dir"], db.get(Project, pid))
    db.commit()
    assert report["problems"] == [], report["problems"]
    after = {m: _count(db, m) for m in (Chapter, Board, BoardNote, Annotation)}
    assert after == before
    assert deck.read_text() == DECK  # a deck is a plain file: never rewritten

    # All files lists them
    tree = c.get("/api/projects/lab/files/tree")
    assert tree.status_code == 200, tree.text
    text = tree.text
    for folder in ("story", "boards", "presentations", "annotations"):
        assert folder in text, folder
    raw = c.get("/api/projects/lab/files/raw", params={"path": "presentations/group-meeting.md"})
    assert raw.status_code == 200 and "Where we stand" in raw.text

    # their old pages and routes are gone
    for path in ("story", "boards", "presentations", "overview", "digest", "annotations"):
        assert c.get(f"/api/projects/lab/{path}").status_code in (404, 405), path
