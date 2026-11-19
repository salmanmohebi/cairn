"""Module F: the MCP server at /mcp (tools, auth, permissions, resources, prompts).

Most tests post JSON-RPC `tools/call` requests to /mcp through the TestClient (the server is
stateless and answers with JSON). One test uses the real MCP Python client over the ASGI app.
"""

from __future__ import annotations

import base64
from typing import Any

import anyio
import httpx
import pytest
from sqlalchemy import select

from cairn.events import verify_chain
from cairn.models import (
    Board,
    Comment,
    DocVersion,
    Event,
    Issue,
    Link,
    Location,
    Notification,
    Step,
    Task,
)

MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}

SPEC_TOOLS = """list_projects get_project_state search get_entity read_log log_step start_step
finish_step report_issue update_issue annotate add_comment create_task update_task claim_task
record_decision register_run add_pointer add_dataset log_finding add_link impact search_papers
add_paper suggest_paper add_paper_note read_doc append_to_doc create_meeting_notes get_feed
propose_idea update_idea vote_idea critique_idea list_ideas add_board_note list_board start_thread
reply_thread share_result react follow get_notifications""".split()

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64).decode()


class ToolFailed(Exception):
    pass


def rpc(client, headers: dict[str, str], method: str, params: dict[str, Any] | None = None):
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers={**MCP_HEADERS, **headers},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert "error" not in body, body
    return body["result"]


def call(client, headers: dict[str, str], tool: str, **args: Any) -> dict[str, Any]:
    res = rpc(client, headers, "tools/call", {"name": tool, "arguments": args})
    if res["isError"]:
        raise ToolFailed(res["content"][0]["text"])
    return res["structuredContent"]


@pytest.fixture
def env(client, make_user, make_project, make_agent_token):
    """Ann owns private project "lab" and has a claude-code agent token."""
    ann = make_user("ann@example.org", "Ann")
    project = make_project(ann, slug="lab", name="Lab")
    tok = make_agent_token(ann)

    class Env:
        pass

    e = Env()
    e.client, e.ann, e.project, e.tok = client, ann, project, tok
    e.call = lambda tool, **kw: call(client, tok, tool, **kw)
    return e


def agent_events(db, project_id: str, agent_id: str) -> list[Event]:
    db.rollback()  # end the old read snapshot, see the rows the server committed
    return list(
        db.scalars(
            select(Event).where(Event.project_id == project_id, Event.actor_agent_id == agent_id)
        )
    )


# --------------------------------------------------------------------------- auth & discovery


def test_missing_bad_and_revoked_tokens_get_401(
    client, make_user, make_user_token, make_agent_token, db
):
    r = client.post(
        "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=MCP_HEADERS
    )
    assert r.status_code == 401
    assert "Missing API token" in r.json()["detail"]
    assert r.headers["www-authenticate"].startswith("Bearer")
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={**MCP_HEADERS, "Authorization": "Bearer cairn_nope"},
    )
    assert r.status_code == 401
    user = make_user("u@example.org")
    personal = make_user_token(user)  # final round (A9): only agent tokens work on /mcp
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={**MCP_HEADERS, **personal},
    )
    assert r.status_code == 401 and "agent token" in r.json()["detail"]
    tok = make_agent_token(user)
    assert call(client, tok, "ping")["ok"] is True
    from cairn.models import ApiToken

    row = db.scalar(select(ApiToken).where(ApiToken.agent_id == tok.agent_id))
    from cairn.db import utcnow

    row.revoked_at = utcnow()
    db.commit()
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={**MCP_HEADERS, **tok},
    )
    assert r.status_code == 401


def test_all_spec_tools_resource_and_prompt_are_listed(env):
    tools = {t["name"]: t for t in rpc(env.client, env.tok, "tools/list")["tools"]}
    missing = [t for t in SPEC_TOOLS if t not in tools]
    assert not missing, missing
    for name in SPEC_TOOLS:
        assert tools[name]["description"].strip(), name
        assert "db" not in tools[name]["inputSchema"].get("properties", {})
        assert "actor" not in tools[name]["inputSchema"].get("properties", {})
    assert tools["get_project_state"]["annotations"]["readOnlyHint"] is True
    assert tools["log_step"]["annotations"]["readOnlyHint"] is False
    assert "why" in tools["log_step"]["inputSchema"]["required"]

    resources = rpc(env.client, env.tok, "resources/list")["resources"]
    assert any(r["uri"] == "cairn://guide" for r in resources)
    guide = rpc(env.client, env.tok, "resources/read", {"uri": "cairn://guide"})
    assert "why" in guide["contents"][0]["text"].lower()
    prompts = rpc(env.client, env.tok, "prompts/list")["prompts"]
    assert any(p["name"] == "log-my-work" for p in prompts)
    msg = rpc(
        env.client, env.tok, "prompts/get", {"name": "log-my-work", "arguments": {"project": "lab"}}
    )
    assert 'project "lab"' in msg["messages"][0]["content"]["text"]


def test_whoami_and_list_projects(env, make_project, make_user):
    me = env.call("whoami")
    assert me["display"] == "claude-code (for Ann)"
    assert me["scopes"] == ["read", "write"]
    other = make_user("bob@example.org", "Bob")
    make_project(other, visibility="public", slug="open-proj")
    make_project(other, slug="bob-secret")
    slugs = [p["slug"] for p in env.call("list_projects")["items"]]
    assert slugs == ["lab"]
    items = {p["slug"]: p for p in env.call("list_projects", include_public=True)["items"]}
    assert set(items) == {"lab", "open-proj"}
    assert items["lab"]["role"] == "owner" and items["lab"]["can_write"] is True
    assert items["open-proj"]["role"] is None and items["open-proj"]["can_write"] is False


def test_with_the_mcp_python_client(app, make_user, make_project, make_agent_token):
    """Initialize, list tools, call a tool, read the guide - with the real MCP client."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    ann = make_user("ann@example.org", "Ann")
    make_project(ann, slug="lab")
    tok = make_agent_token(ann)
    out: dict[str, Any] = {}

    async def main() -> None:
        with anyio.fail_after(30):
            await session_flow()

    async def session_flow() -> None:
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver", headers=tok
            ) as hc:
                async with streamable_http_client("http://testserver/mcp", http_client=hc) as (
                    read,
                    write,
                    _,
                ):
                    async with ClientSession(read, write) as session:
                        init = await session.initialize()
                        out["server"] = init.serverInfo.name
                        out["tools"] = [t.name for t in (await session.list_tools()).tools]
                        res = await session.call_tool(
                            "log_step",
                            {"project": "lab", "title": "Try MCP", "why": "check the client"},
                        )
                        out["step"] = res.structuredContent
                        guide = await session.read_resource("cairn://guide")
                        out["guide"] = guide.contents[0].text

    anyio.run(main)
    assert out["server"] == "cairn"
    assert "log_step" in out["tools"]
    assert out["step"]["type"] == "step" and out["step"]["title"] == "Try MCP"
    assert out["guide"].startswith("# How to work in Cairn")


# --------------------------------------------------------------------------- trace: data, steps, runs, issues


def test_trace_flow_records_agent_events_links_and_search(env, db):
    pid = env.project.id
    db.add(Location(project_id=pid, name="cluster-store", kind="hpc", root="/store/x"))
    db.commit()

    ds = env.call(
        "add_dataset",
        project="lab",
        name="ERA5 hourly",
        description="Reanalysis temperature fields",
        card={"variables": ["t2m"]},
    )
    assert ds["ref"] == "dataset:era5-hourly"
    ptr = env.call(
        "add_pointer",
        project="lab",
        owner="dataset:era5-hourly",
        path="era5/t2m.zarr",
        kind="zarr",
        location="cluster-store",
    )
    assert ptr["owner"] == f"dataset:{ds['id']}"
    with pytest.raises(ToolFailed, match="Unknown location"):
        env.call(
            "add_pointer", project="lab", owner="dataset:era5-hourly", path="x", location="nope"
        )

    derived = env.call("add_dataset", project="lab", name="ERA5 1km", role="derived")
    step = env.call(
        "log_step",
        project="lab",
        title="Regrid ERA5 to 1 km",
        why="The model needs 1 km inputs",
        how="bilinear, see [[dataset:era5-hourly]]",
        stage="data",
        inputs=["dataset:era5-hourly"],
        outputs=[f"dataset:{derived['slug']}"],
        command="python regrid.py",
        git_commit="abc123",
    )
    assert step["inputs"] == [f"dataset:{ds['id']}"]
    with pytest.raises(ToolFailed, match="Bad ref"):
        env.call("log_step", project="lab", title="x", why="y", inputs=["era5"])
    with pytest.raises(ToolFailed, match="Not found"):
        env.call("log_step", project="lab", title="x", why="y", inputs=["dataset:missing"])

    started = env.call(
        "start_step", project="lab", title="Train baseline", why="Need a reference", stage="train"
    )
    assert started["status"] == "running"
    run = env.call(
        "register_run",
        project="lab",
        name="baseline-1",
        intent="Reference model for later comparisons",
        config={"lr": 0.001},
        inputs=[f"dataset:{derived['slug']}"],
    )
    assert run["created"] is True
    run2 = env.call(
        "register_run", project="lab", name="baseline-1", status="done", metrics={"rmse": 1.2}
    )
    assert run2["created"] is False and run2["id"] == run["id"] and run2["metrics"] == {"rmse": 1.2}
    with pytest.raises(ToolFailed, match="intent"):
        env.call("register_run", project="lab", name="new-run")
    finished = env.call(
        "finish_step",
        project="lab",
        step=started["id"],
        status="done",
        outputs=[f"run:{run['id']}"],
        how="Converged after 10 epochs",
    )
    assert finished["status"] == "done"

    issue = env.call(
        "report_issue",
        project="lab",
        title="Wrong units in t2m",
        body="Kelvin, not Celsius",
        severity="high",
        affects=["dataset:era5-hourly"],
    )
    assert issue["ref"] == "issue:1" and issue["number"] == 1
    imp = env.call("impact", project="lab", ref="issue:1")
    impacted = {(i["type"], i["id"]) for i in imp["items"]}
    assert ("dataset", ds["id"]) in impacted
    assert ("step", step["id"]) in impacted
    assert ("dataset", derived["id"]) in impacted
    assert ("run", run["id"]) in impacted

    fix = env.call(
        "log_step", project="lab", title="Convert to Celsius", why="Fix issue 1", fixes=["issue:1"]
    )
    upd = env.call(
        "update_issue",
        project="lab",
        issue="1",
        status="fixed",
        fixed_by=[f"step:{fix['id']}"],
        note="Done",
    )
    assert upd["status"] == "fixed"
    with pytest.raises(ToolFailed, match="Nothing to change"):
        env.call("update_issue", project="lab", issue="1")

    ann = env.call(
        "annotate",
        project="lab",
        target="dataset:era5-hourly",
        body="Bad values in Jan 2020",
        label="glitch",
        selector={"time": ["2020-01-01", "2020-02-01"]},
    )
    assert ann["type"] == "annotation"
    link = env.call(
        "add_link", project="lab", src=f"run:{run['id']}", rel="relates", dst="issue:1", note="seen"
    )
    assert link["rel"] == "relates"

    ent = env.call("get_entity", project="lab", ref="dataset:era5-hourly")
    assert ent["fields"]["card"] == {"variables": ["t2m"]}
    incoming = {(lk["rel"], lk["from"]["type"]) for lk in ent["links"]["incoming"]}
    assert ("derived_from", "step") in incoming and ("affects", "issue") in incoming
    assert ("mentions", "step") in incoming  # the [[dataset:era5-hourly]] wikilink

    log = env.call("read_log", project="lab", kinds=["issue."])
    assert [e["kind"] for e in log["items"]] == ["issue.resolved", "issue.opened"]
    steps = env.call("read_log", project="lab", what="steps", stage="data")
    assert [s["title"] for s in steps["items"]] == ["Regrid ERA5 to 1 km"]
    assert env.call("read_log", project="lab", what="steps", mine=True)["total"] == 3
    assert env.call("read_log", project="lab", actor_kind="user")["total"] == 1  # project.created
    about = env.call("read_log", project="lab", entity="issue:1")
    assert {e["kind"] for e in about["items"]} == {"issue.opened", "issue.resolved"}

    hits = env.call("search", project="lab", query="regrid")
    assert any(h["type"] == "step" and h["id"] == step["id"] for h in hits["items"])
    assert env.call("search", query="celsius")["total"] >= 1  # all my projects

    # every write was recorded with the agent as actor, and the chain is intact
    events = agent_events(db, pid, env.tok.agent_id)
    kinds = {e.kind for e in events}
    assert {
        "dataset.created",
        "pointer.added",
        "step.logged",
        "step.started",
        "step.finished",
        "run.registered",
        "run.updated",
        "issue.opened",
        "issue.resolved",
        "annotation.added",
        "link.added",
    } <= kinds
    assert all(e.actor_user_id == env.ann.id for e in events)
    db.rollback()
    row = db.get(Step, step["id"])
    assert row.source == "mcp" and row.created_by_agent_id == env.tok.agent_id
    assert verify_chain(db, pid)["ok"]
    db.rollback()
    fixes = db.scalars(select(Link).where(Link.rel == "fixes", Link.dst_id == issue["id"])).all()
    assert len(fixes) == 1  # the step that fixes it (log_step + update_issue are idempotent)


# --------------------------------------------------------------------------- work


def test_tasks_decisions_meetings_and_project_state(env, db):
    t = env.call("create_task", project="lab", title="Rerun baseline", priority="high")
    assert t["ref"] == "task:1" and t["status"] == "todo"
    moved = env.call("update_task", project="lab", task="1", status="review")
    assert moved["status"] == "review" and moved["changes"]["status"] == {
        "from": "todo",
        "to": "review",
    }
    t2 = env.call("create_task", project="lab", title="Write methods", status="backlog")
    claimed = env.call("claim_task", project="lab", task=f"task:{t2['number']}")
    assert claimed["status"] == "doing"
    db.rollback()
    row = db.get(Task, t2["id"])
    assert row.assignee_agent_id == env.tok.agent_id and row.assignee_user_id == env.ann.id

    d1 = env.call(
        "record_decision", project="lab", title="Use 25 km grid", decision="25 km everywhere"
    )
    d2 = env.call(
        "record_decision",
        project="lab",
        title="Use 1 km grid",
        decision="1 km for all runs",
        context="Users need detail",
        supersedes=str(d1["number"]),
    )
    assert d2["ref"] == "decision:2"
    old = env.call("get_entity", project="lab", ref="decision:1")
    assert old["status"] == "superseded" and old["fields"]["superseded_by_id"] == d2["id"]

    mtg = env.call(
        "create_meeting_notes",
        project="lab",
        title="Weekly",
        notes="We talked about the grid.",
        date="2026-05-04",
        attendees=["Ann", "Bob"],
        action_items=["Ann: check units"],
        decisions=["Freeze the data split"],
    )
    assert len(mtg["tasks"]) == 1 and len(mtg["decisions"]) == 1
    db.rollback()
    task_row = db.get(Task, mtg["tasks"][0]["id"])
    assert task_row.source_meeting_id == mtg["id"]

    state = env.call("get_project_state", project="lab")
    assert state["project"]["your_role"] == "owner"
    assert state["tasks_by_status"]["doing"] == 1 and state["tasks_by_status"]["todo"] == 1
    assert [x["number"] for x in state["your_tasks"]] == [t2["number"]]
    assert [x["number"] for x in state["recent_decisions"]][:1] == [3]
    kinds = {e.kind for e in agent_events(db, env.project.id, env.tok.agent_id)}
    assert {
        "task.created",
        "task.moved",
        "task.assigned",
        "decision.created",
        "decision.superseded",
        "meeting.created",
    } <= kinds


def test_docs_append_versions_and_wikilinks(env, db):
    created = env.call(
        "append_to_doc", project="lab", doc="Methods", text="First part.", create=True
    )
    assert created["version"] == 1 and created["slug"] == "methods"
    with pytest.raises(ToolFailed, match="create=true"):
        env.call("append_to_doc", project="lab", doc="Nope", text="x")
    env.call("create_task", project="lab", title="T")
    v2 = env.call(
        "append_to_doc",
        project="lab",
        doc="methods",
        text="See [[task:1]].",
        heading="Results",
        base_version=1,
    )
    assert v2["version"] == 2
    with pytest.raises(ToolFailed, match="changed"):
        env.call("append_to_doc", project="lab", doc="Methods", text="late", base_version=1)
    doc = env.call("read_doc", project="lab", doc="Methods")
    assert doc["body"].startswith("First part.") and "## Results" in doc["body"]
    db.rollback()
    assert db.scalars(select(DocVersion).where(DocVersion.doc_id == doc["id"])).all()
    ents = env.call("get_entity", project="lab", ref="task:1")
    assert any(lk["rel"] == "mentions" for lk in ents["links"]["incoming"])


# --------------------------------------------------------------------------- think


def test_ideas_votes_critique_and_boards(env, db, make_user, add_member, make_agent_token):
    idea = env.call(
        "propose_idea",
        project="lab",
        title="Use snow masks as input",
        body="Add the MODIS snow mask as a channel",
        hypothesis="It lowers RMSE in spring",
        effort="m",
        tags=["inputs"],
    )
    assert idea["ref"] == "idea:1" and idea["status"] == "raw"
    sub = env.call("propose_idea", project="lab", title="Sub", body="Smaller part", parent="1")
    assert sub["number"] == 2

    voted = env.call("vote_idea", project="lab", idea="1", value=1)
    assert voted["score"] == 1 and voted["your_vote"] == 1
    bob = make_user("bob@example.org", "Bob")
    add_member(env.project, bob, "viewer")
    bob_tok = make_agent_token(bob, agent_name="codex", kind="codex")
    assert call(env.client, bob_tok, "vote_idea", project="lab", idea="1", value=-1)["score"] == 0
    assert env.call("vote_idea", project="lab", idea="1", value=0)["score"] == -1

    upd = env.call("update_idea", project="lab", idea="1", status="discussing", add_tags=["spring"])
    assert upd["status"] == "discussing" and upd["tags"] == ["inputs", "spring"]

    crit = env.call(
        "critique_idea",
        project="lab",
        idea="1",
        summary="Good idea, but check cloud cover.",
        strengths=["cheap"],
        risks=["clouds"],
        verdict="promising",
    )
    db.rollback()
    c = db.get(Comment, crit["id"])
    assert c.target_type == "idea" and "### Critique: Promising" in c.body and "- clouds" in c.body

    ideas = env.call("list_ideas", project="lab", tag="spring")
    assert [i["number"] for i in ideas["items"]] == [1]
    assert env.call("list_ideas", project="lab", sort="new")["items"][0]["number"] == 2

    board = Board(project_id=env.project.id, title="Next steps", prompt="What next?")
    db.add(board)
    db.commit()
    n1 = env.call(
        "add_board_note", project="lab", board="Next steps", text="More data", cluster="data"
    )
    env.call("add_board_note", project="lab", board=board.id, text="Bigger model", color="blue")
    assert n1["type"] == "note"
    boards = env.call("list_board", project="lab")
    assert boards["items"][0]["notes"] == 2
    detail = env.call("list_board", project="lab", board="next steps")
    assert {n["text"] for n in detail["notes"]} == {"More data", "Bigger model"}
    board.status = "closed"
    db.commit()
    with pytest.raises(ToolFailed, match="closed"):
        env.call("add_board_note", project="lab", board=board.id, text="late")
    kinds = {e.kind for e in agent_events(db, env.project.id, env.tok.agent_id)}
    assert {"idea.created", "idea.voted", "idea.updated", "comment.added", "note.added"} <= kinds


def test_literature_tools(env, db):
    paper = env.call(
        "add_paper",
        project="lab",
        title="Deep Downscaling",
        arxiv_id="arXiv:2401.01234v2",
        authors=["A. Author"],
        tags=["downscaling"],
        why="Same task",
    )
    assert paper["arxiv_id"] == "2401.01234" and paper["already_in_library"] is False
    again = env.call(
        "add_paper", project="lab", title="Other title", url="https://arxiv.org/abs/2401.01234"
    )
    assert again["already_in_library"] is True and again["id"] == paper["id"]

    sug = env.call(
        "suggest_paper", project="lab", title="Snow Mapping Survey", reason="Background on masks"
    )
    assert sug["already_suggested"] is False
    assert env.call("suggest_paper", project="lab", title="snow mapping survey", reason="x")[
        "already_suggested"
    ]
    assert env.call("suggest_paper", project="lab", title="Deep Downscaling", reason="x")[
        "already_in_library"
    ]
    with pytest.raises(ToolFailed, match="reason"):
        env.call("suggest_paper", project="lab", title="New", reason=" ")

    found = env.call("search_papers", project="lab", query="downscaling", include_suggestions=True)
    assert [p["id"] for p in found["items"]] == [paper["id"]]
    assert env.call("search_papers", project="lab", query="Author")["total"] == 1
    snow = env.call("search_papers", project="lab", query="snow", include_suggestions=True)
    assert snow["total"] == 0 and len(snow["suggestions"]) == 1

    noted = env.call(
        "add_paper_note", project="lab", paper="2401.01234", note="Uses a U-Net.", status="read"
    )
    assert noted["status"] == "read"
    full = env.call("get_entity", project="lab", ref=f"paper:{paper['id']}")
    notes = full["text"]["notes"]  # final round (A10): texts come wrapped with their author
    assert "Uses a U-Net." in notes["text"] and "claude-code (for Ann)" in notes["text"]
    assert notes["author_kind"] in ("user", "agent")
    with pytest.raises(ToolFailed, match="No paper"):
        env.call("add_paper_note", project="lab", paper="missing", note="x")
    kinds = {e.kind for e in agent_events(db, env.project.id, env.tok.agent_id)}
    assert {"paper.added", "paper.suggested", "paper.updated"} <= kinds


# --------------------------------------------------------------------------- share & talk


def test_results_threads_feed_reactions_follows_notifications(env, db, settings):
    run = env.call("register_run", project="lab", name="r1", intent="test")
    idea = env.call("propose_idea", project="lab", title="An idea", body="text")
    res = env.call(
        "share_result",
        project="lab",
        title="Model B beats A",
        body="RMSE 1.1 vs 1.3 on [[run:" + run["id"] + "]]",
        evidence=[f"run:{run['id']}", "idea:1"],
        figures=[{"filename": "rmse.png", "data_base64": PNG, "caption": "RMSE"}],
    )
    assert res["type"] == "finding" and res["figures"][0]["filename"] == "rmse.png"
    with pytest.raises(ToolFailed, match="base64"):
        env.call(
            "share_result",
            project="lab",
            title="x",
            body="y",
            figures=[{"filename": "a.png", "data_base64": "%%%"}],
        )
    with pytest.raises(ToolFailed, match="not allowed"):
        env.call(
            "share_result",
            project="lab",
            title="x",
            body="y",
            figures=[{"filename": "a.exe", "data_base64": PNG}],
        )
    fnd = env.call("log_finding", project="lab", title="Small claim", evidence=[f"run:{run['id']}"])
    assert fnd["status"] == "draft"

    th = env.call(
        "start_thread",
        project="lab",
        title="Is B really better?",
        body="Check the test split",
        category="question",
        about="idea:1",
    )
    assert th["ref"] == "thread:1"
    rep = env.call("reply_thread", project="lab", thread="1", body="Yes, I checked.")
    assert rep["type"] == "post"
    with pytest.raises(ToolFailed, match="not a post"):
        env.call("reply_thread", project="lab", thread="1", body="x", parent_post_id="nope")
    com = env.call("add_comment", project="lab", target=f"finding:{res['id']}", body="Nice!")
    reply = env.call(
        "add_comment", project="lab", target=f"finding:{res['id']}", body="+1", parent_id=com["id"]
    )
    assert reply["target"] == f"finding:{res['id']}"

    r1 = env.call("react", project="lab", target=f"finding:{res['id']}", kind="celebrate")
    assert r1["added"] is True and r1["counts"] == {"celebrate": 1}
    r2 = env.call("react", project="lab", target=f"finding:{res['id']}", kind="celebrate")
    assert r2["added"] is False and r2["counts"] == {}
    env.call("react", project="lab", target="idea:1", kind="like")

    f1 = env.call("follow", project="lab", target="idea:1")
    assert f1["following"] is True and f1["followers"] == 1
    assert env.call("follow", project="lab", target="idea:1")["followers"] == 1  # idempotent
    assert env.call("follow", project="lab", on=False)["followers"] == 0
    assert env.call("follow", project="lab")["target"] == "project:lab"

    feed = env.call("get_feed", project="lab")
    types = [i["type"] for i in feed["items"]]
    assert {"finding", "thread", "idea"} <= set(types)
    by_id = {i["id"]: i for i in feed["items"]}
    assert by_id[res["id"]]["comments"] == 2
    assert by_id[idea["id"]]["reactions"] == 1
    assert by_id[th["id"]]["comments"] == 1  # one reply after the first post
    only = env.call("get_feed", project="lab", types=["discussion"])
    assert [i["type"] for i in only["items"]] == ["thread"]

    # notifications are created by module J; add one by hand to test reading them
    db.rollback()
    ev = db.scalar(select(Event).where(Event.kind == "thread.created"))
    db.add(
        Notification(
            user_id=env.ann.id, project_id=env.project.id, event_id=ev.id, reason="mention"
        )
    )
    db.commit()
    notes = env.call("get_notifications")
    assert notes["unread"] == 1 and notes["items"][0]["reason"] == "mention"
    assert notes["items"][0]["url"].endswith("/p/lab/discussions/1")
    marked = env.call("get_notifications", mark_read=True)
    assert marked["unread"] == 0
    assert env.call("get_notifications")["items"] == []
    assert len(env.call("get_notifications", unread_only=False, project="lab")["items"]) == 1

    kinds = {e.kind for e in agent_events(db, env.project.id, env.tok.agent_id)}
    assert {
        "finding.created",
        "attachment.added",
        "thread.created",
        "post.added",
        "comment.added",
        "reaction.added",
        "reaction.removed",
    } <= kinds


# --------------------------------------------------------------------------- permissions


WRITE_CALLS: list[tuple[str, dict[str, Any]]] = [
    ("log_step", {"title": "x", "why": "y"}),
    ("start_step", {"title": "x", "why": "y"}),
    ("report_issue", {"title": "x"}),
    ("create_task", {"title": "x"}),
    ("record_decision", {"title": "x", "decision": "y"}),
    ("register_run", {"name": "x", "intent": "y"}),
    ("add_dataset", {"name": "x"}),
    ("log_finding", {"title": "x"}),
    ("share_result", {"title": "x", "body": "y"}),
    ("add_paper", {"title": "x"}),
    ("suggest_paper", {"title": "x", "reason": "y"}),
    ("append_to_doc", {"doc": "x", "text": "y", "create": True}),
    ("create_meeting_notes", {"title": "x", "notes": "y"}),
    ("propose_idea", {"title": "x", "body": "y"}),
    ("start_thread", {"title": "x", "body": "y"}),
]


def test_read_only_token_can_read_but_not_write(env, make_agent_token, db):
    env.call("create_task", project="lab", title="T")
    env.call("propose_idea", project="lab", title="I", body="b")
    ro = make_agent_token(env.ann, scopes=("read",), agent_name="reader", kind="custom")
    assert call(env.client, ro, "get_project_state", project="lab")["project"]["slug"] == "lab"
    assert call(env.client, ro, "whoami")["can_write"] is False
    for tool, args in WRITE_CALLS:
        with pytest.raises(ToolFailed, match="read-only"):
            call(env.client, ro, tool, project="lab", **args)
    for tool, args in [
        ("claim_task", {"task": "1"}),
        ("vote_idea", {"idea": "1"}),
        ("react", {"target": "idea:1"}),
        ("follow", {}),
    ]:
        with pytest.raises(ToolFailed, match="read-only"):
            call(env.client, ro, tool, project="lab", **args)
    assert not agent_events(db, env.project.id, ro.agent_id)


def test_private_project_is_invisible_to_outsiders(env, make_user, make_agent_token):
    env.call("log_step", project="lab", title="Secret step", why="secret reasons")
    eve = make_user("eve@example.org", "Eve")
    tok = make_agent_token(eve)
    assert call(env.client, tok, "list_projects", include_public=True)["items"] == []
    for tool, args in [
        ("get_project_state", {}),
        ("read_log", {}),
        ("get_feed", {}),
        ("list_ideas", {}),
        ("search", {"query": "secret"}),
        ("log_step", {"title": "x", "why": "y"}),
        ("react", {"target": "idea:1"}),
        ("follow", {}),
    ]:
        with pytest.raises(ToolFailed, match="Project not found"):
            call(env.client, tok, tool, project="lab", **args)
    assert call(env.client, tok, "search", query="secret")["total"] == 0


def test_viewer_can_read_react_and_vote_but_not_edit(env, make_user, add_member, make_agent_token):
    env.call("propose_idea", project="lab", title="I", body="b")
    vic = make_user("vic@example.org", "Vic")
    add_member(env.project, vic, "viewer")
    tok = make_agent_token(vic)
    assert call(env.client, tok, "list_ideas", project="lab")["total"] == 1
    with pytest.raises(ToolFailed, match="editor role"):
        call(env.client, tok, "log_step", project="lab", title="x", why="y")
    assert call(env.client, tok, "react", project="lab", target="idea:1")["added"] is True
    assert call(env.client, tok, "vote_idea", project="lab", idea="1")["score"] == 1


def test_public_project_readable_by_outsider_agent_not_writable(
    client, make_user, make_project, make_agent_token
):
    owner = make_user("own@example.org", "Own")
    make_project(owner, visibility="public", slug="open")
    own_tok = make_agent_token(owner)
    call(client, own_tok, "propose_idea", project="open", title="Open idea", body="b")
    stranger = make_user("str@example.org", "Str")
    tok = make_agent_token(stranger)
    state = call(client, tok, "get_project_state", project="open")
    assert state["project"]["your_role"] is None
    assert call(client, tok, "list_ideas", project="open")["total"] == 1
    assert call(client, tok, "search", project="open", query="open")["total"] >= 1
    assert (
        call(client, tok, "follow", project="open")["following"] is True
    )  # follow needs read only
    with pytest.raises(ToolFailed, match="editor role"):
        call(client, tok, "log_step", project="open", title="x", why="y")
    with pytest.raises(ToolFailed, match="members"):
        call(client, tok, "react", project="open", target="idea:1")
    with pytest.raises(ToolFailed, match="members"):
        call(client, tok, "vote_idea", project="open", idea="1")


def test_personal_token_acts_as_user_without_agent(env, make_user_token, db):
    """A personal token is refused on /mcp (final round, A9); in-process tool calls (tests,
    scripts) still act as the person without an agent."""
    from cairn.mcp_server import run_tool

    tok = make_user_token(env.ann)
    out = run_tool("report_issue", tok.token, project="lab", title="Seen by hand")
    db.rollback()
    row = db.get(Issue, out["id"])
    assert row.created_by_user_id == env.ann.id and row.created_by_agent_id is None
    assert run_tool("whoami", tok.token)["agent"] is None
    r = env.client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={**MCP_HEADERS, **tok},
    )
    assert r.status_code == 401


def test_mcp_writes_notify_mentions_and_replies(env, db, make_user, add_member):
    """Regression: @mentions in MCP comments, results, issues, ideas, steps, decisions, tasks and
    doc appends notify members, and a reply via parent_id notifies the parent's author."""
    lena = make_user("lena@example.org", "Lena Novak")
    tom = make_user("tom@example.org", "Tom Berger")
    add_member(env.project, lena, "editor")
    add_member(env.project, tom, "editor")
    task = env.call("create_task", project="lab", title="Prep tiles")
    ref = f"task:{task['id']}"

    def mentions_of(user) -> int:
        db.rollback()
        return len(
            db.scalars(
                select(Notification).where(
                    Notification.user_id == user.id, Notification.reason == "mention"
                )
            ).all()
        )

    env.call("add_comment", project="lab", target=ref, body="Hi @Lena Novak see this")
    assert mentions_of(lena) == 1
    env.call("share_result", project="lab", title="RMSE down", body="cc @Lena Novak")
    assert mentions_of(lena) == 2
    env.call("report_issue", project="lab", title="Bad mask", body="@Tom Berger please look")
    assert mentions_of(tom) == 1
    env.call("propose_idea", project="lab", title="Use DEM", body="@tom what do you think?")
    assert mentions_of(tom) == 2
    env.call("log_step", project="lab", title="Regrid", why="asked by @Tom Berger")
    assert mentions_of(tom) == 3
    env.call("record_decision", project="lab", title="Use 1 km", decision="ok @Tom Berger")
    assert mentions_of(tom) == 4
    env.call("log_finding", project="lab", title="Found", body="@Tom Berger")
    assert mentions_of(tom) == 5
    env.call("append_to_doc", project="lab", doc="Notes", text="start", create=True)
    env.call("append_to_doc", project="lab", doc="Notes", text="ping @Lena Novak")
    assert mentions_of(lena) == 3
    long_body = "x" * 3000 + " @Lena Novak"
    env.call("add_comment", project="lab", target=ref, body=long_body)
    assert mentions_of(lena) == 4

    # a reply via parent_id notifies the author of the parent comment
    tom_comment = Comment(
        project_id=env.project.id,
        target_type="task",
        target_id=task["id"],
        body="question",
        created_by_user_id=tom.id,
    )
    db.add(tom_comment)
    db.commit()
    env.call("add_comment", project="lab", target=ref, body="answer", parent_id=tom_comment.id)
    db.rollback()
    replies = db.scalars(
        select(Notification).where(Notification.user_id == tom.id, Notification.reason == "reply")
    ).all()
    assert len(replies) == 1
