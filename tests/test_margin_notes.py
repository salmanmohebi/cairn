"""Cairn Lite, notes in the margin: a note (comment) on selected text of any text field of a
decision, meeting, dataset, task, idea, result, run, issue, doc or step is accepted, kept in the
database with its anchor (also `field`), written to the item's comments file (`comments/...`), and
read back with the same anchor when the database is rebuilt from the project folder. A note on
the whole page has no anchor."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.models import Project
from cairn.models.docs import Comment
from cairn.vault import engine, reader
from cairn.vault.fmt import parse_file

URL = "/api/projects/lab/comments"

# (target type, create url, create payload, field of the note or None = main field, quoted text)
CASES = [
    (
        "decision",
        "decisions",
        {
            "title": "Grid",
            "context": "Inputs come on many grids.",
            "decision": "Use the 1 km grid.",
            "alternatives": "A 500 m grid.",
        },
        "context",
        "many grids",
    ),
    (
        "decision",
        "decisions",
        {"title": "Split", "decision": "Test on 2022 only."},
        None,
        "2022 only",
    ),
    (
        "decision",
        "decisions",
        {"title": "Loss", "decision": "Use MSE.", "alternatives": "A focal loss."},
        "alternatives",
        "focal loss",
    ),
    (
        "meeting",
        "meetings",
        {"title": "Sync", "date": "2026-11-17", "notes": "We agreed on ERA5."},
        None,
        "agreed on",
    ),
    (
        "dataset",
        "datasets",
        {"name": "Snow maps", "description": "Daily maps at 1 km."},
        None,
        "Daily maps",
    ),
    (
        "task",
        "tasks",
        {"title": "Check units", "body": "Read the units of every variable."},
        None,
        "every variable",
    ),
    (
        "idea",
        "ideas",
        {"title": "UNet", "body": "Use a small UNet.", "motivation": "Fast to train."},
        "motivation",
        "Fast",
    ),
    ("finding", "findings", {"title": "Skill up", "body": "RMSE drops by 10%."}, None, "drops by"),
    ("run", "runs", {"name": "unet-a", "intent": "Does the mask help?"}, None, "the mask"),
    (
        "issue",
        "issues",
        {"title": "NaN tiles", "body": "Tiles 3 and 4 are NaN.", "workaround": "Skip them."},
        "workaround",
        "Skip",
    ),
    ("doc", "docs", {"title": "Plan", "body": "# Plan\n\nWe test in spring."}, None, "in spring"),
    (
        "step",
        "steps",
        {"title": "Regrid", "why": "One grid for all.", "how": "With xesmf."},
        "how",
        "xesmf",
    ),
]


@pytest.fixture
def lab(db, new_client, make_user, make_project, add_member, login):  # noqa: ANN001
    lena = make_user("lena@example.org", "Lena Novak")
    nina = make_user("nina@example.org", "Nina Roth")
    p = make_project(lena, slug="lab", name="Lab")
    add_member(p, nina, "commenter")
    return {
        "p": p,
        "lena": login(new_client(), lena),
        "nina": login(new_client(), nina),
        "dir": engine.project_dir("lab"),
        "db": db,
    }


def _anchor(quote: str, field: str | None) -> dict:
    a = {"quote": quote, "prefix": "", "suffix": "", "heading_path": ["Notes"]}
    return {**a, "field": field} if field else a


def _sidecar(lab, note: str):  # noqa: ANN001, ANN202
    found = [f for f in (lab["dir"] / "comments").rglob("*.comments.md") if note in f.read_text()]
    assert len(found) == 1, f"no single comments file has {note!r}: {found}"
    return found[0]


@pytest.mark.parametrize(
    ("kind", "url", "payload", "field", "quote"),
    CASES,
    ids=[f"{c[0]}-{c[3] or 'main'}" for c in CASES],
)
def test_anchored_note_is_stored_and_written_for_every_type(
    lab, kind, url, payload, field, quote
) -> None:  # noqa: ANN001
    r = lab["lena"].post(f"/api/projects/lab/{url}", json=payload)
    assert r.status_code == 201, r.text
    row_id = r.json()["id"]
    note = f"Margin note on {kind} {field or 'main'}"
    # a commenter adds the note on selected text
    r = lab["nina"].post(
        URL,
        json={
            "target_type": kind,
            "target_id": row_id,
            "body": note,
            "anchor": _anchor(quote, field),
        },
    )
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["anchor"]["quote"] == quote
    assert out["anchor"].get("field") == field
    # a reply and a note on the whole page
    assert (
        lab["lena"]
        .post(
            URL,
            json={
                "target_type": kind,
                "target_id": row_id,
                "body": "Agreed.",
                "parent_id": out["id"],
            },
        )
        .status_code
        == 201
    )
    page = lab["lena"].post(
        URL, json={"target_type": kind, "target_id": row_id, "body": f"Page note on {kind}"}
    )
    assert page.status_code == 201 and page.json()["anchor"] is None
    # resolve the margin note
    assert lab["nina"].post(f"{URL}/{out['id']}/resolve").status_code == 200

    # listed for the item, with the anchor (what the document view reads after a reload)
    items = lab["lena"].get(URL, params={"target_type": kind, "target_id": row_id}).json()["items"]
    got = {c["body"]: c for c in items}
    assert got[note]["anchor"]["quote"] == quote and got[note]["resolved"] is True
    assert got[f"Page note on {kind}"]["anchor"] is None
    assert got["Agreed."]["parent_id"] == out["id"]

    # the comments file of the item has the note, its anchor (with the field) and the page note
    side = _sidecar(lab, note)
    fm, body = parse_file(side.read_text())
    entry = next(c for c in fm["comments"] if c["id"] == out["id"])
    assert entry["anchor"]["quote"] == quote
    assert entry["anchor"].get("field") == field
    assert entry["anchor"]["heading_path"] == ["Notes"]
    assert entry.get("resolved") is True
    assert f"Page note on {kind}" in body

    # rebuild the database from the project folder: the anchor comes back the same
    db = lab["db"]
    db.rollback()
    project = db.get(Project, lab["p"].id)
    report = reader.rebuild_project(db, lab["dir"], project)
    db.commit()
    assert not [x for x in report["problems"] if x["path"].startswith("comments/")], report[
        "problems"
    ]
    db.expire_all()
    c = db.scalars(select(Comment).where(Comment.id == out["id"])).one()
    assert c.anchor["quote"] == quote
    assert c.anchor.get("field") == field
    assert c.resolved is True


def test_context_names_the_field_of_every_text_part(lab) -> None:  # noqa: ANN001
    """The document view asks /comments/context?field=...: each text part of a page is known."""
    d = (
        lab["lena"]
        .post(
            "/api/projects/lab/decisions",
            json={"title": "G", "context": "c", "decision": "d", "alternatives": "a"},
        )
        .json()
    )
    for field, want in (
        ("context", "context"),
        ("alternatives", "alternatives"),
        (None, "decision"),
    ):
        params = {
            "target_type": "decision",
            "target_id": d["id"],
            **({"field": field} if field else {}),
        }
        r = lab["nina"].get(f"{URL}/context", params=params)
        assert r.status_code == 200, r.text
        assert r.json()["field"] == want and r.json()["can_comment"] is True
    for kind, url, payload, main in (
        ("dataset", "datasets", {"name": "S", "description": "x"}, "description"),
        ("task", "tasks", {"title": "T", "body": "x"}, "body"),
        ("run", "runs", {"name": "r1", "intent": "x"}, "intent"),
        ("meeting", "meetings", {"title": "M", "date": "2026-11-17", "notes": "x"}, "notes"),
    ):
        row = lab["lena"].post(f"/api/projects/lab/{url}", json=payload).json()
        r = lab["nina"].get(f"{URL}/context", params={"target_type": kind, "target_id": row["id"]})
        assert r.status_code == 200, r.text
        assert r.json()["field"] == main
