"""Scenario 53: `python -m cairn.backup run`, then `restore` into an empty data dir: integrity
check passes, same row counts, project folders with git history, saved tokens still decrypt
with the same CAIRN_SECRET_KEY; with a new key, people are told to enter W&B keys again.

Self-contained: starts its own Cairn (fresh data dir) with a local W&B stub, fills it through
the API, backs it up, restores twice (same key, new key) and starts a server on each restore.
Env: CAIRN_E2E_PYTHON / CAIRN_E2E_PYTHONPATH (the code under test), CAIRN_E2E_BACKUP_PORT
(default 9015; the restored servers use the same port, one after the other).
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
import pytest

PY = os.environ.get("CAIRN_E2E_PYTHON", sys.executable)
PORT = int(os.environ.get("CAIRN_E2E_BACKUP_PORT", "9015"))
KEY1 = "verify-backup-secret-key-0123456789abcdef-one"
KEY2 = "verify-backup-secret-key-0123456789abcdef-TWO"
PASSWORD = "e2e-password-123!"


class _Wandb(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("content-length") or 0))
        body = json.dumps({"data": {"viewer": {"username": "ann", "entity": "ann-team"}}})
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *a):  # quiet
        pass


@pytest.fixture(scope="module")
def wandb_stub():
    srv = HTTPServer(("127.0.0.1", 0), _Wandb)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def _env(data: Path, key: str, wandb: str) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(data.parent),
        "CAIRN_DATABASE_URL": f"sqlite:///{data / 'cairn.db'}",
        "CAIRN_VAULT_DIR": str(data / "vault"),
        "CAIRN_ATTACHMENTS_DIR": str(data / "attachments"),
        "CAIRN_ENV": "dev",
        "CAIRN_BACKGROUND_JOBS": "false",
        "CAIRN_VAULT_WATCH": "false",
        "CAIRN_VAULT_GIT_COMMIT_SECONDS": "0.5",
        "CAIRN_DB_INIT": "migrate",
        "CAIRN_SECRET_KEY": key,
        "CAIRN_SIGNUP_MODE": "open",
        "CAIRN_WEB_DIST": str(data / "no-web"),
        "CAIRN_WANDB_API_URL": wandb,
        "CAIRN_BASE_URL": f"http://127.0.0.1:{PORT}",
        "CAIRN_GITHUB_SYNC_MINUTES": "0",
    }
    if os.environ.get("CAIRN_E2E_PYTHONPATH"):
        env["PYTHONPATH"] = os.environ["CAIRN_E2E_PYTHONPATH"]
    return env


class Server:
    def __init__(self, data: Path, key: str, wandb: str):
        data.mkdir(parents=True, exist_ok=True)
        self.log = open(data.parent / f"server-{data.name}.log", "w")
        self.p = subprocess.Popen(
            [
                PY,
                "-m",
                "uvicorn",
                "cairn.app:create_app",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                str(PORT),
            ],
            env=_env(data, key, wandb),
            stdout=self.log,
            stderr=subprocess.STDOUT,
            cwd=str(data.parent),
        )
        self.base = f"http://127.0.0.1:{PORT}"
        for _ in range(80):
            try:
                if httpx.get(f"{self.base}/api/health", timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            if self.p.poll() is not None:
                break
            time.sleep(0.5)
        self.stop()
        raise AssertionError(
            "server did not start: " + (data.parent / f"server-{data.name}.log").read_text()[-2000:]
        )

    def stop(self):
        self.p.terminate()
        try:
            self.p.wait(15)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait(5)


def _counts(db: Path) -> dict[str, int]:
    con = sqlite3.connect(db)
    try:
        names = [
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        return {n: con.execute(f'SELECT count(*) FROM "{n}"').fetchone()[0] for n in names}
    finally:
        con.close()


def _cli(args: list[str], data: Path, key: str, wandb: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [PY, "-m", *args],
        env=_env(data, key, wandb),
        capture_output=True,
        text=True,
        timeout=300,
        cwd=str(data.parent),
    )


@pytest.fixture(scope="module")
def made(tmp_path_factory, wandb_stub):
    root = tmp_path_factory.mktemp("backup")
    data = root / "data"
    srv = Server(data, KEY1, wandb_stub)
    try:
        c = httpx.Client(base_url=srv.base, timeout=30)
        r = c.post(
            "/api/auth/register",
            json={"email": "ann-backup@example.org", "name": "Ann Backup", "password": PASSWORD},
        )
        assert r.status_code == 201, r.text
        slug = c.post("/api/projects", json={"name": "Backup project"}).json()["slug"]
        base = f"/api/projects/{slug}"
        ds = c.post(f"{base}/datasets", json={"name": "ERA5"}).json()
        run = c.post(
            f"{base}/runs",
            json={"name": "unet", "status": "done", "inputs": [f"dataset:{ds['slug']}"]},
        ).json()
        c.post(
            f"{base}/steps", json={"title": "Train", "why": "w", "outputs": [f"run:{run['id']}"]}
        )
        c.post(
            f"{base}/findings",
            json={"title": "UNet wins", "body": "x", "evidence": [f"run:{run['id']}"]},
        )
        c.post(f"{base}/docs", json={"title": "Plan", "body": "v1"})
        r = c.put("/api/me/wandb", json={"api_key": "wandb-key-0123456789abcdef0123456789ab"})
        assert r.status_code == 200, r.text
        time.sleep(2)
        bk = root / "backups"
        p = _cli(["cairn.backup", "run", str(bk)], data, KEY1, wandb_stub)
        assert p.returncode == 0, p.stdout + p.stderr
    finally:
        srv.stop()
    return {
        "root": root,
        "data": data,
        "backups": bk,
        "slug": slug,
        "counts": _counts(data / "cairn.db"),
    }


def test_backup_has_manifest_and_parts(made):
    folders = [d for d in made["backups"].iterdir() if d.name.startswith("cairn-backup-")]
    assert len(folders) == 1, list(made["backups"].iterdir())
    names = {p.name for p in folders[0].iterdir()}
    assert {"cairn.db", "attachments.tar.gz", "vault.tar.gz", "manifest.json"} <= names, names


def _restore(made, name: str, key: str, wandb: str) -> Path:
    data = made["root"] / name
    p = _cli(["cairn.backup", "restore", str(made["backups"])], data, key, wandb)
    assert p.returncode == 0, p.stdout + p.stderr
    return data


def test_restore_same_key(made, wandb_stub):
    data = _restore(made, "restored-same", KEY1, wandb_stub)
    con = sqlite3.connect(data / "cairn.db")
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    con.close()
    after = _counts(data / "cairn.db")
    diff = {
        t: (n, after.get(t))
        for t, n in made["counts"].items()
        if after.get(t) != n and t not in ("sessions",)
    }
    assert not diff, f"counts differ after restore: {diff}"
    pdir = data / "vault" / made["slug"]
    assert (pdir / "project.md").exists() and (pdir / ".git").is_dir()
    log = subprocess.run(
        ["git", "-C", str(pdir), "log", "--oneline"], capture_output=True, text=True
    )
    assert log.returncode == 0 and log.stdout.strip(), log.stdout + log.stderr
    files = subprocess.run(
        ["git", "-C", str(pdir), "ls-files"], capture_output=True, text=True
    ).stdout
    assert "project.md" in files and "steps/" in files and "runs/" in files, files
    srv = Server(data, KEY1, wandb_stub)
    try:
        c = httpx.Client(base_url=srv.base, timeout=30)
        r = c.post(
            "/api/auth/login", json={"email": "ann-backup@example.org", "password": PASSWORD}
        )
        assert r.status_code == 200, r.text
        assert c.get(f"/api/projects/{made['slug']}/steps").json()["total"] >= 1
        r = c.post("/api/me/wandb/test")
        assert r.status_code == 200 and r.json()["connected"] and not r.json()["error"], r.text
        h = c.get(
            f"/api/projects/{made['slug']}/files/history", params={"path": "project.md"}
        ).json()
        assert h["git"] and h["items"], h
    finally:
        srv.stop()


def test_restore_new_key_asks_to_enter_tokens_again(made, wandb_stub):
    data = _restore(made, "restored-newkey", KEY2, wandb_stub)
    p = _cli(["cairn.manage", "rotate-secrets"], data, KEY2, wandb_stub)
    out = p.stdout + p.stderr
    assert "enter them again" in out, out
    srv = Server(data, KEY2, wandb_stub)
    try:
        c = httpx.Client(base_url=srv.base, timeout=30)
        r = c.post(
            "/api/auth/login", json={"email": "ann-backup@example.org", "password": PASSWORD}
        )
        assert r.status_code == 200, r.text
        r = c.post("/api/me/wandb/test")
        assert r.status_code == 422 and "again" in r.text.lower(), r.text
        st = c.get("/api/me/wandb").json()
        print("GET /me/wandb with a new key:", st)
        # the Account page should tell the person too, not only the admin's CLI output
        assert not st["connected"] or st["error"], (
            f"Account › W&B still says connected with no error after the key change: {st}"
        )
    finally:
        srv.stop()


def test_restore_refuses_to_overwrite(made, wandb_stub):
    data = made["data"]  # holds data already
    p = _cli(["cairn.backup", "restore", str(made["backups"])], data, KEY1, wandb_stub)
    assert p.returncode != 0 and "--force" in (p.stdout + p.stderr), p.stdout + p.stderr
