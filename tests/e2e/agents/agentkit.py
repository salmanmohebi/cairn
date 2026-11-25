"""Helpers for the agent-loop scenarios 39-44 (plan items 2, 5, 6): a clean machine for
`cairn agent setup` and `cairn hook`.

AgentBox makes a temp HOME (never the real one), a `cairn` command on PATH (a small wrapper that
runs CAIRN_E2E_PYTHON -m cairn.cli with CAIRN_E2E_PYTHONPATH), and a git repo. The keychain is off
(CAIRN_NO_KEYRING=1) and the `claude` command is never called (CAIRN_NO_CLAUDE_CLI=1), so nothing
outside the temp folder is written.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from conftest import BASE, MCP_HEADERS, _json_or_sse


class AgentBox:
    def __init__(self, root: Path, url: str = BASE):
        self.root = root = Path(root).resolve()
        self.home = root / "home"
        self.bin = root / "bin"
        self.repo = root / "repo"
        self.url = url
        for d in (self.home, self.bin, self.repo):
            d.mkdir(parents=True, exist_ok=True)
        py = os.environ.get("CAIRN_E2E_PYTHON", sys.executable)
        pp = os.environ.get("CAIRN_E2E_PYTHONPATH", "")
        wrapper = self.bin / "cairn"
        # like the installed console script (`cairn = cairn.cli:app`); `python -m cairn.cli`
        # loses the `step start/finish` and `result add` commands (cli_daily registers them on
        # a second copy of the module)
        wrapper.write_text(
            "#!/bin/bash\n"
            + (f"export PYTHONPATH={pp}\n" if pp else "")
            + f'exec {py} -c "import sys; sys.argv[0] = \'cairn\'; from cairn.cli import app; app()" "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)

    def env(self, **extra: str | None) -> dict[str, str]:
        env = {
            "PATH": f"{self.bin}:/usr/bin:/bin:/opt/homebrew/bin",
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "CAIRN_NO_KEYRING": "1",
            "CAIRN_NO_CLAUDE_CLI": "1",
            "NO_COLOR": "1",
            "COLUMNS": "200",
            "GIT_AUTHOR_NAME": "e2e",
            "GIT_AUTHOR_EMAIL": "e2e@example.org",
            "GIT_COMMITTER_NAME": "e2e",
            "GIT_COMMITTER_EMAIL": "e2e@example.org",
        }
        for k, v in extra.items():
            if v is None:
                env.pop(k, None)
            else:
                env[k] = v
        return env

    def run(
        self,
        args: list[str],
        *,
        input: str | None = None,
        cwd: Path | None = None,
        timeout: float = 120,
        **env: str | None,
    ) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["cairn", *args],
            env=self.env(**env),
            cwd=str(cwd or self.repo),
            input=input,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def sh(
        self, script: str, *, cwd: Path | None = None, timeout: float = 300, **env: str | None
    ) -> subprocess.CompletedProcess:
        """Run a bash script like an agent's Bash tool would."""
        return subprocess.run(
            ["bash", "-c", script],
            env=self.env(**env),
            cwd=str(cwd or self.repo),
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def hook(
        self,
        event: str,
        payload: dict[str, Any],
        *,
        env_file: Path | None = None,
        args: list[str] | None = None,
        **env: str | None,
    ) -> tuple[subprocess.CompletedProcess, float]:
        extra = dict(env)
        if env_file is not None:
            extra["CLAUDE_ENV_FILE"] = str(env_file)
        t0 = time.time()
        p = self.run(["hook", event, *(args or [])], input=json.dumps(payload), timeout=30, **extra)
        return p, time.time() - t0

    def login(self, token: str, slug: str) -> None:
        p = self.run(["login", "--url", self.url, "--token", token, "--project", slug])
        assert p.returncode == 0, p.stdout + p.stderr

    def setup(self, *args: str) -> subprocess.CompletedProcess:
        return self.run(["agent", "setup", *args])

    def repo_files(self) -> dict[str, str]:
        out = {}
        for f in self.repo.rglob("*"):
            if f.is_file() and ".git" not in f.relative_to(self.repo).parts:
                out[str(f.relative_to(self.repo))] = f.read_text(encoding="utf-8", errors="replace")
        return out

    def headers_from_helper(self, settings: dict[str, Any]) -> dict[str, str]:
        """Run the .mcp.json headersHelper the way Claude Code does (a shell command in the repo)."""
        helper = settings["mcpServers"]["cairn"]["headersHelper"]
        p = self.sh(helper)
        assert p.returncode == 0, p.stdout + p.stderr
        return json.loads(p.stdout)

    def env_file_vars(self, env_file: Path) -> dict[str, str]:
        p = self.sh(f"set -a; source {env_file}; env")
        return dict(line.split("=", 1) for line in p.stdout.splitlines() if "=" in line)


class McpH:
    """MCP over HTTP with any headers (as a client with a headersHelper sends them)."""

    def __init__(self, url: str, headers: dict[str, str]):
        self.url = url
        self.client = httpx.Client(timeout=60)
        self.headers = {**MCP_HEADERS, **headers}

    def result(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        r = self.client.post(
            self.url,
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
            headers=self.headers,
        )
        assert r.status_code == 200, r.text
        body = _json_or_sse(r)
        assert "error" not in body, body
        return body["result"]

    def call(self, tool: str, **args: Any) -> dict[str, Any]:
        res = self.result("tools/call", {"name": tool, "arguments": args})
        assert not res.get("isError"), res
        return res.get("structuredContent") or json.loads(res["content"][0]["text"])

    def tools(self) -> list[str]:
        return [t["name"] for t in self.result("tools/list")["tools"]]


def sessions_of(person, slug: str) -> list[dict[str, Any]]:
    r = person.get(f"/api/projects/{slug}/agent-sessions")
    assert r.status_code == 200, r.text
    body = r.json()
    return body["items"] if isinstance(body, dict) else body


def session_detail(person, slug: str, sid: str) -> dict[str, Any]:
    r = person.get(f"/api/projects/{slug}/agent-sessions/{sid}")
    assert r.status_code == 200, r.text
    return r.json()
