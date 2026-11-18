"""Regression: links in MCP results and the connect info use the URL people reach the server at.

In Docker the server listens on :8000 and CAIRN_BASE_URL is not set. Links must not point to the
dev port :8810. When CAIRN_BASE_URL is empty, the base URL comes from each request.
"""

from __future__ import annotations

from typing import Any

import anyio
import httpx
import pytest
from fastapi.testclient import TestClient

from cairn.app import create_app
from cairn.config import FALLBACK_BASE_URL, public_base_url


@pytest.fixture
def app(settings):
    settings.base_url = ""  # as in the Docker image
    return create_app(settings)


def _mcp_calls(app: Any, base: str, tok: dict[str, str]) -> dict[str, Any]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    out: dict[str, Any] = {}

    async def main() -> None:
        with anyio.fail_after(30):
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url=base, headers=tok
                ) as hc:
                    async with streamable_http_client(f"{base}/mcp", http_client=hc) as (
                        read,
                        write,
                        _,
                    ):
                        async with ClientSession(read, write) as session:
                            await session.initialize()
                            me = await session.call_tool("whoami", {})
                            out["whoami"] = me.structuredContent
                            step = await session.call_tool(
                                "log_step",
                                {"project": "lab", "title": "Check links", "why": "test"},
                            )
                            assert not step.isError, step.content
                            out["step"] = step.structuredContent

    anyio.run(main)
    return out


def test_mcp_links_use_the_request_url_when_base_url_is_empty(
    app, make_user, make_project, make_agent_token
):
    ann = make_user("ann@example.org", "Ann")
    make_project(ann, slug="lab")
    out = _mcp_calls(app, "http://localhost:8000", dict(make_agent_token(ann)))
    assert out["whoami"]["base_url"] == "http://localhost:8000"
    assert out["step"]["url"].startswith("http://localhost:8000/p/lab/"), out["step"]
    assert "8810" not in str(out)


def test_mcp_links_use_base_url_when_it_is_set(
    app, settings, make_user, make_project, make_agent_token
):
    settings.base_url = "https://cairn.example.org/"
    ann = make_user("ann@example.org", "Ann")
    make_project(ann, slug="lab")
    out = _mcp_calls(app, "http://localhost:8000", dict(make_agent_token(ann)))
    assert out["whoami"]["base_url"] == "https://cairn.example.org"
    assert out["step"]["url"].startswith("https://cairn.example.org/p/lab/")


def test_connect_info_uses_the_request_url(app):
    with TestClient(app, base_url="http://localhost:8000") as c:
        info = c.get("/api/agents/connect-info").json()
    assert info["base_url"] == "http://localhost:8000"
    assert info["mcp_url"] == "http://localhost:8000/mcp"


def test_fallback_without_a_request(app):
    assert public_base_url() == FALLBACK_BASE_URL


def test_session_cookie_is_secure_on_https(app, make_user):
    ann = make_user("ann@example.org", "Ann")
    body = {"email": ann.email, "password": "password123"}
    # No `with`: the app lifespan (MCP session manager) runs at most once per app.
    r = TestClient(app, base_url="https://cairn.example.org").post("/api/auth/login", json=body)
    assert r.status_code == 200, r.text
    assert "secure" in r.headers["set-cookie"].lower()
    r = TestClient(app, base_url="http://localhost:8000").post("/api/auth/login", json=body)
    assert r.status_code == 200, r.text
    assert "secure" not in r.headers["set-cookie"].lower()


def test_empty_base_url_does_not_open_the_csrf_guard(app, make_user, make_project, login):
    ann = make_user("ann@example.org", "Ann")
    make_project(ann, slug="lab")
    with TestClient(app, base_url="http://localhost:8000") as c:
        login(c, ann)
        # "evil" has no host part: before the fix it matched the empty base_url host.
        r = c.post("/api/projects/lab/issues", json={"title": "x"}, headers={"Origin": "evil"})
        assert r.status_code == 403
        r = c.post(
            "/api/projects/lab/issues",
            json={"title": "x"},
            headers={"Origin": "http://localhost:8000"},
        )
        assert r.status_code == 201, r.text
