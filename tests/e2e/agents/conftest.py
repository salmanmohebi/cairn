"""Shared helpers for the "agents" end-to-end checks (plan section 4 D and E).

Run against a live Cairn server:

    CAIRN_E2E_URL=http://127.0.0.1:9013 pytest -q e2e/agents

Every test makes its own people, projects, agents and tokens through the REST API, so the
checks can run again against a new build or a new database.

Env:
  CAIRN_E2E_URL        the server (default http://127.0.0.1:9013); needs CAIRN_SIGNUP_MODE=open
  CAIRN_E2E_PYTHON     python with cairn installed (for the CLI); default: sys.executable
  CAIRN_E2E_PYTHONPATH PYTHONPATH for that python (a source copy's src/), optional
  CAIRN_E2E_VAULT_DIR  the server's CAIRN_VAULT_DIR (vault checks E; skipped if unset)
  CAIRN_E2E_DB_URL     the server's CAIRN_DATABASE_URL (vault rebuild check; skipped if unset)

Note: sign-up is limited to 5 per hour per IP. The server trusts X-Forwarded-For from
127.0.0.1 (uvicorn --proxy-headers default), so each new account sends its own fake IP.
"""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest

BASE = os.environ.get("CAIRN_E2E_URL", "http://127.0.0.1:9013").rstrip("/")
PASSWORD = "e2e-password-123!"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def uid(n: int = 8) -> str:
    return uuid.uuid4().hex[:n]


def fake_ip() -> str:
    return f"10.{random.randint(0, 255)}.{random.randint(0, 255)}.{random.randint(1, 254)}"


class Person:
    """A logged-in person (cookie session) with helpers for REST calls."""

    def __init__(self, name: str, email: str, client: httpx.Client, me: dict[str, Any]):
        self.name, self.email, self.client, self.me = name, email, client, me
        self.id = me["user"]["id"]

    def get(self, path: str, **kw: Any) -> httpx.Response:
        return self.client.get(path, **kw)

    def post(self, path: str, **kw: Any) -> httpx.Response:
        return self.client.post(path, **kw)

    def patch(self, path: str, **kw: Any) -> httpx.Response:
        return self.client.patch(path, **kw)

    def put(self, path: str, **kw: Any) -> httpx.Response:
        return self.client.put(path, **kw)

    def delete(self, path: str, **kw: Any) -> httpx.Response:
        return self.client.delete(path, **kw)

    # ---- projects, agents, tokens
    def project(self, name: str | None = None, **extra: Any) -> str:
        name = name or f"E2E {uid()}"
        r = self.post("/api/projects", json={"name": name, **extra})
        assert r.status_code == 201, r.text
        return r.json()["slug"]

    def agent(self, slug: str | None = None, kind: str = "claude-code") -> dict[str, Any]:
        """A new agent with its first token (default scopes: log + read)."""
        body: dict[str, Any] = {"name": f"agent-{uid(6)}", "kind": kind}
        if slug:
            body["projects"] = [slug]
        r = self.post("/api/agents", json=body)
        assert r.status_code == 201, r.text
        out = r.json()
        return {
            "id": out["agent"]["id"],
            "name": out["agent"]["name"],
            "token": out["token"]["token"],
            "token_id": out["token"]["id"],
        }

    def token(self, agent_id: str | None, scopes: list[str], slug: str | None = None) -> dict:
        body: dict[str, Any] = {"name": f"tok-{uid(6)}", "agent_id": agent_id, "scopes": scopes}
        if slug:
            body["projects"] = [slug]
        r = self.post("/api/tokens", json=body)
        assert r.status_code == 201, r.text
        return {"token": r.json()["token"], "token_id": r.json()["id"]}

    def invite(self, slug: str, role: str = "editor") -> str:
        email = f"e2e-{uid()}@example.org"
        r = self.post(f"/api/projects/{slug}/members", json={"email": email, "role": role})
        assert r.status_code == 201, r.text
        return r.json()["token"], email


def new_client() -> httpx.Client:
    return httpx.Client(base_url=BASE, timeout=60.0, follow_redirects=False)


def register(name: str | None = None) -> Person:
    name = name or f"Pers {uid(4)}"
    email = f"e2e-{uid()}@example.org"
    c = new_client()
    r = c.post(
        "/api/auth/register",
        json={"email": email, "name": name, "password": PASSWORD},
        headers={"X-Forwarded-For": fake_ip()},
    )
    assert r.status_code == 201, f"register failed (sign-up must be open): {r.status_code} {r.text}"
    return Person(name, email, c, r.json())


def join(owner: Person, slug: str, role: str = "editor", name: str | None = None) -> Person:
    """A new person who signs up with an invite link of `owner` for `slug`."""
    token, email = owner.invite(slug, role)
    name = name or f"Mem {uid(4)}"
    c = new_client()
    r = c.post(
        "/api/auth/register-invite",
        json={"email": email, "name": name, "password": PASSWORD, "token": token},
        headers={"X-Forwarded-For": fake_ip()},
    )
    assert r.status_code == 201, r.text
    return Person(name, email, c, r.json())


# --------------------------------------------------------------------------- MCP (JSON-RPC)


class ToolError(Exception):
    pass


class Mcp:
    def __init__(self, token: str, query: str = "", timeout: float = 60.0):
        self.token = token
        self.client = httpx.Client(base_url=BASE, timeout=timeout)
        self.path = "/mcp" + query

    def rpc(self, method: str, params: dict[str, Any] | None = None) -> httpx.Response:
        return self.client.post(
            self.path,
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
            headers={**MCP_HEADERS, "Authorization": f"Bearer {self.token}"},
        )

    def result(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        r = self.rpc(method, params)
        assert r.status_code == 200, r.text
        body = _json_or_sse(r)
        assert "error" not in body, body
        return body["result"]

    def raw_call(self, tool: str, **args: Any) -> dict[str, Any]:
        return self.result("tools/call", {"name": tool, "arguments": args})

    def call(self, tool: str, **args: Any) -> dict[str, Any]:
        res = self.raw_call(tool, **args)
        if res.get("isError"):
            raise ToolError(res["content"][0]["text"])
        sc = res.get("structuredContent")
        if sc is None:
            text = res["content"][0]["text"] if res.get("content") else "{}"
            try:
                sc = json.loads(text)
            except ValueError:
                sc = {"text": text}
        return sc

    def error(self, tool: str, **args: Any) -> str:
        """Call a tool that must fail; return the error text."""
        res = self.raw_call(tool, **args)
        assert res.get("isError"), f"{tool} should have been refused: {res}"
        return res["content"][0]["text"]

    def tools(self) -> list[dict[str, Any]]:
        return self.result("tools/list")["tools"]


def _json_or_sse(r: httpx.Response) -> dict[str, Any]:
    ct = r.headers.get("content-type", "")
    if "text/event-stream" in ct:
        for line in r.text.splitlines():
            if line.startswith("data:"):
                return json.loads(line[5:].strip())
        raise AssertionError(f"no data in SSE answer: {r.text[:300]}")
    return r.json()


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def rest(token: str) -> httpx.Client:
    """A REST client that sends a Bearer token (CLI-like)."""
    return httpx.Client(base_url=BASE, timeout=60.0, headers=bearer(token))


# --------------------------------------------------------------------------- CLI


def cli(
    args: list[str],
    token: str,
    project: str,
    home: Path,
    *,
    input: str | None = None,
    cwd: Path | None = None,
    env_extra: dict[str, str] | None = None,
    timeout: float = 120,
) -> subprocess.CompletedProcess:
    py = os.environ.get("CAIRN_E2E_PYTHON", sys.executable)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "CAIRN_URL": BASE,
        "CAIRN_TOKEN": token,
        "CAIRN_PROJECT": project,
        "CAIRN_CONFIG": str(home / "cairn-config.toml"),
        "NO_COLOR": "1",
        "COLUMNS": "200",
    }
    if os.environ.get("CAIRN_E2E_PYTHONPATH"):
        env["PYTHONPATH"] = os.environ["CAIRN_E2E_PYTHONPATH"]
    env.update(env_extra or {})
    return subprocess.run(
        # the installed `cairn` console script (cairn.cli:app); see agentkit.py for why not -m
        [py, "-c", "import sys; sys.argv[0] = 'cairn'; from cairn.cli import app; app()", *args],
        env=env,
        cwd=str(cwd or home),
        input=input,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def wait_until(fn, timeout: float = 15.0, every: float = 0.5):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        last = fn()
        if last:
            return last
        time.sleep(every)
    return last


@pytest.fixture
def home(tmp_path: Path) -> Path:
    h = tmp_path / "home"
    h.mkdir()
    return h


@pytest.fixture(scope="session", autouse=True)
def _server_up():
    if os.environ.get("CAIRN_E2E") != "1":
        return
    try:
        r = httpx.get(f"{BASE}/api/health", timeout=10)
    except httpx.HTTPError as exc:  # pragma: no cover
        pytest.exit(f"Cairn is not reachable at {BASE}: {exc}")
    assert r.status_code == 200, r.text


# --------------------------------------------------------------------------- opt-in switch
# These checks need a live server; `make e2e` (tests/e2e/run.py) starts one and sets CAIRN_E2E=1.
E2E_ENABLED = os.environ.get("CAIRN_E2E") == "1"


def pytest_collection_modifyitems(config, items):  # noqa: ANN001
    if E2E_ENABLED:
        return
    mark = pytest.mark.skip(reason="end-to-end check: run with `make e2e` (CAIRN_E2E=1)")
    for item in items:
        item.add_marker(mark)
