"""Scenario 45: a person reviews an agent session card ("Mark reviewed", web); a paused or a
revoked agent token is refused at once (MCP and CLI)."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

import pytest

from conftest import BASE, PASSWORD, Mcp, cli, register, rest

pw = pytest.importorskip("playwright.sync_api")
# screenshots go to the pytest temp folder (make e2e: CAIRN_E2E_TMP/agents/pytest)
SHOTS = Path(os.environ.get("CAIRN_E2E_SHOTS") or tempfile.gettempdir()) / "cairn-e2e-shots"
SHOTS.mkdir(parents=True, exist_ok=True)


def _login(page, person):
    page.goto(f"{BASE}/login")
    page.get_by_label(re.compile("e-?mail", re.I)).fill(person.email)
    page.get_by_label(re.compile("password", re.I)).fill(PASSWORD)
    page.get_by_role("button", name=re.compile("log in|sign in", re.I)).click()
    page.wait_for_url(re.compile(r"^(?!.*/login).*$"), timeout=15000)


def test_mark_session_reviewed_in_web():
    ann = register("Ann Review")
    slug = ann.project()
    agent = ann.agent(slug)
    m = Mcp(agent["token"])
    m.call("briefing", project=slug)
    m.call("log_step", project=slug, title="Clip masks", why="NaN borders")
    m.call("wrap_up_session", project=slug, note="Clipped the masks; please check the borders.")
    sessions = ann.get(f"/api/projects/{slug}/agent-sessions").json()
    items = sessions["items"] if isinstance(sessions, dict) else sessions
    assert items, "no session card"
    sid = items[0]["id"]
    assert not items[0].get("reviewed_at")

    with pw.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        try:
            _login(page, ann)
            page.goto(f"{BASE}/p/{slug}/agents")
            page.get_by_text("Clipped the masks").first.wait_for(timeout=15000)
            page.get_by_role("button", name="Mark reviewed").first.click()
            # the card says "Reviewed by ..." or leaves the "to review" list with an Undo toast
            page.get_by_text(re.compile(r"Reviewed by Ann Review|marked reviewed")).first.wait_for(
                timeout=10000
            )
            page.screenshot(path=str(SHOTS / "s45-reviewed.png"), full_page=True)
        finally:
            browser.close()
    one = ann.get(f"/api/projects/{slug}/agent-sessions/{sid}").json()
    assert one.get("reviewed_at"), one
    # MCP twin sees it reviewed
    got = m.call("get_session", project=slug, session=sid)
    assert "review" in str(got).lower(), got


def test_paused_agent_refused_at_once_mcp_and_cli(home):
    ann = register("Ann Pause")
    slug = ann.project()
    agent = ann.agent(slug)
    m = Mcp(agent["token"])
    m.call("log_step", project=slug, title="Before pause", why="w")
    r = ann.post(f"/api/agents/{agent['id']}/pause")
    assert r.status_code == 200, r.text
    # MCP: writes refused with a clear reason; reads still work
    msg = m.error("log_step", project=slug, title="While paused", why="w")
    assert "paused" in msg.lower(), msg
    assert m.call("briefing", project=slug)["project"]["slug"] == slug
    # REST / CLI: refused too
    p = cli(["step", "log", "--title", "CLI while paused", "-m", "w"], agent["token"], slug, home)
    assert p.returncode != 0, p.stdout
    assert "paused" in (p.stdout + p.stderr).lower(), p.stdout + p.stderr
    r = rest(agent["token"]).post(f"/api/projects/{slug}/steps", json={"title": "x", "why": "y"})
    assert r.status_code == 403 and "paused" in r.text.lower(), r.text
    # resume: works again at once
    assert ann.post(f"/api/agents/{agent['id']}/resume").status_code == 200
    m.call("log_step", project=slug, title="After resume", why="w")
    p = cli(["step", "log", "--title", "CLI after resume", "-m", "w"], agent["token"], slug, home)
    assert p.returncode == 0, p.stdout + p.stderr


def test_revoked_token_refused_at_once_mcp_and_cli(home):
    ann = register("Ann Revoke")
    slug = ann.project()
    agent = ann.agent(slug)
    m = Mcp(agent["token"])
    m.call("log_step", project=slug, title="Before revoke", why="w")
    r = ann.post(f"/api/tokens/{agent['token_id']}/revoke")
    assert r.status_code == 200, r.text
    r = m.rpc("tools/call", {"name": "briefing", "arguments": {"project": slug}})
    assert r.status_code == 401, (r.status_code, r.text)
    assert "revoked" in r.text.lower() or "invalid" in r.text.lower(), r.text
    p = cli(["log"], agent["token"], slug, home)
    assert p.returncode != 0, p.stdout
    out = (p.stdout + p.stderr).lower()
    assert "revoked" in out or "invalid" in out or "401" in out, out
    p = cli(["step", "log", "--title", "after revoke", "-m", "w"], agent["token"], slug, home)
    assert p.returncode != 0
