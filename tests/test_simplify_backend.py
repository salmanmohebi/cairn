"""The simpler Cairn (one design, 8 + 4 rows): removed routes answer 404, notifications say
"result", the merged MCP tools work (add_comment with a quote, add_paper with suggest=true) and
an old tool name gets a clear hint."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.mcp_server import CairnToolError, run_tool
from cairn.models import Comment, Event, Notification, Suggestion

P = "/api/projects/lab"

REMOVED_GET = [
    "/overview",
    "/digest",
    "/story",
    "/story/chapters",
    "/boards",
    "/presentations",
    "/reactions?target_type=project&target_id=x",
    "/annotations",
    "/timeline/stages",
    "/activity",
    "/radar",
]
REMOVED_POST = [
    "/presence",
    "/meetings/parse",
    "/status/pins",
    "/status/hide",
    "/status/snapshot",
    "/presentations",
    "/boards",
    "/reactions",
    "/annotations",
    "/radar",
]


@pytest.fixture
def lab(client, make_user, make_project, add_member, login, new_client, make_agent_token):  # noqa: ANN001
    ana = make_user("ana@example.org", "Ana")
    tom = make_user("tom@example.org", "Tom")
    p = make_project(ana, slug="lab")
    add_member(p, tom, "editor")
    return {
        "p": p,
        "ana": ana,
        "tom": tom,
        "c": login(client, ana),
        "tom_c": login(new_client(), tom),
        "tok": make_agent_token(ana),
        "log": make_agent_token(ana, scopes=("read", "log"), agent_name="logger"),
    }


def test_removed_routes_answer_404(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    for path in REMOVED_GET:
        assert c.get(f"{P}{path}").status_code in (404, 405), path
    for path in REMOVED_POST:
        assert c.post(f"{P}{path}", json={}).status_code in (404, 405), path
    assert c.get("/api/follows").status_code in (404, 405)
    assert c.get("/api/me/calendar-feeds").status_code in (404, 405)
    # kept: the status summary, the log, the live stream, dataset lineage, follow toggles
    assert c.get(f"{P}/status").status_code == 200
    assert c.get(f"{P}/timeline").status_code == 200
    assert c.get(f"{P}/graph").status_code == 200
    assert c.get(f"{P}/follows").status_code == 200


def test_comment_notification_says_result(lab, db) -> None:  # noqa: ANN001
    """Bug 11: the bell said 'Commented on finding ...'."""
    c, tom_c = lab["c"], lab["tom_c"]
    f = c.post(f"{P}/findings", json={"title": "Masks help"}).json()
    r = tom_c.post(
        f"{P}/comments", json={"target_type": "finding", "target_id": f["id"], "body": "Nice"}
    )
    assert r.status_code == 201, r.text
    db.rollback()
    ev = db.scalar(select(Event).where(Event.kind == "comment.added"))
    assert ev.summary == 'Commented on result "Masks help"'
    note = db.scalar(select(Notification).where(Notification.user_id == lab["ana"].id))
    assert note is not None and note.event.summary.startswith("Commented on result")
    # the MCP tool says the same
    run_tool("add_comment", lab["tok"].token, project="lab", target=f"finding:{f['id']}", body="x")
    db.rollback()
    kinds = [e.summary for e in db.scalars(select(Event).where(Event.kind == "comment.added"))]
    assert kinds[-1] == 'Commented on result "Masks help"'


def test_add_comment_with_a_quote_is_a_margin_comment(lab, db) -> None:  # noqa: ANN001
    c = lab["c"]
    doc = c.post(f"{P}/docs", json={"title": "Plan", "body": "# Plan\n\nThe snow line moves."})
    tok = lab["tok"].token
    out = run_tool(
        "add_comment",
        tok,
        project="lab",
        target=f"doc:{doc.json()['id']}",
        body="Which line?",
        quote="snow line",
        client_key="q-1",
    )
    assert out["quote"] == "snow line"
    again = run_tool(
        "add_comment",
        tok,
        project="lab",
        target=f"doc:{doc.json()['id']}",
        body="Which line?",
        quote="snow line",
        client_key="q-1",
    )
    assert again["id"] == out["id"] and again["duplicate"] is True
    db.rollback()
    row = db.get(Comment, out["id"])
    assert row.anchor["quote"] == "snow line" and row.client_key == "q-1"
    with pytest.raises(CairnToolError, match="not in the text"):
        run_tool("add_comment", tok, project="lab", target="doc:Plan", body="x", quote="nope nope")
    with pytest.raises(CairnToolError, match="field is used with quote"):
        run_tool("add_comment", tok, project="lab", target="doc:Plan", body="x", field="context")


def test_add_paper_suggest_and_log_scope(lab, db) -> None:  # noqa: ANN001
    log = lab["log"].token
    with pytest.raises(CairnToolError, match="suggest=true"):
        run_tool("add_paper", log, project="lab", title="Deep Snow")
    out = run_tool(
        "add_paper", log, project="lab", title="Deep Snow", why="Same task", suggest=True
    )
    assert out["already_suggested"] is False
    db.rollback()
    s = db.get(Suggestion, out["suggestion"]["id"])
    assert s.status == "pending" and s.reason == "Same task" and s.source == "agent"
    # share_result with only a title is a draft (log scope: drafts only)
    res = run_tool("share_result", log, project="lab", title="Masks help")
    assert res["status"] == "draft"
    with pytest.raises(CairnToolError, match="draft"):
        run_tool("share_result", log, project="lab", title="x", status="published")


def test_removed_tool_names_get_a_hint(lab) -> None:  # noqa: ANN001
    tok = lab["tok"].token
    for name, hint in (
        ("log_finding", "use share_result"),
        ("get_project_state", 'briefing(detail="full")'),
        ("suggest_paper", "add_paper with suggest=true"),
        ("add_anchored_comment", "add_comment with quote"),
        ("react", "vote_idea"),
    ):
        with pytest.raises(CairnToolError, match="was removed") as e:
            run_tool(name, tok, project="lab")
        assert hint in str(e.value), name


def test_search_leaves_out_removed_types(lab, db) -> None:  # noqa: ANN001
    from cairn import search

    pid = lab["p"].id
    search.index_entity(db, pid, "note", "n1", "Glacier sticky note")
    search.index_entity(db, pid, "chapter", "c1", "Glacier chapter")
    search.index_entity(db, pid, "post", "p1", "Glacier reply")
    db.commit()
    hits, total = search.search(db, pid, "glacier")
    assert {h.entity_type for h in hits} == {"post"} and total == 1  # a reply stays findable
    hits, _ = search.search(db, pid, "glacier", entity_types=["note"])
    assert [h.entity_id for h in hits] == ["n1"]  # asked for by type: still there
