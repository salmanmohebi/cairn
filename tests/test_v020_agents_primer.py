"""0.2.0 lane A: the newcomer primer (plan section 5 item 4).

briefing in primer mode for an actor (person or agent) with no earlier event in the project;
REST GET /briefing?detail=primer (token or web login) and MCP briefing(primer=...) twins.
"""

from __future__ import annotations

from sqlalchemy import select

from cairn import agent_sessions as sessions
from cairn import demo
from cairn.mcp_server import run_tool
from cairn.models.core import Project
from cairn.primer import MAX_LINES, first_paragraph


def _demo(settings, db) -> Project:
    demo.seed(settings)
    db.expire_all()
    return db.scalar(select(Project).where(Project.slug == demo.DEMO_SLUG))


def test_first_paragraph_is_plain() -> None:
    text = "\n\nWelcome! This is a **demo** with [[notes/a|a link]] and [x](http://y).\n\nMore."
    assert first_paragraph(text) == "Welcome! This is a demo with a link and x."


def test_rest_primer_for_new_member_by_web_login(
    settings, db, client, make_user, add_member, login
) -> None:
    p = _demo(settings, db)
    new = make_user("newbie@example.org", "Newbie")
    add_member(p, new, "editor")
    login(client, new)

    r = client.get(f"/api/projects/{p.slug}/briefing", params={"detail": "primer"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["new_here"] is True
    assert 3 <= len(out["lines"]) <= MAX_LINES
    assert out["start_here"]["text"].startswith("Welcome!")
    assert out["decisions"] and out["decisions"][0]["ref"].startswith("decision:")
    assert out["datasets"] and out["best_runs"]
    assert out["best_runs"][0]["group"] and out["best_runs"][0]["ref"].startswith("run:")
    assert out["open_issues_total"] >= 1 and out["open_issues"][0]["ref"].startswith("issue:")
    assert out["last_7_days"]["changes"] >= 1
    text = out["text"].splitlines()
    assert text[0].startswith("New here?") and len(text) <= MAX_LINES + 1
    assert all(len(line) <= 160 for line in out["lines"])
    for key in ("Key decisions:", "Datasets in use:", "Best run per group:"):
        assert key in out["lines"]

    t = client.get(
        f"/api/projects/{p.slug}/briefing", params={"detail": "primer", "format": "text"}
    )
    assert t.status_code == 200 and t.text.startswith("New here?")
    assert len(t.text.strip().splitlines()) <= MAX_LINES + 1


def test_primer_anonymous_and_outsider(
    settings, db, new_client, make_user, login, make_project
) -> None:
    owner = make_user("own@example.org", "Own")
    p = make_project(owner, slug="secret")
    anon = new_client()
    assert anon.get("/api/projects/secret/briefing", params={"detail": "primer"}).status_code == 401
    out = login(new_client(), make_user("out@example.org", "Out"))
    assert out.get("/api/projects/secret/briefing", params={"detail": "primer"}).status_code == 404
    # the owner made the project: not new, and an empty project gives a short primer
    me = login(new_client(), owner)
    r = me.get(f"/api/projects/{p.slug}/briefing", params={"detail": "primer"}).json()
    assert r["new_here"] is False
    assert r["decisions"] == [] and r["open_issues_total"] == 0
    assert any(line.startswith("Last 7 days: 1 change by 1 person") for line in r["lines"])
    assert r["lines"][-1].startswith("  - Created project")


def test_mcp_briefing_adds_primer_for_new_agent_only(
    settings, db, client, make_user, add_member, make_agent_token
) -> None:
    p = _demo(settings, db)
    new = make_user("agentowner@example.org", "Agent Owner")
    add_member(p, new, "editor")
    tok = make_agent_token(new)
    sessions._BOUND.clear()

    first = run_tool("briefing", tok.token, project=p.slug)
    assert first["primer"]["new_here"] is True
    assert 1 <= len(first["primer"]["lines"]) <= MAX_LINES
    assert "rules_for_agents" in first  # the normal briefing is still there

    off = run_tool("briefing", tok.token, project=p.slug, primer=False)
    assert "primer" not in off

    run_tool("log_step", tok.token, project=p.slug, title="Looked around", why="first session")
    later = run_tool("briefing", tok.token, project=p.slug)
    assert "primer" not in later
    forced = run_tool("briefing", tok.token, project=p.slug, primer=True)
    assert forced["primer"]["new_here"] is False and forced["primer"]["lines"]

    # REST twin with the agent token
    r = client.get(
        f"/api/projects/{p.slug}/briefing",
        params={"detail": "primer"},
        headers={"Authorization": f"Bearer {tok.token}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["new_here"] is False


def test_joining_does_not_count_as_earlier_work(
    db, client, make_user, make_project, login, new_client
) -> None:
    owner = make_user("o2@example.org", "Owner Two")
    p = make_project(owner, slug="joinme")
    me = login(new_client(), owner)
    inv = me.post(f"/api/projects/{p.slug}/invites", json={"role": "editor"})
    assert inv.status_code in (200, 201), inv.text
    token = inv.json().get("token") or inv.json().get("code")
    joiner = make_user("joiner@example.org", "Joiner")
    jc = login(new_client(), joiner)
    acc = jc.post(f"/api/invites/{token}/accept")
    assert acc.status_code in (200, 201), acc.text
    r = jc.get(f"/api/projects/{p.slug}/briefing", params={"detail": "primer"}).json()
    assert r["new_here"] is True


def test_hook_text_has_the_primer_on_short_lines_for_a_new_agent(
    settings, db, client, make_user, add_member, make_agent_token
) -> None:
    p = _demo(settings, db)
    new = make_user("hooky@example.org", "Hooky")
    add_member(p, new, "editor")
    tok = make_agent_token(new)
    sessions._BOUND.clear()
    r = client.get(
        f"/api/projects/{p.slug}/briefing",
        params={"detail": "short", "format": "text"},
        headers={"Authorization": f"Bearer {tok.token}"},
    )
    assert r.status_code == 200, r.text
    lines = r.text.strip().splitlines()
    assert len(lines) <= 15
    # the primer keeps one line per part (head line, then "  Key decisions: a; b", ...)
    head = lines.index("New here? The project in short:")
    parts = [line for line in lines[head + 1 :] if line.startswith("  ")]
    assert any(line.startswith("  Key decisions: ") for line in parts)
    full = client.get(
        f"/api/projects/{p.slug}/briefing",
        params={"detail": "concise", "format": "text"},
        headers={"Authorization": f"Bearer {tok.token}"},
    ).text
    assert "New here? The project in short:" in full and "Best run per group:" in full
