"""Scenario 54 (new part): signed upload URLs (MCP get_upload_url) expire and work once; the
token's rights apply (viewer refused; a paused agent's URL stops working); tampering fails.

The expiry check signs a token in this process with the server's CAIRN_SECRET_KEY and an end
time in the past (cairn.attachments.sign_upload(now=...)). Needs CAIRN_SECRET_KEY and the
build's src on PYTHONPATH (run_all.sh sets it from CAIRN_E2E_SRC).
"""

from __future__ import annotations

import hashlib
import os
import time

import httpx
import pytest

from conftest import PNG_BYTES, P, Person


def _setup(owner: Person):
    slug = owner.project()
    run = owner.api.post(
        P(slug, "/runs"), json={"name": "upload run", "intent": "x", "status": "done"}
    ).json()
    agent, tok = owner.make_agent()
    from conftest import Mcp

    return slug, run, agent, Mcp(tok)


def test_54_upload_url_works_once(owner: Person) -> None:
    slug, run, agent, m = _setup(owner)
    err, ans = m.call(
        "get_upload_url",
        project=slug,
        target_ref=f"run:{run['id']}",
        filename="loss.png",
        caption="out/loss.png",
    )
    assert not err, ans
    url = ans["url"]
    assert url.startswith("http") and "/api/uploads/" in url, ans
    assert ans["curl"].startswith("curl") and ans["expires_at"], ans
    anon = httpx.Client(timeout=30)
    r = anon.put(url, content=PNG_BYTES)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["sha256"] == hashlib.sha256(PNG_BYTES).hexdigest() and body["size"] == len(
        PNG_BYTES
    )
    r2 = anon.put(url, content=PNG_BYTES)
    assert r2.status_code == 410 and "used already" in r2.text, (r2.status_code, r2.text)
    det = owner.api.get(P(slug, f"/runs/{run['id']}")).json()
    files = det["files"]
    assert len(files) == 1 and files[0]["sha256"] == body["sha256"], files
    # who did it: the agent (for the person)
    ev = owner.api.get(P(slug, "/events"), params={"limit": 20})
    if ev.status_code == 200:
        assert agent["name"] in ev.text or agent["id"] in ev.text, ev.text[:500]
    # a tampered token fails
    err, ans = m.call(
        "get_upload_url", project=slug, target_ref=f"run:{run['id']}", filename="b.png"
    )
    bad = ans["url"][:-3] + ("AAA" if not ans["url"].endswith("AAA") else "BBB")
    assert anon.put(bad, content=PNG_BYTES).status_code == 403
    # the type must match the name the URL was made for: a .png URL with text
    r3 = anon.put(ans["url"], content=b"just text, not a png")
    assert r3.status_code in (400, 415, 422), (r3.status_code, r3.text)


def test_54_upload_url_expires(owner: Person) -> None:
    if not os.environ.get("CAIRN_SECRET_KEY"):
        pytest.skip("set CAIRN_SECRET_KEY (the server's) to sign an expired URL")
    from cairn import attachments as atts

    slug, run, agent, m = _setup(owner)
    pid = owner.api.get(P(slug)).json()["id"]
    token, _att, exp = atts.sign_upload(
        project_id=pid,
        target_type="run",
        target_id=run["id"],
        filename="old.png",
        user_id=owner.id,
        agent_id=agent["id"],
        now=time.time() - 16 * 60,
    )
    assert exp < time.time()
    r = httpx.put(
        f"{os.environ.get('CAIRN_E2E_URL', 'http://127.0.0.1:9012')}/api/uploads/{token}",
        content=PNG_BYTES,
        timeout=30,
    )
    assert r.status_code == 410 and "expired" in r.text.lower(), (r.status_code, r.text)
    # a fresh one (same way) works: the check above is about time, not about signing
    token, _att, _ = atts.sign_upload(
        project_id=pid,
        target_type="run",
        target_id=run["id"],
        filename="new.png",
        user_id=owner.id,
        agent_id=agent["id"],
    )
    r = httpx.put(
        f"{os.environ.get('CAIRN_E2E_URL', 'http://127.0.0.1:9012')}/api/uploads/{token}",
        content=PNG_BYTES,
        timeout=30,
    )
    assert r.status_code == 201, r.text


def test_54_upload_url_rights(owner: Person) -> None:
    slug, run, agent, m = _setup(owner)
    viewer = Person()
    owner.add_member(slug, viewer, "viewer")
    err, ans = viewer.mcp().call(
        "get_upload_url", project=slug, target_ref=f"run:{run['id']}", filename="v.png"
    )
    assert err, ans
    # blocked type
    err, ans = m.call(
        "get_upload_url", project=slug, target_ref=f"run:{run['id']}", filename="x.exe"
    )
    assert err and "not allowed" in str(ans), ans
    # a paused agent: its URL stops working
    err, ans = m.call(
        "get_upload_url", project=slug, target_ref=f"run:{run['id']}", filename="p.png"
    )
    assert not err, ans
    r = owner.web.post(f"/api/agents/{agent['id']}/pause")
    assert r.status_code == 200, r.text
    put = httpx.put(ans["url"], content=PNG_BYTES, timeout=30)
    assert put.status_code == 403, (put.status_code, put.text)
    # a member who lost the editor role: URL stops working
    owner.web.post(f"/api/agents/{agent['id']}/resume")
    ed = Person()
    owner.add_member(slug, ed, "editor")
    m2 = ed.mcp()
    eds = (
        ed.api.post(
            P(slug, "/runs"), json={"name": "ed run", "intent": "x", "status": "done"}
        ).json()
        if hasattr(ed, "api")
        else None
    )
    assert eds and eds.get("id"), eds
    err, ans = m2.call(
        "get_upload_url", project=slug, target_ref=f"run:{eds['id']}", filename="e.png"
    )
    assert not err, ans
    mem = [
        x
        for x in owner.web.get(P(slug, "/members")).json()
        if (x.get("user") or {}).get("id") == ed.id or x.get("user_id") == ed.id
    ][0]
    r = owner.web.patch(P(slug, f"/members/{mem.get('id') or ed.id}"), json={"role": "viewer"})
    if r.status_code >= 400:
        r = owner.web.patch(P(slug, f"/members/{ed.id}"), json={"role": "viewer"})
    assert r.status_code == 200, r.text
    put = httpx.put(ans["url"], content=PNG_BYTES, timeout=30)
    assert put.status_code == 403, (put.status_code, put.text)
    # too big
    err, ans = m.call(
        "get_upload_url", project=slug, target_ref=f"run:{run['id']}", filename="big.csv"
    )
    big = b"a,b\n" + b"1,2\n" * (3 * 1024 * 1024)
    put = httpx.put(ans["url"], content=big, timeout=60)
    assert put.status_code == 413, (put.status_code, put.text[:200])
