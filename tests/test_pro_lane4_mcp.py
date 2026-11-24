"""Lane 4 MCP twins: similar_items, meeting_follow_up, mark_answer, check_doc_numbers and
freeze_doc_numbers give agents what the web forms and pages give people."""

from __future__ import annotations

import pytest

from cairn.mcp_server import CairnToolError, run_tool

P = "/api/projects/lab"


@pytest.fixture
def lab(db, new_client, make_user, make_project, add_member, login, make_agent_token):  # noqa: ANN001
    lena = make_user("lena@example.org", "Lena Novak")
    nina = make_user("nina@example.org", "Nina Roth")
    p = make_project(lena, slug="lab", name="Lab")
    add_member(p, nina, "commenter")
    full = make_agent_token(lena, ("read", "write"))
    log = make_agent_token(nina, ("read", "log"), agent_name="nina-agent")
    return {
        "p": p,
        "lena": login(new_client(), lena),
        "nina": login(new_client(), nina),
        "full": full.token,
        "log": log.token,
    }


def test_similar_items_tool(lab) -> None:  # noqa: ANN001
    c = lab["lena"]
    i = c.post(f"{P}/ideas", json={"title": "Use a focal loss for snow masks"}).json()
    c.patch(f"{P}/ideas/{i['number']}", json={"status": "rejected"})
    out = run_tool(
        "similar_items", lab["log"], project="lab", title="focal loss for the snow masks"
    )
    assert out["items"] and out["items"][0]["why"] == "Rejected idea"
    assert out["items"][0]["ref"] == f"idea:{i['id']}"
    assert "past 'no'" in out["hint"]
    out = run_tool("similar_items", lab["log"], project="lab", title="Write the related work")
    assert out["items"] == [] and out["hint"] == "Nothing close was found."


def test_meeting_follow_up_tool(lab) -> None:  # noqa: ANN001
    c = lab["lena"]
    m = c.post(
        f"{P}/meetings",
        json={
            "title": "Sync",
            "attendees": ["Lena"],
            "notes": "## Action items\n\n- [ ] Lena: fix the loader\n",
        },
    ).json()
    c.post(f"{P}/meetings/{m['id']}/extract")
    out = run_tool("meeting_follow_up", lab["log"], project="lab", of="last", title="Sync")
    assert out["previous"]["id"] == m["id"]
    assert out["open_tasks"] == ["task:1"]
    assert "## Open from last time" in out["notes"] and "Fix the loader" in out["notes"]
    out = run_tool("meeting_follow_up", lab["log"], project="lab", of="last", title="Other")
    assert out["previous"] is None
    with pytest.raises(CairnToolError):
        run_tool("meeting_follow_up", lab["log"], project="lab", of="meeting:nope")


def test_mark_answer_tool(lab) -> None:  # noqa: ANN001
    c = lab["lena"]
    ds = c.post(f"{P}/datasets", json={"name": "Snow"}).json()
    q = c.post(
        f"{P}/comments",
        json={"target_type": "dataset", "target_id": ds["id"], "body": "Which grid?"},
    ).json()
    a = (
        lab["nina"]
        .post(
            f"{P}/comments",
            json={
                "target_type": "dataset",
                "target_id": ds["id"],
                "body": "1 km",
                "parent_id": q["id"],
            },
        )
        .json()
    )
    # a log-only token cannot mark answers (it changes the state of others' threads)
    with pytest.raises(CairnToolError):
        run_tool("mark_answer", lab["log"], project="lab", reply=f"comment:{a['id']}")
    out = run_tool(
        "mark_answer", lab["full"], project="lab", reply=f"comment:{a['id']}", record_decision=True
    )
    assert out["thread_resolved"] is True
    assert out["decision"]["status"] == "proposed"  # an agent proposes, a person accepts
    # a discussion post
    t = c.post(
        f"{P}/threads", json={"title": "Which loss?", "body": "MSE or MAE?", "category": "question"}
    )
    assert t.status_code == 201, t.text
    th = t.json()
    r = lab["nina"].post(f"{P}/threads/{th['number']}/posts", json={"body": "MAE."})
    assert r.status_code == 201, r.text
    post = r.json()
    out = run_tool("mark_answer", lab["full"], project="lab", reply=f"post:{post['id']}")
    assert out["answer"] == f"post:{post['id']}" and out["decision"] is None


def test_doc_number_tools(lab) -> None:  # noqa: ANN001
    c = lab["lena"]
    c.post(f"{P}/runs", json={"name": "unet", "status": "done", "metrics": {"rmse": 0.8}})
    d = c.post(
        f"{P}/docs",
        json={"title": "Report", "body": "Best: [[run:unet#rmse]].\n\nOld score 0.93 RMSE.\n"},
    ).json()
    out = run_tool("check_doc_numbers", lab["log"], project="lab", doc=d["id"])
    assert out["live"] is True and [n["value"] for n in out["numbers"]] == ["0.93"]
    with pytest.raises(CairnToolError):
        run_tool("freeze_doc_numbers", lab["log"], project="lab", doc=d["id"])
    out = run_tool("freeze_doc_numbers", lab["full"], project="lab", doc=f"doc:{d['id']}")
    assert out["frozen"] == 1 and out["doc"]["version"] == 2
    body = c.get(f"{P}/docs/{d['id']}").json()["body"]
    assert body.startswith("Best: 0.8 ([[run:unet|unet]], ")
