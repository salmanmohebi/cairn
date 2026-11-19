"""Regression tests for the vault findings of the v2 audit, round 2: a rebuild into a new
database keeps people and the event log, rebuild numbering, ignored files, the mass-delete guard
of the watcher, the 30-second wait on hand-saved files, hand-made files that are renamed or
copied, Obsidian Canvas node ids, and comments of a renamed file."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time

import pytest
from sqlalchemy import select

from cairn.models import Comment, Event, Idea, IdeaVote, Project, User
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
        "lena_user": lena,
        "tom_user": tom,
        "lena": login(new_client(), lena),
        "tom": login(new_client(), tom),
        "dir": engine.project_dir("lab"),
        "db": db,
    }


def _files(root) -> dict[str, bytes]:  # noqa: ANN001
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and ".git" not in p.relative_to(root).parts
    }


def _ingest(lab, *paths: str) -> None:  # noqa: ANN001
    db = lab["db"]
    db.rollback()
    project = db.get(Project, lab["p"].id)
    for path in paths:
        reader.ingest_path(db, project, path)
    db.commit()
    db.expire_all()


# --------------------------------------------------------------------------- new database


def test_rebuild_into_a_new_database_keeps_people_and_history(lab, settings, tmp_path) -> None:  # noqa: ANN001
    from typer.testing import CliRunner

    from cairn.cli import app
    from cairn.db import SessionLocal
    from cairn.events import verify_chain

    lena, tom = lab["lena"], lab["tom"]
    idea = lena.post("/api/projects/lab/ideas", json={"title": "Masks"}).json()
    tom.post(f"/api/projects/lab/ideas/{idea['id']}/vote", json={"value": 1})
    task = lena.post("/api/projects/lab/tasks", json={"title": "Keep me"}).json()
    lena.patch(f"/api/projects/lab/tasks/{task['id']}", json={"assignee_id": lab["tom_user"].id})
    lena.post(
        "/api/projects/lab/comments",
        json={"target_type": "idea", "target_id": idea["id"], "body": "Looks good"},
    )
    flush_commits()
    before = _files(lab["dir"])
    events_before = _event_lines(lab["dir"])
    assert "tom" in before[next(p for p in before if p.startswith("ideas/"))].decode()
    lab["db"].close()
    # the database is lost: a new, empty one
    settings.database_url = f"sqlite:///{tmp_path / 'new.db'}"
    runner = CliRunner()
    r = runner.invoke(app, ["vault", "rebuild"])
    assert r.exit_code == 0, r.output
    assert "placeholder" in r.output
    # export ("safe to repeat") writes nothing: people stay in the files
    r = runner.invoke(app, ["vault", "export"])
    assert r.exit_code == 0, r.output
    assert "lab: 0 files written" in r.output, r.output
    assert _files(lab["dir"]) == before
    with SessionLocal() as db:
        p = db.scalar(select(Project).where(Project.slug == "lab"))
        assert verify_chain(db, p.id)["ok"] is True
        tom_row = db.get(User, lab["tom_user"].id)
        assert tom_row is not None and tom_row.name == "Tom Berger"
        assert tom_row.email.endswith("@restored.cairn.local")
        assert db.scalar(select(IdeaVote.user_id)) == tom_row.id
        # a new write only appends to the event log
        from cairn.events import record_event

        record_event(db, p.id, None, "project.note", "project", p.id, "A new event")
        db.commit()
    after = _event_lines(lab["dir"])
    assert after[: len(events_before)] == events_before
    assert len(after) == len(events_before) + 1


def _event_lines(pdir) -> list[str]:  # noqa: ANN001
    out: list[str] = []
    for f in engine.event_files(pdir):
        out += f.read_text("utf-8").splitlines()
    return out


def test_event_log_repair_never_rewrites_old_lines(lab) -> None:  # noqa: ANN001
    db, lena = lab["db"], lab["lena"]
    lena.post("/api/projects/lab/ideas", json={"title": "One"})
    lena.post("/api/projects/lab/ideas", json={"title": "Two"})
    old = _event_lines(lab["dir"])
    path = engine.event_files(lab["dir"])[-1]
    # the database made the hash chain again (a rebuild without the people)
    for ev in db.scalars(select(Event).where(Event.project_id == lab["p"].id)):
        ev.hash = "0" * 64
        ev.actor_user_id = None
    db.commit()
    # and a line of a write that rolled back is at the end of the file (the files are written
    # just before the database commits; the commit failed)
    with path.open("a") as f:
        f.write(json.dumps({"id": "01ROLLEDBACK00000000000000", "ts": "x"}) + "\n")
    (lab["dir"] / engine.EVENTS_STATE).write_text(
        json.dumps({"seq": 999, "id": "01ROLLEDBACK00000000000000"})
    )
    lena.post("/api/projects/lab/ideas", json={"title": "Three"})
    now = _event_lines(lab["dir"])
    assert now[: len(old)] == old  # history is never written again
    assert "01ROLLEDBACK" not in "".join(now[len(old) :])
    assert "Three" in now[-1] or any("Three" in line for line in now[len(old) :])
    dropped = (lab["dir"] / engine.DROPPED_EVENTS_FILE).read_text("utf-8")
    assert "01ROLLEDBACK" in dropped


# --------------------------------------------------------------------------- rebuild numbering


def test_rebuild_keeps_numbers_and_ids_of_older_files(lab) -> None:  # noqa: ANN001
    db, lena = lab["db"], lab["lena"]
    made = [
        lena.post("/api/projects/lab/ideas", json={"title": f"Idea {i}"}).json() for i in (1, 2, 3)
    ]
    ideas = lab["dir"] / "ideas"
    names = sorted(p.name for p in ideas.iterdir())
    old = time.time() - 3600
    for n in names:
        os.utime(ideas / n, (old, old))
    # a hand-made file whose name sorts first, an editor lock file, and a copy of idea 2
    (ideas / "(draft).md").write_text("---\ntitle: A draft\n---\n")
    shutil.copy(ideas / names[0], ideas / ".#0001-lock.md")
    shutil.copy(ideas / names[1], ideas / "0002-copy.md")
    pid = lab["p"].id
    report = reader.rebuild_project(db, lab["dir"], db.get(Project, pid))
    db.commit()
    db.expire_all()
    rows = [
        (i.title, i.number, i.id) for i in db.scalars(select(Idea).where(Idea.project_id == pid))
    ]
    for i, m in enumerate(made, start=1):
        assert (f"Idea {i}", i, m["id"]) in rows, rows
    assert len(rows) == 5, rows  # 3 ideas + the draft + the copy; the lock file is no item
    draft = next(r for r in rows if r[0] == "A draft")
    assert draft[1] > 3
    # the copy is a new item with a new id and number (the older file keeps them)
    copy = next(r for r in rows if r[0] == "Idea 2" and r[2] != made[1]["id"])
    assert copy[1] > 3 and copy[1] != draft[1]
    assert any("copy" in p["error"] for p in report["problems"]), report["problems"]
    assert not any(p["path"].startswith("ideas/.#") for p in report["problems"])


# --------------------------------------------------------------------------- watcher


@pytest.fixture
def quiet():  # noqa: ANN201
    from cairn.vault import watcher

    watcher.reset()
    engine.reset_quiet()
    yield watcher
    watcher.reset()
    engine.reset_quiet()


def test_watcher_holds_a_mass_delete(lab, quiet) -> None:  # noqa: ANN001
    db, lena = lab["db"], lab["lena"]
    for i in range(25):
        lena.post("/api/projects/lab/tasks", json={"title": f"Task {i}"})
    db.commit()
    root = engine.vault_root()
    tasks = sorted((lab["dir"] / "tasks").iterdir())
    # a script removes the files one by one: several small batches
    t0 = 1000.0
    for k, f in enumerate(tasks):
        f.unlink()
        quiet.apply_changes(root, {str(f)}, now=t0 + k * 0.05)
    quiet.apply_changes(root, set(), now=t0 + 10)
    db.rollback()
    from cairn.models import Task, VaultProblem

    assert len(list(db.scalars(select(Task)))) == 25  # nothing was deleted
    probs = [p.error for p in db.scalars(select(VaultProblem))]
    assert any("did not delete" in e for e in probs), probs
    # one file removed alone is deleted after the delay
    r = lena.post("/api/projects/lab/ideas", json={"title": "Gone soon"})
    assert r.status_code == 201, r.text
    db.rollback()
    assert len(list(db.scalars(select(Idea)))) == 1
    quiet.reset()
    f = next((lab["dir"] / "ideas").iterdir())
    f.unlink()
    quiet.apply_changes(root, {str(f)}, now=t0 + 100)
    db.rollback()
    assert len(list(db.scalars(select(Idea)))) == 1  # not yet: the delete delay
    quiet.apply_changes(root, set(), now=t0 + 103)
    db.rollback()
    assert list(db.scalars(select(Idea))) == []


def test_links_to_an_item_come_back_with_its_file(lab, quiet) -> None:  # noqa: ANN001
    db, lena = lab["db"], lab["lena"]
    ds = lena.post("/api/projects/lab/datasets", json={"name": "Snow maps"}).json()
    task = lena.post("/api/projects/lab/tasks", json={"title": "Make maps"}).json()
    r = lena.post(
        "/api/projects/lab/links",
        json={
            "src_type": "dataset",
            "src_id": ds["id"],
            "rel": "produced_by",
            "dst_type": "task",
            "dst_id": task["id"],
        },
    )
    assert r.status_code == 201, r.text
    root = engine.vault_root()
    tfile = next((lab["dir"] / "tasks").iterdir())
    saved = tfile.read_bytes()
    tfile.unlink()
    quiet.apply_changes(root, {str(tfile)}, now=10.0)
    quiet.apply_changes(root, set(), now=13.0)
    dfile = next((lab["dir"] / "datasets").iterdir())
    assert "produced_by" not in dfile.read_text()
    # undo: the file comes back (Obsidian's .trash, git checkout)
    tfile.write_bytes(saved)
    quiet.apply_changes(root, {str(tfile)}, now=20.0)
    db.rollback()
    r = lena.get("/api/projects/lab/links", params={"type": "dataset", "id": ds["id"]}).json()
    assert any(lk["rel"] == "produced_by" for lk in r["outgoing"]), r
    assert "produced_by" in dfile.read_text()


def test_renamed_hand_made_file_keeps_its_item_and_comments(lab, quiet) -> None:  # noqa: ANN001
    db, lena = lab["db"], lab["lena"]
    root = engine.vault_root()
    src = lab["dir"] / "ideas" / "night-passes.md"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text("---\ntitle: Use night passes\n---\n\nLess cloud at night.\n")
    quiet.apply_changes(root, {str(src)}, now=1.0)
    db.rollback()
    idea = db.scalar(select(Idea).where(Idea.title == "Use night passes"))
    number, iid = idea.number, idea.id
    lena.post(
        "/api/projects/lab/comments",
        json={"target_type": "idea", "target_id": iid, "body": "Good one"},
    )
    assert (lab["dir"] / "comments" / "ideas" / "night-passes.comments.md").is_file()
    # the comment write did not touch the idea file: it still has no id
    assert "id:" not in src.read_text()
    dest = lab["dir"] / "ideas" / "use-night-passes.md"
    src.rename(dest)
    quiet.apply_changes(root, {str(src), str(dest)}, now=100.0)
    quiet.apply_changes(root, set(), now=103.0)
    db.rollback()
    rows = list(db.scalars(select(Idea)))
    assert [(r.id, r.number) for r in rows] == [(iid, number)]
    assert (lab["dir"] / "comments" / "ideas" / "use-night-passes.comments.md").is_file()
    assert not (lab["dir"] / "comments" / "ideas" / "night-passes.comments.md").exists()
    # a rebuild finds the comment of the renamed file
    report = reader.rebuild_project(db, lab["dir"], db.get(Project, lab["p"].id))
    db.commit()
    assert not [p for p in report["problems"] if p["path"].startswith("comments/")], report
    assert [c.body for c in db.scalars(select(Comment))] == ["Good one"]


def test_cairn_waits_30_seconds_after_a_hand_save(lab, quiet) -> None:  # noqa: ANN001
    db, tom = lab["db"], lab["tom"]
    root = engine.vault_root()
    f = lab["dir"] / "ideas" / "typing.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("---\ntitle: Typing right now\n---\n\nHalf a sent\n")
    t = time.monotonic()
    quiet.apply_changes(root, {str(f)}, now=t)
    db.rollback()
    idea = db.scalar(select(Idea).where(Idea.title == "Typing right now"))
    r = tom.post(f"/api/projects/lab/ideas/{idea.id}/vote", json={"value": 1})
    assert r.status_code == 200, r.text
    # the file was not written: the person may still be typing
    assert "votes" not in f.read_text() and "id:" not in f.read_text()
    # the editor saves its own copy (it never saw the vote)
    f.write_text("---\ntitle: Typing right now\n---\n\nHalf a sentence, now done.\n")
    quiet.apply_changes(root, {str(f)}, now=t + 5)
    db.rollback()
    row = db.get(Idea, idea.id)
    assert "now done" in row.body
    assert db.scalar(select(IdeaVote.value).where(IdeaVote.idea_id == idea.id)) == 1
    # after the quiet window Cairn writes the file: id, number and the vote
    assert engine.flush_deferred(now=t + 5 + engine.HAND_QUIET_SECONDS + 1) == 1
    text = f.read_text()
    fm, body = parse_file(text)
    assert fm["id"] == idea.id and fm["number"] == row.number
    assert fm.get("upvotes") == ["tom"] and "now done" in body


def test_canvas_keeps_obsidian_node_ids_and_dot_votes(lab, quiet) -> None:  # noqa: ANN001
    db, lena, tom = lab["db"], lab["lena"], lab["tom"]
    b = lena.post("/api/projects/lab/boards", json={"title": "Cloud gaps", "prompt": "How?"})
    assert b.status_code == 201, b.text
    bid = b.json()["id"]
    lena.post(f"/api/projects/lab/boards/{bid}/notes", json={"text": "From Cairn"})
    root = engine.vault_root()
    canvas = next((lab["dir"] / "boards").glob("*.canvas"))
    data = json.loads(canvas.read_text())
    data["nodes"].append(
        {
            "id": "handnode01",
            "type": "text",
            "text": "New sticky from Obsidian",
            "x": 0,
            "y": 900,
            "width": 250,
            "height": 60,
        }
    )
    data["edges"].append({"id": "e1", "fromNode": "handnode01", "toNode": data["nodes"][0]["id"]})
    canvas.write_text(json.dumps(data, indent=2))
    quiet.apply_changes(root, {str(canvas)}, now=1.0)
    db.rollback()
    nodes = {n["id"]: n for n in json.loads(canvas.read_text())["nodes"]}
    assert "handnode01" in nodes and nodes["handnode01"]["width"] == 250
    detail = lena.get(f"/api/projects/lab/boards/{bid}").json()
    note = next(n for n in detail["notes"] if n["text"] == "New sticky from Obsidian")
    # a dot vote in the app (after the quiet window): Cairn writes the files, the node keeps
    # its id, size and the person's edge
    engine.reset_quiet()
    assert (
        lena.patch(f"/api/projects/lab/boards/{bid}", json={"status": "voting"}).status_code == 200
    )
    r = tom.post(f"/api/projects/lab/boards/{bid}/notes/{note['id']}/vote", json={"value": 1})
    assert r.status_code == 200, r.text
    after = json.loads(canvas.read_text())
    nodes = {n["id"]: n for n in after["nodes"]}
    assert "handnode01" in nodes and nodes["handnode01"]["width"] == 250
    assert after["edges"] and after["edges"][0]["fromNode"] == "handnode01"
    md = parse_file(canvas.with_suffix(".md").read_text())[0]
    assert md["notes"]["handnode01"]["id"] == note["id"]
    assert "tom" in str(md["votes"]["handnode01"])
    # Obsidian saves its own copy again (the note moved): same note, the vote stays
    nodes["handnode01"]["y"] = 950
    canvas.write_text(json.dumps(after, indent=2))
    quiet.apply_changes(root, {str(canvas)}, now=200.0)
    db.rollback()
    detail = lena.get(f"/api/projects/lab/boards/{bid}").json()
    again = next(n for n in detail["notes"] if n["text"] == "New sticky from Obsidian")
    assert again["id"] == note["id"] and again["y"] == 950
    assert again["votes"] == 1


def test_unknown_handle_stays_in_the_file(lab) -> None:  # noqa: ANN001
    lena = lab["lena"]
    f = lab["dir"] / "ideas" / "0001-bob-idea.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("---\ntitle: Bob's idea\nowner: bob\nnumber: 1\n---\n\nText.\n")
    _ingest(lab, "ideas/0001-bob-idea.md")
    idea = lab["db"].scalar(select(Idea).where(Idea.title == "Bob's idea"))
    r = lena.patch(f"/api/projects/lab/ideas/{idea.id}", json={"status": "planned"})
    assert r.status_code == 200, r.text
    fm, _body = parse_file(f.read_text())
    assert fm["status"] == "planned" and fm["owner"] == "bob"


@pytest.mark.usefixtures("vault_git")
def test_gitignore_is_committed(lab) -> None:  # noqa: ANN001
    lab["lena"].post("/api/projects/lab/ideas", json={"title": "One"})
    flush_commits()
    out = subprocess.run(
        ["git", "-C", str(lab["dir"]), "status", "--porcelain"], capture_output=True, text=True
    ).stdout
    assert ".gitignore" not in out, out
