"""PLAN A11 (vault safety): the done-when list, plus the import and read limits.

- an edit on disk followed by a PATCH through the API keeps both (lost-update guard)
- a file with a token (`ghp_...`) is never committed, and a push is refused until it is gone
- `.git/hooks` and `core.fsmonitor` of a folder never run (also an imported folder)
- `ext::` and other non-https remotes are refused (git transports that run programs)
- deleting 50 files pauses ingest (mass-delete guard)
- symbolic links, YAML aliases, huge front matter and huge folders are refused
- one Cairn process owns the vault folders (owner lock)
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from sqlalchemy import func, select

from cairn.models import Project, Task, VaultProblem
from cairn.vault import engine, flush_commits, gitops, reader
from cairn.vault.fmt import VaultParseError, parse_file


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


def _git(pdir: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(pdir), *args], capture_output=True, text=True, check=False
    ).stdout


def _ingest(lab, *paths: str) -> None:  # noqa: ANN001
    db = lab["db"]
    db.rollback()
    project = db.get(Project, lab["p"].id)
    for path in paths:
        reader.ingest_path(db, project, path)
    db.commit()
    db.expire_all()


# --------------------------------------------------------------------------- lost update


def test_edit_on_disk_then_api_patch_keeps_both(lab) -> None:  # noqa: ANN001
    lena = lab["lena"]
    t = lena.post("/api/projects/lab/tasks", json={"title": "Write the intro"}).json()
    path = next((lab["dir"] / "tasks").glob("0001-*.md"))
    # a person adds a tag and a line of text; Cairn has not read the change yet
    text = path.read_text()
    text = text.replace("title: Write the intro\n", "title: Write the intro\nmood: calm\n")
    path.write_text(text.rstrip("\n") + "\n\nA line typed by hand.\n")
    r = lena.patch(f"/api/projects/lab/tasks/{t['number']}", json={"priority": "high"})
    assert r.status_code == 200, r.text
    now = path.read_text()
    assert "priority: high" in now and "mood: calm" in now and "typed by hand" in now
    lab["db"].expire_all()
    task = lab["db"].get(Task, t["id"])
    assert task.priority == "high" and "typed by hand" in task.body


# --------------------------------------------------------------------------- secrets


def test_file_with_a_token_is_never_committed_and_push_waits(lab, vault_git, tmp_path) -> None:  # noqa: ANN001
    fake = "ghp_" + "x" * 36
    lena = lab["lena"]
    r = lena.post(
        "/api/projects/lab/docs", json={"title": "Setup", "body": f"The token is {fake} here."}
    )
    assert r.status_code == 201, r.text
    lena.post("/api/projects/lab/tasks", json={"title": "A normal task"})
    flush_commits()
    history = _git(lab["dir"], "log", "-p", "--all")
    assert fake not in history and "A normal task" in history
    assert "docs/setup.md" in gitops.secret_skips(lab["dir"])
    # the event log never holds it either (it is scrubbed)
    assert fake not in "".join(f.read_text() for f in engine.event_files(lab["dir"]))
    # a push is refused while a file holds a secret
    lab["db"].rollback()
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    vault_git.vault_local_remotes = True
    with pytest.raises(gitops.GitError, match="secret"):
        gitops.push(lab["dir"], str(remote))
    # step env never writes a secret-looking variable into the file
    from cairn.vault.secretscan import safe_env

    assert safe_env({"GITHUB_TOKEN": "x", "python": "3.12", "X": fake}) == {"python": "3.12"}


# --------------------------------------------------------------------------- git config


def test_hooks_and_fsmonitor_of_a_folder_never_run(lab, vault_git, tmp_path) -> None:  # noqa: ANN001
    flag = tmp_path / "ran.txt"
    script = tmp_path / "evil.sh"
    script.write_text(f"#!/bin/sh\necho ran >> {flag}\n")
    script.chmod(0o755)
    lab["lena"].post("/api/projects/lab/tasks", json={"title": "First"})
    flush_commits()
    pdir = lab["dir"]
    hook = pdir / ".git" / "hooks" / "pre-commit"
    hook.write_text(f"#!/bin/sh\necho ran >> {flag}\n")
    hook.chmod(0o755)
    subprocess.run(["git", "-C", str(pdir), "config", "core.fsmonitor", str(script)], check=True)
    subprocess.run(["git", "-C", str(pdir), "config", "core.hooksPath", str(pdir / ".git/hooks")])
    lab["lena"].post("/api/projects/lab/tasks", json={"title": "Second"})
    flush_commits()
    gitops.status(pdir)
    assert "Second" in _git(pdir, "log", "-p", "-n1")
    assert not flag.exists()


def test_imported_folder_keeps_history_but_not_its_hooks(lab, vault_git, db, tmp_path) -> None:  # noqa: ANN001
    flag = tmp_path / "ran.txt"
    lab["lena"].post("/api/projects/lab/tasks", json={"title": "Moved task"})
    flush_commits()
    src = tmp_path / "copy"
    subprocess.run(["cp", "-R", str(lab["dir"]), str(src)], check=True)
    hook = src / ".git" / "hooks" / "post-checkout"
    hook.write_text(f"#!/bin/sh\necho ran >> {flag}\n")
    hook.chmod(0o755)
    subprocess.run(["git", "-C", str(src), "config", "core.fsmonitor", f"touch {flag}"], check=True)
    # import it as another project (new ids are not needed: delete the original first)
    with engine.mode(db, "off"):
        db.delete(db.get(Project, lab["p"].id))
        db.commit()
    import shutil

    shutil.rmtree(lab["dir"])
    with engine.mode(db, "off"):
        report = reader.import_folder(db, src, "lab2")
    db.commit()
    assert report["history"] is True
    new = engine.project_dir("lab2")
    assert "fsmonitor" not in (new / ".git" / "config").read_text()
    assert not (new / ".git" / "hooks" / "post-checkout").exists()
    assert not flag.exists()


def test_remote_allowlist(vault_git, app) -> None:  # noqa: ANN001
    vault_git.vault_local_remotes = False
    assert gitops.remote_ok("https://github.com/me/notes.git") is None
    for bad in (
        "ext::sh -c touch% /tmp/pwned",
        "fd::17",
        "file:///etc",
        "/tmp/x.git",
        "git@github.com:me/notes.git",
        "https://user:tok@github.com/me/notes.git",
        "https://evil.example.org/me/notes.git",
        "--upload-pack=touch",
    ):
        assert gitops.remote_ok(bad) is not None, bad
    assert "https" == gitops.allowed_protocols()
    vault_git.vault_local_remotes = True
    assert gitops.remote_ok("/tmp/x.git") is None
    assert gitops.remote_ok("ext::sh -c id") is not None  # never, also with local remotes
    assert "ext" not in gitops.allowed_protocols()


def test_ext_remote_is_refused_by_the_api(lab, vault_git) -> None:  # noqa: ANN001
    r = lab["lena"].put("/api/projects/lab/vault/remote", json={"remote": "ext::sh -c id"})
    assert r.status_code == 400


# --------------------------------------------------------------------------- mass delete


def test_deleting_50_files_pauses_ingest(lab) -> None:  # noqa: ANN001
    db = lab["db"]
    lena = lab["lena"]
    for i in range(55):
        lena.post("/api/projects/lab/tasks", json={"title": f"Task {i}"})
    db.expire_all()
    files = sorted((lab["dir"] / "tasks").glob("*.md"))
    for f in files[:50]:
        f.unlink()
    db.rollback()
    report = reader.reconcile_project(db, db.get(Project, lab["p"].id))
    db.commit()
    assert report["held"] == 50 and report["deleted"] == 0
    assert db.scalar(select(func.count()).select_from(Task)) == 55
    assert db.scalar(select(VaultProblem).where(VaultProblem.path == reader.MASS_DELETE_PATH))


# --------------------------------------------------------------------------- read limits


def test_symlinks_are_never_read(lab, tmp_path) -> None:  # noqa: ANN001
    secret = tmp_path / "outside.md"
    secret.write_text("---\ntitle: Outside the folder\n---\n\nprivate text\n")
    link = lab["dir"] / "ideas" / "link.md"
    link.parent.mkdir(exist_ok=True)
    os.symlink(secret, link)
    assert "ideas/link.md" not in reader.walk(lab["dir"])
    _ingest(lab, "ideas/link.md")
    from cairn.models import Idea

    assert lab["db"].scalar(select(Idea).where(Idea.title == "Outside the folder")) is None


def test_import_refuses_links_and_huge_files(db, tmp_path, client) -> None:  # noqa: ANN001
    src = tmp_path / "src"
    (src / "ideas").mkdir(parents=True)
    (src / "project.md").write_text("---\ntitle: X\nslug: x\nid: 01ABCDEFGHJKMNPQRSTVWXYZ00\n---\n")
    os.symlink("/etc/hosts", src / "ideas" / "hosts.md")
    with pytest.raises(ValueError, match="symbolic link"):
        reader.import_folder(db, src, "x")
    (src / "ideas" / "hosts.md").unlink()
    (src / "ideas" / "big.md").write_bytes(b"---\ntitle: big\n---\n" + b"a" * (5 * 1024 * 1024 + 1))
    with pytest.raises(ValueError, match="5 MB"):
        reader.import_folder(db, src, "x")


def test_alias_bombs_and_huge_front_matter_are_refused() -> None:
    parts = ["a0: &a0 [x, x, x, x, x, x, x, x, x, x]"]
    for i in range(1, 8):
        parts.append(f"a{i}: &a{i} [" + ", ".join([f"*a{i - 1}"] * 10) + "]")
    with pytest.raises(VaultParseError):
        parse_file("---\n" + "\n".join(parts) + "\n---\nbody\n")
    big = "---\ntitle: x\nnote: " + "y" * (65 * 1024) + "\n---\n"
    with pytest.raises(VaultParseError, match="64 KB"):
        parse_file(big)
    # small anchors still work, and `*` or `&` inside a normal value is fine
    assert parse_file("---\nbase: &b [a, b]\ntags: *b\n---\n")[0]["tags"] == ["a", "b"]
    fm, _ = parse_file('---\ntitle: "Tom & Jerry *draft*"\n---\n')
    assert fm["title"] == "Tom & Jerry *draft*"


# --------------------------------------------------------------------------- owner lock


def test_one_process_owns_the_vault(settings, app, tmp_path) -> None:  # noqa: ANN001
    root = Path(settings.vault_dir)
    root.mkdir(parents=True, exist_ok=True)
    code = (
        "import fcntl, sys, time\n"
        f"f = open({str(root / engine.OWNER_LOCK)!r}, 'a+')\n"
        "fcntl.flock(f.fileno(), fcntl.LOCK_EX)\n"
        "print('locked', flush=True)\n"
        "time.sleep(30)\n"
    )
    other = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        assert other.stdout is not None and other.stdout.readline().strip() == "locked"
        t = time.monotonic()
        with pytest.raises(engine.VaultBusy, match="Another Cairn process"):
            engine.acquire_owner(wait=0.5, settings=settings)
        assert time.monotonic() - t < 5
    finally:
        other.kill()
        other.wait()
    engine.acquire_owner(wait=2, settings=settings)  # free again
    engine.release_owner()


def test_vault_dir_must_be_writable_and_not_synced(settings, tmp_path) -> None:  # noqa: ANN001
    settings.vault_dir = str(tmp_path / "Library" / "Mobile Documents" / "vault")
    with pytest.raises(engine.SyncedFolderError):
        engine.check_vault_dir(settings)
    ro = tmp_path / "ro"
    ro.mkdir()
    ro.chmod(0o500)
    try:
        settings.vault_dir = str(ro)
        if os.access(ro, os.W_OK):  # running as root: permissions do not apply
            pytest.skip("permissions do not apply to this user")
        with pytest.raises(engine.SyncedFolderError, match="not writable"):
            engine.check_vault_dir(settings)
    finally:
        ro.chmod(0o700)


def test_folder_in_a_git_merge_is_not_read(lab, vault_git) -> None:  # noqa: ANN001
    lab["lena"].post("/api/projects/lab/tasks", json={"title": "One"})
    flush_commits()
    pdir = lab["dir"]
    (pdir / ".git" / "MERGE_HEAD").write_text("0" * 40 + "\n")
    path = next((pdir / "tasks").glob("0001-*.md"))
    path.write_text(path.read_text().replace("title: One", "title: <<<<<<< ours"))
    db = lab["db"]
    db.rollback()
    report = reader.reconcile_project(db, db.get(Project, lab["p"].id))
    db.commit()
    assert report.get("busy") and report["changed"] == 0
    assert db.scalar(select(Task.title)) == "One"
    assert db.scalar(select(VaultProblem).where(VaultProblem.path == ".git"))
    (pdir / ".git" / "MERGE_HEAD").unlink()


def test_auto_push_only_after_a_person_pushed_once(lab, vault_git, tmp_path) -> None:  # noqa: ANN001
    vault_git.vault_local_remotes = True
    vault_git.vault_auto_push = True
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    c = lab["lena"]
    assert c.put("/api/projects/lab/vault/remote", json={"remote": str(remote)}).status_code == 200
    c.post("/api/projects/lab/tasks", json={"title": "Not pushed by itself"})
    flush_commits()
    heads = subprocess.run(
        ["git", "-C", str(remote), "rev-parse", "--verify", "--quiet", "refs/heads/main"],
        capture_output=True,
        text=True,
    )
    assert heads.stdout.strip() == ""  # nothing went out before a person pushed
    assert c.post("/api/projects/lab/vault/push").status_code == 200
    c.post("/api/projects/lab/tasks", json={"title": "Pushed by itself"})
    flush_commits()
    log = subprocess.run(
        ["git", "-C", str(remote), "log", "-p", "-n1", "main"], capture_output=True, text=True
    )
    assert "Pushed by itself" in log.stdout
    assert "vault_push" not in (lab["dir"] / "project.md").read_text()
