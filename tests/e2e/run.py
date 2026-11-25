"""Run the end-to-end checks (docs/CHECKLIST.md) against a real Cairn server.

    make e2e                                   # all three suites
    CAIRN_E2E=1 uv run python tests/e2e/run.py people data agents [-- pytest args]

For each suite this script starts its own server from the working tree (uvicorn, port
CAIRN_E2E_PORT, default 9040) on a fresh, empty data dir under CAIRN_E2E_TMP (default: a new
temp dir), runs pytest in tests/e2e/<suite>, and stops the server. It never touches ./data.

Ports used (base = CAIRN_E2E_PORT): base = server, base+1 fake W&B, base+2 "Cairn is down" proxy,
base+3 restore server, base+4 backup server, base+5 SMTP sink.

The web pages are served from CAIRN_WEB_DIST (default web/dist); it is built when missing.
"""

from __future__ import annotations

import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
SUITES = ("people", "data", "agents")


def _ports() -> dict[str, int]:
    base = int(os.environ.get("CAIRN_E2E_PORT", "9040"))
    return {
        "server": base,
        "wandb": base + 1,
        "proxy": base + 2,
        "restore": base + 3,
        "backup": base + 4,
        "smtp": base + 5,
    }


def _web_dist() -> Path:
    dist = Path(os.environ.get("CAIRN_WEB_DIST", REPO / "web" / "dist"))
    if not (dist / "index.html").exists():
        print(f"e2e: building the web app into {dist}", flush=True)
        subprocess.run(
            [
                "npm",
                "--prefix",
                str(REPO / "web"),
                "run",
                "build",
                "--",
                "--outDir",
                str(dist),
                "--emptyOutDir",
            ],
            check=True,
        )
    return dist


def _server_env(suite: str, data: Path, ports: dict[str, int], dist: Path) -> dict[str, str]:
    url = f"http://127.0.0.1:{ports['server']}"
    env = {
        "CAIRN_DATABASE_URL": f"sqlite:///{data}/cairn.db",
        "CAIRN_VAULT_DIR": str(data / "vault"),
        "CAIRN_ATTACHMENTS_DIR": str(data / "attachments"),
        "CAIRN_WEB_DIST": str(dist),
        "CAIRN_SECRET_KEY": f"e2e-{suite}-secret-key-0123456789abcdef",
        "CAIRN_BASE_URL": url,
        "CAIRN_BACKGROUND_JOBS": "false",
        "CAIRN_VAULT_WATCH": "false",
        "CAIRN_GITHUB_SYNC_MINUTES": "0",
    }
    if suite == "people":
        env.update(
            {
                "CAIRN_SMTP_HOST": "127.0.0.1",
                "CAIRN_SMTP_PORT": str(ports["smtp"]),
                "CAIRN_SMTP_TLS": "false",
            }
        )
    if suite == "data":
        env["CAIRN_WANDB_API_URL"] = f"http://127.0.0.1:{ports['wandb']}"
    if suite == "agents":
        env.update(
            {
                "CAIRN_ENV": "dev",
                "CAIRN_SIGNUP_MODE": "open",
                "CAIRN_VAULT_WATCH": "true",
                "CAIRN_VAULT_GIT": "true",
                "CAIRN_VAULT_GIT_COMMIT_SECONDS": "1",
                "CAIRN_VAULT_LOCAL_REMOTES": "true",
                "CAIRN_DB_INIT": "migrate",
            }
        )
    return env


def _clean_env() -> dict[str, str]:
    """The caller's environment without its own CAIRN_* settings (never the dev DB)."""
    return {k: v for k, v in os.environ.items() if not k.startswith("CAIRN_")}


class Server:
    def __init__(self, suite: str, root: Path, ports: dict[str, int], dist: Path):
        self.suite, self.root, self.ports = suite, root, ports
        self.data = root / "data"
        self.data.mkdir(parents=True, exist_ok=True)
        self.env = _server_env(suite, self.data, ports, dist)
        self.url = f"http://127.0.0.1:{ports['server']}"
        self.log = root / "server.log"
        self.env_file = root / "server-env.sh"
        self.env_file.write_text(
            "".join(f"export {k}={shlex.quote(v)}\n" for k, v in self.env.items())
        )
        self.procs: list[subprocess.Popen] = []
        self.pidfile = root / "server.pid"

    def _spawn(self, argv: list[str], log: Path, env: dict[str, str]) -> subprocess.Popen:
        p = subprocess.Popen(
            argv,
            cwd=self.root,
            env=env,
            stdout=open(log, "a"),
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        self.procs.append(p)
        return p

    def start(self) -> None:
        try:
            httpx.get(f"{self.url}/api/health", timeout=2)
        except httpx.HTTPError:
            pass
        else:
            raise SystemExit(f"e2e: port {self.ports['server']} is in use; set CAIRN_E2E_PORT")
        env = {**_clean_env(), **self.env, "PYTHONPATH": str(REPO / "src")}
        if self.suite == "people":
            self._spawn(
                [
                    sys.executable,
                    str(HERE / "people" / "tools" / "smtp_sink.py"),
                    str(self.ports["smtp"]),
                    str(self.root / "mail"),
                ],
                self.root / "smtp.log",
                env,
            )
        # data: per-IP HTTP rate limits off (one IP makes many accounts); agent limits stay on.
        argv = [
            sys.executable,
            str(HERE / "data" / "serve_e2e.py"),
            "--port",
            str(self.ports["server"]),
        ]
        if self.suite == "agents":
            argv = [
                sys.executable,
                "-m",
                "uvicorn",
                "cairn.app:create_app",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                str(self.ports["server"]),
            ]
        # The server runs from a small script that keeps its pid in server.pid, so restart.sh
        # (CAIRN_E2E_RESTART, used by the agents suite) can stop and start it again.
        # only what the server needs (the script file must not carry the caller's other env)
        keep = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "PYTHONPATH")
        server_env = {k: v for k, v in env.items() if k in keep or k.startswith("CAIRN_")}
        envline = " ".join(f"{k}={shlex.quote(v)}" for k, v in server_env.items())
        start = self.root / "start-server.sh"
        start.write_text(
            "#!/bin/bash\n"
            f"cd {shlex.quote(str(self.root))}\n"
            f"env -i {envline} {' '.join(shlex.quote(a) for a in argv)} "
            f">> {shlex.quote(str(self.log))} 2>&1 &\n"
            f"echo $! > {shlex.quote(str(self.pidfile))}\n"
        )
        restart = self.root / "restart.sh"
        restart.write_text(
            "#!/bin/bash\n"
            f"PIDFILE={shlex.quote(str(self.pidfile))}\n"
            'if [ -f "$PIDFILE" ]; then kill "$(cat "$PIDFILE")" 2>/dev/null; '
            'for i in $(seq 1 40); do kill -0 "$(cat "$PIDFILE")" 2>/dev/null || break; sleep 0.25; done; fi\n'
            f"bash {shlex.quote(str(start))}\n"
            f"for i in $(seq 1 120); do curl -sf {self.url}/api/health >/dev/null && echo up && exit 0; "
            "sleep 0.5; done\n"
            "echo 'not up'; exit 1\n"
        )
        start.chmod(0o755)
        restart.chmod(0o755)
        subprocess.run(["bash", str(start)], check=True)
        end = time.time() + 90
        while time.time() < end:
            if not self._alive():
                raise SystemExit("e2e: server exited:\n" + self.log.read_text()[-3000:])
            try:
                if httpx.get(f"{self.url}/api/health", timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.3)
        self.stop()
        raise SystemExit("e2e: server did not start:\n" + self.log.read_text()[-3000:])

    def _pid(self) -> int | None:
        try:
            return int(self.pidfile.read_text().strip())
        except (OSError, ValueError):
            return None

    def _alive(self) -> bool:
        pid = self._pid()
        if pid is None:
            return False
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True

    def stop(self) -> None:
        pid = self._pid()
        if pid is not None and self._alive():
            os.kill(pid, signal.SIGTERM)
            for _ in range(80):
                if not self._alive():
                    break
                time.sleep(0.25)
            else:
                os.kill(pid, signal.SIGKILL)
        for p in reversed(self.procs):
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                except ProcessLookupError:
                    continue
                try:
                    p.wait(20)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
        self.procs.clear()

    def test_env(self) -> dict[str, str]:
        p, src = self.ports, str(REPO / "src")
        env = {
            **_clean_env(),
            "CAIRN_E2E": "1",
            "CAIRN_E2E_URL": self.url,
            "CAIRN_E2E_SHOTS": str(self.root / "shots"),
            "PYTHONPATH": src,
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        if self.suite == "people":
            env.update(
                {
                    "CAIRN_E2E_PY": sys.executable,
                    "CAIRN_E2E_PYTHONPATH": src,
                    "CAIRN_E2E_SERVER_ENV": str(self.env_file),
                    "CAIRN_E2E_MAILDIR": str(self.root / "mail"),
                }
            )
        if self.suite == "data":
            env.update(
                {
                    "CAIRN_E2E_SRC": str(REPO),
                    "CAIRN_E2E_DATA": str(self.data),
                    "CAIRN_SECRET_KEY": self.env["CAIRN_SECRET_KEY"],
                    "CAIRN_E2E_FAKE_WANDB_PORT": str(p["wandb"]),
                    "CAIRN_E2E_PROXY_PORT": str(p["proxy"]),
                    "CAIRN_E2E_RESTORE_PORT": str(p["restore"]),
                }
            )
        if self.suite == "agents":
            env.update(
                {
                    "CAIRN_E2E_PYTHON": sys.executable,
                    "CAIRN_E2E_PYTHONPATH": src,
                    "CAIRN_E2E_VAULT_DIR": self.env["CAIRN_VAULT_DIR"],
                    "CAIRN_E2E_DB_URL": self.env["CAIRN_DATABASE_URL"],
                    "CAIRN_E2E_BACKUP_PORT": str(p["backup"]),
                    "CAIRN_E2E_RESTART": str(self.root / "restart.sh"),
                }
            )
        return env


def main(argv: list[str]) -> int:
    if "--" in argv:
        i = argv.index("--")
        names, extra = argv[:i], argv[i + 1 :]
    else:
        names, extra = argv, []
    names = names or list(SUITES)
    for n in names:
        if n not in SUITES:
            raise SystemExit(f"e2e: unknown suite {n!r} (one of {', '.join(SUITES)})")
    tmp = Path(os.environ.get("CAIRN_E2E_TMP") or tempfile.mkdtemp(prefix="cairn-e2e-"))
    tmp.mkdir(parents=True, exist_ok=True)
    dist = _web_dist()
    ports = _ports()
    failed: list[str] = []
    for name in names:
        root = tmp / name
        if root.exists():
            shutil.rmtree(root)
        root.mkdir(parents=True)
        server = Server(name, root, ports, dist)
        print(f"\n=== e2e {name}: server {server.url}, data {server.data}", flush=True)
        server.start()
        try:
            code = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "-q",
                    "-rfEsx",
                    "-p",
                    "no:cacheprovider",
                    "--basetemp",
                    str(root / "pytest"),
                    *extra,
                ],
                cwd=HERE / name,
                env=server.test_env(),
            ).returncode
        finally:
            server.stop()
        if code != 0:
            failed.append(name)
            print(f"e2e {name}: FAILED (server log: {server.log})", flush=True)
    print(
        f"\ne2e: {len(names) - len(failed)} of {len(names)} suites passed"
        + (f"; failed: {', '.join(failed)}" if failed else ""),
        flush=True,
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
