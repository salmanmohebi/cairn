"""A hand-made minimal file stays minimal (docs/VAULT.md "Cairn changes only what changed").

A person writes a 3-line file. Cairn adds only `id:` and `number:`. Later app changes add or
change only the keys whose value changed: default and empty values (`priority: normal`,
`track: ""`, `deadline: null`), `created`, `by` and the board `position` stay implicit, and the
`id:` line keeps its form. A project-wide rewrite (export, a new time zone) leaves such files as
they are.
"""

from __future__ import annotations

import difflib
import time

import pytest
from sqlalchemy import select

from cairn.models import Project, Task
from cairn.models.submissions import Submission
from cairn.vault import engine, reader
from cairn.vault.fmt import parse_file


@pytest.fixture
def lab(db, new_client, make_user, make_project, login):  # noqa: ANN001
    lena = make_user("lena@example.org", "Lena Novak")
    p = make_project(lena, slug="lab", name="Lab")
    return {"p": p, "lena": login(new_client(), lena), "dir": engine.project_dir("lab"), "db": db}


@pytest.fixture
def quiet():  # noqa: ANN201
    from cairn.vault import watcher

    watcher.reset()
    engine.reset_quiet()
    yield watcher
    watcher.reset()
    engine.reset_quiet()


def _ok(r, code: int = 200):  # noqa: ANN001, ANN202
    assert r.status_code == code, r.text
    return r.json()


def _hand(lab, quiet, files: dict[str, str]) -> None:  # noqa: ANN001
    """Write hand-made files, let the watcher read them and stamp `id:` / `number:`."""
    paths = set()
    for rel, text in files.items():
        full = lab["dir"] / rel
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(text)
        paths.add(str(full))
    t = time.monotonic()
    quiet.apply_changes(engine.vault_root(), paths, now=t)
    lab["db"].rollback()
    assert engine.flush_deferred(now=t + engine.HAND_QUIET_SECONDS + 1) == len(files)
    quiet.reset()
    engine.reset_quiet()


def _settle(lab) -> None:  # noqa: ANN001
    lab["db"].rollback()
    if engine.has_waiting():
        engine.flush_deferred(force=True)


def _changed_lines(before: str, after: str) -> list[str]:
    return [
        ln
        for ln in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
        if ln[:1] in "+-" and not ln.startswith(("+++", "---"))
    ]


TASK = "---\ntitle: Hand task two\nstatus: todo\n---\n\nDo the thing.\n"
SUB = "---\ntitle: Hand sub two\n---\n"


def test_app_edit_of_a_hand_task_changes_one_line(lab, quiet) -> None:  # noqa: ANN001
    _hand(lab, quiet, {"tasks/hand-task-two.md": TASK})
    path = lab["dir"] / "tasks" / "hand-task-two.md"
    stamped = path.read_text()
    fm, _ = parse_file(stamped)
    assert set(fm) == {"title", "status", "id", "number"}
    # the id line as the stamp wrote it (Cairn keeps this form)
    id_line = next(ln for ln in stamped.splitlines() if ln.startswith("id:"))

    _ok(lab["lena"].patch(f"/api/projects/lab/tasks/{fm['number']}", json={"status": "doing"}))
    _settle(lab)
    after = path.read_text()
    assert _changed_lines(stamped, after) == ["-status: todo", "+status: doing"]
    assert id_line in after.splitlines()
    for key in ("priority:", "position:", "created:", "by:"):
        assert key not in after

    # a value that is not the default is added as one line
    _ok(lab["lena"].patch(f"/api/projects/lab/tasks/{fm['number']}", json={"priority": "high"}))
    _settle(lab)
    final = path.read_text()
    assert _changed_lines(after, final) == ["+priority: high"]

    # reading the short file again keeps the board position (it is not reset to 0)
    db = lab["db"]
    db.rollback()
    task = db.scalar(select(Task).where(Task.id == fm["id"]))
    pos = task.position
    assert pos > 0
    path.write_text(final.replace("Do the thing.", "Do the thing now."))
    reader.ingest_path(db, db.get(Project, lab["p"].id), "tasks/hand-task-two.md")
    db.commit()
    db.expire_all()
    task = db.get(Task, fm["id"])
    assert task.position == pos and task.status == "doing" and task.priority == "high"
    assert task.body.strip() == "Do the thing now."


def test_app_edit_of_a_hand_submission_adds_only_the_changed_key(lab, quiet) -> None:  # noqa: ANN001
    _hand(lab, quiet, {"submissions/hand-sub-two.md": SUB})
    path = lab["dir"] / "submissions" / "hand-sub-two.md"
    stamped = path.read_text()
    assert set(parse_file(stamped)[0]) == {"title", "id"}

    _ok(lab["lena"].patch("/api/projects/lab/submissions/hand-sub-two", json={"venue": "NeurIPS"}))
    _settle(lab)
    after = path.read_text()
    assert _changed_lines(stamped, after) == ["+venue: NeurIPS"]
    db = lab["db"]
    db.rollback()
    sub = db.scalar(select(Submission).where(Submission.slug == "hand-sub-two"))
    assert sub is not None and sub.venue == "NeurIPS" and sub.status == "drafting"


def test_project_wide_rewrite_leaves_hand_files_alone(lab, quiet) -> None:  # noqa: ANN001
    _hand(
        lab,
        quiet,
        {
            "tasks/hand-task-two.md": TASK,
            "submissions/hand-sub-two.md": SUB,
            "ideas/hand-idea.md": "---\ntitle: A hand idea\n---\n",
        },
    )
    files = ["tasks/hand-task-two.md", "submissions/hand-sub-two.md", "ideas/hand-idea.md"]
    before = {rel: (lab["dir"] / rel).read_text() for rel in files}
    db = lab["db"]
    db.rollback()
    reader.export_project(db, db.get(Project, lab["p"].id))
    db.commit()
    assert {rel: (lab["dir"] / rel).read_text() for rel in files} == before

    # a new time zone in project.md rewrites the item files: the short ones stay short
    pmd = lab["dir"] / "project.md"
    text = pmd.read_text()
    assert "timezone:" in text
    pmd.write_text(
        "\n".join(
            "timezone: Europe/Zurich" if ln.startswith("timezone:") else ln
            for ln in text.split("\n")
        )
    )
    db.rollback()
    reader.ingest_path(db, db.get(Project, lab["p"].id), "project.md")
    db.commit()
    _settle(lab)
    assert {rel: (lab["dir"] / rel).read_text() for rel in files} == before


def test_cairn_made_file_is_still_written_in_full(lab) -> None:  # noqa: ANN001
    t = _ok(lab["lena"].post("/api/projects/lab/tasks", json={"title": "Made in the app"}), 201)
    path = next((lab["dir"] / "tasks").glob("0001-*.md"))
    fm, _ = parse_file(path.read_text())
    assert {"status", "priority", "position", "created", "id"} <= set(fm)
    before = path.read_text()
    _ok(lab["lena"].patch(f"/api/projects/lab/tasks/{t['number']}", json={"priority": "low"}))
    assert _changed_lines(before, path.read_text()) == ["-priority: normal", "+priority: low"]
