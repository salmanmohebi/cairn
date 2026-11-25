"""End-to-end checks for the "people" scenarios (plan section 4 A 1-6, B 7-18, F 52-53).

Run against a live server:

    CAIRN_E2E_URL=http://127.0.0.1:9011 \
    CAIRN_E2E_PY=/path/to/.venv/bin/python CAIRN_E2E_PYTHONPATH=/path/to/copy/src \
    CAIRN_E2E_SERVER_ENV=/path/to/env.sh CAIRN_E2E_MAILDIR=/path/to/mail \
    uv run --no-project --with pytest --with httpx --with playwright pytest -q .

Env:
- CAIRN_E2E_URL           the server (required)
- CAIRN_E2E_PY            python that can import cairn (for the CLI and cairn.manage)
- CAIRN_E2E_PYTHONPATH    PYTHONPATH for that python (the code copy under test)
- CAIRN_E2E_SERVER_ENV    a shell file that exports the server's CAIRN_* settings (DB, vault).
                          Needed for `cairn.manage` (revoke-sessions, add-user when the register
                          rate limit of 5/hour/IP is used up). Tests that need it skip without it.
- CAIRN_E2E_MAILDIR       folder where an SMTP sink stores mails (password reset). Optional.
- CAIRN_E2E_HEADED=1      show the browser.

Every run makes its own users and projects (names end with a random run id), so it can be
rerun against the same server.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest

URL = os.environ.get("CAIRN_E2E_URL", "").rstrip("/")
PY = os.environ.get("CAIRN_E2E_PY", "python")
PYPATH = os.environ.get("CAIRN_E2E_PYTHONPATH", "")
SERVER_ENV = os.environ.get("CAIRN_E2E_SERVER_ENV", "")
MAILDIR = os.environ.get("CAIRN_E2E_MAILDIR", "")
RUN = uuid.uuid4().hex[:6]
PASSWORD = "e2e-Password-1234!"

MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def pytest_configure(config):  # noqa: ANN001
    if os.environ.get("CAIRN_E2E") == "1" and not URL:
        raise pytest.UsageError("Set CAIRN_E2E_URL (for example http://127.0.0.1:9011)")


# --------------------------------------------------------------------------- HTTP


class ApiError(AssertionError):
    def __init__(self, r: httpx.Response):
        super().__init__(
            f"{r.request.method} {r.request.url.path} -> {r.status_code}: {r.text[:500]}"
        )
        self.status = r.status_code
        self.response = r


class Api:
    """A logged-in person (cookie session) or a token (Bearer)."""

    def __init__(self, token: str | None = None):
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.c = httpx.Client(base_url=URL, headers=headers, timeout=60)
        self.user: dict[str, Any] = {}
        self.email = ""
        self.token = token

    def req(self, method: str, path: str, ok: tuple[int, ...] = (200, 201, 204), **kw: Any) -> Any:
        r = self.c.request(method, path, **kw)
        if r.status_code not in ok:
            raise ApiError(r)
        if r.status_code == 204 or not r.content:
            return None
        try:
            return r.json()
        except ValueError:
            return r.text

    def raw(self, method: str, path: str, **kw: Any) -> httpx.Response:
        return self.c.request(method, path, **kw)

    def get(self, path: str, **kw: Any) -> Any:
        return self.req("GET", path, **kw)

    def post(self, path: str, json: Any = None, **kw: Any) -> Any:  # noqa: A002
        return self.req("POST", path, json=json, **kw)

    def patch(self, path: str, json: Any = None, **kw: Any) -> Any:  # noqa: A002
        return self.req("PATCH", path, json=json, **kw)

    def put(self, path: str, json: Any = None, **kw: Any) -> Any:  # noqa: A002
        return self.req("PUT", path, json=json, **kw)

    def delete(self, path: str, **kw: Any) -> Any:
        return self.req("DELETE", path, **kw)

    @property
    def cookie(self) -> str | None:
        for name in ("cairn_session", "__Host-cairn_session"):
            v = self.c.cookies.get(name)
            if v:
                return v
        return None

    # ---- people helpers
    def login(self, email: str, password: str = PASSWORD) -> Api:
        me = self.post("/api/auth/login", {"email": email, "password": password})
        self.user = me.get("user", me)
        self.email = email
        return self

    def project(self, slug: str, tail: str = "") -> str:
        return f"/api/projects/{slug}{tail}"

    def notifications(self, **params: Any) -> list[dict[str, Any]]:
        data = self.get("/api/notifications", params={"limit": 100, **params})
        return data["items"] if isinstance(data, dict) else data


def server_env() -> dict[str, str]:
    """The server's CAIRN_* settings, read from CAIRN_E2E_SERVER_ENV (a shell file)."""
    if not SERVER_ENV:
        return {}
    out = subprocess.run(
        ["bash", "-c", f"source {shlex.quote(SERVER_ENV)} >/dev/null 2>&1; env -0"],
        capture_output=True,
        check=True,
    ).stdout.decode()
    return dict(kv.split("=", 1) for kv in out.split("\0") if "=" in kv)


def py_env(extra: dict[str, str] | None = None, home: str | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("CAIRN_")}
    if PYPATH:
        env["PYTHONPATH"] = PYPATH
    home = home or tempfile.mkdtemp(prefix="cairn-e2e-home-")
    env["HOME"] = home
    env["XDG_CONFIG_HOME"] = str(Path(home) / ".config")
    env.update(extra or {})
    return env


def manage(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    """Run `python -m cairn.manage ...` on the server's database."""
    senv = server_env()
    if not senv:
        pytest.skip("CAIRN_E2E_SERVER_ENV is not set (needed for cairn.manage)")
    env = py_env({k: v for k, v in senv.items() if k.startswith("CAIRN_")})
    return subprocess.run(
        [PY, "-m", "cairn.manage", *args],
        input=stdin,
        capture_output=True,
        text=True,
        env=env,
        cwd=tempfile.gettempdir(),
        timeout=120,
    )


def cli(
    *args: str,
    token: str,
    project: str | None = None,
    cwd: str | None = None,
    check: bool = True,
    home: str | None = None,
    timeout: int = 120,
) -> subprocess.CompletedProcess:
    """Run the `cairn` CLI with a token (never touches a real home config)."""
    extra = {"CAIRN_URL": URL, "CAIRN_TOKEN": token}
    if project:
        extra["CAIRN_PROJECT"] = project
    env = py_env(extra, home)
    # The installed `cairn` command is the console script `cairn.cli:app`. `python -m cairn.cli`
    # differs: cairn.cli runs as __main__ and the optional modules (cli_daily) add `step start`,
    # `step finish` and `result add` to a second copy of the module, so they are missing there.
    # CAIRN_E2E_CLI_MODE=m runs `python -m cairn.cli` instead.
    if os.environ.get("CAIRN_E2E_CLI_MODE") == "m":
        argv = [PY, "-m", "cairn.cli", *args]
    else:
        argv = [
            PY,
            "-c",
            "import sys; sys.argv[0] = 'cairn'; from cairn.cli import app; sys.exit(app())",
            *args,
        ]
    p = subprocess.run(
        argv,
        capture_output=True,
        text=True,
        env=env,
        cwd=cwd or tempfile.mkdtemp(prefix="cairn-e2e-cwd-"),
        timeout=timeout,
    )
    if check and p.returncode != 0:
        raise AssertionError(
            f"cairn {' '.join(args)} failed ({p.returncode}):\n{p.stdout}\n{p.stderr}"
        )
    return p


# --------------------------------------------------------------------------- MCP


class ToolFailed(AssertionError):
    pass


class Mcp:
    def __init__(self, token: str):
        self.c = httpx.Client(
            base_url=URL, timeout=60, headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"}
        )

    def rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        r = self.c.post(
            "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        )
        assert r.status_code == 200, f"MCP {method}: {r.status_code} {r.text[:400]}"
        text = r.text
        if text.startswith("event:") or text.startswith("data:"):
            text = next(line[5:].strip() for line in text.splitlines() if line.startswith("data:"))
        body = json.loads(text)
        assert "error" not in body, body
        return body["result"]

    def call_raw(self, tool: str, **args: Any) -> dict[str, Any]:
        return self.rpc("tools/call", {"name": tool, "arguments": args})

    def call(self, tool: str, **args: Any) -> dict[str, Any]:
        res = self.call_raw(tool, **args)
        if res.get("isError"):
            raise ToolFailed(f"{tool}: {res['content'][0]['text']}")
        if "structuredContent" in res:
            sc = res["structuredContent"]
            return sc.get("result", sc) if isinstance(sc, dict) and list(sc) == ["result"] else sc
        return json.loads(res["content"][0]["text"])

    def tools(self) -> list[str]:
        return [t["name"] for t in self.rpc("tools/list")["tools"]]


# --------------------------------------------------------------------------- people


class People:
    """Users of this run. Registers through the API; when the register limit (5 per hour per
    IP) is used up, falls back to `cairn.manage add-user` (needs CAIRN_E2E_SERVER_ENV)."""

    def __init__(self) -> None:
        self.made: dict[str, Api] = {}
        self.register_limited = False

    def email(self, key: str) -> str:
        return f"{key}-{RUN}@e2e.example.org"

    def name(self, key: str) -> str:
        return f"{key.capitalize()} {RUN}"

    def get(self, key: str) -> Api:
        if key in self.made:
            return self.made[key]
        api = Api()
        email, name = self.email(key), self.name(key)
        r = api.raw(
            "POST", "/api/auth/register", json={"email": email, "name": name, "password": PASSWORD}
        )
        if r.status_code == 429 or (r.status_code in (400, 403) and "invite" in r.text.lower()):
            self.register_limited = self.register_limited or r.status_code == 429
            p = manage("add-user", email, "--name", name, "--password-stdin", stdin=PASSWORD + "\n")
            assert p.returncode == 0, p.stderr + p.stdout
            api.login(email)
        elif r.status_code in (200, 201):
            api.user = r.json().get("user", r.json())
            api.email = email
        else:
            raise ApiError(r)
        self.made[key] = api
        return api


@pytest.fixture(scope="session")
def people() -> People:
    return People()


@pytest.fixture(scope="session")
def run_id() -> str:
    return RUN


def new_project(owner: Api, key: str, **kw: Any) -> dict[str, Any]:
    slug = f"{key}-{RUN}"[:60]
    body = {"name": f"{key} {RUN}", "slug": slug, "visibility": "private", **kw}
    return owner.post("/api/projects", body)


def add_member(owner: Api, slug: str, member: Api, role: str) -> None:
    """Add a member through a one-use invite link (the real path: "Add member" makes an invite)."""
    inv = owner.post(f"/api/projects/{slug}/invites", {"role": role, "max_uses": 1})
    token = inv.get("token") or inv["url"].rstrip("/").split("/")[-1]
    member.post(f"/api/invites/{token}/accept", {})


def agent_token(
    owner: Api, name: str, scopes: list[str] | None = None, projects: list[str] | None = None
) -> tuple[dict[str, Any], str]:
    agent = owner.post(
        "/api/agents", {"name": f"{name}-{RUN}", "kind": "claude-code", "create_token": False}
    )
    agent = agent.get("agent", agent)
    body: dict[str, Any] = {
        "name": f"{name} token",
        "agent_id": agent["id"],
        "scopes": scopes or ["log"],
    }
    if projects:
        body["projects"] = projects
    tok = owner.post("/api/tokens", body)
    return agent, tok["token"]


def person_token(owner: Api, scopes: list[str] | None = None) -> str:
    tok = owner.post("/api/tokens", {"name": f"cli {RUN}", "scopes": scopes or ["read", "write"]})
    return tok["token"]


def wait_for(fn, timeout: float = 10.0, interval: float = 0.25, what: str = "condition"):  # noqa: ANN001, ANN201
    end = time.time() + timeout
    last = None
    while time.time() < end:
        last = fn()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {what}; last={last!r}")


def files_raw(api: Api, slug: str, path: str) -> str:
    data = api.get(f"/api/projects/{slug}/files/raw", params={"path": path})
    return data["content"] if isinstance(data, dict) else data


def file_of(api: Api, slug: str, type_: str, id_: str) -> str | None:
    """Path of the vault file of an entity (Files API)."""
    r = api.raw("GET", f"/api/projects/{slug}/files/entity", params={"type": type_, "id": id_})
    if r.status_code != 200:
        return None
    data = r.json()
    return data.get("path") if isinstance(data, dict) else None


# --------------------------------------------------------------------------- browser


@pytest.fixture(scope="session")
def browser():
    from playwright.sync_api import sync_playwright

    p = sync_playwright().start()
    b = p.chromium.launch(headless=os.environ.get("CAIRN_E2E_HEADED") != "1")
    yield b
    b.close()
    p.stop()


def web_login(browser, email: str, password: str = PASSWORD):  # noqa: ANN001, ANN201
    """A new browser context logged in through the login form."""
    ctx = browser.new_context(base_url=URL, viewport={"width": 1400, "height": 900})
    page = ctx.new_page()
    page.goto("/login")
    page.get_by_label(re.compile("e-?mail", re.I)).fill(email)
    page.get_by_label(re.compile("password", re.I)).first.fill(password)
    page.get_by_role("button", name=re.compile("^(log in|sign in)$", re.I)).click()
    page.wait_for_url(lambda u: "/login" not in u, timeout=15000)
    return ctx, page


# --------------------------------------------------------------------------- opt-in switch
# These checks need a live server; `make e2e` (tests/e2e/run.py) starts one and sets CAIRN_E2E=1.
E2E_ENABLED = os.environ.get("CAIRN_E2E") == "1"


def pytest_collection_modifyitems(config, items):  # noqa: ANN001
    if E2E_ENABLED:
        return
    mark = pytest.mark.skip(reason="end-to-end check: run with `make e2e` (CAIRN_E2E=1)")
    for item in items:
        item.add_marker(mark)
