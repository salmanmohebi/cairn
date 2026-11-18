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


def _post_project(server: str, headers: dict, slug: str) -> tuple[int, float]:
    t0 = time.monotonic()
    r = httpx.post(
        f"{server}/api/projects", headers=headers, json={"name": slug, "slug": slug}, timeout=8
    )
    return r.status_code, time.monotonic() - t0


def test_slow_import_body_does_not_block_other_writers(
    server, make_user, make_project, make_user_token
):
    """A client that sends an import body slowly must not hold the write gate."""
    import socket
    from urllib.parse import urlparse

    alice = make_user("alice@example.org", "Alice")
    bob = make_user("bob@example.org", "Bob")
    make_project(alice, slug="secret")
    ha, hb = dict(make_user_token(alice)), dict(make_user_token(bob))
    u = urlparse(server)
    sock = socket.create_connection((u.hostname, u.port))
    try:
        head = (
            "POST /api/projects/secret/import/minutes HTTP/1.1\r\n"
            f"Host: {u.hostname}:{u.port}\r\n"
            f"Authorization: {ha['Authorization']}\r\n"
            "Content-Type: text/plain\r\n"
            "Content-Length: 100000\r\n\r\n"
            "# Date 2026-01-01\n"
        )
        sock.sendall(head.encode())
        time.sleep(0.3)  # the server now waits for the rest of the body
        code, took = _post_project(server, hb, "bobproj")
        assert code == 201
        assert took < 3, f"a write waited {took:.1f}s behind a slow import body"
    finally:
        sock.close()


def test_paper_fetch_does_not_block_other_writers(
    server, monkeypatch, make_user, make_project, make_user_token
):
    """While POST /papers waits for the network, other writers go on."""
    from cairn import metadata_fetch as mf

    started, finish = threading.Event(), threading.Event()

    def slow_http_get(url, params=None):
        started.set()
        finish.wait(10)
        raise mf.FetchError("offline")

    monkeypatch.setattr(mf, "http_get", slow_http_get)
    alice = make_user("alice@example.org", "Alice")
    bob = make_user("bob@example.org", "Bob")
    make_project(alice, slug="lit")
    ha, hb = dict(make_user_token(alice)), dict(make_user_token(bob))
    with ThreadPoolExecutor(max_workers=2) as ex:
        add = ex.submit(
            httpx.post,
            f"{server}/api/projects/lit/papers",
            headers=ha,
            json={"title": "", "identifier": "2401.01234"},
            timeout=30,
        )
        assert started.wait(10), "the paper lookup did not start"
        try:
            code, took = _post_project(server, hb, "bobproj")
        finally:
            finish.set()
        r = add.result()
    assert code == 201
    assert took < 3, f"a write waited {took:.1f}s behind a paper lookup"
    # The paper request takes the gate again and finishes normally (here: lookup failed).
    assert r.status_code in (201, 422), r.text
