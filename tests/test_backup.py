"""Backups (PLAN A2): `cairn.backup.run` copies the database with VACUUM INTO, checks it, packs the
attachments and the project folders (with .git), keeps the last N; `restore` puts a backup into
fresh paths, refuses to overwrite data without --force, and never unpacks unsafe archives."""

from __future__ import annotations

import io
import json
import sqlite3
import subprocess
import tarfile
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cairn import backup
from cairn.config import Settings
from cairn.vault import engine, flush_commits


@pytest.fixture
def lab(vault_git, db, new_client, make_user, make_project, login):  # noqa: ANN001
    lena = make_user("lena@example.org", "Lena Novak")
    make_project(lena, slug="lab", name="Lab")
    c = login(new_client(), lena)
    assert c.post("/api/projects/lab/ideas", json={"title": "Regrid first"}).status_code == 201
    assert c.post("/api/projects/lab/tasks", json={"title": "Check units"}).status_code == 201
    flush_commits()
    att = Path(vault_git.attachments_dir)
    (att / "lab").mkdir(parents=True, exist_ok=True)
    (att / "lab" / "loss.png").write_bytes(b"\x89PNG fake figure")
    return {"settings": vault_git, "client": c, "dir": engine.project_dir("lab")}


def _fresh_settings(base: Settings, root: Path) -> Settings:
    return base.model_copy(
        update={
            "database_url": f"sqlite:///{root / 'restored.db'}",
            "attachments_dir": str(root / "attachments"),
            "vault_dir": str(root / "vault"),
        }
    )


def _git(pdir: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(pdir), *args], capture_output=True, text=True, check=True
    ).stdout


def test_backup_has_checked_db_attachments_and_vault_with_git(lab, tmp_path) -> None:  # noqa: ANN001
    out = backup.run(tmp_path / "backups", settings=lab["settings"])
    assert out.parent == tmp_path / "backups" and out.name.startswith("cairn-backup-")
    m = json.loads((out / "manifest.json").read_text())
    assert m["format"] == 1 and m["database"]["integrity"] == "ok"
    assert m["database"]["users"] == 1 and m["database"]["projects"] == 1
    assert m["vault"]["files"] > 3 and m["attachments"]["files"] == 1
    for part in ("database", "attachments", "vault"):
        assert len(m[part]["sha256"]) == 64
    conn = sqlite3.connect(out / "cairn.db")
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert conn.execute("select slug from projects").fetchone()[0] == "lab"
    conn.close()
    with tarfile.open(out / "vault.tar.gz") as tar:
        names = tar.getnames()
    assert any(n.startswith("vault/lab/.git/") for n in names)
    assert any(n.startswith("vault/lab/ideas/") for n in names)
    with tarfile.open(out / "attachments.tar.gz") as tar:
        assert "attachments/lab/loss.png" in tar.getnames()
    # private: password hashes are inside
    assert (out / "cairn.db").stat().st_mode & 0o077 == 0
    # no partial folder is left
    assert not list((tmp_path / "backups").glob(".*partial"))


def test_restore_into_fresh_paths_gives_a_working_copy(lab, tmp_path) -> None:  # noqa: ANN001
    out = backup.run(tmp_path / "backups", settings=lab["settings"])
    fresh = _fresh_settings(lab["settings"], tmp_path / "fresh")
    summary = backup.restore(tmp_path / "backups", settings=fresh)  # newest in the folder
    assert summary["backup"] == str(out)
    assert summary["moved_aside"] == []
    conn = sqlite3.connect(tmp_path / "fresh" / "restored.db")
    assert conn.execute("select count(*) from ideas").fetchone()[0] == 1
    conn.close()
    restored = tmp_path / "fresh" / "vault" / "lab"
    assert sorted(p.name for p in (restored / "ideas").iterdir()) == sorted(
        p.name for p in (lab["dir"] / "ideas").iterdir()
    )
    # the git history came along and is usable
    assert _git(restored, "log", "--format=%s") == _git(lab["dir"], "log", "--format=%s")
    assert _git(restored, "status", "--porcelain") == _git(lab["dir"], "status", "--porcelain")
    fig = tmp_path / "fresh" / "attachments" / "lab" / "loss.png"
    assert fig.read_bytes() == b"\x89PNG fake figure"


def test_restored_server_starts_and_serves_the_project(lab, tmp_path) -> None:  # noqa: ANN001
    from fastapi.testclient import TestClient

    from cairn.app import create_app
    from cairn.config import set_settings

    backup.run(tmp_path / "backups", settings=lab["settings"])
    fresh = _fresh_settings(lab["settings"], tmp_path / "fresh")
    backup.restore(tmp_path / "backups", settings=fresh)
    try:
        app = create_app(fresh)
        with TestClient(app) as c:
            r = c.post(
                "/api/auth/login", json={"email": "lena@example.org", "password": "password123"}
            )
            assert r.status_code == 200, r.text
            titles = [i["title"] for i in c.get("/api/projects/lab/ideas").json()["items"]]
            assert titles == ["Regrid first"]
    finally:
        set_settings(lab["settings"])


def test_restore_refuses_existing_data_and_force_moves_it_aside(lab, tmp_path) -> None:  # noqa: ANN001
    backup.run(tmp_path / "backups", settings=lab["settings"])
    fresh = _fresh_settings(lab["settings"], tmp_path / "fresh")
    backup.restore(tmp_path / "backups", settings=fresh)
    marker = tmp_path / "fresh" / "vault" / "lab" / "mine.md"
    marker.write_text("written after the restore\n")
    with pytest.raises(backup.BackupError, match="already hold data"):
        backup.restore(tmp_path / "backups", settings=fresh)
    summary = backup.restore(tmp_path / "backups", settings=fresh, force=True)
    assert len(summary["moved_aside"]) == 3
    assert not marker.exists()
    kept = [Path(p) for p in summary["moved_aside"] if Path(p).name.startswith("vault.")]
    assert (kept[0] / "lab" / "mine.md").read_text() == "written after the restore\n"


def test_keep_only_the_last_n_complete_backups(lab, tmp_path) -> None:  # noqa: ANN001
    dest = tmp_path / "backups"
    made = [backup.run(dest, keep=2, settings=lab["settings"]) for _ in range(3)]
    assert backup.list_backups(dest) == made[1:]
    # a foreign folder is never touched
    (dest / "my-notes").mkdir()
    backup.run(dest, keep=1, settings=lab["settings"])
    assert (dest / "my-notes").is_dir() and len(backup.list_backups(dest)) == 1


def test_damaged_backup_is_refused(lab, tmp_path) -> None:  # noqa: ANN001
    out = backup.run(tmp_path / "backups", settings=lab["settings"])
    with (out / "vault.tar.gz").open("ab") as f:
        f.write(b"x")
    fresh = _fresh_settings(lab["settings"], tmp_path / "fresh")
    with pytest.raises(backup.BackupError, match="checksum"):
        backup.restore(out, settings=fresh)
    assert not (tmp_path / "fresh" / "restored.db").exists()


def test_unsafe_archive_entries_are_refused(lab, tmp_path) -> None:  # noqa: ANN001
    out = backup.run(tmp_path / "backups", settings=lab["settings"])
    evil = out / "vault.tar.gz"
    with tarfile.open(evil, "w:gz") as tar:
        for name, kind in (("vault", tarfile.DIRTYPE), ("vault/x", tarfile.SYMTYPE)):
            info = tarfile.TarInfo(name)
            info.type = kind
            if kind == tarfile.SYMTYPE:
                info.linkname = "../../../../etc/passwd"
            tar.addfile(info, io.BytesIO(b""))
    m = json.loads((out / "manifest.json").read_text())
    m["vault"]["sha256"] = backup._sha256(evil)
    (out / "manifest.json").write_text(json.dumps(m))
    fresh = _fresh_settings(lab["settings"], tmp_path / "fresh")
    with pytest.raises(backup.BackupError, match="unsafe"):
        backup.restore(out, settings=fresh)
    assert not (tmp_path / "fresh" / "vault").exists()


def test_missing_database_is_not_created_and_postgres_is_refused(tmp_path) -> None:
    s = Settings(
        database_url=f"sqlite:///{tmp_path / 'nope.db'}",
        attachments_dir=str(tmp_path / "a"),
        vault_dir=str(tmp_path / "v"),
    )
    with pytest.raises(backup.BackupError, match="no database file"):
        backup.run(tmp_path / "b", settings=s)
    assert not (tmp_path / "nope.db").exists()
    assert not list((tmp_path / "b").iterdir())
    pg = s.model_copy(update={"database_url": "postgresql+psycopg://u:p@h/cairn"})
    with pytest.raises(backup.BackupError, match="pg_dump"):
        backup.run(tmp_path / "b", settings=pg)


def test_cli_run_list_restore(lab, tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from cairn.config import set_settings

    runner = CliRunner()
    r = runner.invoke(backup.cli, ["run", str(tmp_path / "backups"), "--keep", "3"])
    assert r.exit_code == 0, r.output
    assert "Backup done" in r.output
    r = runner.invoke(backup.cli, ["list", str(tmp_path / "backups")])
    assert "users=1 projects=1" in r.output
    # restore over the live data without --force: refused with a clear message
    r = runner.invoke(backup.cli, ["restore", str(tmp_path / "backups")])
    assert r.exit_code == 1 and "--force" in r.output
    fresh = _fresh_settings(lab["settings"], tmp_path / "fresh")
    set_settings(fresh)
    try:
        r = runner.invoke(backup.cli, ["restore", str(tmp_path / "backups")])
        assert r.exit_code == 0, r.output
        assert "Restored" in r.output
    finally:
        set_settings(lab["settings"])
