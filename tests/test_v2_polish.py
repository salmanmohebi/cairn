"""Regression tests for the final v2 polish: hand-made free Markdown files are committed on
their own (not swept into the next unrelated Cairn commit)."""

from __future__ import annotations

import subprocess

import pytest

from cairn.models import Project
from cairn.vault import engine, reader


@pytest.fixture
def lab(db, new_client, make_user, make_project, login, vault_git):  # noqa: ANN001
    lena = make_user("lena@example.org", "Lena Novak")
    p = make_project(lena, slug="lab", name="Lab")
    engine.flush_commits()
    return {"p": p, "lena": login(new_client(), lena), "dir": engine.project_dir("lab"), "db": db}


def _git(pdir, *args: str) -> str:  # noqa: ANN001
    return subprocess.run(
        ["git", *args], cwd=pdir, capture_output=True, text=True, check=True
    ).stdout


def test_hand_made_free_file_is_committed(lab) -> None:  # noqa: ANN001
    pdir = lab["dir"]
    (pdir / "notes").mkdir(exist_ok=True)
    (pdir / "notes" / "a.md").write_text("# Field trip\n\nSnow was deep.\n")
    db = lab["db"]
    db.rollback()
    project = db.get(Project, lab["p"].id)
    assert reader.ingest_path(db, project, "notes/a.md") is not None
    db.commit()
    engine.flush_commits()
    assert "notes/" not in _git(pdir, "status", "--porcelain")
    log = _git(pdir, "log", "-1", "--format=%s%n%an", "--", "notes/a.md")
    assert "notes/a.md" in log


def test_hand_changed_number_in_use_keeps_the_number(
    db, new_client, make_user, make_project, login
) -> None:  # noqa: ANN001
    """Changing `number:` by hand to a number in use: a friendly note, the item keeps its
    number, and the other edits of the file (status) still count."""
    lena = make_user("lena@example.org", "Lena Novak")
    p = make_project(lena, slug="lab2", name="Lab 2")
    c = login(new_client(), lena)
    for title in ("First idea", "Second idea"):
        assert c.post("/api/projects/lab2/ideas", json={"title": title}).status_code == 201
    pdir = engine.project_dir("lab2")
    path = next((pdir / "ideas").glob("0001-*.md"))
    text = path.read_text()
    assert "number: 1" in text and "status: raw" in text
    path.write_text(
        text.replace("number: 1", "number: 2").replace("status: raw", "status: planned")
    )
    db.rollback()
    project = db.get(Project, p.id)
    reader.ingest_path(db, project, path.relative_to(pdir).as_posix())
    db.commit()
    first = c.get("/api/projects/lab2/ideas/1").json()
    assert first["title"] == "First idea" and first["status"] == "planned"
    assert c.get("/api/projects/lab2/ideas/2").json()["title"] == "Second idea"
    probs = c.get("/api/projects/lab2/vault/status").json()["problems"]
    msg = " ".join(x["error"] for x in probs)
    assert "number 2 is already used" in msg and "SQL" not in msg
