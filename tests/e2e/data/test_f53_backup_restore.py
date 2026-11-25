"""Scenario 53: `python -m cairn.backup run` on a live server, then `restore` into an empty data
dir: integrity ok, same counts, project folders with git history, attachments, people log in;
saved W&B key still decrypts with the same CAIRN_SECRET_KEY; with a new key, people are told
to enter it again.

Needs:
  CAIRN_E2E_URL        the live server
  CAIRN_E2E_DATA       its data dir (cairn.db, vault/, attachments/) - read only (VACUUM INTO)
  CAIRN_E2E_SRC        the source tree of this build (for PYTHONPATH)
  CAIRN_SECRET_KEY     the live server's key
  The live server and the restored one use CAIRN_WANDB_API_URL=http://127.0.0.1:<fake port>.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from conftest import FAKE_PORT, PASSWORD, PNG_BYTES, WANDB_KEY, P, Person, fake_wandb  # noqa: F401

DATA = os.environ.get("CAIRN_E2E_DATA")
SRC = os.environ.get("CAIRN_E2E_SRC")
PORT = int(os.environ.get("CAIRN_E2E_RESTORE_PORT", "9073"))
KEY = os.environ.get("CAIRN_SECRET_KEY", "")

pytestmark = pytest.mark.skipif(
    not (DATA and SRC and KEY), reason="set CAIRN_E2E_DATA, CAIRN_E2E_SRC and CAIRN_SECRET_KEY"
)


def _env(data: Path, key: str = KEY) -> dict[str, str]:
    e = {k: v for k, v in os.environ.items() if not k.startswith("CAIRN_")}
    e.update(
        {
            "PYTHONPATH": str(Path(SRC) / "src"),
            "CAIRN_DATABASE_URL": f"sqlite:///{data}/cairn.db",
            "CAIRN_VAULT_DIR": str(data / "vault"),
            "CAIRN_ATTACHMENTS_DIR": str(data / "attachments"),
            "CAIRN_BACKGROUND_JOBS": "false",
            "CAIRN_VAULT_WATCH": "false",
            "CAIRN_WEB_DIST": "/nonexistent",
            "CAIRN_SECRET_KEY": key,
            "CAIRN_WANDB_API_URL": f"http://127.0.0.1:{FAKE_PORT}",
        }
    )
    return e


def _backup(cmd: list[str], data: Path, key: str = KEY) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "cairn.backup", *cmd],
        env=_env(data, key),
        capture_output=True,
        text=True,
        timeout=600,
        cwd=data.parent,
    )


def _counts(db: Path) -> dict[str, int]:
    con = sqlite3.connect(db)
    names = [
        r[0]
        for r in con.execute(
            "select name from sqlite_master where type='table' and name not like 'sqlite_%'"
        )
    ]
    out = {n: con.execute(f'select count(*) from "{n}"').fetchone()[0] for n in names}
    con.close()
    return out


class Server:
    def __init__(self, data: Path, key: str, log: Path):
        self.log = open(log, "w")
        self.proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "cairn.app:create_app",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                str(PORT),
            ],
            cwd=data,
            env=_env(data, key),
            stdout=self.log,
            stderr=subprocess.STDOUT,
        )
        self.base = f"http://127.0.0.1:{PORT}"
        for _ in range(60):
            try:
                if httpx.get(f"{self.base}/api/health", timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        self.stop()
        raise AssertionError(log.read_text()[-3000:])

    def login(self, email: str) -> httpx.Client:
        c = httpx.Client(base_url=self.base, headers={"Origin": self.base}, timeout=30)
        r = c.post("/api/auth/login", json={"email": email, "password": PASSWORD})
        assert r.status_code == 200, r.text
        return c

    def stop(self) -> None:
        self.proc.terminate()
        self.proc.wait(timeout=30)


def test_53_backup_and_restore(tmp_path: Path, fake_wandb) -> None:
    owner = Person()
    slug = owner.project()
    run = owner.api.post(
        P(slug, "/runs"),
        json={"name": "backup run", "status": "done", "intent": "x", "metrics": {"rmse": 0.2}},
    ).json()
    f = owner.api.post(
        P(slug, "/findings"), json={"title": "Backup claim", "evidence": [f"run:{run['id']}"]}
    ).json()
    att = owner.web.post(
        P(slug, "/attachments"),
        files={"file": ("fig.png", PNG_BYTES, "image/png")},
        data={"target_type": "finding", "target_id": f["id"]},
    )
    assert att.status_code == 201, att.text
    att = att.json()
    r = owner.web.put("/api/me/wandb", json={"api_key": WANDB_KEY})
    assert r.status_code == 200 and r.json()["connected"], r.text
    time.sleep(5)  # vault commits are flushed in bursts (CAIRN_VAULT_GIT_COMMIT_SECONDS=3)

    live = Path(DATA)
    backups = tmp_path / "backups"
    r = _backup(["run", str(backups)], live)
    assert r.returncode == 0, r.stdout + r.stderr
    made = sorted(p for p in backups.iterdir() if p.name.startswith("cairn-backup-"))
    assert len(made) == 1, list(backups.iterdir())
    b = made[0]
    manifest = json.loads((b / "manifest.json").read_text())
    for part in ("database", "attachments", "vault"):
        assert (b / manifest[part]["file"]).is_file() and manifest[part]["sha256"], manifest
    r = _backup(["list", str(backups)], live)
    assert r.returncode == 0 and b.name in r.stdout, r.stdout + r.stderr

    # restore into an empty data dir
    new = tmp_path / "restored"
    new.mkdir()
    r = _backup(["restore", str(b)], new)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (new / "cairn.db").is_file()
    con = sqlite3.connect(new / "cairn.db")
    assert con.execute("pragma integrity_check").fetchone()[0] == "ok"
    con.close()
    assert _counts(new / "cairn.db") == _counts(b / "cairn.db")
    # a second restore over the data is refused without --force
    r = _backup(["restore", str(b)], new)
    assert r.returncode != 0 and "force" in (r.stdout + r.stderr).lower(), r.stdout + r.stderr
    # project folder with git history
    pdir = new / "vault" / slug
    assert (pdir / "project.md").is_file(), list(pdir.iterdir()) if pdir.exists() else "no folder"
    log = subprocess.run(
        ["git", "-C", str(pdir), "log", "--oneline"], capture_output=True, text=True
    )
    if log.returncode != 0:  # one repo for the whole vault
        log = subprocess.run(
            ["git", "-C", str(new / "vault"), "log", "--oneline"], capture_output=True, text=True
        )
    assert log.returncode == 0 and log.stdout.strip(), log.stderr
    # same key: the server starts, people log in, files and the W&B key work
    srv = Server(new, KEY, tmp_path / "srv1.log")
    try:
        c = srv.login(owner.email)
        assert c.get(P(slug, f"/runs/{run['id']}")).json()["metrics"] == {"rmse": 0.2}
        assert c.get(P(slug, f"/findings/{f['id']}")).status_code == 200
        dl = c.get(att["url"])
        assert dl.status_code == 200 and dl.content == PNG_BYTES, dl.status_code
        t = c.post("/api/me/wandb/test")
        assert t.status_code == 200, t.text
        hist = c.get(P(slug, "/files/history"), params={"path": "project.md"})
        assert hist.status_code in (200, 404)
    finally:
        srv.stop()
    # a new key: the stored W&B key cannot be read; the person is told to enter it again
    srv = Server(new, KEY[::-1] + "-new-key", tmp_path / "srv2.log")
    try:
        c = srv.login(owner.email)
        t = c.post("/api/me/wandb/test")
        text = t.text.lower()
        assert t.status_code >= 400 or not t.json().get("connected", True), t.text
        assert "again" in text or "enter" in text or "paste" in text, t.text
        k = c.get("/api/me/wandb").json()
        print("GET /me/wandb with a new key:", k)
        assert k.get("connected") is False, (
            "GET /me/wandb says connected with an unreadable key",
            k,
        )
    finally:
        srv.stop()
