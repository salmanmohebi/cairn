"""Request body limits: big bodies are refused while they stream in, also without
Content-Length, and imports check access before they read the body."""

from __future__ import annotations

from typing import Any

import anyio

from cairn.body_limit import FORM_OVERHEAD, MB, body_limit
from cairn.importers.common import MAX_TEXT_BYTES

CHUNK = b"a" * MB


def _asgi_post(
    app: Any, path: str, chunks: int, headers: list[tuple[bytes, bytes]] | None = None
) -> tuple[int, int, bytes]:
    """POST `chunks` x 1 MB to the app as a chunked body (no Content-Length).
    Returns (status, how many chunks the app pulled, response body)."""
    pulled = 0
    status = 0
    out = b""

    async def receive() -> dict[str, Any]:
        nonlocal pulled
        if pulled >= chunks:
            return {"type": "http.disconnect"}
        pulled += 1
        return {"type": "http.request", "body": CHUNK, "more_body": pulled < chunks}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status, out
        if message["type"] == "http.response.start":
            status = message["status"]
        elif message["type"] == "http.response.body":
            out += message.get("body", b"")

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"testserver"),
            (b"content-type", b"text/plain"),
            (b"transfer-encoding", b"chunked"),
            *(headers or []),
        ],
        "client": ("127.0.0.1", 1234),
        "server": ("testserver", 80),
    }

    async def run() -> None:
        await app(scope, receive, send)

    anyio.run(run)
    return status, pulled, out


def test_limits_per_route(settings):
    assert body_limit("POST", "/api/projects/x/import/minutes", settings) == (
        MAX_TEXT_BYTES + FORM_OVERHEAD
    )
    assert body_limit("POST", "/api/projects/x/pointers/check", settings) == (
        MAX_TEXT_BYTES + FORM_OVERHEAD
    )
    assert body_limit("POST", "/api/projects/x/attachments", settings) == MB + FORM_OVERHEAD
    assert body_limit("POST", "/api/projects/x/threads", settings) == 2 * MB
    assert body_limit("POST", "/mcp/", settings) == 2 * MB


def test_anonymous_import_is_refused_before_the_body_is_read(app, make_user, make_project):
    ana = make_user("ana@example.org")
    make_project(ana, "private", slug="priv")
    make_project(ana, "public", slug="pub")
    # unknown project, private project, public project: no body is read at all
    for path, code in (
        ("/api/projects/nope/import/minutes", 404),
        ("/api/projects/priv/import/minutes", 404),
        ("/api/projects/pub/import/minutes", 401),
    ):
        status, pulled, _ = _asgi_post(app, path, chunks=400)
        assert status == code, path
        assert pulled <= 1, (path, pulled)


def test_import_viewer_is_refused_before_the_body_is_read(
    app, make_user, make_project, add_member, make_user_token
):
    ana = make_user("ana@example.org")
    vic = make_user("vic@example.org")
    p = make_project(ana, "private", slug="priv")
    add_member(p, vic, "viewer")
    h = make_user_token(vic)
    auth = [(b"authorization", h["Authorization"].encode())]
    status, pulled, _ = _asgi_post(app, "/api/projects/priv/import/minutes", 400, auth)
    assert status == 403 and pulled <= 1
    bad = [(b"authorization", b"Bearer cairn_nope")]
    status, pulled, _ = _asgi_post(app, "/api/projects/priv/import/minutes", 400, bad)
    assert status == 401 and pulled <= 1


def test_chunked_import_body_stops_at_the_limit(app, make_user, make_project, make_user_token):
    ana = make_user("ana@example.org")
    make_project(ana, "private", slug="priv")
    h = make_user_token(ana)
    auth = [(b"authorization", h["Authorization"].encode())]
    status, pulled, body = _asgi_post(app, "/api/projects/priv/import/minutes", 400, auth)
    assert status == 413, body
    assert b"too large" in body
    # 5 MB text limit + a little: it stops after about 6 chunks, not 400
    assert pulled <= MAX_TEXT_BYTES // MB + 2


def test_chunked_body_on_other_routes_is_limited(
    app, client, make_user, make_project, make_user_token
):
    ana = make_user("ana@example.org")
    make_project(ana, "private", slug="priv")
    h = make_user_token(ana)
    auth = [(b"authorization", h["Authorization"].encode())]
    status, pulled, body = _asgi_post(app, "/api/projects/priv/threads", 400, auth)
    assert status == 413 and pulled <= 3, (status, pulled, body)
    # anonymous: the same limit (the body is never read past it)
    status, pulled, _ = _asgi_post(app, "/api/projects/priv/threads", 400)
    assert status in (404, 413) and pulled <= 3
    # also through a real client, with a generator body (no Content-Length)
    r = client.post(
        "/api/projects/priv/threads",
        content=(CHUNK for _ in range(3)),
        headers={**h, "Content-Type": "application/json"},
    )
    assert r.status_code == 413 and "too large" in r.json()["detail"]
    # a declared Content-Length above the limit is refused without reading
    status, pulled, _ = _asgi_post(
        app, "/api/projects/priv/threads", 1, [*auth, (b"content-length", b"999999999")]
    )
    assert status == 413 and pulled == 0


def test_small_bodies_still_work(client, login, make_user, make_project):
    ana = make_user("ana@example.org")
    make_project(ana, "private", slug="priv")
    login(client, ana)
    r = client.post(
        "/api/projects/priv/import/minutes",
        content=iter([b"# Date: 2026-01-05\n\n", b"## Notes\n\nHello\n"]),
        headers={"Content-Type": "text/plain"},
    )
    assert r.status_code == 200, r.text
    r = client.post("/api/projects/priv/threads", json={"title": "Hi", "body": "Hello"})
    assert r.status_code == 201, r.text
