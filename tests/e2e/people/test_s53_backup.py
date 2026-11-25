"""Scenario 53: `python -m cairn.backup run` on a live server, then `restore` into an empty data
dir: integrity, same counts, project folders with git history, attachments, tokens; saved
W&B/GitHub keys decrypt with the same CAIRN_SECRET_KEY, and with a new key people are told to
enter them again.

Uses the code under test (CAIRN_E2E_PY + CAIRN_E2E_PYTHONPATH); servers run on unix sockets.
"""

from __future__ import annotations

import base64
import json
import sqlite3
import subprocess
from pathlib import Path

import pytest
from fresh_server import FreshServer

from conftest import PY, py_env

PW = "e2e-Backup-Pass-123!"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
NEW_KEY = "e2e-another-secret-key-0123456789abcdefgh"


def counts(db: Path) -> dict[str, int]:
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


def py(data: Path, code: str, **over: str) -> subprocess.CompletedProcess:
    env = py_env(FreshServer.settings(data, **over))
    return subprocess.run(
        [PY, "-c", code], env=env, cwd=data, capture_output=True, text=True, timeout=300
    )


def mod(data: Path, *args: str, **over: str) -> subprocess.CompletedProcess:
    env = py_env(FreshServer.settings(data, **over))
    return subprocess.run(
        [PY, "-m", *args], env=env, cwd=data, capture_output=True, text=True, timeout=600
    )


def git_commits(folder: Path) -> int:
    p = subprocess.run(
        ["git", "-C", str(folder), "rev-list", "--count", "HEAD"], capture_output=True, text=True
    )
    return int(p.stdout.strip() or 0)


SECRETS_CODE = """
import sys
from cairn.config import get_settings
from cairn.db import init_engine, session_scope
from cairn.models.github import UserSecret
from cairn.models.core import User
from cairn.secrets import encrypt, decrypt, SecretError
from sqlalchemy import select
init_engine(get_settings().database_url)
mode = sys.argv[1] if len(sys.argv) > 1 else "{mode}"
with session_scope(write=(mode == "put")) as db:
    u = db.scalar(select(User).where(User.email == "keeper@e2e.example.org"))
    if mode == "put":
        db.add(UserSecret(user_id=u.id, kind="wandb", ciphertext=encrypt("wandb-key-0123456789abcdef0123456789abcdef"),
                          meta={{"login": "keeper", "entity": "lab", "last4": "cdef"}}))
        db.add(UserSecret(user_id=u.id, kind="github", ciphertext=encrypt("ghp_e2eFakeToken0123456789abcdefghijklmn"),
                          meta={{"login": "keeper", "last4": "klmn"}}))
        print("put")
    else:
        rows = db.scalars(select(UserSecret).where(UserSecret.user_id == u.id)).all()
        for r in rows:
            try:
                print(r.kind, "ok", decrypt(r.ciphertext)[:4])
            except SecretError as e:
                print(r.kind, "unreadable", e)
"""


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    root = tmp_path_factory.mktemp("s53")
    data = root / "data"
    data.mkdir()
    backups = root / "backups"
    info: dict = {"root": root, "data": data, "backups": backups}
    with FreshServer(data) as srv:
        c = srv.client
        assert c.post(
            "/api/auth/register",
            json={"email": "keeper@e2e.example.org", "name": "Keeper", "password": PW},
        ).status_code in (200, 201)
        assert (
            c.post("/api/projects", json={"name": "Backup me", "slug": "backup-me"}).status_code
            == 201
        )
        P = "/api/projects/backup-me"
        run = c.post(
            f"{P}/runs", json={"name": "bk-run", "status": "done", "metrics": {"acc": 0.5}}
        ).json()
        res = c.post(
            f"{P}/findings",
            json={
                "title": "Backed up result",
                "status": "published",
                "evidence": [{"type": "run", "id": run["id"]}],
            },
        ).json()
        for i in range(3):
            c.post(f"{P}/steps", json={"title": f"Backup step {i}", "why": "w", "status": "done"})
        att = c.post(
            f"{P}/attachments",
            data={"target_type": "finding", "target_id": res["id"]},
            files={"file": ("fig.png", PNG, "image/png")},
        )
        assert att.status_code in (200, 201), att.text
        info["att"] = att.json()["id"]
        ag = c.post(
            "/api/agents", json={"name": "bk-agent", "kind": "claude-code", "create_token": True}
        ).json()
        info["token"] = ag["token"]["token"]
        p = py(data, SECRETS_CODE.format(mode="put"))
        assert p.returncode == 0, p.stderr
        # backup while the server runs
        p = mod(data, "cairn.backup", "run", str(backups))
        assert p.returncode == 0, p.stderr[-3000:]
        assert "Backup done" in p.stdout, p.stdout
        info["backup_out"] = p.stdout
    info["counts"] = counts(data / "cairn.db")
    info["commits"] = git_commits(data / "vault" / "backup-me")
    return info


def test_s53_backup_has_manifest_and_integrity(made):
    bks = [p for p in made["backups"].iterdir() if p.name.startswith("cairn-backup-")]
    assert len(bks) == 1, bks
    m = json.loads((bks[0] / "manifest.json").read_text())
    assert m["database"].get("integrity", "ok") in ("ok", True), m["database"]
    assert m["vault"]["files"] > 3
    p = mod(made["data"], "cairn.backup", "list", str(made["backups"]))
    assert "users=1" in p.stdout and "projects=1" in p.stdout, p.stdout


def test_s53_restore_into_empty_dir_same_key(made):
    new = made["root"] / "restored"
    new.mkdir()
    p = mod(new, "cairn.backup", "restore", str(made["backups"]))
    assert p.returncode == 0, p.stderr[-3000:]
    # a second restore refuses to overwrite
    p2 = mod(new, "cairn.backup", "restore", str(made["backups"]))
    assert p2.returncode != 0 and "force" in (p2.stdout + p2.stderr).lower(), p2.stdout + p2.stderr
    c_old, c_new = made["counts"], counts(new / "cairn.db")
    diff = {
        t: (c_old[t], c_new.get(t))
        for t in c_old
        if c_old[t] != c_new.get(t) and t != "user_sessions"
    }
    assert not diff, f"counts differ after restore: {diff}"
    restored_commits = git_commits(new / "vault" / "backup-me")
    con = sqlite3.connect(new / "cairn.db")
    assert con.execute("pragma integrity_check").fetchone()[0] == "ok"
    con.close()
    p = py(new, SECRETS_CODE.format(mode="get"))
    assert "wandb ok" in p.stdout and "github ok" in p.stdout, p.stdout + p.stderr
    with FreshServer(new) as srv:
        c = srv.client
        assert (
            c.post(
                "/api/auth/login", json={"email": "keeper@e2e.example.org", "password": PW}
            ).status_code
            == 200
        )
        assert "Backed up result" in c.get("/api/projects/backup-me/findings").text
        r = c.get(f"/api/projects/backup-me/attachments/{made['att']}/download")
        assert r.status_code == 200 and r.content[:4] == b"\x89PNG", r.status_code
        r = c.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {made['token']}",
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "list_projects", "arguments": {}},
            },
        )
        assert r.status_code == 200 and "backup-me" in r.text, r.text[:400]
        hist = c.get("/api/projects/backup-me/files/history", params={"path": "project.md"}).json()
        vs = c.get("/api/projects/backup-me/vault/status").json()
    dirty = [x for x in (vs.get("git") or {}).get("dirty", []) if not x.startswith(".obsidian")]
    # The backup was made right after the writes (inside the 3 s git commit window). The files are
    # restored, but are they in git, and does the restored server commit them?
    assert hist["items"] and not dirty, (
        f"restored project folder: {restored_commits} commits; History of project.md: {len(hist['items'])} "
        f"entries; files left outside git after the restored server started: {dirty}"
    )


def test_s53_restore_with_new_key_asks_to_enter_keys_again(made):
    new = made["root"] / "restored-newkey"
    new.mkdir()
    assert mod(new, "cairn.backup", "restore", str(made["backups"])).returncode == 0
    p = py(new, SECRETS_CODE.format(mode="get"), CAIRN_SECRET_KEY=NEW_KEY)
    assert "wandb unreadable" in p.stdout and "github unreadable" in p.stdout, p.stdout + p.stderr
    with FreshServer(new, extra={"CAIRN_SECRET_KEY": NEW_KEY}) as srv:
        c = srv.client
        assert (
            c.post(
                "/api/auth/login", json={"email": "keeper@e2e.example.org", "password": PW}
            ).status_code
            == 200
        )
        w = c.get("/api/me/wandb").json()
        g = c.get("/api/me/github").json()
        shown_without_action = bool(w.get("error")) and bool(g.get("error"))
        wt = c.post("/api/me/wandb/test")
        assert wt.status_code == 422 and "again" in wt.text, wt.text
        gt = c.post("/api/me/github/test")
        assert "again" in gt.text, gt.text
        # using the key: what does a W&B fetch say?
        run = c.post(
            "/api/projects/backup-me/runs",
            json={
                "name": "wb-run",
                "status": "done",
                "tracker_url": "https://wandb.ai/lab/proj/runs/abc123",
            },
        ).json()
        fr = c.post(f"/api/projects/backup-me/runs/{run['id']}/wandb/fetch")
        print("W&B fetch with an unreadable key:", fr.status_code, fr.text)
        # the account page must say it before the person presses "Test"
        assert shown_without_action, (
            "with a new CAIRN_SECRET_KEY, GET /api/me/wandb and /api/me/github still say connected with no "
            f"error until the person presses Test: wandb={w} github={g}"
        )


def test_s53_kill_inside_commit_window_then_restart(tmp_path):
    """Same root cause without a backup: the server is killed (OOM, power) within the 3 s commit
    window. After the restart, are the files of the last writes committed?"""
    import time

    data = tmp_path / "data"
    data.mkdir()
    srv = FreshServer(data)
    with srv:
        c = srv.client
        c.post(
            "/api/auth/register", json={"email": "k@e2e.example.org", "name": "K", "password": PW}
        )
        c.post("/api/projects", json={"name": "Kill me", "slug": "kill-me"})
        time.sleep(5)  # the project is committed
        c.post(
            "/api/projects/kill-me/steps",
            json={"title": "Last step before the crash", "why": "w", "status": "done"},
        )
        srv.proc.kill()  # SIGKILL inside the commit window
        srv.proc.wait()
    with FreshServer(data) as srv2:
        c = srv2.client
        c.post("/api/auth/login", json={"email": "k@e2e.example.org", "password": PW})
        time.sleep(6)
        vs = c.get("/api/projects/kill-me/vault/status").json()
    dirty = [x for x in (vs.get("git") or {}).get("dirty", []) if not x.startswith(".obsidian")]
    assert not dirty, f"after a kill and restart these stay outside git: {dirty}"
