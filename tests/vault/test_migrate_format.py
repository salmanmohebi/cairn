"""`cairn vault migrate-format` (SPEC-V2 S.5): a folder written in the format before S.5 moves
to the frozen format once, keeps every item, link, vote, comment and event, makes one git
commit "Migrate file format", and does nothing when it runs again.

The fixture `fixtures/old_format/` was written by Cairn before S.5 (a small fictional project):
`cairn_type`, `created_by`, `votes` / `reactions` maps, one `.cairn/events.jsonl` with the hash
chain, `.cairn/links.yaml`, `literature/radar.yaml`, `literature/suggestions/`, a step file with
an id in its name, an attachment named `<id>-<name>`, user ids in project.md."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import func, select
from typer.testing import CliRunner

from cairn.events import verify_chain
from cairn.models import Attachment, Comment, Event, IdeaVote, Link, Project, Reaction, Step
from cairn.vault import engine, reader
from cairn.vault.fmt import parse_file

FIXTURE = Path(__file__).parent / "fixtures" / "old_format"


def _files(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
        and ".git" not in p.relative_to(root).parts
        and not p.relative_to(root).as_posix().startswith(".cairn/cache/")
    }


def _counts(db, pid: str) -> dict[str, int]:  # noqa: ANN001
    def n(model, *where) -> int:  # noqa: ANN001
        return db.scalar(select(func.count()).select_from(model).where(*where)) or 0

    return {
        "steps": n(Step, Step.project_id == pid),
        "events": n(Event, Event.project_id == pid),
        "links": n(Link, Link.project_id == pid),
        "reactions": n(Reaction, Reaction.project_id == pid),
        "comments": n(Comment, Comment.project_id == pid),
        "attachments": n(Attachment, Attachment.project_id == pid),
        "votes": db.scalar(select(func.count()).select_from(IdeaVote)) or 0,
    }


@pytest.fixture
def old(db, settings, vault_git, client):  # noqa: ANN001
    """The old-format fixture, imported into an empty server (people become placeholders)."""
    with engine.mode(db, "off"):
        report = reader.import_folder(db, FIXTURE, "snowfix")
    db.commit()
    assert report["problems"] == [], report["problems"]
    project = db.scalar(select(Project).where(Project.slug == "snowfix"))
    return {"p": project, "dir": engine.project_dir("snowfix"), "db": db}


def test_old_folder_is_read_as_it_is(old) -> None:  # noqa: ANN001
    db, pid = old["db"], old["p"].id
    c = _counts(db, pid)
    assert c["steps"] == 1 and c["votes"] == 1 and c["reactions"] == 1 and c["comments"] == 1
    assert c["attachments"] == 1 and c["links"] >= 2
    # the review point link came from .cairn/links.yaml
    assert db.scalar(select(Link).where(Link.src_type == "review_point")) is not None
    assert reader.needs_migration(old["dir"])


def test_migrate_format_once(old, settings) -> None:  # noqa: ANN001
    db, pdir = old["db"], old["dir"]
    project = db.get(Project, old["p"].id)
    before = _counts(db, project.id)
    report = reader.migrate_format(db, project)
    db.commit()
    sha = reader.commit_migration(project.slug)
    assert sha is not None and report["reasons"] and report["reasons_left"] == []
    files = _files(pdir)
    # S.5.5 events: monthly files, no hashes; S.5.3 no links file; S.5.11 radar.md, no suggestions
    assert ".cairn/events.jsonl" not in files and ".cairn/links.yaml" not in files
    shards = [p for p in files if p.startswith(".cairn/events/")]
    assert shards and all(p.endswith(".jsonl") for p in shards)
    lines = [json.loads(x) for p in shards for x in files[p].decode().splitlines()]
    assert lines and not any("hash" in d or "prev_hash" in d or "seq" in d for d in lines)
    assert "literature/radar.md" in files and "literature/radar.yaml" not in files
    assert not any(p.startswith("literature/suggestions/") for p in files)
    # S.5.6 step names without an id; the comments file moved with the step
    steps = [p for p in files if p.startswith("steps/")]
    assert steps == ["steps/2026-11/2026-11-19-train-the-first-model.md"]
    assert "comments/steps/2026-11/2026-11-19-train-the-first-model.comments.md" in files
    # S.5.8 attachments: <date>-<name>
    assert [p for p in files if p.startswith("attachments/")] == [
        "attachments/2026-11-19-loss-curve.png"
    ]
    # S.5.1, S.5.2, S.5.4: no type key, by/via, dates, flat vote and reaction lists
    for path, data in files.items():
        if path.endswith(".md") and not path.startswith(("README", "comments/")):
            text = data.decode()
            assert "cairn_type:" not in text and "created_by:" not in text, path
    fm, _ = parse_file(files["ideas/0001-mask-clouds.md"].decode())
    assert fm["upvotes"] == ["ed"] and fm["reactions_like"] == ["ed"] and fm["by"] == "ana"
    assert "votes" not in fm and "reactions" not in fm and len(str(fm["created"])) == 10
    sfm, _ = parse_file(files["steps/2026-11/2026-11-19-train-the-first-model.md"].decode())
    assert sfm["by"] == "ana" and sfm["via"] == "claude-code"
    # S.5.10 project.md: members are a copy without ids; no visibility
    pfm, _ = parse_file(files["project.md"].decode())
    assert "visibility" not in pfm and "user_id" not in files["project.md"].decode()
    assert {m["handle"] for m in pfm["members"]} == {"ana", "ed"}
    # S.5.3 the review point link lives in the submission file now
    sub, _ = parse_file(files["submissions/snow-paper.md"].decode())
    assert sub["point_links"]["R1.1"]["related"] == ["[[0001-add-2022-as-a-test-year|#1]]"]
    # nothing was lost
    db.expire_all()
    assert _counts(db, project.id) == before
    assert verify_chain(db, project.id)["ok"]
    # one commit with the message, a clean working tree
    git = ["git", "-C", str(pdir)]
    msg = subprocess.run([*git, "log", "-n1", "--format=%s"], capture_output=True, text=True)
    assert msg.stdout.strip() == reader.MIGRATE_MESSAGE
    st = subprocess.run([*git, "status", "--porcelain"], capture_output=True, text=True)
    assert st.stdout.strip() == ""
    # idempotent: a second run changes nothing and makes no commit
    project = db.get(Project, project.id)
    again = reader.migrate_format(db, project)
    db.commit()
    assert again["reasons"] == [] and reader.commit_migration(project.slug) is None
    assert _files(pdir) == files
    # and a rebuild of the migrated folder gives the same items and files
    report = reader.rebuild_project(db, pdir, db.get(Project, project.id))
    db.commit()
    assert report["problems"] == [] and report["events"]["ok"]
    assert _counts(db, project.id) == before
    reader.export_project(db, db.get(Project, project.id))
    db.commit()
    assert _files(pdir) == files


def test_migrate_format_command(old, settings) -> None:  # noqa: ANN001
    from cairn.cli import app

    old["db"].close()
    runner = CliRunner()
    r = runner.invoke(app, ["vault", "migrate-format", "--project", "snowfix"])
    assert r.exit_code == 0, r.output
    assert "Migrate file format" in r.output and "was: one .cairn/events.jsonl" in r.output
    r = runner.invoke(app, ["vault", "migrate-format", "--project", "snowfix"])
    assert r.exit_code == 0 and "already in the new format" in r.output, r.output


def test_migrate_format_api_is_for_owners(
    db, new_client, make_user, make_project, add_member, login
) -> None:  # noqa: ANN001
    owner = make_user("o@example.org", "Olga Owner")
    ed = make_user("e@example.org", "Eli Editor")
    p = make_project(owner, slug="mig")
    add_member(p, ed, "editor")
    assert login(new_client(), ed).post("/api/projects/mig/vault/migrate-format").status_code == 403
    r = login(new_client(), owner).post("/api/projects/mig/vault/migrate-format")
    assert r.status_code == 200, r.text
    assert r.json()["changed"] is False  # a new project is in the new format already


def test_fixture_is_untouched() -> None:
    """The tests copy the fixture; it stays in the old format."""
    assert (FIXTURE / ".cairn" / "events.jsonl").is_file()
    assert "cairn_type: idea" in (FIXTURE / "ideas" / "0001-mask-clouds.md").read_text()
    assert shutil.which("git") is None or not (FIXTURE / ".git").exists()
