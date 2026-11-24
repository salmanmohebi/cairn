"""Fixes from the review of the simpler Cairn: one word for threads ("question"), readable log
lines, comments rank after items in search, doc excerpts without a repeated title, a meeting
decision without a repeated body, share links without drafts, a register_run retry without a
second event, comment links without ?tab=, and clear hints for removed MCP tools."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.mcp_server import CairnToolError, run_tool
from cairn.models import Event

P = "/api/projects/lab"


@pytest.fixture
def lab(client, make_user, make_project, add_member, login, new_client, make_agent_token):  # noqa: ANN001
    ana = make_user("ana@example.org", "Ana")
    tom = make_user("tom@example.org", "Tom")
    p = make_project(ana, slug="lab")
    add_member(p, tom, "editor")
    return {
        "p": p,
        "ana": ana,
        "c": login(client, ana),
        "tom_c": login(new_client(), tom),
        "tok": make_agent_token(ana),
    }


def _summaries(db, kind: str) -> list[str]:  # noqa: ANN001
    db.rollback()
    return [e.summary for e in db.scalars(select(Event).where(Event.kind == kind))]


def test_threads_are_questions_in_the_log_and_the_bell(lab, db) -> None:  # noqa: ANN001
    c, tom_c = lab["c"], lab["tom_c"]
    t = c.post(f"{P}/threads", json={"title": "Why April?", "body": "Any idea?"}).json()
    assert _summaries(db, "thread.created") == ['Asked question #1 "Why April?"']
    tom_c.post(f"{P}/threads/{t['number']}/posts", json={"body": "Clouds."})
    assert _summaries(db, "post.added")[0].startswith("Replied to question #1")
    r = tom_c.post(
        f"{P}/comments", json={"target_type": "thread", "target_id": t["id"], "body": "x"}
    )
    assert r.status_code == 201, r.text
    assert _summaries(db, "comment.added") == ['Commented on question "#1 Why April?"']


def test_link_events_use_words_not_type_names(lab, db) -> None:  # noqa: ANN001
    c = lab["c"]
    task = c.post(f"{P}/tasks", json={"title": "Fix masks"}).json()
    f = c.post(f"{P}/findings", json={"title": "Masks help"}).json()
    r = c.post(
        f"{P}/links",
        json={
            "src_type": "finding",
            "src_id": f["id"],
            "rel": "relates",
            "dst_type": "task",
            "dst_id": task["id"],
        },
    )
    assert r.status_code in (200, 201), r.text
    added = _summaries(db, "link.added")
    assert added == ['Linked: result "Masks help" relates to task "#1 Fix masks"']
    assert "finding" not in added[0]


def test_comments_rank_after_items_in_search(lab, db) -> None:  # noqa: ANN001
    from cairn import search

    pid = lab["p"].id
    search.index_entity(db, pid, "comment", "c1", "glacier glacier", "glacier glacier")
    search.index_entity(db, pid, "idea", "i1", "A glacier idea", "about the glacier melt")
    db.commit()
    hits, _ = search.search(db, pid, "glacier")
    assert [h.entity_type for h in hits] == ["idea", "comment"]


def test_doc_excerpt_skips_a_heading_that_repeats_the_title(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    c.post(f"{P}/docs", json={"title": "Data pipeline", "body": "# Data pipeline\n\nDownload."})
    c.post(f"{P}/docs", json={"title": "Paper draft", "body": "# Snow cover\n\nIntro."})
    rows = {d["title"]: d["excerpt"] for d in c.get(f"{P}/docs").json()["items"]}
    assert rows["Data pipeline"] == "Download."
    assert rows["Paper draft"].startswith("Snow cover")  # a different heading stays


def test_meeting_decision_does_not_repeat_its_title(lab, db) -> None:  # noqa: ANN001
    from cairn.models import Decision

    c = lab["c"]
    notes = "## Decisions\nDecision: Treat cloudy pixels as missing.\n"
    m = c.post(f"{P}/meetings", json={"title": "Sync", "notes": notes}).json()
    assert c.post(f"{P}/meetings/{m['id']}/extract").status_code == 200
    db.rollback()
    d = db.scalar(select(Decision))
    assert d.title == "Treat cloudy pixels as missing." and d.decision == ""
    assert not c.get(f"{P}/meetings/{m['id']}").json()["has_raw"]


def test_section_share_hides_draft_results(lab, anon_client) -> None:  # noqa: ANN001
    c = lab["c"]
    # a result without evidence stays a draft (Lane 2 trust): give it a dataset
    ds = c.post(f"{P}/datasets", json={"name": "Masks"}).json()
    pub = c.post(
        f"{P}/findings",
        json={"title": "Masks help", "status": "published", "evidence": [f"dataset:{ds['id']}"]},
    ).json()
    draft = c.post(f"{P}/findings", json={"title": "Maybe elevation", "status": "draft"}).json()
    s = c.post(f"{P}/shares", json={"target": {"kind": "section", "section": "results"}}).json()
    view = anon_client.get(f"/api/share/{s['token']}").json()
    assert [i["title"] for i in view["items"]] == ["Masks help"]
    base = f"/api/share/{s['token']}/items/finding"
    assert anon_client.get(f"{base}/{pub['id']}").status_code == 200
    assert anon_client.get(f"{base}/{draft['id']}").status_code == 404
    # shared by itself, a draft shows
    one = c.post(
        f"{P}/shares", json={"target": {"kind": "entity", "refs": [f"finding:{draft['id']}"]}}
    )
    token = one.json()["token"]
    assert anon_client.get(f"/api/share/{token}/items/finding/{draft['id']}").status_code == 200


def test_register_run_retry_with_the_same_key_logs_nothing(lab, db) -> None:  # noqa: ANN001
    tok = lab["tok"].token
    kw = {"project": "lab", "name": "unet", "intent": "Try masks", "client_key": "r-1"}
    first = run_tool("register_run", tok, **kw)
    again = run_tool("register_run", tok, **{**kw, "intent": "changed"})
    assert again["id"] == first["id"] and again["created"] is False
    db.rollback()
    kinds = [e.kind for e in db.scalars(select(Event).where(Event.entity_type == "run"))]
    assert kinds == ["run.registered"]


def test_comment_links_have_no_tab(lab) -> None:  # noqa: ANN001
    c = lab["c"]
    idea = c.post(f"{P}/ideas", json={"title": "Masks"}).json()
    out = run_tool(
        "add_comment", lab["tok"].token, project="lab", target=f"idea:{idea['number']}", body="x"
    )
    assert "tab=" not in out["url"] and f"?comment={out['id']}" in out["url"]


def test_removed_presentation_tools_say_where_the_files_are(lab) -> None:  # noqa: ANN001
    with pytest.raises(CairnToolError) as e:
        run_tool("make_presentation", lab["tok"].token, project="lab")
    assert str(e.value) == (
        "make_presentation was removed; the presentation files stay (list_files)."
    )
