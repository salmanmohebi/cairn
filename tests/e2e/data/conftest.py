"""Shared helpers for the "data" e2e checks (plan section 4 C and F).

Run against a live server:
    CAIRN_E2E_URL=http://127.0.0.1:9012 <venv>/bin/python -m pytest -q <this folder>

Every test makes its own users, projects and tokens through the API, so the checks can be
re-run against any build. The CLI is run as a subprocess: `CAIRN_E2E_CLI` (default
"<this python> -m cairn.cli"), with HOME and CAIRN_CONFIG set to a temp dir.
"""

from __future__ import annotations

import base64
import json
import os
import shlex
import subprocess
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest

BASE = os.environ.get("CAIRN_E2E_URL", "http://127.0.0.1:9012").rstrip("/")
CLI = shlex.split(os.environ.get("CAIRN_E2E_CLI", f"{sys.executable} -m cairn.cli"))
PASSWORD = "e2e-Password-123456"
PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06"
    b"\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00"
    b"\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)


def uid(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:8]}"


class Person:
    """A logged-in person (session cookie) plus a personal API token."""

    def __init__(self, name: str | None = None):
        self.name = name or uid("Tester ")
        self.email = f"{uid('e2e-')}@example.org"
        self.web = httpx.Client(base_url=BASE, timeout=60, headers={"Origin": BASE})
        r = self.web.post(
            "/api/auth/register",
            json={"email": self.email, "name": self.name, "password": PASSWORD},
        )
        assert r.status_code == 201, r.text
        self.me = r.json()
        self.id = self.me["user"]["id"]
        self._token: str | None = None
        self._api: httpx.Client | None = None

    # ---------------------------------------------------------------- tokens
    def make_token(
        self,
        scopes: list[str] | None = None,
        agent: str | None = None,
        projects: list[str] | None = None,
    ) -> str:
        body: dict[str, Any] = {"name": uid("tok-"), "scopes": scopes or ["read", "write"]}
        if agent:
            body["agent_id"] = agent
        if projects:
            body["projects"] = projects
        r = self.web.post("/api/tokens", json=body)
        assert r.status_code == 201, r.text
        return r.json()["token"]

    def make_agent(self, name: str | None = None) -> tuple[dict, str]:
        """An agent with its default (log) token."""
        r = self.web.post("/api/agents", json={"name": name or uid("agent-"), "kind": "custom"})
        assert r.status_code == 201, r.text
        data = r.json()
        return data["agent"], (data.get("token") or {}).get("token")

    @property
    def token(self) -> str:
        if self._token is None:
            self._token = self.make_token()
        return self._token

    def agent_token(self, full: bool = False) -> str:
        """A token of a new agent of this person: log scope (default) or read+write."""
        agent, tok = self.make_agent()
        if full:
            tok = self.make_token(scopes=["read", "write"], agent=agent["id"])
        return tok

    def mcp(self, full: bool = False) -> Mcp:
        return Mcp(self.agent_token(full))

    @property
    def api(self) -> httpx.Client:
        if self._api is None:
            self._api = token_client(self.token)
        return self._api

    def project(self, name: str | None = None, visibility: str = "private") -> str:
        name = name or uid("E2E data ")
        r = self.web.post("/api/projects", json={"name": name, "visibility": visibility})
        assert r.status_code == 201, r.text
        return r.json()["slug"]

    def add_member(
        self, slug: str, other: Person, role: str, scopes: list[str] | None = None
    ) -> None:
        """Invite link for that role (send_email off), accepted by the other person."""
        r = self.web.post(
            f"/api/projects/{slug}/invites",
            json={"role": role, "send_email": False, "scopes": scopes or []},
        )
        assert r.status_code == 201, r.text
        tok = r.json()["token"]
        r = other.web.post(f"/api/invites/{tok}/accept")
        assert r.status_code in (200, 201), r.text


def token_client(token: str) -> httpx.Client:
    return httpx.Client(base_url=BASE, timeout=60, headers={"Authorization": f"Bearer {token}"})


def P(slug: str, tail: str = "") -> str:
    return f"/api/projects/{slug}{tail}"


# --------------------------------------------------------------------------- CLI


def cli(
    args: list[str],
    token: str,
    slug: str | None,
    cwd: Path,
    home: Path,
    env: dict[str, str] | None = None,
    timeout: int = 120,
    input: str | None = None,
) -> subprocess.CompletedProcess:
    e = dict(os.environ)
    e.update(
        {
            "HOME": str(home),
            "CAIRN_CONFIG": str(home / "cairn.toml"),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "CAIRN_URL": BASE,
            "CAIRN_TOKEN": token,
            "NO_COLOR": "1",
            "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
        }
    )
    if slug:
        e["CAIRN_PROJECT"] = slug
    if env:
        e.update(env)
    return subprocess.run(
        CLI + args,
        cwd=cwd,
        env=e,
        capture_output=True,
        text=True,
        timeout=timeout,
        input=input,
        stdin=None if input else subprocess.DEVNULL,
    )


def git(cwd: Path, *args: str) -> str:
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME="e2e",
        GIT_AUTHOR_EMAIL="e2e@example.org",
        GIT_COMMITTER_NAME="e2e",
        GIT_COMMITTER_EMAIL="e2e@example.org",
    )
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


def make_repo(path: Path, files: dict[str, str]) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    for name, text in files.items():
        f = path / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "init")
    return path


# --------------------------------------------------------------------------- MCP


class Mcp:
    """JSON-RPC over the streamable HTTP endpoint (stateless, JSON answers)."""

    def __init__(self, token: str):
        self.http = httpx.Client(
            base_url=BASE,
            timeout=60,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
        )
        self.n = 0
        r = self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "e2e", "version": "1"},
            },
        )
        assert "result" in r, r

    def _rpc(self, method: str, params: dict) -> dict:
        self.n += 1
        r = self.http.post(
            "/mcp/",
            json={"jsonrpc": "2.0", "id": self.n, "method": method, "params": params},
            follow_redirects=True,
        )
        assert r.status_code == 200, (r.status_code, r.text[:500])
        text = r.text
        if text.startswith("event:") or text.startswith("data:"):
            text = next(l[5:] for l in text.splitlines() if l.startswith("data:"))
        return json.loads(text)

    def tools(self) -> list[str]:
        return [t["name"] for t in self._rpc("tools/list", {})["result"]["tools"]]

    def call(self, _tool: str, **args: Any) -> tuple[bool, Any]:
        """(is_error, parsed answer)."""
        r = self._rpc("tools/call", {"name": _tool, "arguments": args})
        if "error" in r:
            return True, r["error"]
        res = r["result"]
        content = res.get("structuredContent")
        if content is None:
            texts = [c.get("text", "") for c in res.get("content", [])]
            text = "\n".join(texts)
            try:
                content = json.loads(text)
            except ValueError:
                content = text
        elif isinstance(content, dict) and set(content) == {"result"}:
            content = content["result"]
        return bool(res.get("isError")), content


@pytest.fixture
def owner() -> Person:
    return Person()


@pytest.fixture
def home(tmp_path: Path) -> Path:
    h = tmp_path / "home"
    h.mkdir()
    (h / ".gitconfig").write_text("[user]\n\tname = e2e\n\temail = e2e@example.org\n")
    return h


# --------------------------------------------------------------------------- browser


@pytest.fixture
def browser():
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def page_for(browser, person: Person):
    """A Playwright page logged in as this person (the session cookie of person.web)."""
    from urllib.parse import urlparse

    host = urlparse(BASE).hostname
    ctx = browser.new_context(base_url=BASE, permissions=["clipboard-read", "clipboard-write"])
    ctx.add_cookies(
        [
            {"name": c.name, "value": c.value, "domain": host, "path": "/"}
            for c in person.web.cookies.jar
        ]
    )
    page = ctx.new_page()
    page.set_default_timeout(15000)
    return page


# --------------------------------------------------------------------------- fake W&B
# The Cairn server must run with CAIRN_WANDB_API_URL=http://127.0.0.1:<FAKE_PORT>.

WANDB_KEY = "wandb-key-0123456789abcdef"
FAKE_PORT = int(os.environ.get("CAIRN_E2E_FAKE_WANDB_PORT", "9071"))


def _node(name, display, state="finished", group="sweep-1", rmse=0.42):
    return {
        "name": name,
        "displayName": display,
        "state": state,
        "group": group,
        "jobType": "train",
        "notes": "",
        "tags": ["a"],
        "config": json.dumps({"lr": {"value": 0.001, "desc": None}, "_wandb": {"value": {}}}),
        "summaryMetrics": json.dumps({"val/rmse": rmse, "_step": 99}),
        "createdAt": "2026-11-10T08:00:00",
        "heartbeatAt": "2026-11-10T10:00:00",
    }


RUNS = [
    _node("aaa111", "baseline"),
    _node("bbb222", "bigger", rmse=0.40),
    _node("ccc333", "other", group="sweep-2", state="crashed"),
]


class _Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def do_POST(self):  # noqa: N802
        auth = self.headers.get("Authorization", "")
        try:
            user, _, key = base64.b64decode(auth.split(" ", 1)[1]).decode().partition(":")
        except Exception:  # noqa: BLE001
            user, key = "", ""
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        q, v = body["query"], body.get("variables") or {}
        if user != "api" or key != WANDB_KEY:
            return self._send(401, {"errors": [{"message": "unauthorized"}]})
        if "viewer" in q:
            return self._send(200, {"data": {"viewer": {"username": "e2e", "entity": "team"}}})
        if v.get("entity") != "team" or v.get("project") != "snow":
            return self._send(200, {"data": {"project": None}})
        if "run(name" in q:
            node = next((r for r in RUNS if r["name"] == v["name"]), None)
            return self._send(200, {"data": {"project": {"run": node}}})
        if "runs(" in q:
            group = json.loads(v["filters"])["group"] if v.get("filters") else None
            rows = [r for r in RUNS if group is None or r["group"] == group]
            start = int(v.get("cursor") or 0)
            page, more = rows[start : start + 2], start + 2 < len(rows)
            return self._send(
                200,
                {
                    "data": {
                        "project": {
                            "runs": {
                                "pageInfo": {
                                    "hasNextPage": more,
                                    "endCursor": str(start + 2) if more else None,
                                },
                                "edges": [{"node": n} for n in page],
                            }
                        }
                    }
                },
            )
        return self._send(200, {"data": {"project": {"name": "snow"}}})

    def _send(self, code, data):
        raw = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def fake_wandb():
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", FAKE_PORT), _Fake)
    except OSError as e:
        pytest.skip(f"cannot start the fake W&B server on {FAKE_PORT}: {e}")
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv
    srv.shutdown()
    srv.server_close()


# --------------------------------------------------------------------------- round 1 helpers
# A TCP proxy in front of the Cairn server that can be switched off and on: "Cairn is down"
# without stopping the real server (scenarios 22, 23). Port: CAIRN_E2E_PROXY_PORT (default 9135).

import socket  # noqa: E402
import time as _time  # noqa: E402
from urllib.parse import urlparse as _urlparse  # noqa: E402

PROXY_PORT = int(os.environ.get("CAIRN_E2E_PROXY_PORT", "9135"))


class ToggleProxy:
    def __init__(self, port: int = PROXY_PORT):
        u = _urlparse(BASE)
        self.target = (u.hostname, u.port or 80)
        self.port = port
        self.url = f"http://127.0.0.1:{port}"
        self.sock: socket.socket | None = None
        self.conns: list[socket.socket] = []
        self.lock = threading.Lock()

    def up(self) -> None:
        if self.sock is not None:
            return
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", self.port))
        s.listen(64)
        self.sock = s
        threading.Thread(target=self._accept, args=(s,), daemon=True).start()

    def down(self) -> None:
        s, self.sock = self.sock, None
        if s is not None:
            try:
                s.close()
            except OSError:
                pass
        with self.lock:
            for c in self.conns:
                try:
                    c.shutdown(socket.SHUT_RDWR)
                    c.close()
                except OSError:
                    pass
            self.conns.clear()

    def _accept(self, s: socket.socket) -> None:
        while True:
            try:
                c, _ = s.accept()
            except OSError:
                return
            try:
                u = socket.create_connection(self.target)
            except OSError:
                c.close()
                continue
            with self.lock:
                self.conns += [c, u]
            for a, b in ((c, u), (u, c)):
                threading.Thread(target=self._pipe, args=(a, b), daemon=True).start()

    @staticmethod
    def _pipe(a: socket.socket, b: socket.socket) -> None:
        try:
            while True:
                d = a.recv(65536)
                if not d:
                    break
                b.sendall(d)
        except OSError:
            pass
        finally:
            for x in (a, b):
                try:
                    x.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass


@pytest.fixture
def proxy():
    p = ToggleProxy()
    try:
        p.up()
    except OSError as e:
        pytest.skip(f"cannot bind the proxy port {p.port}: {e}")
    yield p
    p.down()


def run_id_from(text: str) -> str:
    """The run id from `cairn run` output (a .../runs/<id> link)."""
    import re as _re

    m = _re.search(r"/runs/([0-9A-Z]{20,})", text)
    assert m, f"no run link in the output:\n{text}"
    return m.group(1)


def wait_for(fn, timeout: float = 10.0, every: float = 0.3):
    end = _time.time() + timeout
    last = None
    while _time.time() < end:
        last = fn()
        if last:
            return last
        _time.sleep(every)
    return last


# --------------------------------------------------------------------------- opt-in switch
# These checks need a live server; `make e2e` (tests/e2e/run.py) starts one and sets CAIRN_E2E=1.
E2E_ENABLED = os.environ.get("CAIRN_E2E") == "1"


def pytest_collection_modifyitems(config, items):  # noqa: ANN001
    if E2E_ENABLED:
        return
    mark = pytest.mark.skip(reason="end-to-end check: run with `make e2e` (CAIRN_E2E=1)")
    for item in items:
        item.add_marker(mark)
