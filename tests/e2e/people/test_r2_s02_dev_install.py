"""Round 2, plan section 4 A, scenario 2: a fresh dev install (`uv sync && cairn serve`, empty data dir).

Pass when: the server starts on an empty data dir, the schema is complete, the example project can be
made, and the database can go on to the migration path (CAIRN_DB_INIT=migrate, as in Docker and on
a server) without losing anything.

- default dev start (CAIRN_DB_INIT=create_all): no alembic_version; restart with migrate stamps it at
  head and keeps the data; `alembic upgrade head` then is a no-op;
- an empty data dir with CAIRN_DB_INIT=migrate: the migrations run from zero; the schema equals the
  one create_all makes (every table and column);
- the installed console script `cairn` exists in the venv and `cairn serve --help` works.

These start their own servers on a unix socket (no TCP port).
"""

from __future__ import annotations

import sqlite3
import subprocess
from pathlib import Path

from fresh_server import FreshServer

from conftest import PASSWORD, PY, PYPATH, py_env


def _schema(db: Path) -> dict[str, set[str]]:
    con = sqlite3.connect(db)
    try:
        tables = [
            r[0]
            for r in con.execute(
                "select name from sqlite_master where type='table' and name not like 'sqlite_%' "
                "and name not like '%fts%' and name != 'alembic_version'"
            )
        ]
        return {t: {r[1] for r in con.execute(f"pragma table_info('{t}')")} for t in tables}
    finally:
        con.close()


def _alembic_version(db: Path) -> str | None:
    con = sqlite3.connect(db)
    try:
        if not con.execute("select 1 from sqlite_master where name='alembic_version'").fetchone():
            return None
        row = con.execute("select version_num from alembic_version").fetchone()
        return row[0] if row else None
    finally:
        con.close()


def _heads() -> str:
    src = Path(PYPATH).parent  # .../src/src -> .../src
    p = subprocess.run(
        [PY, "-m", "alembic", "-c", str(src / "alembic.ini"), "heads"],
        capture_output=True,
        text=True,
        env=py_env(),
        cwd=src,
        timeout=120,
    )
    assert p.returncode == 0, p.stderr
    return p.stdout.split()[0]


def _sign_up_and_example(srv: FreshServer, email: str) -> str:
    r = srv.post(
        "/api/auth/register", json={"email": email, "name": "Dev Person", "password": PASSWORD}
    )
    assert r.status_code in (200, 201), r.text
    r = srv.post("/api/example-project", json={})
    assert r.status_code in (200, 201), r.text
    slug = r.json().get("slug") or r.json()["url"].rstrip("/").split("/")[-1]
    assert srv.get(f"/api/projects/{slug}/runs").json()["total"] > 0
    return slug


def test_r2_s02_create_all_then_migrate_keeps_data(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    db = data / "cairn.db"
    with FreshServer(data) as srv:  # dev default: CAIRN_DB_INIT=create_all
        assert srv.get("/api/health").json()["status"] == "ok"
        slug = _sign_up_and_example(srv, "dev@e2e.example.org")
    assert _alembic_version(db) is None  # documented: create_all does not stamp
    head = _heads()
    with FreshServer(data, extra={"CAIRN_DB_INIT": "migrate"}) as srv:
        assert srv.get("/api/health").json()["status"] == "ok"
        r = srv.post("/api/auth/login", json={"email": "dev@e2e.example.org", "password": PASSWORD})
        assert r.status_code == 200, r.text
        assert srv.get(f"/api/projects/{slug}/runs").json()["total"] > 0
        assert srv.get(f"/api/projects/{slug}/findings").json()["total"] > 0
    assert _alembic_version(db) == head
    # plain alembic on that database: nothing left to do, no error
    src = Path(PYPATH).parent
    p = subprocess.run(
        [PY, "-m", "alembic", "-c", str(src / "alembic.ini"), "upgrade", "head"],
        capture_output=True,
        text=True,
        cwd=src,
        timeout=120,
        env=py_env(FreshServer.settings(data)),
    )
    assert p.returncode == 0, p.stderr[-2000:]
    assert _alembic_version(db) == head


def test_r2_s02_empty_dir_with_migrate_equals_create_all(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    with FreshServer(a) as srv:
        assert srv.get("/api/health").json()["status"] == "ok"
    with FreshServer(b, extra={"CAIRN_DB_INIT": "migrate"}) as srv:
        assert srv.get("/api/health").json()["status"] == "ok"
        _sign_up_and_example(srv, "mig@e2e.example.org")
    assert _alembic_version(b / "cairn.db") == _heads()
    sa, sb = _schema(a / "cairn.db"), _schema(b / "cairn.db")
    missing = {
        t: sorted(cols - sb.get(t, set())) for t, cols in sa.items() if cols - sb.get(t, set())
    }
    extra = {
        t: sorted(cols - sa.get(t, set())) for t, cols in sb.items() if cols - sa.get(t, set())
    }
    assert not missing, f"migrations lack what create_all makes: {missing}"
    assert not extra, f"migrations make what the models lack: {extra}"


def test_r2_s02_console_script_serve_help():
    exe = Path(PY).parent / "cairn"
    assert exe.exists(), f"no console script {exe} (uv sync installs it)"
    p = subprocess.run(
        [str(exe), "serve", "--help"], capture_output=True, text=True, env=py_env(), timeout=60
    )
    assert p.returncode == 0 and "--port" in p.stdout, p.stdout + p.stderr
    p = subprocess.run(
        [PY, "-m", "cairn.cli", "serve", "--help"],
        capture_output=True,
        text=True,
        env=py_env(),
        timeout=60,
    )
    assert p.returncode == 0 and "--port" in p.stdout, p.stdout + p.stderr
