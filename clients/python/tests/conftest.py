"""Fixtures for the cairn-client tests.

The live tests start a real Cairn server from this repo (its own empty DB, vault and
attachments in a temp folder; port $CAIRN_CLIENT_TEST_PORT, default 9303) with the repo's own
Python ($CAIRN_SERVER_PYTHON, default <repo>/.venv/bin/python), and run the real `cairn` CLI
from that Python for `cairn sync`. The client itself runs in the Python that runs pytest (3.9+).

    # from the repo root, in the repo's env (Python 3.12) plus IPython:
    uv run --with ipython pytest -q clients/python/tests -p no:cacheprovider
    # or in a Python 3.9 venv with only the client installed:
    uv venv --python 3.9 /tmp/c39 && uv pip install --python /tmp/c39 ./clients/python pytest ipython
    /tmp/c39/bin/python -m pytest -q clients/python/tests -p no:cacheprovider
"""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
SRC = HERE.parent / "src"
try:
    import cairn_client  # noqa: F401
except ImportError:  # not installed: use the source folder
    sys.path.insert(0, str(SRC))

PORT = int(os.environ.get("CAIRN_CLIENT_TEST_PORT", "9303"))
SERVER_PY = Path(os.environ.get("CAIRN_SERVER_PYTHON") or REPO / ".venv" / "bin" / "python")
PASSWORD = "client-Test-Password-123"
PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06"
    b"\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00"
    b"\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


@pytest.fixture(scope="session")
def server(tmp_path_factory: pytest.TempPathFactory) -> Any:
    """A real Cairn server (uvicorn) on PORT with its own data folder."""
    if not SERVER_PY.exists():
        pytest.skip(f"no server Python at {SERVER_PY} (set CAIRN_SERVER_PYTHON)")
    if not _free(PORT):
        pytest.fail(f"port {PORT} is in use; set CAIRN_CLIENT_TEST_PORT")
    root = tmp_path_factory.mktemp("server")
    data = root / "data"
    data.mkdir()
    url = f"http://127.0.0.1:{PORT}"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CAIRN_", "VIRTUAL_ENV"))}
    env.update(
        {
            "HOME": str(root),
            "PYTHONPATH": str(REPO / "src"),
            "CAIRN_DATABASE_URL": f"sqlite:///{data}/cairn.db",
            "CAIRN_VAULT_DIR": str(data / "vault"),
            "CAIRN_ATTACHMENTS_DIR": str(data / "attachments"),
            "CAIRN_WEB_DIST": str(root / "no-web"),
            "CAIRN_SECRET_KEY": "client-tests-secret-key-0123456789abcdef",
            "CAIRN_BASE_URL": url,
            "CAIRN_BACKGROUND_JOBS": "false",
            "CAIRN_VAULT_WATCH": "false",
            "CAIRN_GITHUB_SYNC_MINUTES": "0",
            "CAIRN_SIGNUP_MODE": "open",
        }
    )
    log = open(root / "server.log", "w")  # noqa: SIM115
    proc = subprocess.Popen(
        [
            str(SERVER_PY),
            str(REPO / "tests" / "e2e" / "data" / "serve_e2e.py"),
            "--port",
            str(PORT),
        ],
        cwd=root,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    end = time.time() + 90
    while time.time() < end:
        if proc.poll() is not None:
            pytest.fail("the Cairn server exited:\n" + (root / "server.log").read_text()[-3000:])
        try:
            if httpx.get(f"{url}/api/health", timeout=2).status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    else:
        os.killpg(proc.pid, signal.SIGKILL)
        pytest.fail("the Cairn server did not start")
    yield url
    os.killpg(proc.pid, signal.SIGTERM)
    try:
        proc.wait(20)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
    log.close()


class Person:
    def __init__(self, base: str):
        self.base = base
        self.web = httpx.Client(base_url=base, timeout=60, headers={"Origin": base})
        email = f"client-{uuid.uuid4().hex[:8]}@example.org"
        r = self.web.post(
            "/api/auth/register",
            json={"email": email, "name": "Client Tester", "password": PASSWORD},
        )
        assert r.status_code == 201, r.text
        r = self.web.post("/api/tokens", json={"name": "nb", "scopes": ["read", "write"]})
        assert r.status_code == 201, r.text
        self.token = r.json()["token"]
        self.api = httpx.Client(
            base_url=base, timeout=60, headers={"Authorization": f"Bearer {self.token}"}
        )

    def project(self) -> str:
        r = self.web.post("/api/projects", json={"name": f"NB {uuid.uuid4().hex[:6]}"})
        assert r.status_code == 201, r.text
        return r.json()["slug"]

    def get(self, path: str) -> Any:
        r = self.api.get(path)
        assert r.status_code == 200, r.text
        return r.json()


@pytest.fixture(scope="session")
def person(server: str) -> Person:
    return Person(server)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temp HOME, config, cache and outbox; no CAIRN_* of the caller; cwd = a temp folder."""
    h = tmp_path / "home"
    (h / ".config").mkdir(parents=True)
    for k in list(os.environ):
        if k.startswith("CAIRN_"):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(h / ".config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(h / ".cache"))
    monkeypatch.setenv("CAIRN_OUTBOX", str(tmp_path / "outbox"))
    monkeypatch.setenv("CAIRN_CONFIG", str(h / "cairn.toml"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(h / ".gitconfig"))
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    return h


@pytest.fixture
def logged_in(home: Path, person: Person, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    slug = person.project()
    monkeypatch.setenv("CAIRN_URL", person.base)
    monkeypatch.setenv("CAIRN_TOKEN", person.token)
    monkeypatch.setenv("CAIRN_PROJECT", slug)
    return {"url": person.base, "token": person.token, "project": slug}


def cairn_cli(
    args: list[str], env_over: dict[str, str] | None = None, cwd: Path | None = None
) -> subprocess.CompletedProcess:
    """The real `cairn` CLI of this repo (server Python), with the test's environment."""
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    env.update({"NO_COLOR": "1", "PYTHONPATH": str(REPO / "src")})
    env.update(env_over or {})
    return subprocess.run(
        [str(SERVER_PY), "-m", "cairn.cli", *args],
        check=False,
        cwd=cwd or Path.cwd(),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        stdin=subprocess.DEVNULL,
    )


def git(cwd: Path, *args: str) -> str:
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.org",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.org",
    )
    out = subprocess.run(
        ["git", "-C", str(cwd), *args], env=env, capture_output=True, text=True, check=True
    )
    return out.stdout.strip()


@pytest.fixture
def repo(home: Path) -> Path:
    """The cwd as a git repo with one commit."""
    if not shutil.which("git"):
        pytest.skip("git is not installed")
    cwd = Path.cwd()
    git(cwd, "init", "-q", "-b", "main")
    (cwd / "train.py").write_text("lr = 0.1\n")
    git(cwd, "add", "train.py")
    git(cwd, "commit", "-q", "-m", "first")
    return cwd


class Proxy:
    """A TCP proxy to the server that can be switched off ("Cairn is down")."""

    def __init__(self, target_port: int):
        self.target = target_port
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.sock: socket.socket | None = None
        self.conns: list[socket.socket] = []

    def up(self) -> None:
        if self.sock is not None:
            return
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", self.port))
        s.listen(64)
        self.sock = s
        threading.Thread(target=self._accept, args=(s,), daemon=True).start()

    def down(self) -> None:
        if self.sock is not None:
            self.sock.close()
            self.sock = None
        for c in self.conns:
            try:
                c.close()
            except OSError:
                pass
        self.conns.clear()

    def _accept(self, s: socket.socket) -> None:
        while True:
            try:
                client, _ = s.accept()
            except OSError:
                return
            try:
                upstream = socket.create_connection(("127.0.0.1", self.target))
            except OSError:
                client.close()
                continue
            self.conns += [client, upstream]
            for a, b in ((client, upstream), (upstream, client)):
                threading.Thread(target=self._pipe, args=(a, b), daemon=True).start()

    @staticmethod
    def _pipe(a: socket.socket, b: socket.socket) -> None:
        try:
            while True:
                data = a.recv(65536)
                if not data:
                    break
                b.sendall(data)
        except OSError:
            pass
        finally:
            for x in (a, b):
                try:
                    x.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass


@pytest.fixture
def proxy(server: str) -> Any:
    p = Proxy(PORT)
    yield p
    p.down()
