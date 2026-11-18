"""Regression: many write requests at once (or a flood of anonymous logins) must not stall all
writes for 30 s and end in 500s ("QueuePool limit reached" / "database is locked").

This runs the app in a real uvicorn server (40 worker threads, as in production) on a free port.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
import uvicorn


@pytest.fixture
def server(app):
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="on")
    srv = uvicorn.Server(config)
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not srv.started:
        assert time.monotonic() < deadline, "server did not start"
        time.sleep(0.02)
    port = srv.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    thread.join(timeout=10)


def test_login_flood_and_parallel_writes_do_not_stall(
    server, make_user, make_project, make_user_token
):
    ana = make_user("ana@example.org", "Ana")
    make_project(ana, slug="busy")
    h = dict(make_user_token(ana))
    issues = f"{server}/api/projects/busy/issues"
    login = f"{server}/api/auth/login"

    with ThreadPoolExecutor(max_workers=120) as ex:
        logins = [
            ex.submit(
                httpx.post,
                login,
                json={"email": "ana@example.org", "password": "wrong"},
                timeout=60,
            )
            for _ in range(60)
        ]
        time.sleep(0.3)
        t0 = time.monotonic()
        victim = httpx.post(issues, headers=h, json={"title": "victim"}, timeout=60)
        victim_s = time.monotonic() - t0
        writes = [
            ex.submit(httpx.post, issues, headers=h, json={"title": f"w{i}"}, timeout=60)
            for i in range(90)
        ]
        login_codes = [f.result().status_code for f in logins]
        write_codes = [f.result().status_code for f in writes]

    assert victim.status_code == 201, victim.text
    assert victim_s < 10, f"a write waited {victim_s:.1f}s behind the login flood"
    assert set(login_codes) <= {401, 429}, login_codes
    assert 429 in login_codes  # failed logins are throttled
    assert write_codes == [201] * 90, sorted(set(write_codes))
    # a good login still works for another address? The email is throttled for a while:
    r = httpx.post(login, json={"email": "ana@example.org", "password": "password123"})
    assert r.status_code == 429
