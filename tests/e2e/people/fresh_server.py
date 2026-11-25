"""Start a Cairn server of the code under test on a unix socket (no TCP port), on a data dir."""

from __future__ import annotations

import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx

from conftest import PY, py_env


class FreshServer:
    def __init__(self, data: Path, extra: dict[str, str] | None = None, cli_serve: bool = False):
        self.data = Path(data)
        self.sock = Path(tempfile.mkdtemp(prefix="cairn-sock-", dir="/tmp")) / "s.sock"
        self.extra = extra or {}
        self.proc: subprocess.Popen | None = None
        self.client: httpx.Client | None = None
        self.log = self.data.parent / f"server-{self.data.name}.log"

    @staticmethod
    def settings(data: Path, **over: str) -> dict[str, str]:
        data = Path(data)
        s = {
            "CAIRN_DATABASE_URL": f"sqlite:///{data}/cairn.db",
            "CAIRN_VAULT_DIR": str(data / "vault"),
            "CAIRN_ATTACHMENTS_DIR": str(data / "attachments"),
            "CAIRN_BACKGROUND_JOBS": "false",
            "CAIRN_VAULT_WATCH": "false",
            "CAIRN_SECRET_KEY": "e2e-fresh-secret-key-0123456789abcdefgh",
        }
        s.update(over)
        return s

    def __enter__(self) -> FreshServer:
        env = py_env({**self.settings(self.data), **self.extra})
        self.proc = subprocess.Popen(
            [PY, "-m", "uvicorn", "cairn.app:create_app", "--factory", "--uds", str(self.sock)],
            cwd=self.data,
            env=env,
            stdout=open(self.log, "w"),
            stderr=subprocess.STDOUT,
        )
        transport = httpx.HTTPTransport(uds=str(self.sock))
        self.client = httpx.Client(transport=transport, base_url="http://cairn.local", timeout=60)
        end = time.time() + 60
        while time.time() < end:
            if self.proc.poll() is not None:
                raise RuntimeError("server exited:\n" + self.log.read_text()[-3000:])
            try:
                if self.client.get("/api/health").status_code in (200, 503):
                    return self
            except httpx.HTTPError:
                pass
            time.sleep(0.3)
        raise RuntimeError("server did not start:\n" + self.log.read_text()[-3000:])

    def __exit__(self, *exc: Any) -> None:
        if self.client:
            self.client.close()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(20)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def get(self, path: str, **kw: Any) -> httpx.Response:
        assert self.client
        return self.client.get(path, **kw)

    def post(self, path: str, **kw: Any) -> httpx.Response:
        assert self.client
        return self.client.post(path, **kw)
