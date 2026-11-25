"""Scenario 54 (not the (new) signed-upload part):
- a viewer cannot write (web, REST, MCP, CLI);
- a guest / share link shows only shared items, never agent sessions, items or attachments of
  private (not shared) items;
- a private project is invisible to non-members in search and in MCP list_projects.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

from conftest import BASE, P, Person, cli, page_for

PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
    b"\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00"
    b"\x00\x00IEND\xaeB`\x82"
)


def _team(owner: Person) -> tuple[str, Person, dict]:
    slug = owner.project()
    viewer = Person()
    owner.add_member(slug, viewer, "viewer")
    run = owner.api.post(
        P(slug, "/runs"), json={"name": "secret run zebracorn", "status": "done", "intent": "x"}
    ).json()
    task = owner.api.post(P(slug, "/tasks"), json={"title": "owner task"}).json()
    return slug, viewer, {"run": run, "task": task}


def test_54_viewer_rest_cannot_write(owner: Person) -> None:
    slug, viewer, items = _team(owner)
    api = viewer.api
    assert api.get(P(slug, "/runs")).status_code == 200  # can read
    writes = [
        ("POST", P(slug, "/runs"), {"name": "x", "intent": "y"}),
        ("PATCH", P(slug, f"/runs/{items['run']['id']}"), {"status": "failed"}),
        ("POST", P(slug, "/steps"), {"title": "x", "why": "y"}),
        ("POST", P(slug, "/findings"), {"title": "claim"}),
        ("POST", P(slug, "/datasets"), {"name": "d"}),
        ("POST", P(slug, "/issues"), {"title": "bug", "kind": "data"}),
        ("POST", P(slug, "/tasks"), {"title": "t"}),
        ("PATCH", P(slug, f"/tasks/{items['task']['number']}"), {"state": "done"}),
        ("POST", P(slug, "/decisions"), {"title": "d", "why": "w"}),
        ("POST", P(slug, "/docs"), {"title": "doc"}),
        ("DELETE", P(slug, f"/runs/{items['run']['id']}"), None),
    ]
    bad = []
    for method, path, body in writes:
        r = api.request(method, path, json=body) if body is not None else api.request(method, path)
        if r.status_code not in (401, 403):
            bad.append((method, path, r.status_code, r.text[:120]))
    assert not bad, bad
    # the same with the browser session (cookie), not only with a token
    r = viewer.web.post(P(slug, "/runs"), json={"name": "x", "intent": "y"})
    assert r.status_code == 403, r.text
    assert (
        "viewer" in r.text.lower() or "permission" in r.text.lower() or "role" in r.text.lower()
    ), r.text


def test_54_viewer_mcp_cannot_write(owner: Person) -> None:
    slug, viewer, items = _team(owner)
    for full in (False, True):
        m = viewer.mcp(full=full)
        err, ans = m.call("get_entity", project=slug, ref=f"run:{items['run']['id']}")
        assert not err, ans
        for tool, args in [
            ("log_step", {"title": "x", "why": "y"}),
            ("register_run", {"name": "r", "intent": "y"}),
            ("report_issue", {"title": "bug", "description": "d"}),
            ("create_task", {"title": "t"}),
            ("update_task", {"task": str(items["task"]["number"]), "state": "done"}),
        ]:
            err, ans = m.call(tool, project=slug, **args)
            assert err, f"{tool} worked for a viewer's agent (full={full}): {ans}"
            assert (
                "viewer" in str(ans).lower()
                or "permission" in str(ans).lower()
                or "role" in str(ans).lower()
                or "cannot" in str(ans).lower()
            ), (tool, ans)
    assert owner.api.get(P(slug, "/runs")).json()["total"] == 1
    assert owner.api.get(P(slug, "/steps")).json()["total"] == 0


def test_54_viewer_cli_cannot_write(owner: Person, tmp_path: Path, home: Path) -> None:
    slug, viewer, items = _team(owner)
    r = cli(["issue", "report", "Bug from a viewer", "-m", "x"], viewer.token, slug, tmp_path, home)
    assert r.returncode != 0, r.stdout + r.stderr
    assert "403" in r.stderr, r.stderr
    r = cli(["step", "log", "--title", "a step", "-m", "why"], viewer.token, slug, tmp_path, home)
    assert r.returncode != 0 and "403" in r.stderr, r.stdout + r.stderr
    r = cli(["run", "--", sys.executable, "-c", "print(1)"], viewer.token, slug, tmp_path, home)
    # the command may run, but nothing is saved and the refusal is shown
    assert "403" in r.stderr, r.stderr
    assert owner.api.get(P(slug, "/runs")).json()["total"] == 1
    assert owner.api.get(P(slug, "/steps")).json()["total"] == 0
    r = cli(["log"], viewer.token, slug, tmp_path, home)
    assert r.returncode == 0, r.stderr  # reading works


def test_54_viewer_web_has_no_write_controls(owner: Person, browser) -> None:
    slug, viewer, items = _team(owner)
    page = page_for(browser, viewer)
    page.goto(f"/p/{slug}/runs/{items['run']['id']}")
    page.get_by_role("heading", name="secret run zebracorn").first.wait_for()
    assert page.get_by_role("button", name="Edit").count() == 0
    assert page.get_by_role("button", name="New").count() == 0
    page.goto(f"/p/{slug}/tasks")
    page.get_by_text("owner task").first.wait_for()
    assert page.get_by_role("button", name="New task").count() == 0


def _share_setup(owner: Person) -> dict:
    slug = owner.project()
    run = owner.api.post(
        P(slug, "/runs"), json={"name": "hidden run quokka", "status": "done", "intent": "x"}
    ).json()
    shared = owner.api.post(
        P(slug, "/findings"),
        json={
            "title": "Shared claim",
            "body": f"Built on [[run:{run['id']}]].",
            "evidence": [f"run:{run['id']}"],
        },
    ).json()
    private = owner.api.post(P(slug, "/findings"), json={"title": "Private claim narwhal"}).json()
    atts = {}
    for key, fid in (("shared", shared["id"]), ("private", private["id"])):
        r = owner.web.post(
            P(slug, "/attachments"),
            files={"file": (f"{key}.png", PNG, "image/png")},
            data={"target_type": "finding", "target_id": fid},
        )
        assert r.status_code == 201, r.text
        atts[key] = r.json()["id"]
    # an agent session with a wrap-up note
    m = owner.mcp()
    m.call("log_step", project=slug, title="agent work walrus", why="private reason walrus")
    m.call("wrap_up_session", project=slug, note="session note walrus")
    share = owner.web.post(
        P(slug, "/shares"), json={"target": {"kind": "entity", "refs": [f"finding:{shared['id']}"]}}
    )
    assert share.status_code == 201, share.text
    return {
        "slug": slug,
        "run": run,
        "shared": shared,
        "private": private,
        "atts": atts,
        "token": share.json()["token"],
    }


def test_54_share_link_shows_only_shared(owner: Person) -> None:
    s = _share_setup(owner)
    anon = httpx.Client(base_url=BASE, timeout=30)
    base = f"/api/share/{s['token']}"
    view = anon.get(base).json()
    assert [i["id"] for i in view["items"]] == [s["shared"]["id"]] or [
        i["type"] for i in view["items"]
    ] == ["finding"], view
    item = anon.get(f"{base}/items/finding/{s['shared']['id']}")
    assert item.status_code == 200, item.text
    md = item.json()["markdown"]
    assert "Built on *private item*" in md, md  # the inline link to the run is hidden
    assert anon.get(f"{base}/items/finding/{s['private']['id']}").status_code == 404
    assert anon.get(f"{base}/items/run/{s['run']['id']}").status_code == 404
    assert anon.get(f"{base}/attachments/{s['atts']['shared']}").status_code == 200
    assert anon.get(f"{base}/attachments/{s['atts']['private']}").status_code == 404
    # nothing of the project API without an account
    assert anon.get(P(s["slug"], "/agent-sessions")).status_code in (401, 404)
    assert anon.get(P(s["slug"], "/runs")).status_code in (401, 404)
    whole = json.dumps(view) + item.text
    for word in ("walrus", "narwhal"):
        assert word not in whole


def test_54_share_evidence_names_run_as_plain_text_only(owner: Person) -> None:
    """ARCHITECTURE (guests and share links) has one planned exception: the Evidence summary of a
    shared result names each evidence run as plain text (name, status, metrics, commit), with no
    link, and the run itself stays closed (404)."""
    s = _share_setup(owner)
    anon = httpx.Client(base_url=BASE, timeout=30)
    md = anon.get(f"/api/share/{s['token']}/items/finding/{s['shared']['id']}").json()["markdown"]
    assert f"/runs/{s['run']['id']}" not in md and f"run:{s['run']['id']}" not in md, md
    assert anon.get(f"/api/share/{s['token']}/items/run/{s['run']['id']}").status_code == 404


def test_54_guest_sees_only_scoped(owner: Person) -> None:
    s = _share_setup(owner)
    slug = s["slug"]
    guest = Person()
    owner.add_member(slug, guest, "guest", scopes=[f"finding:{s['shared']['id']}"])
    g = guest.web
    assert g.get(P(slug, f"/findings/{s['shared']['id']}")).status_code == 200
    assert g.get(P(slug, f"/findings/{s['private']['id']}")).status_code in (403, 404)
    assert g.get(P(slug, f"/runs/{s['run']['id']}")).status_code in (403, 404)
    lst = g.get(P(slug, "/findings"))
    if lst.status_code == 200:
        assert "narwhal" not in lst.text
    steps = g.get(P(slug, "/steps"))
    assert steps.status_code in (403, 404) or "walrus" not in steps.text
    srch = g.get(P(slug, "/search"), params={"q": "walrus"})
    assert srch.status_code in (403, 404) or srch.json()["total"] == 0, srch.text[:300]
    srch = g.get("/api/search", params={"q": "narwhal"})
    assert srch.status_code != 200 or srch.json()["total"] == 0, srch.text[:300]
    att = g.get(P(slug, f"/attachments/{s['atts']['private']}/download"))
    assert att.status_code in (403, 404), att.status_code
    # an agent of the guest: same limits over MCP
    m = guest.mcp()
    err, ans = m.call("get_entity", project=slug, ref=f"finding:{s['private']['id']}")
    assert err, ans
    err, ans = m.call("search", query="walrus", project=slug)
    assert err or "walrus" not in json.dumps(ans), ans


def test_54_private_project_invisible(owner: Person, tmp_path: Path, home: Path) -> None:
    slug = owner.project()
    owner.api.post(P(slug, "/findings"), json={"title": "Platypus finding", "body": "platypus"})
    stranger = Person()
    assert stranger.web.get(P(slug)).status_code == 404
    assert stranger.web.get(P(slug, "/findings")).status_code == 404
    r = stranger.web.get("/api/search", params={"q": "platypus"})
    assert r.status_code == 200 and r.json()["total"] == 0, r.text
    assert slug not in stranger.web.get("/api/projects").text
    m = stranger.mcp()
    err, ans = m.call("list_projects")
    assert not err and slug not in json.dumps(ans), ans
    err, ans = m.call("list_projects", include_public=True)
    assert slug not in json.dumps(ans), ans
    err, ans = m.call("search", query="platypus")
    assert "Platypus" not in json.dumps(ans), ans
    err, ans = m.call("search", query="platypus", project=slug)
    assert err or "Platypus" not in json.dumps(ans), ans
    r = cli(["log", "-p", slug], stranger.token, None, tmp_path, home)
    assert r.returncode != 0 and "404" in r.stderr, r.stdout + r.stderr
    # the owner does find it
    r = owner.web.get("/api/search", params={"q": "platypus"})
    assert r.json()["total"] >= 1


def test_54_guest_cannot_read_agent_sessions(owner: Person) -> None:
    """A guest who may see one result must not read the agent work sessions (step titles,
    wrap-up notes) of the project: REST list, one session, and MCP."""
    s = _share_setup(owner)
    slug = s["slug"]
    guest = Person()
    owner.add_member(slug, guest, "guest", scopes=[f"finding:{s['shared']['id']}"])
    me = [
        m
        for m in owner.web.get(P(slug, "/members")).json()
        if m.get("user", {}).get("id") == guest.id or m.get("user_id") == guest.id
    ]
    assert me and me[0]["role"] == "guest", me
    g = guest.web
    sess = g.get(P(slug, "/agent-sessions"))
    leaks = []
    if sess.status_code == 200 and "walrus" in sess.text:
        leaks.append(f"GET /agent-sessions -> {sess.text[:200]}")
    if sess.status_code == 200:
        for item in sess.json()["items"]:
            one = g.get(P(slug, f"/agent-sessions/{item['id']}"))
            if one.status_code == 200 and "walrus" in one.text:
                leaks.append(f"GET /agent-sessions/{{sid}} -> {one.text[:200]}")
    err, ans = guest.mcp().call("list_sessions", project=slug)
    if not err and "walrus" in json.dumps(ans):
        leaks.append(f"MCP list_sessions -> {json.dumps(ans)[:200]}")
    assert not leaks, leaks
