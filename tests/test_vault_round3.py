"""Regression tests for the vault findings of the v2 audit, round 3: bad values keep the last
good state, hand-made files keep their text, warnings go away, thread activity times, search of
child rows, body wikilinks and renamed files after a rebuild, hand replies in comment files,
git authors and secrets in the event log, and the folder checks on startup."""

from __future__ import annotations

import time
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from cairn.models import Comment, Idea, Link, Project, Task, Thread
from cairn.vault import engine, reader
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


@pytest.fixture
def quiet():  # noqa: ANN201
    from cairn.vault import watcher

    watcher.reset()
    engine.reset_quiet()
    yield watcher
    watcher.reset()
    engine.reset_quiet()


def _ingest(lab, *paths: str) -> None:  # noqa: ANN001
    db = lab["db"]
    db.rollback()
    project = db.get(Project, lab["p"].id)
    for path in paths:
        reader.ingest_path(db, project, path)
    db.commit()
    db.expire_all()


def _ok(r, code: int = 200):  # noqa: ANN001, ANN202
    assert r.status_code == code, r.text
    return r.json()


def _problems(lab) -> list[dict]:  # noqa: ANN001
    return _ok(lab["lena"].get("/api/projects/lab/vault/status"))["problems"]


# --------------------------------------------------------------- bad values keep the last state


def test_unknown_status_keeps_the_last_good_state_and_the_typed_text(lab) -> None:  # noqa: ANN001
    lena = lab["lena"]
    t = _ok(lena.post("/api/projects/lab/tasks", json={"title": "Check masks"}), 201)
    _ok(lena.patch(f"/api/projects/lab/tasks/{t['number']}", json={"status": "review"}))
    path = next((lab["dir"] / "tasks").glob("0001-*.md"))
    rel = path.relative_to(lab["dir"]).as_posix()
    path.write_text(path.read_text().replace("status: review", "status: bogus"))
    _ingest(lab, rel)
    got = _ok(lena.get(f"/api/projects/lab/tasks/{t['number']}"))
    assert got["status"] == "review"  # not reset to "todo"
    probs = [p for p in _problems(lab) if p["path"] == rel]
    assert probs and "bogus" in probs[0]["error"]
    # an app write of another key keeps the person's text for status
    _ok(lena.patch(f"/api/projects/lab/tasks/{t['number']}", json={"title": "Check the masks"}))
    assert "status: bogus" in path.read_text()
    # export (no memory of the read) also keeps it while the problem is shown
    engine.reset_quiet()
    db = lab["db"]
    db.rollback()
    reader.export_project(db, db.get(Project, lab["p"].id))
    db.commit()
    assert "status: bogus" in path.read_text()
    # the app sets a valid status: the file gets it and the warning goes away
    _ok(lena.patch(f"/api/projects/lab/tasks/{t['number']}", json={"status": "done"}))
    assert "status: done" in path.read_text()
    assert not [p for p in _problems(lab) if p["path"] == rel]


def test_files_put_with_unknown_status_keeps_the_idea_state(lab) -> None:  # noqa: ANN001
    lena = lab["lena"]
    idea = _ok(lena.post("/api/projects/lab/ideas", json={"title": "Night passes"}), 201)
    _ok(lena.patch(f"/api/projects/lab/ideas/{idea['number']}", json={"status": "discussing"}))
    path = next((lab["dir"] / "ideas").glob("0001-*.md"))
    rel = path.relative_to(lab["dir"]).as_posix()
    raw = _ok(lena.get(f"/api/projects/lab/files/raw?path={rel}"))
    content = raw["content"].replace("status: discussing", "status: nope")
    r = lena.put(
        "/api/projects/lab/files/raw",
        json={"path": rel, "content": content, "base_sha": raw["sha256"]},
    )
    assert r.status_code in (200, 422), r.text
    if r.status_code == 200:
        assert any("nope" in w for w in r.json()["warnings"])
    assert _ok(lena.get(f"/api/projects/lab/ideas/{idea['number']}"))["status"] == "discussing"


def test_hand_made_file_gets_only_id_and_number(lab, quiet) -> None:  # noqa: ANN001
    db = lab["db"]
    root = engine.vault_root()
    a = lab["dir"] / "ideas" / "only-heading.md"
    a.parent.mkdir(parents=True, exist_ok=True)
    a.write_text("# Just a heading idea\n\nNo front matter.\n")
    b = lab["dir"] / "ideas" / "hand-idea.md"
    b.write_text(
        "---\ntitle: Try a diffusion model for snow\nstatus: doing\nmy_extra: keep me\n---\n\nBody.\n"
    )
    t = time.monotonic()
    quiet.apply_changes(root, {str(a), str(b)}, now=t)
    db.rollback()
    assert engine.flush_deferred(now=t + engine.HAND_QUIET_SECONDS + 1) == 2
    ta = a.read_text()
    assert ta.endswith("# Just a heading idea\n\nNo front matter.\n")
    fa, _ = parse_file(ta)
    assert set(fa) == {"id", "number"}
    tb = b.read_text()
    assert "status: doing" in tb and "my_extra: keep me" in tb and tb.endswith("\n\nBody.\n")
    fb, _ = parse_file(tb)
    assert fb["id"] and fb["number"]
    assert "title: Try a diffusion model for snow" in tb
    idea = db.scalar(select(Idea).where(Idea.title == "Just a heading idea"))
    assert idea is not None and fa["id"] == idea.id
    # the warning goes away when the app sets a valid status
    hand = db.scalar(select(Idea).where(Idea.title == "Try a diffusion model for snow"))
    assert [p for p in _problems(lab) if p["path"] == "ideas/hand-idea.md"]
    _ok(lab["lena"].patch(f"/api/projects/lab/ideas/{hand.number}", json={"status": "planned"}))
    quiet.reset()
    engine.reset_quiet()
    db.rollback()
    if engine.has_waiting():
        engine.flush_deferred(force=True)
    assert "status: planned" in b.read_text()
    assert not [p for p in _problems(lab) if p["path"] == "ideas/hand-idea.md"]


# --------------------------------------------------------------- thread activity time


def test_thread_last_activity_is_written_and_survives_a_rebuild(lab, tmp_path) -> None:  # noqa: ANN001
    lena = lab["lena"]
    th = _ok(lena.post("/api/projects/lab/threads", json={"title": "Live", "body": "x"}), 201)
    path = next((lab["dir"] / "discussions").glob("0001-*.md"))
    fm, _ = parse_file(path.read_text())
    assert "last_activity" in fm
    db = lab["db"]
    db.rollback()
    before = db.get(Thread, th["id"]).last_activity_at
    project = db.get(Project, lab["p"].id)
    reader.rebuild_project(db, lab["dir"], project)
    db.commit()
    db.expire_all()
    after = db.get(Thread, th["id"]).last_activity_at
    assert after.replace(tzinfo=None, microsecond=0) == before.replace(tzinfo=None, microsecond=0)


# --------------------------------------------------------------- search of child rows


def test_rebuild_and_hand_edits_index_child_rows(lab) -> None:  # noqa: ANN001
    lena = lab["lena"]
    th = _ok(lena.post("/api/projects/lab/threads", json={"title": "Talk", "body": "first"}), 201)
    _ok(
        lena.post(
            f"/api/projects/lab/threads/{th['number']}/posts", json={"body": "whole window cloudy"}
        ),
        201,
    )
    d = _ok(lena.post("/api/projects/lab/docs", json={"title": "Pipeline", "body": "Text"}), 201)
    _ok(
        lena.post(
            "/api/projects/lab/comments",
            json={"target_type": "doc", "target_id": d["id"], "body": "dashed lines here"},
        ),
        201,
    )

    def hits(q: str) -> set[str]:
        out = _ok(lena.get(f"/api/projects/lab/search?q={q}"))
        return {i["type"] for i in out["items"]}

    assert "post" in hits("cloudy") and "comment" in hits("dashed")
    db = lab["db"]
    db.rollback()
    reader.rebuild_project(db, lab["dir"], db.get(Project, lab["p"].id))
    db.commit()
    assert "post" in hits("cloudy") and "comment" in hits("dashed")
    # a reply typed by hand, and an edited first post
    path = next((lab["dir"] / "discussions").glob("0001-*.md"))
    rel = path.relative_to(lab["dir"]).as_posix()
    text = path.read_text().replace("first", "EDITEDFIRST")
    text += "\n### tom · 2026-11-19 10:32\n\nI wrote this by hand in Obsidian\n"
    path.write_text(text)
    _ingest(lab, rel)
    assert hits("Obsidian") & {"post", "thread"}
    assert hits("EDITEDFIRST") & {"post", "thread"}


# --------------------------------------------------------------- wikilinks typed in a body


def test_body_wikilink_survives_a_rebuild(lab) -> None:  # noqa: ANN001
    lena = lab["lena"]
    idea = _ok(lena.post("/api/projects/lab/ideas", json={"title": "Pretrain on snow"}), 201)
    t = _ok(lena.post("/api/projects/lab/tasks", json={"title": "Read logs"}), 201)
    ipath = next((lab["dir"] / "ideas").glob("0001-*.md"))
    tpath = next((lab["dir"] / "tasks").glob("0001-*.md"))
    tpath.write_text(tpath.read_text().rstrip("\n") + f"\n\nSee also [[{ipath.stem}]].\n")
    _ingest(lab, tpath.relative_to(lab["dir"]).as_posix())
    db = lab["db"]

    def mention() -> bool:
        db.rollback()
        return (
            db.scalar(
                select(Link.id).where(
                    Link.src_type == "task",
                    Link.src_id == t["id"],
                    Link.rel == "mentions",
                    Link.dst_type == "idea",
                    Link.dst_id == idea["id"],
                )
            )
            is not None
        )

    assert mention()
    reader.rebuild_project(db, lab["dir"], db.get(Project, lab["p"].id))
    db.commit()
    assert mention()


# --------------------------------------------------------------- renamed files


def test_renamed_file_updates_cairn_written_links(lab, tmp_path) -> None:  # noqa: ANN001
    lena = lab["lena"]
    idea = _ok(lena.post("/api/projects/lab/ideas", json={"title": "Add elevation"}), 201)
    t = _ok(lena.post("/api/projects/lab/tasks", json={"title": "Try it"}), 201)
    _ok(
        lena.post(
            "/api/projects/lab/links",
            json={
                "src_type": "task",
                "src_id": t["id"],
                "rel": "relates",
                "dst_type": "idea",
                "dst_id": idea["id"],
            },
        ),
        201,
    )
    ipath = next((lab["dir"] / "ideas").glob("0001-*.md"))
    tpath = next((lab["dir"] / "tasks").glob("0001-*.md"))
    assert ipath.stem in tpath.read_text()
    new = ipath.with_name("elevation-renamed.md")
    ipath.rename(new)
    _ingest(lab, "ideas/elevation-renamed.md", ipath.relative_to(lab["dir"]).as_posix())
    text = tpath.read_text()
    assert "elevation-renamed" in text and ipath.stem not in text
    db = lab["db"]
    db.rollback()
    reader.rebuild_project(db, lab["dir"], db.get(Project, lab["p"].id))
    db.commit()
    assert db.scalar(
        select(Link.id).where(
            Link.dst_type == "idea", Link.dst_id == idea["id"], Link.rel == "relates"
        )
    )


# --------------------------------------------------------------- hand replies in comment files


def test_hand_reply_attaches_to_the_comment_above(lab) -> None:  # noqa: ANN001
    lena = lab["lena"]
    d = _ok(lena.post("/api/projects/lab/docs", json={"title": "Data pipeline", "body": "T"}), 201)
    first = _ok(
        lena.post(
            "/api/projects/lab/comments",
            json={"target_type": "doc", "target_id": d["id"], "body": "Lena's comment"},
        ),
        201,
    )
    cpath = lab["dir"] / "comments" / "docs" / "data-pipeline.comments.md"
    assert cpath.is_file()
    # written by hand after the app comment (the file keeps comments in date order)
    day = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    cpath.write_text(
        cpath.read_text().rstrip("\n")
        + f"\n\n**lena** · {day} 11:00: A hand-written comment.\n"
        + f"**tom** · {day} 11:05 (reply): And a hand reply.\n"
    )
    _ingest(lab, "comments/docs/data-pipeline.comments.md")
    db = lab["db"]
    db.rollback()
    rows = {c.body: c for c in db.scalars(select(Comment).where(Comment.target_id == d["id"]))}
    hand = rows["A hand-written comment."]
    reply = rows["And a hand reply."]
    assert reply.parent_id == hand.id
    assert hand.parent_id is None and rows["Lena's comment"].id == first["id"]
    # another app comment: the person's comments keep their place
    _ok(
        lena.post(
            "/api/projects/lab/comments",
            json={"target_type": "doc", "target_id": d["id"], "body": "Newest from the app"},
        ),
        201,
    )
    text = cpath.read_text()
    order = [
        text.index(s) for s in ("Lena's comment", "A hand-written", "And a hand reply", "Newest")
    ]
    assert order == sorted(order), text


# --------------------------------------------------------------- tasks keep their status


def test_new_hand_file_with_unknown_status_keeps_the_text(lab, quiet) -> None:  # noqa: ANN001
    db = lab["db"]
    root = engine.vault_root()
    f = lab["dir"] / "tasks" / "doing-it.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("---\ntitle: Do it\nstatus: doing-it\n---\n")
    t = time.monotonic()
    quiet.apply_changes(root, {str(f)}, now=t)
    engine.flush_deferred(now=t + engine.HAND_QUIET_SECONDS + 1)
    assert "status: doing-it" in f.read_text()
    db.rollback()
    assert db.scalar(select(Task).where(Task.title == "Do it")) is not None


# --------------------------------------------------------------- git: one author per commit


def _git(lab, *args: str) -> str:  # noqa: ANN001
    import subprocess

    return subprocess.run(
        ["git", "-C", str(lab["dir"]), *args], capture_output=True, text=True, check=True
    ).stdout


def test_git_commits_never_mix_authors(lab, vault_git) -> None:  # noqa: ANN001
    from cairn.vault import flush_commits

    lena, tom = lab["lena"], lab["tom"]
    t = _ok(lena.post("/api/projects/lab/tasks", json={"title": "Old title"}), 201)
    flush_commits()
    vault_git.vault_git_commit_seconds = 30
    _ok(lena.patch(f"/api/projects/lab/tasks/{t['number']}", json={"title": "Lena title"}))
    _ok(tom.patch(f"/api/projects/lab/tasks/{t['number']}", json={"priority": "high"}))
    flush_commits()
    log = _git(lab, "log", "-n2", "--format=%H%x1f%an%x1f%B%x1e").strip().split("\x1e")
    commits = [c.strip().split("\x1f") for c in log if c.strip()]
    (tom_sha, tom_name, tom_msg), (lena_sha, lena_name, lena_msg) = commits
    assert lena_name == "Lena Novak" and tom_name == "Tom Berger"
    assert "Cairn-Events:" in lena_msg and "Cairn-Events:" in tom_msg
    rel = next((lab["dir"] / "tasks").glob("0001-*.md")).relative_to(lab["dir"]).as_posix()
    lena_file = _git(lab, "show", f"{lena_sha}:{rel}")
    assert "Lena title" in lena_file and "priority: high" not in lena_file
    assert "priority: high" in _git(lab, "show", f"{tom_sha}:{rel}")
    lena_events = _git(lab, "show", f"{lena_sha}", "--", ".cairn/events")
    assert "Lena title" in lena_events and "priority" not in lena_events.split("Lena title")[-1]
    assert _git(lab, "status", "--porcelain", "--untracked-files=no").strip() == ""


def test_write_after_quiet_window_keeps_the_author(lab, vault_git, quiet) -> None:  # noqa: ANN001
    from cairn.vault import flush_commits

    lena, tom = lab["lena"], lab["tom"]
    t = _ok(lena.post("/api/projects/lab/tasks", json={"title": "Hand edited"}), 201)
    flush_commits()
    path = next((lab["dir"] / "tasks").glob("0001-*.md"))
    path.write_text(path.read_text().rstrip("\n") + "\n\nA line typed by hand.\n")
    now = time.monotonic()
    quiet.apply_changes(engine.vault_root(), {str(path)}, now=now)
    _ok(tom.patch(f"/api/projects/lab/tasks/{t['number']}", json={"priority": "high"}))
    assert "priority: high" not in path.read_text()  # waits for the quiet window
    engine.flush_deferred(now=now + engine.HAND_QUIET_SECONDS + 1)
    flush_commits()
    assert "priority: high" in path.read_text() and "typed by hand" in path.read_text()
    name, subject = _git(lab, "log", "-n1", "--format=%an%x1f%s").strip().split("\x1f")
    assert name == "Tom Berger" and "Update 1 file" not in subject


def test_a_token_in_an_event_never_blocks_the_event_log(lab, vault_git) -> None:  # noqa: ANN001
    from cairn.vault import flush_commits

    lena = lab["lena"]
    fake = "ghp_" + "Z9y8X7w6V5u4T3s2R1q0P9o8N7m6L5k4J3i2"
    _ok(
        lena.post(
            "/api/projects/lab/threads",
            json={"title": "Token pasted by mistake", "body": f"my token is {fake} oops"},
        ),
        201,
    )
    _ok(lena.post("/api/projects/lab/tasks", json={"title": "A normal task"}), 201)
    flush_commits()
    events = "".join(f.read_text() for f in engine.event_files(lab["dir"]))
    assert fake not in events
    dirty = _git(lab, "status", "--porcelain")
    assert ".cairn/events" not in dirty
    assert "A normal task" in _git(lab, "show", "HEAD", "--", ".cairn/events")
    # the discussion file holds the token: not in git, and Vault health says so
    assert fake not in _git(lab, "log", "-p", "--all")
    probs = [p for p in _problems(lab) if p["path"].startswith("discussions/")]
    assert probs and "secret" in probs[0]["error"]


# --------------------------------------------------------------- folder checks (S.5.16)


def test_vault_dir_inside_a_synced_folder_is_refused(settings, tmp_path) -> None:  # noqa: ANN001
    settings.vault_dir = str(tmp_path / "Library" / "Mobile Documents" / "cairn")
    with pytest.raises(engine.SyncedFolderError, match="synced folder"):
        engine.check_vault_dir(settings)
    settings.vault_dir = str(tmp_path / "Dropbox" / "vault")
    with pytest.raises(engine.SyncedFolderError):
        engine.check_vault_dir(settings)
    settings.vault_allow_synced_dir = True
    engine.check_vault_dir(settings)  # the operator said yes
    settings.vault_allow_synced_dir = False
    settings.vault_dir = str(tmp_path / "workspace" / "vault")
    engine.check_vault_dir(settings)


def test_new_folder_gets_gitattributes_and_obsidian_settings(lab) -> None:  # noqa: ANN001
    import json

    _ok(lab["lena"].post("/api/projects/lab/tasks", json={"title": "Any"}), 201)
    root = lab["dir"]
    assert "merge=union" in (root / ".gitattributes").read_text()
    assert (
        ".cairn/" in json.loads((root / ".obsidian" / "app.json").read_text())["userIgnoreFilters"]
    )
    assert "types" in json.loads((root / ".obsidian" / "types.json").read_text())
