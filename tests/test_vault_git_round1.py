"""Regression tests (audit round 1) for git in project folders: the GitHub token goes only to
GitHub, ssh and local remotes need the operator's opt-in, auto-push is off, commits stage only
the written paths, never mix authors, skip files with secrets, and a steady stream of writes is
still committed."""

from __future__ import annotations

import subprocess
import time

import pytest

from cairn.vault import engine, flush_commits, gitops


@pytest.fixture
def lab(vault_git, db, new_client, make_user, make_project, add_member, login):  # noqa: ANN001
    lena = make_user("lena@example.org", "Lena Novak")
    tom = make_user("tom@example.org", "Tom Berger")
    p = make_project(lena, slug="lab", name="Lab")
    add_member(p, tom, "editor")
    return {
        "p": p,
        "lena": login(new_client(), lena),
        "tom": login(new_client(), tom),
        "dir": engine.project_dir("lab"),
        "settings": vault_git,
    }


def _git(pdir, *args: str) -> str:  # noqa: ANN001
    return subprocess.run(
        ["git", "-C", str(pdir), *args], capture_output=True, text=True, check=True
    ).stdout


def test_token_goes_only_to_github_hosts(lab) -> None:  # noqa: ANN001
    settings = lab["settings"]
    assert gitops.token_host_ok("https://github.com/me/x.git")
    for bad in (
        "https://attacker.example/x.git",
        "https://github.com.attacker.example/x.git",
        "https://user@github.com/x.git",
        "https://github.com:8443/x.git",
        "http://github.com/x.git",
        "git@github.com:me/x.git",
        "file:///tmp/x.git",
    ):
        assert not gitops.token_host_ok(bad), bad
    settings.github_api_url = "https://git.example.org/api/v3"
    assert gitops.token_host_ok("https://git.example.org/me/x.git")


def test_push_sends_no_token_to_another_host(lab, monkeypatch) -> None:  # noqa: ANN001
    seen: list[dict] = []

    def fake_run(pdir, *args, **kw):  # noqa: ANN001, ANN002, ANN003
        if args and args[0] == "push":
            seen.append(kw.get("env") or {})

        class P:
            returncode = 0
            stdout = "main"
            stderr = ""

        return P()

    lab["lena"].post("/api/projects/lab/ideas", json={"title": "x"})
    flush_commits()
    monkeypatch.setattr(gitops, "run", fake_run)
    # A11: only GitHub remotes, unless the operator allows other hosts ...
    with pytest.raises(gitops.GitError):
        gitops.push(lab["dir"], "https://attacker.example/r.git", "ghp_" + "a" * 36)
    # ... and then the GitHub token still never goes to them
    from cairn.config import get_settings

    monkeypatch.setattr(get_settings(), "vault_local_remotes", True)
    gitops.push(lab["dir"], "https://attacker.example/r.git", "ghp_" + "a" * 36)
    assert seen and not any("http.extraheader" in str(e) for e in seen)
    gitops.push(lab["dir"], "https://github.com/me/r.git", "ghp_" + "a" * 36)
    assert "http.extraheader" in str(seen[-1])


def test_remote_must_be_https_unless_allowed(lab, tmp_path) -> None:  # noqa: ANN001
    c = lab["lena"]
    for remote in (str(tmp_path / "r.git"), "file:///tmp/r.git", "git@github.com:me/r.git"):
        r = c.put("/api/projects/lab/vault/remote", json={"remote": remote})
        assert r.status_code == 400, remote
    ok = c.put("/api/projects/lab/vault/remote", json={"remote": "https://github.com/me/r.git"})
    assert ok.status_code == 200
    lab["settings"].vault_local_remotes = True
    r = c.put("/api/projects/lab/vault/remote", json={"remote": str(tmp_path / "r.git")})
    assert r.status_code == 200


def test_no_auto_push_by_default(lab, tmp_path) -> None:  # noqa: ANN001
    lab["settings"].vault_local_remotes = True
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    c = lab["lena"]
    assert c.put("/api/projects/lab/vault/remote", json={"remote": str(remote)}).status_code == 200
    c.post("/api/projects/lab/ideas", json={"title": "Not pushed"})
    flush_commits()
    out = subprocess.run(
        ["git", "-C", str(remote), "log", "--format=%s"], capture_output=True, text=True
    )
    assert "Not pushed" not in out.stdout
    assert c.post("/api/projects/lab/vault/push").status_code == 200
    assert "Not pushed" in _git(remote, "log", "--format=%s")


def test_commits_use_handles_split_authors_and_stage_written_paths(lab) -> None:  # noqa: ANN001
    pdir = lab["dir"]
    lab["lena"].post("/api/projects/lab/ideas", json={"title": "First"})
    flush_commits()
    stray = pdir / "stray.env"
    stray.write_text("NOT_A_SECRET=1\n")
    lab["lena"].post("/api/projects/lab/tasks", json={"title": "Lena task"})
    lab["tom"].post("/api/projects/lab/tasks", json={"title": "Tom task"})
    flush_commits()
    log = _git(pdir, "log", "--format=%an <%ae> | %cn | %s")
    assert "Lena Novak <lena@users.cairn.local> | Cairn | Created task #1" in log
    assert "Tom Berger <tom@users.cairn.local> | Cairn | Created task #2" in log
    assert "users.cairn.local" in log and "@users.cairn.local> | Cairn" in log
    # a file nobody wrote through Cairn is not committed
    assert "stray.env" not in _git(pdir, "ls-files")
    tom_commit = _git(pdir, "log", "-n1", "--author=Tom", "--name-only", "--format=")
    assert any(x.startswith("tasks/0002-") for x in tom_commit.split())
    assert not any(x.startswith("tasks/0001-") for x in tom_commit.split())


def test_file_with_a_secret_is_not_committed(lab) -> None:  # noqa: ANN001
    from cairn.vault import reader

    pdir = lab["dir"]
    lab["lena"].post("/api/projects/lab/ideas", json={"title": "First"})
    flush_commits()
    (pdir / "notes").mkdir(exist_ok=True)
    (pdir / "notes" / "keys.md").write_text("# Keys\n\nghp_" + "x" * 36 + "\n")
    (pdir / "notes" / "ok.md").write_text("# Fine\n")
    from cairn.db import SessionLocal
    from cairn.models import Project

    with SessionLocal() as db:
        p = db.get(Project, lab["p"].id)
        reader.ingest_path(db, p, "notes/keys.md")
        reader.ingest_path(db, p, "notes/ok.md")
        db.commit()
    flush_commits()
    files = _git(pdir, "ls-files")
    assert "notes/ok.md" in files and "notes/keys.md" not in files


def test_steady_writes_are_committed_within_max_delay(lab, monkeypatch) -> None:  # noqa: ANN001
    lab["settings"].vault_git_commit_seconds = 0.4
    monkeypatch.setattr(gitops, "MAX_DELAY", 1.0)
    pdir = lab["dir"]
    flush_commits()
    before = int(_git(pdir, "rev-list", "--count", "HEAD").strip() or 0)
    end = time.monotonic() + 2.6
    n = 0
    while time.monotonic() < end:
        lab["lena"].post("/api/projects/lab/steps", json={"title": f"step {n}"})
        n += 1
        time.sleep(0.2)
    after = int(_git(pdir, "rev-list", "--count", "HEAD").strip())
    assert after - before >= 2, (before, after, n)


def test_docker_image_keeps_project_folders_on_the_volume_and_has_git() -> None:
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text()
    assert "CAIRN_VAULT_DIR=/data/vault" in text
    assert 'VOLUME ["/data"]' in text
    assert "apt-get install" in text and " git" in text
