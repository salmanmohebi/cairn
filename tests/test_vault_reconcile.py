"""Regression tests (audit round 1): edits made while Cairn did not watch the folder are read at
startup (reconcile), a database restored from a backup gets its newer events back, and a hand
edit that races with an API write is merged or kept, never lost."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from sqlalchemy import select

from cairn.models import Event, Idea, Project, Task, VaultProblem
from cairn.vault import engine, flush_commits, reader
from cairn.vault.fmt import parse_file


@pytest.fixture
def lab(db, new_client, make_user, make_project, add_member, login):  # noqa: ANN001
    lena = make_user("lena@example.org", "Lena Novak")
    tom = make_user("tom@example.org", "Tom Berger")
    p = make_project(lena, slug="lab", name="Lab")
    add_member(p, tom, "editor")
    return {
        "p": p,
        "lena": login(new_client(), lena),
        "tom": login(new_client(), tom),
        "dir": engine.project_dir("lab"),
        "db": db,
    }


def _reconcile(db, lab) -> dict:  # noqa: ANN001
    db.rollback()
    out = reader.reconcile_project(db, db.get(Project, lab["p"].id))
    db.commit()
    db.expire_all()
    return out


def _file(lab, folder: str) -> str:  # noqa: ANN001
    return next(p.name for p in (lab["dir"] / folder).iterdir() if p.suffix == ".md")


def test_offline_edits_are_read_by_reconcile(lab) -> None:  # noqa: ANN001
    db, c = lab["db"], lab["lena"]
    idea = c.post("/api/projects/lab/ideas", json={"title": "Masks", "body": "first"}).json()
    c.post("/api/projects/lab/tasks", json={"title": "Old task"})
    name = _file(lab, "ideas")
    full = lab["dir"] / "ideas" / name
    # the server is "stopped": a person edits files and adds one
    text = full.read_text().replace("status: raw", "status: parked") + "\nOFFLINE BODY LINE\n"
    full.write_text(text)
    (lab["dir"] / "tasks" / "offline-task.md").write_text("---\ntitle: Offline new task\n---\n")
    out = _reconcile(db, lab)
    assert out["changed"] >= 2
    row = db.get(Idea, idea["id"])
    assert row.status == "parked" and "OFFLINE BODY LINE" in row.body
    titles = {t.title for t in db.scalars(select(Task))}
    assert "Offline new task" in titles
    # the next API write keeps the edit
    r = c.patch(f"/api/projects/lab/ideas/{idea['number']}", json={"effort": "s"})
    assert r.status_code == 200, r.text
    after = full.read_text()
    assert "status: parked" in after and "OFFLINE BODY LINE" in after


def test_mass_delete_is_held(lab) -> None:  # noqa: ANN001
    db, c = lab["db"], lab["lena"]
    for n in range(8):
        c.post("/api/projects/lab/tasks", json={"title": f"t{n}"})
    shutil.rmtree(lab["dir"] / "tasks")
    out = _reconcile(db, lab)
    assert out["held"] == 8 and out["deleted"] == 0
    assert len(list(db.scalars(select(Task)))) == 8
    prob = db.scalar(select(VaultProblem).where(VaultProblem.path == reader.MASS_DELETE_PATH))
    assert prob is not None and "8 files" in prob.error


def test_one_deleted_file_deletes_its_item(lab) -> None:  # noqa: ANN001
    db, c = lab["db"], lab["lena"]
    for n in range(12):
        c.post("/api/projects/lab/tasks", json={"title": f"t{n}"})
    victim = sorted((lab["dir"] / "tasks").iterdir())[0]
    victim.unlink()
    out = _reconcile(db, lab)
    assert out["deleted"] == 1 and len(list(db.scalars(select(Task)))) == 11


def test_restored_database_gets_newer_events_and_items_back(lab, settings) -> None:  # noqa: ANN001
    db, c = lab["db"], lab["lena"]
    c.post("/api/projects/lab/tasks", json={"title": "before backup"})
    db_path = settings.database_url.removeprefix("sqlite:///")
    db.close()
    backup = db_path + ".backup"
    con = __import__("sqlite3").connect(db_path)
    out = __import__("sqlite3").connect(backup)
    con.backup(out)
    out.close()
    con.close()
    for n in range(3):
        c.post("/api/projects/lab/tasks", json={"title": f"after backup {n}"})

    def event_lines() -> list[str]:
        return [x for f in engine.event_files(lab["dir"]) for x in f.read_text().splitlines()]

    n_lines = len(event_lines())
    # restore the backup (the server is stopped)
    from cairn.db import get_engine

    get_engine().dispose()
    shutil.copyfile(backup, db_path)
    report = _reconcile(db, lab)
    assert report["events"] >= 3
    titles = sorted(t.title for t in db.scalars(select(Task)))
    assert titles == ["after backup 0", "after backup 1", "after backup 2", "before backup"]
    r = c.post("/api/projects/lab/tasks", json={"title": "after restore"})
    assert r.status_code == 201 and r.json()["number"] == 5
    lines = event_lines()
    assert len(lines) > n_lines and sum("after backup" in x for x in lines) >= 3
    from cairn.events import verify_chain

    db.expire_all()
    assert verify_chain(db, lab["p"].id)["ok"] is True
    assert len({json.loads(x)["id"] for x in lines}) == len(lines)
    assert db.scalar(select(Event).where(Event.summary.like("%after backup 2%"))) is not None


@pytest.mark.usefixtures("vault_git")
def test_hand_edit_racing_an_api_write_is_merged(lab) -> None:  # noqa: ANN001
    db, lena, tom = lab["db"], lab["lena"], lab["tom"]
    idea = lena.post("/api/projects/lab/ideas", json={"title": "Masks", "body": "first"}).json()
    flush_commits()
    full = lab["dir"] / "ideas" / _file(lab, "ideas")
    text = full.read_text().replace("status: raw", "status: parked") + "\nHAND EDIT LINE\n"
    full.write_text(text)
    # the API write comes before the watcher read the change
    r = tom.patch(f"/api/projects/lab/ideas/{idea['number']}", json={"effort": "l"})
    assert r.status_code == 200, r.text
    after = full.read_text()
    fm, body = parse_file(after)
    assert fm["status"] == "parked" and fm["effort"] == "l" and "HAND EDIT LINE" in body
    db.expire_all()
    row = db.get(Idea, idea["id"])
    assert row.status == "parked" and "HAND EDIT LINE" in row.body and row.effort == "l"
    flush_commits()
    log = subprocess.run(
        ["git", "-C", str(lab["dir"]), "log", "-p", "--format=%s"], capture_output=True, text=True
    ).stdout
    assert "HAND EDIT LINE" in log


@pytest.mark.usefixtures("vault_git")
def test_hand_edit_conflicting_with_an_api_write_is_kept_as_a_copy(lab) -> None:  # noqa: ANN001
    db, lena = lab["db"], lab["lena"]
    idea = lena.post("/api/projects/lab/ideas", json={"title": "Masks"}).json()
    flush_commits()
    full = lab["dir"] / "ideas" / _file(lab, "ideas")
    full.write_text(full.read_text().replace("status: raw", "status: parked"))
    r = lena.patch(f"/api/projects/lab/ideas/{idea['number']}", json={"status": "testing"})
    assert r.status_code == 200, r.text
    assert "status: testing" in full.read_text()
    copies = list((lab["dir"] / engine.CONFLICTS_DIR).iterdir())
    assert len(copies) == 1 and "status: parked" in copies[0].read_text()
    db.expire_all()
    prob = db.scalar(select(VaultProblem).where(VaultProblem.path.like(".cairn/conflicts/%")))
    assert prob is not None and "status" in prob.error


def test_three_way_rules() -> None:
    base = ({"title": "a", "status": "raw", "tags": ["x"]}, "body")
    disk = ({"title": "a", "status": "parked", "tags": ["x"], "mine": 1}, "body\nhand")
    new = ({"title": "b", "status": "raw", "tags": ["x"]}, "body")
    fm, body, took, conflicts = engine.three_way(base, disk, new)
    assert fm == {"title": "b", "status": "parked", "tags": ["x"], "mine": 1}
    assert body == "body\nhand" and conflicts == [] and set(took) == {"status", "mine", "(text)"}
    new2 = ({"title": "a", "status": "testing", "tags": ["x"]}, "other")
    fm, body, took, conflicts = engine.three_way(base, disk, new2)
    assert fm["status"] == "testing" and set(conflicts) == {"status", "(text)"}


def _ingest(db, lab, rel: str):  # noqa: ANN001, ANN202
    db.rollback()
    out = reader.ingest_path(db, db.get(Project, lab["p"].id), rel)
    db.commit()
    db.expire_all()
    return out


def test_reply_typed_by_hand_is_a_new_post(lab) -> None:  # noqa: ANN001
    from cairn.models import Post

    db, lena, tom = lab["db"], lab["lena"], lab["tom"]
    t = lena.post(
        "/api/projects/lab/threads", json={"title": "Which grid?", "body": "Start here."}
    ).json()
    r = lena.post(f"/api/projects/lab/threads/{t['number']}/posts", json={"body": "Lena reply."})
    assert r.status_code == 201, r.text
    rel = "discussions/" + _file(lab, "discussions")
    full = lab["dir"] / rel
    full.write_text(
        full.read_text() + "\n### tom · 2026-11-18 10:00\n\nA new reply written by hand.\n"
    )
    _ingest(db, lab, rel)
    posts = list(
        db.scalars(select(Post).where(Post.thread_id == t["id"]).order_by(Post.created_at))
    )
    bodies = [p.body for p in posts]
    assert "A new reply written by hand." in bodies
    assert not any("### tom" in b for b in bodies)
    new = next(p for p in posts if p.body == "A new reply written by hand.")
    first = next(p for p in posts if p.body == "Start here.")
    assert new.created_by_user_id is not None
    assert new.created_by_user_id != first.created_by_user_id  # tom, not lena
    # the next Cairn write gives it a marker
    tom.post(f"/api/projects/lab/threads/{t['number']}/posts", json={"body": "Tom again."})
    text = full.read_text()
    assert text.count("<!-- post:") == 4 and f"<!-- post:{new.id} -->" in text


def test_comment_typed_by_hand_is_a_new_comment(lab) -> None:  # noqa: ANN001
    from cairn.models import Comment

    db, lena = lab["db"], lab["lena"]
    idea = lena.post("/api/projects/lab/ideas", json={"title": "Masks"}).json()
    r = lena.post(
        "/api/projects/lab/comments",
        json={"target_type": "idea", "target_id": idea["id"], "body": "First comment."},
    )
    assert r.status_code == 201, r.text
    rel = "comments/ideas/" + _file(lab, "ideas")[:-3] + ".comments.md"
    full = lab["dir"] / rel
    full.write_text(
        full.read_text() + "\n**tom** · 2026-11-18 11:00: A new comment written by hand.\n"
    )
    _ingest(db, lab, rel)
    rows = list(db.scalars(select(Comment).order_by(Comment.created_at)))
    assert sorted(c.body for c in rows) == ["A new comment written by hand.", "First comment."]
    # reading the same file again (before Cairn wrote the marker) does not make a copy
    full.write_text(full.read_text() + "\n")
    _ingest(db, lab, rel)
    assert len(list(db.scalars(select(Comment)))) == 2


@pytest.mark.usefixtures("vault_git")
def test_rebuild_into_an_empty_database_reads_the_folders(lab, settings, tmp_path) -> None:  # noqa: ANN001
    from typer.testing import CliRunner

    from cairn.cli import app
    from cairn.db import SessionLocal
    from cairn.events import verify_chain

    lena = lab["lena"]
    lena.post("/api/projects/lab/tasks", json={"title": "Keep me"})
    lena.post("/api/projects/lab/ideas", json={"title": "Me too"})
    flush_commits()
    pdir = lab["dir"]
    commits = subprocess.run(
        ["git", "-C", str(pdir), "rev-list", "--count", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    lab["db"].close()
    # the database is lost: a new, empty one
    settings.database_url = f"sqlite:///{tmp_path / 'empty.db'}"
    runner = CliRunner()
    r = runner.invoke(app, ["vault", "rebuild"])
    assert r.exit_code == 0, r.output
    assert "lab: not in the database; read from the folder." in r.output
    assert "event log ok" in r.output and "not on this server" in r.output
    with SessionLocal() as db:
        p = db.scalar(select(Project).where(Project.slug == "lab"))
        assert p is not None
        assert {t.title for t in db.scalars(select(Task))} == {"Keep me"}
        assert verify_chain(db, p.id)["ok"] is True
    after = subprocess.run(
        ["git", "-C", str(pdir), "rev-list", "--count", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    assert int(after) >= int(commits)  # the history is still there
    # a second run finds nothing new to read and keeps the project
    r = runner.invoke(app, ["vault", "rebuild"])
    assert r.exit_code == 0, r.output and "lab:" in r.output


def test_import_reads_a_vault_folder_in_place(lab, settings, tmp_path) -> None:  # noqa: ANN001
    from typer.testing import CliRunner

    from cairn.cli import app

    lab["lena"].post("/api/projects/lab/tasks", json={"title": "Keep me"})
    lab["db"].close()
    settings.database_url = f"sqlite:///{tmp_path / 'empty2.db'}"
    r = CliRunner().invoke(app, ["vault", "import", str(lab["dir"])])
    assert r.exit_code == 0, r.output
    assert "Imported lab (in place)" in r.output
