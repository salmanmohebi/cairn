"""Module H: git history importer. Builds a small throwaway repo in tmp_path."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import select

from cairn.importers import ImportFormatError, run_import
from cairn.importers.git_log import clean_remote, collect, guess_stage
from cairn.models.core import Event
from cairn.models.log import Step

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _git(repo: Path, *args: str, date: str | None = None) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Ada Example",
        "GIT_AUTHOR_EMAIL": "ada@example.org",
        "GIT_COMMITTER_NAME": "Ada Example",
        "GIT_COMMITTER_EMAIL": "ada@example.org",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
    }
    if date:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = date
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)


def _commit(repo: Path, files: dict[str, str], msg: str, date: str) -> None:
    for name, text in files.items():
        f = repo / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg, date=date)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "demo-repo"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    _git(r, "remote", "add", "origin", "https://someone:s3cret@git.example.org/team/demo.git")
    _commit(
        r,
        {"data/download.py": "x"},
        "Add download script\n\nWe need the raw files.",
        "2026-11-03T09:00:00+00:00",
    )
    _commit(
        r,
        {"models/unet.py": "x", "train.py": "y"},
        "Add the U-Net model",
        "2026-11-03T15:00:00+00:00",
    )
    _commit(r, {"eval/metrics.py": "x"}, "Add RMSE metric", "2026-11-04T10:00:00+00:00")
    return r


def test_clean_remote_drops_credentials():
    assert (
        clean_remote("https://u:tok@git.example.org/a/b.git") == "https://git.example.org/a/b.git"
    )
    assert clean_remote("git@git.example.org:a/b.git") == "git.example.org:a/b.git"
    assert clean_remote("ssh://git@host:2222/a/b") == "ssh://host:2222/a/b"


def test_guess_stage():
    assert guess_stage(["data/raw/get.py"]) == "data"
    assert guess_stage(["models/unet.py", "train.py"]) == "train"
    assert guess_stage(["eval/metrics.py"]) == "eval"
    assert guess_stage(["README.md", "src/util.py"]) == "code"
    assert guess_stage([]) == "code"


def test_collect_bundle(repo: Path):
    bundle = json.loads(collect(repo))
    assert bundle["format"] == "cairn-git-log"
    assert bundle["repo"] == "https://git.example.org/team/demo.git"  # no password
    assert "s3cret" not in json.dumps(bundle)
    assert [c["subject"] for c in bundle["commits"]] == [
        "Add RMSE metric",
        "Add the U-Net model",
        "Add download script",
    ]
    assert bundle["commits"][2]["body"] == "We need the raw files."
    assert bundle["commits"][1]["files"] == ["models/unet.py", "train.py"]
    assert len(json.loads(collect(repo, since="2026-11-04"))["commits"]) == 1


def test_import_per_commit(db, make_user, make_project, actor_for, repo: Path):
    u = make_user("ada@example.org")
    p = make_project(u)
    res = run_import(db, p, actor_for(u), "git", repo)  # a Path is collected locally
    db.commit()
    assert res.created == 3
    steps = {s.title: s for s in db.scalars(select(Step).where(Step.project_id == p.id))}
    s = steps["Add download script"]
    assert (s.stage, s.source, s.status) == ("data", "import", "done")
    assert s.why == "We need the raw files."
    assert s.git_repo == "https://git.example.org/team/demo.git" and len(s.git_commit) == 40
    assert s.started_at is not None and "data/download.py" in s.how
    assert steps["Add the U-Net model"].stage == "train"
    assert steps["Add RMSE metric"].stage == "eval"
    ev = db.scalars(select(Event).where(Event.kind == "step.logged")).all()
    assert len(ev) == 3 and all(e.payload["source"] == "import" for e in ev)

    again = run_import(db, p, actor_for(u), "git", collect(repo))
    assert (again.created, again.updated, again.skipped) == (0, 0, 3)


def test_import_per_day(db, make_user, make_project, actor_for, repo: Path):
    u = make_user("ada@example.org")
    p = make_project(u)
    res = run_import(db, p, actor_for(u), "git", collect(repo), {"group": "day"})
    db.commit()
    assert res.created == 2
    day = db.scalar(select(Step).where(Step.title.like("2 commits on 2026-11-03%")))
    assert day is not None and len(day.env["commits"]) == 2
    _commit(repo, {"data/clean.py": "x"}, "Clean data", "2026-11-04T18:00:00+00:00")
    more = run_import(db, p, actor_for(u), "git", collect(repo), {"group": "day"})
    db.commit()
    assert (more.created, more.updated, more.skipped) == (0, 1, 1)


def test_bad_bundle(db, make_user, make_project, actor_for):
    u = make_user("ada@example.org")
    p = make_project(u)
    with pytest.raises(ImportFormatError):
        run_import(db, p, actor_for(u), "git", "commit abc\nAuthor: x")
    with pytest.raises(ImportFormatError):
        run_import(db, p, actor_for(u), "git", '{"format": "other"}')
    with pytest.raises(ImportFormatError):
        run_import(
            db, p, actor_for(u), "git", '{"format": "cairn-git-log", "commits": []}', {"group": "x"}
        )
