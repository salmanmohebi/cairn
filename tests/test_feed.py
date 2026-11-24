"""Module J: the project home feed."""

from __future__ import annotations

import datetime as dt

import pytest

from cairn.models import (
    Board,
    Comment,
    Decision,
    Finding,
    Idea,
    Issue,
    Step,
    Suggestion,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def seeded(db, make_user, make_project, add_member, actor_for, make_agent_token):
    ana = make_user("ana@example.org", "Ana")
    bob = make_user("bob@example.org", "Bob")
    out = make_user("out@example.org", "Out")
    p = make_project(ana, "private", slug="priv")
    add_member(p, bob, "editor")
    pub = make_project(ana, "public", slug="pub")
    h = make_agent_token(bob)  # creates the agent row
    a = actor_for(ana).creator_fields()
    base = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
    t = lambda n: base + dt.timedelta(minutes=n)  # noqa: E731
    rows = [
        Idea(project_id=p.id, number=1, title="Idea one", body="An **idea**", created_at=t(1), **a),
        Finding(project_id=p.id, title="Result one", body="MAE 0.3", created_at=t(2), **a),
        Finding(project_id=p.id, title="Retracted", status="retracted", created_at=t(3), **a),
        Decision(
            project_id=p.id, number=1, title="Use grid", decision="1 km", created_at=t(4), **a
        ),
        Issue(
            project_id=p.id, number=1, title="NaNs in tile 3", severity="high", created_at=t(5), **a
        ),
        Step(project_id=p.id, title="Regrid", why="Need 1 km", created_at=t(6), **a),
        Step(project_id=p.id, title="git commit", source="import", why="x", created_at=t(7), **a),
        Step(project_id=p.id, title="no why", created_at=t(8), **a),
        Suggestion(project_id=p.id, title="A paper", reason="Close to ours", created_at=t(9), **a),
        Suggestion(project_id=p.id, title="Old", status="rejected", created_at=t(10), **a),
        Board(project_id=p.id, title="Brainstorm", prompt="What next?", created_at=t(11), **a),
        Idea(
            project_id=p.id,
            number=2,
            title="Agent idea",
            created_at=t(12),
            created_by_user_id=bob.id,
            created_by_agent_id=h.agent_id,
        ),
    ]
    db.add_all(rows)
    db.commit()
    return {"ana": ana, "bob": bob, "out": out, "p": p, "pub": pub, "rows": rows, "agent": h}


def test_feed_mixed_stream(client, login, seeded, db):
    login(client, seeded["ana"])
    # a discussion (newest), a comment and a reaction and a figure on the result
    client.post("/api/projects/priv/threads", json={"title": "Chat", "body": "Hello @Bob"})
    result = seeded["rows"][1]
    db.add(
        Comment(
            project_id=seeded["p"].id,
            target_type="finding",
            target_id=result.id,
            body="Nice",
            **{"created_by_user_id": seeded["ana"].id},
        )
    )
    db.commit()
    # an old reaction row (reactions have no routes any more; old rows still show)
    from cairn.models import Reaction

    db.add(
        Reaction(
            project_id=seeded["p"].id,
            target_type="finding",
            target_id=result.id,
            kind="celebrate",
            user_id=seeded["ana"].id,
        )
    )
    db.commit()
    r = client.post(
        "/api/projects/priv/attachments",
        data={"target_type": "finding", "target_id": result.id, "caption": "Loss curve"},
        files={"file": ("loss.png", PNG, "image/png")},
    )
    assert r.status_code == 201, r.text

    r = client.get("/api/projects/priv/feed")
    assert r.status_code == 200, r.text
    feed = r.json()
    types = [i["type"] for i in feed["items"]]
    titles = [i["title"] for i in feed["items"]]
    assert types[0] == "thread"
    assert "Retracted" not in titles and "git commit" not in titles and "no why" not in titles
    assert "Old" not in titles
    assert set(types) == {
        "thread",
        "idea",
        "finding",
        "decision",
        "issue",
        "step",
        "suggestion",
        "board",
    }
    assert feed["next_cursor"] is None
    res = next(i for i in feed["items"] if i["type"] == "finding")
    assert res["comment_count"] == 1 and res["figure_count"] == 1
    assert res["figures"][0]["caption"] == "Loss curve"
    assert res["figures"][0]["url"].endswith("/download")
    assert res["reactions"][0]["kind"] == "celebrate" and res["reactions"][0]["mine"] is True
    assert res["url"] == f"/p/priv/results/{result.id}"
    agent_idea = next(i for i in feed["items"] if i["title"] == "#2 Agent idea")
    assert agent_idea["actor"]["agent"]["name"] == "claude-code"
    assert agent_idea["actor"]["user"]["name"] == "Bob"
    issue = next(i for i in feed["items"] if i["type"] == "issue")
    assert issue["badges"] == ["high"] and issue["snippet"] == ""
    idea = next(i for i in feed["items"] if i["title"] == "#1 Idea one")
    assert idea["snippet"] == "An idea"


def test_feed_filters_and_cursor(client, login, seeded):
    login(client, seeded["ana"])
    r = client.get("/api/projects/priv/feed", params={"types": "idea,finding"}).json()
    assert [i["title"] for i in r["items"]] == ["#2 Agent idea", "Result one", "#1 Idea one"]
    r = client.get("/api/projects/priv/feed", params={"actor_kind": "agent"}).json()
    assert [i["title"] for i in r["items"]] == ["#2 Agent idea"]
    r = client.get("/api/projects/priv/feed", params={"actor_kind": "person"}).json()
    assert "#2 Agent idea" not in [i["title"] for i in r["items"]]
    assert client.get("/api/projects/priv/feed", params={"types": "nope"}).status_code == 422
    assert client.get("/api/projects/priv/feed", params={"cursor": "%%%"}).status_code == 422

    # walk all pages with limit=3: no duplicates, nothing missing, newest first
    seen, cursor = [], None
    while True:
        params = {"limit": 3, **({"cursor": cursor} if cursor else {})}
        page = client.get("/api/projects/priv/feed", params=params).json()
        seen += [i["key"] for i in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    full = client.get("/api/projects/priv/feed", params={"limit": 100}).json()["items"]
    assert seen == [i["key"] for i in full] and len(seen) == len(set(seen)) == 8
    ts = [i["ts"] for i in full]
    assert ts == sorted(ts, reverse=True)


def test_feed_permissions(client, new_client, anon_client, login, seeded):
    assert anon_client.get("/api/projects/priv/feed").status_code == 404
    oc = login(new_client(), seeded["out"])
    assert oc.get("/api/projects/priv/feed").status_code == 404
    # public project: readable by anyone
    login(client, seeded["ana"])
    client.post("/api/projects/pub/threads", json={"title": "Open", "body": "Hi"})
    r = anon_client.get("/api/projects/pub/feed")
    assert r.status_code == 200 and r.json()["items"][0]["title"] == "#1 Open"
    assert oc.get("/api/projects/pub/feed").status_code == 200
    # agent token reads the feed
    h = seeded["agent"]
    assert anon_client.get("/api/projects/priv/feed", headers=h).status_code == 200


def test_feed_groups_routine_steps(client, login, make_user, make_project, make_agent_token, db):
    """Regression: the Home feed is not a log. Routine steps of agents and the CLI are grouped
    per actor and day; failed steps, steps written in the web app and fixes keep their card."""
    from cairn.models.core import Link

    ana = make_user("ana@example.org", "Ana")
    p = make_project(ana, "private", slug="g")
    h = make_agent_token(ana, agent_name="verifier-bot", kind="custom")
    me = {"created_by_user_id": ana.id}
    bot = {"created_by_user_id": ana.id, "created_by_agent_id": h.agent_id}
    base = dt.datetime(2026, 3, 2, 9, tzinfo=dt.UTC)
    t = lambda n: base + dt.timedelta(minutes=n)  # noqa: E731
    fix = Step(project_id=p.id, title="Fix mask", why="fix", source="mcp", created_at=t(9), **bot)
    rows = [
        Idea(project_id=p.id, number=1, title="Idea", created_at=t(0), **me),
        Step(project_id=p.id, title="old bot", why="w", source="mcp", created_at=t(-1440), **bot),
        Step(project_id=p.id, title="check 1", why="w", source="mcp", created_at=t(1), **bot),
        Step(project_id=p.id, title="check 2", why="w", source="mcp", created_at=t(2), **bot),
        Finding(project_id=p.id, title="Result", created_at=t(3), **me),
        Step(project_id=p.id, title="check 3", why="w", source="mcp", created_at=t(4), **bot),
        Step(
            project_id=p.id,
            title="crashed",
            why="w",
            status="failed",
            source="mcp",
            created_at=t(5),
            **bot,
        ),
        Step(project_id=p.id, title="echo hi", why="w", source="cli", created_at=t(6), **me),
        Step(project_id=p.id, title="Wrote by hand", why="w", source="web", created_at=t(7), **me),
        fix,
    ]
    db.add_all(rows)
    db.flush()
    issue = Issue(project_id=p.id, number=1, title="Bug", created_at=t(-2000), **me)
    db.add(issue)
    db.flush()
    db.add(
        Link(
            project_id=p.id,
            src_type="step",
            src_id=fix.id,
            rel="fixes",
            dst_type="issue",
            dst_id=issue.id,
            **me,
        )
    )
    db.commit()
    login(client, ana)

    feed = client.get("/api/projects/g/feed").json()["items"]
    steps = [i for i in feed if i["type"] == "step"]
    titles = [i["title"] for i in steps]
    # one card for the three routine bot steps of the day, own cards for the important ones
    assert titles == ["Fix mask", "Wrote by hand", "echo hi", "crashed", "3 steps", "old bot"]
    group = next(i for i in steps if i["group"])
    assert group["group"]["count"] == 3 and group["group"]["day"] == "2026-03-02"
    assert [s["title"] for s in group["group"]["steps"]] == ["check 3", "check 2", "check 1"]
    assert group["actor"]["agent"]["name"] == "verifier-bot"
    assert group["key"].startswith("step-group:") and group["url"] == "/p/g/steps?who=agent"
    assert group["snippet"] == "check 3 · check 2 · check 1"
    assert sum(1 for i in feed if i["type"] == "step") == 6  # not 8 cards
    assert next(i for i in steps if i["title"] == "echo hi")["group"] is None

    # walking the pages gives the same items, no duplicates
    seen, cursor = [], None
    while True:
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        page = client.get("/api/projects/g/feed", params=params).json()
        seen += [i["key"] for i in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert seen == [i["key"] for i in feed] and len(seen) == len(set(seen))

    # asking for steps (or group_steps=false) shows every step
    only_steps = client.get("/api/projects/g/feed", params={"types": "step"}).json()["items"]
    assert len(only_steps) == 8 and all(i["group"] is None for i in only_steps)
    flat = client.get("/api/projects/g/feed", params={"group_steps": "false"}).json()["items"]
    assert sum(1 for i in flat if i["type"] == "step") == 8
    grouped = client.get(
        "/api/projects/g/feed", params={"types": "step", "group_steps": "true"}
    ).json()["items"]
    assert [i["title"] for i in grouped] == titles
    # the agent filter keeps the group; the person filter does not show it
    agent = client.get("/api/projects/g/feed", params={"actor_kind": "agent"}).json()["items"]
    assert "3 steps" in [i["title"] for i in agent]
    person = client.get("/api/projects/g/feed", params={"actor_kind": "person"}).json()["items"]
    assert "3 steps" not in [i["title"] for i in person]
