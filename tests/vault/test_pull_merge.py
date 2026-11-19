"""Pull and merge with `git merge-tree` (SPEC-V2 S.5.14, D10, PLAN E15): two clones of a
project folder and a local bare remote. Cairn merges front matter per key, unions the event
log, takes new files, and never leaves conflict markers. When both sides changed the text of
the same file, this server's text stays, the other text is saved in .cairn/conflicts/ and
Vault health names the file."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import select

from cairn.models import Doc, Idea, Project, Task
from cairn.vault import engine, flush_commits, reader

ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "Tom Berger",
    "GIT_AUTHOR_EMAIL": "tom@users.cairn.local",
    "GIT_COMMITTER_NAME": "Tom Berger",
    "GIT_COMMITTER_EMAIL": "tom@users.cairn.local",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}


def git(cwd: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-c", "protocol.file.allow=always", "-c", "init.defaultBranch=main", *args],
        cwd=cwd,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stderr
    return out.stdout


@pytest.fixture
def two(db, vault_git, new_client, make_user, make_project, add_member, login, tmp_path):  # noqa: ANN001
    vault_git.vault_local_remotes = True  # a local bare repo as the remote (tests only)
    lena = make_user("lena@example.org", "Lena Novak")
    tom = make_user("tom@example.org", "Tom Berger")
    p = make_project(lena, slug="lab", name="Lab")
    add_member(p, tom, "editor")
    c = login(new_client(), lena)
    t = c.post("/api/projects/lab/tasks", json={"title": "Write it", "body": "First text."})
    d = c.post("/api/projects/lab/docs", json={"title": "Notes", "body": "Line one."})
    assert t.status_code == 201 and d.status_code == 201
    flush_commits()
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    assert c.put("/api/projects/lab/vault/remote", json={"remote": str(remote)}).status_code == 200
    r = c.post("/api/projects/lab/vault/push")
    assert r.status_code == 200, r.text
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(remote), str(clone))
    return {
        "c": c,
        "db": db,
        "p": p,
        "dir": engine.project_dir("lab"),
        "clone": clone,
        "task": t.json(),
        "doc": d.json(),
    }


def _no_markers(root: Path) -> None:
    for f in root.rglob("*"):
        if f.is_file() and ".git" not in f.parts:
            text = f.read_bytes().decode("utf-8", errors="ignore")
            assert "<<<<<<<" not in text and ">>>>>>>" not in text, f


def test_pull_merges_front_matter_per_key_and_new_files(two) -> None:  # noqa: ANN001
    c, clone = two["c"], two["clone"]
    # the other clone: a new priority (front matter), a new idea file, an event line
    task_file = next((clone / "tasks").glob("0001-*.md"))
    task_file.write_text(task_file.read_text().replace("priority: normal", "priority: high"))
    (clone / "ideas").mkdir(exist_ok=True)
    (clone / "ideas" / "from-the-clone.md").write_text(
        "---\ntitle: An idea from the other clone\n---\n\nWritten on a laptop.\n"
    )
    git(clone, "add", "-A")
    git(clone, "commit", "-q", "-m", "Work on the laptop")
    git(clone, "push", "-q", "origin", "HEAD:main")
    # this server: another key of the same file, and a new task
    r = c.patch(f"/api/projects/lab/tasks/{two['task']['number']}", json={"title": "Write it up"})
    assert r.status_code == 200, r.text
    c.post("/api/projects/lab/tasks", json={"title": "Second task"})
    flush_commits()
    r = c.post("/api/projects/lab/vault/pull")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "merged" and out["conflicts"] == [], out
    pdir = two["dir"]
    _no_markers(pdir)
    text = next((pdir / "tasks").glob("0001-*.md")).read_text()
    assert "priority: high" in text and "title: Write it up" in text
    db = two["db"]
    db.rollback()
    task = db.get(Task, two["task"]["id"])
    assert task.priority == "high" and task.title == "Write it up"
    assert db.scalar(select(Idea).where(Idea.title == "An idea from the other clone"))
    # the event log has the lines of both sides (union), each event once
    ids = [
        line.split('"id":"', 1)[1][:26]
        for f in engine.event_files(pdir)
        for line in f.read_text().splitlines()
    ]
    assert len(ids) == len(set(ids))
    # a second pull: nothing new
    flush_commits()
    again = c.post("/api/projects/lab/vault/pull").json()
    assert again["status"] in ("up_to_date", "ahead")


def test_pull_with_a_text_conflict_keeps_this_side_and_saves_the_other(two) -> None:  # noqa: ANN001
    c, clone = two["c"], two["clone"]
    doc_file = clone / "docs" / "notes.md"
    doc_file.write_text(doc_file.read_text().replace("Line one.", "Line one, from the laptop."))
    git(clone, "commit", "-q", "-am", "Edit the notes on the laptop")
    git(clone, "push", "-q", "origin", "HEAD:main")
    r = c.put(
        f"/api/projects/lab/docs/{two['doc']['id']}",
        json={"body": "Line one, here.", "base_version": two["doc"]["version"]},
    )
    assert r.status_code == 200, r.text
    flush_commits()
    out = c.post("/api/projects/lab/vault/pull").json()
    assert out["status"] == "merged" and out["conflicts"] == ["docs/notes.md"], out
    pdir = two["dir"]
    _no_markers(pdir)
    assert "Line one, here." in (pdir / "docs" / "notes.md").read_text()
    saved = list((pdir / engine.CONFLICTS_DIR / "docs").glob("notes.md.*"))
    assert saved and "from the laptop" in saved[0].read_text()
    db = two["db"]
    db.rollback()
    assert db.get(Doc, two["doc"]["id"]).body == "Line one, here."
    probs = reader.problems_of(db, db.get(Project, two["p"].id))
    assert any(p["path"] == "docs/notes.md" and "remote" in p["error"] for p in probs)


def test_pull_needs_an_editor_and_a_remote(two, new_client, make_user, add_member, login) -> None:  # noqa: ANN001
    # final review: editors may pull (it only brings in the team's pushed edits); commenters
    # and viewers may not
    ed = make_user("ed@example.org", "Ed Moreau")
    add_member(two["db"].get(Project, two["p"].id), ed, "commenter")
    assert login(new_client(), ed).post("/api/projects/lab/vault/pull").status_code == 403
    two["c"].put("/api/projects/lab/vault/remote", json={"remote": None})
    assert two["c"].post("/api/projects/lab/vault/pull").status_code == 400


def test_background_pull_and_editors_get_hand_edits(two, new_client, make_user, login) -> None:  # noqa: ANN001
    """Final review: a hand edit pushed from a clone reaches the server without the owner
    pressing "Pull now" (the background pull), and editors may pull too."""
    from cairn.api.vault import pull_all
    from cairn.config import get_settings
    from cairn.vault.engine import pull_enabled

    clone = two["clone"]
    task_file = next((clone / "tasks").glob("0001-*.md"))
    task_file.write_text(task_file.read_text().replace("priority: normal", "priority: high"))
    git(clone, "commit", "-q", "-am", "Edit in Obsidian")
    git(clone, "push", "-q", "origin", "HEAD:main")
    out = pull_all()
    assert out and out[0]["project"] == "lab" and out[0]["status"] == "fast_forward", out
    db = two["db"]
    db.rollback()
    assert db.get(Task, two["task"]["id"]).priority == "high"
    # an editor may pull now
    tom = db.scalar(select(Project).where(Project.slug == "lab"))
    assert tom is not None
    from cairn.models import User

    tom_user = db.scalar(select(User).where(User.email == "tom@example.org"))
    ed = login(new_client(), tom_user)
    r = ed.post("/api/projects/lab/vault/pull")
    assert r.status_code == 200, r.text
    st = ed.get("/api/projects/lab/vault/status").json()
    assert st["can_pull"] is True and st["can_manage"] is False
    # the loop runs with background jobs and git on, every CAIRN_VAULT_PULL_MINUTES
    s = get_settings().model_copy(update={"background_jobs": True, "vault_git": True})
    assert pull_enabled(s) is True
    assert pull_enabled(s.model_copy(update={"vault_pull_minutes": 0})) is False
