"""Module N (SPEC-V2 N): document view backend: Markdown anchors (find a rendered quote in the
source, after edits), presence heartbeats (20 s TTL, in memory), and the MCP tools
list_comments, add_anchored_comment, suggest_edit, resolve_comment."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.api import presence
from cairn.api.comments import anchor_for_quote, heading_path_at, locate_quote, plain_text
from cairn.mcp_server import CairnToolError, run_tool
from cairn.models import Event
from cairn.models.core import Project
from cairn.models.docs import Comment, Doc
from cairn.models.vault import VaultFile

MD = """# Plan

The **snow line** moves up by [about 40 m](http://x.org) per decade.

## Results

- first item with snow line
- [x] done task here

The snow line moves up again.
"""


# --------------------------------------------------------------------------- anchors


def _span(md: str, anchor: dict) -> str | None:
    pos = locate_quote(md, anchor)
    return md[pos[0] : pos[1]] if pos else None


def test_locate_quote_across_markup_and_blocks():
    assert _span(MD, {"quote": "about 40"}) == "about 40"
    # a quote that crosses bold and a link takes the whole markup in
    assert (
        _span(MD, {"quote": "snow line moves up by about 40 m per"})
        == "**snow line** moves up by [about 40 m](http://x.org) per"
    )
    # a cut link is taken whole
    assert _span(MD, {"quote": "40 m per"}) == "[about 40 m](http://x.org) per"
    # across list items and task boxes
    assert _span(MD, {"quote": "with snow line done task"}) == "with snow line\n- [x] done task"
    assert _span(MD, {"quote": "not in the text"}) is None
    assert locate_quote("", {"quote": "x"}) is None


def test_locate_quote_picks_the_right_repeat():
    first = locate_quote(MD, {"quote": "snow line", "prefix": "The ", "suffix": " moves up by"})
    item = locate_quote(MD, {"quote": "snow line", "prefix": "first item with ", "suffix": ""})
    last = locate_quote(MD, {"quote": "snow line", "prefix": "The ", "suffix": " moves up again"})
    assert first and item and last and len({first[0], item[0], last[0]}) == 3
    assert MD[last[1] :].startswith(" moves up again")
    # heading_path wins over weak context
    by_head = locate_quote(MD, {"quote": "snow line", "heading_path": ["Plan", "Results"]})
    assert by_head is not None and heading_path_at(MD, by_head[0]) == ["Plan", "Results"]


def test_heading_path_ignores_code_and_plain_text():
    md = "# A\n\n```\n# not a heading\n```\n\n## B **bold**\n\ntext\n"
    assert heading_path_at(md, md.index("text")) == ["A", "B bold"]
    assert plain_text("- [x] **a** [b](c) `d`") == "a b d"


def test_anchor_for_quote_gives_rendered_text_and_context():
    a = anchor_for_quote(MD, "**snow line** moves", 1)
    assert a == {
        "quote": "snow line moves",
        "prefix": "Plan\n\nThe ",
        "suffix": " up by about 40 m per decade.\n\nR",
        "heading_path": ["Plan"],
    }
    third = anchor_for_quote(MD, "snow line", 3)
    assert third["heading_path"] == ["Plan", "Results"] and third["suffix"].startswith(
        " moves up a"
    )
    assert anchor_for_quote(MD, "snow line", 4) is None
    # the anchor made for an agent is found again
    assert _span(MD, third) == "snow line"


# --------------------------------------------------------------------------- presence


@pytest.fixture
def team(db, make_user, make_project, add_member, client, login, new_client):
    presence.STORE.clear()
    ana = make_user("ana@example.org", "Ana")
    ed = make_user("ed@example.org", "Ed")
    vic = make_user("vic@example.org", "Vic")
    out = make_user("out@example.org", "Out")
    cid = make_user("cid@example.org", "Cid")
    p = make_project(ana, "private", slug="lab")
    pub = make_project(ana, "public", slug="pub")
    add_member(p, ed, "editor")
    add_member(p, vic, "viewer")
    add_member(p, cid, "commenter")
    login(client, ana)
    doc = client.post("/api/projects/lab/docs", json={"title": "Method notes", "body": MD}).json()
    pub_doc = client.post("/api/projects/pub/docs", json={"title": "Open", "body": "Hi"}).json()
    yield {
        "p": p,
        "pub": pub,
        "doc": doc,
        "pub_doc": pub_doc,
        "users": {"ana": ana, "ed": ed, "vic": vic, "out": out, "cid": cid},
        "c": {
            "ana": client,
            "ed": login(new_client(), ed),
            "vic": login(new_client(), vic),
            "out": login(new_client(), out),
            "anon": new_client(),
        },
    }
    presence.STORE.clear()


PURL = "/api/projects/lab/presence"


def test_presence_heartbeat_lists_people_and_editing(team):
    target = f"doc:{team['doc']['slug']}"
    r = team["c"]["ana"].post(PURL, json={"target": target, "client_id": "tab1"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["target"] == f"doc:{team['doc']['id']}" and out["ttl_seconds"] == 20
    assert [v["actor"]["user"]["name"] for v in out["viewers"]] == ["Ana"]
    assert out["viewers"][0]["me"] is True
    r = team["c"]["ed"].post(PURL, json={"target": target, "editing": True, "client_id": "a"})
    names = {v["actor"]["user"]["name"]: v for v in r.json()["viewers"]}
    assert set(names) == {"Ana", "Ed"} and names["Ed"]["editing"] is True
    assert names["Ana"]["me"] is False
    # a second tab of the same person is one viewer; editing in any tab wins
    team["c"]["ana"].post(PURL, json={"target": target, "client_id": "tab2", "editing": True})
    got = team["c"]["vic"].get(PURL, params={"target": target}).json()["viewers"]
    assert len(got) == 2 and all(v["editing"] for v in got)
    # a viewer cannot be "editing"
    r = team["c"]["vic"].post(PURL, json={"target": target, "editing": True})
    vic = [v for v in r.json()["viewers"] if v["actor"]["user"]["name"] == "Vic"][0]
    assert vic["editing"] is False
    # leave
    assert (
        team["c"]["ed"].delete(PURL, params={"target": target, "client_id": "a"}).status_code == 204
    )
    got = team["c"]["vic"].get(PURL, params={"target": target}).json()["viewers"]
    assert {v["actor"]["user"]["name"] for v in got} == {"Ana", "Vic"}


def test_presence_expires_after_ttl(team, monkeypatch):
    target = f"doc:{team['doc']['id']}"
    now = [1000.0]
    monkeypatch.setattr(presence.time, "time", lambda: now[0])
    team["c"]["ana"].post(PURL, json={"target": target})
    now[0] += 15
    team["c"]["ed"].post(PURL, json={"target": target})
    now[0] += 10  # Ana's last beat is 25 s old, Ed's 10 s
    got = team["c"]["vic"].get(PURL, params={"target": target}).json()["viewers"]
    assert [v["actor"]["user"]["name"] for v in got] == ["Ed"]
    now[0] += 30
    assert team["c"]["vic"].get(PURL, params={"target": target}).json()["viewers"] == []


def test_presence_permissions_and_agents(team, make_agent_token, client):
    target = f"doc:{team['doc']['id']}"
    # outsiders and anonymous visitors of a private project: 404
    assert team["c"]["out"].post(PURL, json={"target": target}).status_code == 404
    assert team["c"]["anon"].get(PURL, params={"target": target}).status_code == 404
    # bad targets
    assert team["c"]["ana"].post(PURL, json={"target": "nonsense"}).status_code == 422
    assert team["c"]["ana"].post(PURL, json={"target": "doc:missing"}).status_code == 404
    # public project: anonymous may look but is not listed
    pub_target = f"doc:{team['pub_doc']['id']}"
    r = team["c"]["anon"].post("/api/projects/pub/presence", json={"target": pub_target})
    assert r.status_code == 200 and r.json()["viewers"] == []
    # an agent shows as "agent (for user)"
    tok = make_agent_token(team["users"]["ed"])
    r = client.post(PURL, headers=tok, json={"target": target, "editing": True})
    assert r.status_code == 200, r.text
    [v] = r.json()["viewers"]
    assert v["actor"]["agent"]["name"] == "claude-code" and v["actor"]["user"]["name"] == "Ed"
    assert v["editing"] is True and v["me"] is True


def test_presence_does_not_write_to_the_database(team, db):
    before = db.scalar(select(Event.seq).order_by(Event.seq.desc()).limit(1))
    for _ in range(3):
        team["c"]["ana"].post(PURL, json={"target": f"doc:{team['doc']['id']}"})
    db.rollback()
    assert db.scalar(select(Event.seq).order_by(Event.seq.desc()).limit(1)) == before


# --------------------------------------------------------------------------- MCP tools


def test_mcp_tools_are_listed(client, team, make_agent_token):
    tok = make_agent_token(team["users"]["ana"])
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            **tok,
        },
    )
    names = {t["name"] for t in r.json()["result"]["tools"]}
    assert {"list_comments", "add_anchored_comment", "suggest_edit", "resolve_comment"} <= names


def test_mcp_anchored_comment_suggest_list_resolve(team, db, make_agent_token):
    tok = make_agent_token(team["users"]["cid"])  # a commenter's agent
    other = make_agent_token(team["users"]["vic"], agent_name="other-bot")
    ed_tok = make_agent_token(team["users"]["ed"], agent_name="ed-bot")
    doc = team["doc"]
    r = run_tool(
        "add_anchored_comment",
        tok.token,
        project="lab",
        target="doc:Method notes",
        quote="snow line",
        occurrence=2,
        body="Which item? @Ana",
    )
    assert r["type"] == "comment" and r["quote"] == "snow line"
    c = db.get(Comment, r["id"])
    assert c.anchor["heading_path"] == ["Plan", "Results"]
    assert c.created_by_agent_id == tok.agent_id
    with pytest.raises(CairnToolError, match="not in the text"):
        run_tool(
            "add_anchored_comment",
            tok.token,
            project="lab",
            target=f"doc:{doc['id']}",
            quote="missing words",
            body="x",
        )
    with pytest.raises(CairnToolError, match="2 time"):
        run_tool(
            "add_anchored_comment",
            tok.token,
            project="lab",
            target=f"doc:{doc['id']}",
            quote="moves up",
            occurrence=5,
            body="x",
        )
    s = run_tool(
        "suggest_edit",
        tok.token,
        project="lab",
        target=f"doc:{doc['id']}",
        quote="per decade",
        replacement="each decade",
        comment="Clearer",
    )
    assert s["suggestion"] == {"replacement": "each decade", "status": "open"}
    listed = run_tool("list_comments", tok.token, project="lab", target=f"doc:{doc['id']}")
    assert listed["open_threads"] == 2
    by_id = {t["id"]: t for t in listed["threads"]}
    assert by_id[r["id"]]["anchor_status"] == "anchored"
    assert by_id[r["id"]]["section"] == "Plan › Results"
    assert by_id[s["id"]]["suggestion"]["replacement"] == "each decade"
    assert "(for Cid)" in by_id[s["id"]]["author"]

    # an editor accepts the suggestion over HTTP; the first comment's text then changes
    ed = team["c"]["ed"]
    assert ed.post(f"/api/projects/lab/comments/{s['id']}/accept").status_code == 200
    db.rollback()
    assert "each decade" in db.get(Doc, doc["id"]).body
    team["c"]["ana"].put(
        f"/api/projects/lab/docs/{doc['id']}",
        json={"base_version": 2, "body": "# Plan\n\nAll rewritten.\n"},
    )
    listed = run_tool(
        "list_comments", tok.token, project="lab", target=f"doc:{doc['id']}", open_only=False
    )
    by_id = {t["id"]: t for t in listed["threads"]}
    assert by_id[r["id"]]["anchor_status"] == "detached"
    assert by_id[s["id"]]["suggestion"]["status"] == "accepted"

    # resolve: the author's agent may; another commenter may not
    done = run_tool("resolve_comment", tok.token, project="lab", comment_id=r["id"])
    assert done["resolved"] is True
    again = run_tool("resolve_comment", tok.token, project="lab", comment_id=r["id"], reopen=True)
    assert again["resolved"] is False
    with pytest.raises(CairnToolError, match="author of the thread or an editor"):
        run_tool("resolve_comment", other.token, project="lab", comment_id=r["id"])
    assert run_tool("resolve_comment", ed_tok.token, project="lab", comment_id=r["id"])["resolved"]
    db.rollback()
    kinds = [e.kind for e in db.scalars(select(Event).where(Event.actor_agent_id == tok.agent_id))]
    assert kinds.count("comment.added") == 2 and "comment.resolved" in kinds


def test_mcp_start_here_fields_and_permissions(team, db, make_agent_token):
    ana = team["c"]["ana"]
    tok = make_agent_token(team["users"]["vic"])  # viewers may comment (v1 rule)
    ro = make_agent_token(team["users"]["ed"], scopes=("read",), agent_name="ro")
    out = make_agent_token(team["users"]["out"], agent_name="out")
    ana.patch("/api/projects/lab", json={"start_here": "Read the **method** first."})
    idea = ana.post(
        "/api/projects/lab/ideas", json={"title": "UNet", "motivation": "Fast to train."}
    ).json()
    r = run_tool(
        "suggest_edit",
        tok.token,
        project="lab",
        target="start_here",
        quote="method",
        replacement="plan",
    )
    assert r["target"].startswith("project:")
    r = run_tool(
        "add_anchored_comment",
        tok.token,
        project="lab",
        target=f"idea:{idea['number']}",
        quote="Fast",
        body="Is it?",
        field="motivation",
    )
    assert db.get(Comment, r["id"]).anchor["field"] == "motivation"
    with pytest.raises(CairnToolError, match="Unknown field"):
        run_tool(
            "add_anchored_comment",
            tok.token,
            project="lab",
            target=f"idea:{idea['number']}",
            quote="Fast",
            body="x",
            field="nope",
        )
    # read-only token, outsiders
    with pytest.raises(CairnToolError, match="read-only"):
        run_tool(
            "add_anchored_comment",
            ro.token,
            project="lab",
            target="start_here",
            quote="first",
            body="x",
        )
    assert run_tool("list_comments", ro.token, project="lab", target="start_here")["threads"]
    with pytest.raises(CairnToolError, match="not found"):
        run_tool("list_comments", out.token, project="lab", target="start_here")
    # types without Markdown text
    loc = ana.post(
        "/api/projects/lab/locations", json={"name": "store", "kind": "hpc", "root": "/x"}
    )
    assert loc.status_code == 201, loc.text
    with pytest.raises(CairnToolError, match="no Markdown text"):
        run_tool(
            "add_anchored_comment",
            tok.token,
            project="lab",
            target=f"location:{loc.json()['id']}",
            quote="x",
            body="x",
        )


def test_mcp_comments_on_project_folder_files(team, db, make_agent_token, vault_dir, monkeypatch):
    p = db.get(Project, team["p"].id)
    folder = vault_dir / "lab"
    (folder / "notes").mkdir(parents=True, exist_ok=True)
    (folder / "notes" / "plan.md").write_text("# Plan\n\nWe start in **May**.\n", "utf-8")
    from cairn.vault import engine

    monkeypatch.setattr(engine, "project_dir", lambda slug, settings=None: vault_dir / slug)
    db.add(VaultFile(project_id=p.id, path="notes/plan.md", sha256="x"))
    db.commit()
    tok = make_agent_token(team["users"]["cid"])
    r = run_tool(
        "suggest_edit",
        tok.token,
        project="lab",
        target="file:notes/plan.md",
        quote="in May",
        replacement="in June",
    )
    assert r["quote"] == "in May"
    listed = run_tool("list_comments", tok.token, project="lab", target="file:notes/plan.md")
    assert listed["threads"][0]["anchor_status"] == "anchored"
    (folder / "notes" / "plan.md").write_text("# Plan\n\nWe start later.\n", "utf-8")
    listed = run_tool("list_comments", tok.token, project="lab", target="file:notes/plan.md")
    assert listed["threads"][0]["anchor_status"] == "detached"
