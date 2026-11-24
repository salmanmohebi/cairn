"""P9 (pro round, lane 4): mark a reply in a comment thread as the answer, optionally record it
as a decision. The mark is in the comments file (`answer: true`) and survives a rebuild."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.models import Link, Project
from cairn.models.docs import Comment
from cairn.models.tasks import Decision
from cairn.vault import engine, reader
from cairn.vault.fmt import parse_file

C = "/api/projects/lab/comments"


@pytest.fixture
def lab(db, new_client, make_user, make_project, add_member, login, make_agent_token):  # noqa: ANN001
    lena = make_user("lena@example.org", "Lena Novak")
    nina = make_user("nina@example.org", "Nina Roth")
    omar = make_user("omar@example.org", "Omar")
    p = make_project(lena, slug="lab", name="Lab")
    add_member(p, nina, "commenter")
    add_member(p, omar, "commenter")
    return {
        "p": p,
        "db": db,
        "lena": login(new_client(), lena),
        "nina": login(new_client(), nina),
        "omar": login(new_client(), omar),
        "dir": engine.project_dir("lab"),
        "token": make_agent_token,
        "lena_user": lena,
    }


def _thread(lab) -> tuple[str, str, str, str]:  # noqa: ANN001
    ds = lab["lena"].post("/api/projects/lab/datasets", json={"name": "Snow maps"}).json()
    q = (
        lab["nina"]
        .post(
            C,
            json={
                "target_type": "dataset",
                "target_id": ds["id"],
                "body": "Which grid should we use for the snow maps?",
            },
        )
        .json()
    )
    a1 = (
        lab["lena"]
        .post(
            C,
            json={
                "target_type": "dataset",
                "target_id": ds["id"],
                "body": "2 km",
                "parent_id": q["id"],
            },
        )
        .json()
    )
    a2 = (
        lab["omar"]
        .post(
            C,
            json={
                "target_type": "dataset",
                "target_id": ds["id"],
                "body": "The 1 km grid.",
                "parent_id": q["id"],
            },
        )
        .json()
    )
    return ds["id"], q["id"], a1["id"], a2["id"]


def test_mark_answer_resolves_and_moves(lab) -> None:  # noqa: ANN001
    ds, q, a1, a2 = _thread(lab)
    # only a reply can be the answer
    assert lab["nina"].post(f"{C}/{q}/answer").status_code == 422
    # someone who did not ask (and is not an editor) cannot mark it
    assert lab["omar"].post(f"{C}/{a2}/answer").status_code == 403
    # the person who asked can
    r = lab["nina"].post(f"{C}/{a1}/answer")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["comment"]["is_answer"] is True and out["root"]["resolved"] is True
    assert out["decision"] is None
    # another reply becomes the answer: only one answer per thread
    lab["lena"].post(f"{C}/{a2}/answer")
    items = lab["lena"].get(C, params={"target_type": "dataset", "target_id": ds}).json()["items"]
    flat = {c["id"]: c for c in items}
    for c in items:
        for r_ in c.get("replies", []) or []:
            flat[r_["id"]] = r_
    if a1 in flat:
        assert flat[a1]["is_answer"] is False
    db = lab["db"]
    db.expire_all()
    assert db.get(Comment, a1).is_answer is False and db.get(Comment, a2).is_answer is True
    # unmark
    r = lab["lena"].delete(f"{C}/{a2}/answer")
    assert r.status_code == 200 and r.json()["is_answer"] is False


def test_record_as_decision(lab) -> None:  # noqa: ANN001
    ds, q, a1, a2 = _thread(lab)
    # a commenter cannot record a decision
    assert lab["nina"].post(f"{C}/{a2}/answer", json={"record_decision": True}).status_code == 403
    r = lab["lena"].post(f"{C}/{a2}/answer", json={"record_decision": True})
    assert r.status_code == 200, r.text
    d = r.json()["decision"]
    assert d["title"] == "Which grid should we use for the snow maps"
    assert d["status"] == "accepted"
    db = lab["db"]
    db.expire_all()
    row = db.get(Decision, d["id"])
    assert row.decision == "The 1 km grid."
    assert "Which grid should we use" in row.context
    link = db.scalars(
        select(Link).where(
            Link.src_type == "decision",
            Link.src_id == row.id,
            Link.dst_id == ds,
            Link.rel == "relates",
        )
    ).first()
    assert link is not None


def test_agent_records_a_proposed_decision(lab, new_client) -> None:  # noqa: ANN001
    ds, q, a1, a2 = _thread(lab)
    headers = lab["token"](lab["lena_user"], scopes=("read", "write"))
    agent = new_client()
    r = agent.post(
        f"{C}/{a2}/answer", json={"record_decision": True, "title": "Grid"}, headers=headers
    )
    assert r.status_code == 200, r.text
    assert r.json()["decision"]["status"] == "proposed"


def test_answer_is_in_the_file_and_survives_a_rebuild(lab) -> None:  # noqa: ANN001
    ds, q, a1, a2 = _thread(lab)
    assert lab["nina"].post(f"{C}/{a2}/answer").status_code == 200
    files = [
        f for f in (lab["dir"] / "comments").rglob("*.comments.md") if "1 km grid" in f.read_text()
    ]
    assert len(files) == 1
    fm, _body = parse_file(files[0].read_text())
    entry = next(e for e in fm["comments"] if e["id"] == a2)
    assert entry.get("answer") is True
    other = next(e for e in fm["comments"] if e["id"] == a1)
    assert "answer" not in other
    db = lab["db"]
    db.rollback()
    project = db.get(Project, lab["p"].id)
    reader.rebuild_project(db, lab["dir"], project)
    db.commit()
    db.expire_all()
    assert db.get(Comment, a2).is_answer is True
    assert db.get(Comment, a1).is_answer is False
    assert db.get(Comment, q).resolved is True
