"""Module O1: paper submissions, review points, rebuttal export, MCP tools, vault file format."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from cairn.api.submissions import split_review_text
from cairn.mcp_server import CairnToolError, run_tool
from cairn.models import Doc, Event, Link, Repo, ReviewPoint, Submission, Task
from cairn.vault import registry
from cairn.vault import serializers_o as ser


@pytest.fixture
def team(db, make_user, make_project, add_member):
    ana = make_user("ana@example.org", "Ana")  # owner
    eve = make_user("eve@example.org", "Eve")  # editor
    cid = make_user("cid@example.org", "Cid")  # commenter
    vic = make_user("vic@example.org", "Vic")  # viewer
    gus = make_user("gus@example.org", "Gus")  # guest with the submissions section
    out = make_user("out@example.org", "Out")  # not a member
    p = make_project(ana, "private", slug="lab")
    add_member(p, eve, "editor")
    add_member(p, cid, "commenter")
    add_member(p, vic, "viewer")
    m = add_member(p, gus, "guest")
    m.scopes = ["submissions"]
    db.commit()
    return {"ana": ana, "eve": eve, "cid": cid, "vic": vic, "gus": gus, "out": out, "p": p}


BASE = "/api/projects/lab/submissions"


def _create(client, **kw):
    body = {"title": "Snow maps from coarse data", "venue": "Example Conf 2027", **kw}
    r = client.post(BASE, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_create_list_get_patch(client, login, team, db):
    login(client, team["eve"])
    deadline = (date.today() + timedelta(days=10)).isoformat()
    s = _create(client, track="Main", deadline=deadline, notes="Our first paper.")
    assert s["slug"] == "snow-maps-from-coarse-data"
    assert s["status"] == "drafting"
    assert s["days_left"] == 10
    assert s["url"] == f"/p/lab/submissions/{s['id']}"
    assert s["progress"]["total"] == 0 and s["reviewers"] == []
    assert s["created_by"]["user"]["name"] == "Eve"
    # second one with the same title gets a new slug
    s2 = _create(client)
    assert s2["slug"] == "snow-maps-from-coarse-data-2"

    r = client.get(BASE)
    assert r.json()["total"] == 2
    assert client.get(f"{BASE}/{s['slug']}").json()["id"] == s["id"]
    assert client.get(f"{BASE}?q=nothing-like-this").json()["total"] == 0
    assert client.get(f"{BASE}?status=drafting").json()["total"] == 2
    assert client.get(f"{BASE}/nope").status_code == 404

    r = client.patch(f"{BASE}/{s['id']}", json={"status": "accepted", "venue": "Other Conf"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "accepted" and out["venue"] == "Other Conf"
    assert out["decision_date"] == date.today().isoformat()  # set when decided
    assert client.get(f"{BASE}?active=true").json()["total"] == 2  # accepted is still active
    client.patch(f"{BASE}/{s2['id']}", json={"status": "withdrawn"})
    assert client.get(f"{BASE}?active=true").json()["total"] == 1

    kinds = list(
        db.scalars(select(Event.kind).where(Event.entity_type == "submission").order_by(Event.seq))
    )
    assert kinds[:2] == ["submission.created", "submission.created"]
    assert "submission.status_changed" in kinds and "submission.updated" in kinds
    ev = db.scalar(select(Event).where(Event.kind == "submission.status_changed"))
    assert ev.payload["to"] == "accepted" and ev.actor_user_id == team["eve"].id

    r = client.patch(f"{BASE}/{s['id']}", json={"arxiv_url": "javascript:alert(1)"})
    assert r.status_code == 422
    r = client.patch(f"{BASE}/{s['id']}", json={"status": "doing"})
    assert r.status_code == 422


def test_paper_doc_and_repo_links(client, login, team, db, actor_for):
    login(client, team["eve"])
    doc = client.post("/api/projects/lab/docs", json={"title": "Paper draft"}).json()
    repo = Repo(project_id=team["p"].id, owner="example", name="snow-model")
    db.add(repo)
    db.commit()
    s = _create(client, paper_doc_id=doc["slug"], repos=["example/snow-model"])
    assert s["paper_doc"]["id"] == doc["id"]
    assert s["paper_doc"]["url"] == f"/p/lab/docs/{doc['id']}"
    assert [x["type"] for x in s["linked"]] == ["repo"]
    assert s["linked"][0]["title"] == "example/snow-model"
    r = client.post(f"{BASE}/{s['id']}/links", json={"ref": f"doc:{doc['id']}"})
    assert r.status_code == 201
    assert {x["type"] for x in r.json()["linked"]} == {"repo", "doc"}
    r = client.post(f"{BASE}/{s['id']}/links", json={"ref": "comment:x"})
    assert r.status_code == 422
    r = client.delete(f"{BASE}/{s['id']}/links/repo/{repo.id}")
    assert [x["type"] for x in r.json()["linked"]] == ["doc"]
    assert client.delete(f"{BASE}/{s['id']}/links/repo/{repo.id}").status_code == 404
    r = client.patch(f"{BASE}/{s['id']}", json={"paper_doc_id": "missing"})
    assert r.status_code == 422
    r = client.patch(f"{BASE}/{s['id']}", json={"paper_doc_id": None})
    assert r.json()["paper_doc"] is None


def test_review_points_and_rebuttal(client, login, team, db):
    login(client, team["eve"])
    s = _create(client)
    url = f"{BASE}/{s['id']}/points"
    p1 = client.post(url, json={"quote": "The baseline is weak.", "category": "experiment"})
    assert p1.status_code == 201, p1.text
    p1 = p1.json()
    assert (p1["label"], p1["status"]) == ("R1.1", "todo")
    p2 = client.post(url, json={"quote": "Typo in eq. 3", "reviewer": "r1"}).json()
    assert p2["label"] == "R1.2"
    p3 = client.post(
        url, json={"quote": "Cite prior work.", "reviewer": "Reviewer 2", "response": "Done."}
    ).json()
    assert (p3["label"], p3["status"]) == ("R2.1", "drafted")
    assert client.post(url, json={"quote": "x", "reviewer": "R2", "number": 1}).status_code == 409
    assert client.post(url, json={"quote": "   "}).status_code == 422

    # paste a whole review
    r = client.post(
        f"{url}/bulk",
        json={"reviewer": "R10", "text": "1. First point\n   more text\n2. Second point\n"},
    )
    assert r.status_code == 201, r.text
    assert [x["label"] for x in r.json()] == ["R10.1", "R10.2"]
    assert r.json()[0]["quote"] == "First point\nmore text"

    # respond, mark done, by label
    r = client.patch(f"{url}/R1.1", json={"response": "We added a stronger baseline."})
    assert r.json()["status"] == "drafted"
    r = client.patch(f"{url}/r1.1", json={"status": "done"})
    assert r.json()["status"] == "done"
    r = client.patch(f"{url}/{p2['id']}", json={"status": "wont_address"})
    assert r.json()["status"] == "wont_address"
    # move a point to another reviewer: it gets the next number there
    r = client.patch(f"{url}/R10.2", json={"reviewer": "R2"})
    assert r.json()["label"] == "R2.2"

    detail = client.get(f"{BASE}/{s['id']}").json()
    assert [g["reviewer"] for g in detail["reviewers"]] == ["R1", "R2", "R10"]
    pr = detail["progress"]
    assert (pr["total"], pr["done"], pr["wont_address"], pr["drafted"], pr["todo"]) == (
        5,
        1,
        1,
        1,
        2,
    )
    assert pr["addressed"] == 2 and pr["percent"] == 40
    assert detail["reviewers"][0]["progress"]["percent"] == 100
    positions = [p["position"] for g in detail["reviewers"] for p in g["points"]]
    assert positions == [0.0, 1.0, 2.0, 3.0, 4.0]

    md = client.get(f"{BASE}/{s['id']}/rebuttal.md")
    assert md.status_code == 200 and md.headers["content-type"].startswith("text/markdown")
    text = md.text
    assert text.startswith("# Rebuttal: Snow maps from coarse data\n")
    assert "## Reviewer R1" in text and "### R1.1 (Experiment)" in text
    assert "> The baseline is weak.\n\nWe added a stronger baseline." in text
    assert "R1.2" not in text  # won't address, no response
    assert "_No response yet._" in text
    ready = client.get(f"{BASE}/{s['id']}/rebuttal.md?only_ready=true").text
    assert "R2.1" not in ready and "R1.1" in ready
    dl = client.get(f"{BASE}/{s['id']}/rebuttal.md?download=true")
    assert "attachment" in dl.headers["content-disposition"]

    r = client.post(f"{BASE}/{s['id']}/rebuttal/doc", json={})
    assert r.status_code == 201, r.text
    doc = db.get(Doc, r.json()["id"])
    assert doc.kind == "rebuttal" and doc.title == "Rebuttal: Snow maps from coarse data"
    r = client.post(f"{BASE}/{s['id']}/rebuttal/doc", json={})
    assert r.json()["title"].endswith("(2)")

    # a task for a point, linked to it
    r = client.post(f"{url}/R1.1/task", json={})
    assert r.status_code == 201, r.text
    linked = r.json()["linked"]
    assert linked[0]["type"] == "task" and "Rebuttal R1.1" in linked[0]["title"]
    db.rollback()
    task = db.scalar(select(Task).where(Task.project_id == team["p"].id))
    assert task.stage == "review"
    run_id = client.post("/api/projects/lab/runs", json={"name": "r", "intent": "x"}).json()["id"]
    r = client.post(f"{url}/R1.1/links", json={"ref": f"run:{run_id}"})
    assert {x["type"] for x in r.json()["linked"]} == {"task", "run"}
    r = client.delete(f"{url}/R1.1/links/run/{run_id}")
    assert {x["type"] for x in r.json()["linked"]} == {"task"}

    # delete a point
    assert client.delete(f"{url}/R2.2").status_code == 204
    assert client.get(f"{BASE}/{s['id']}").json()["progress"]["total"] == 4
    assert client.patch(f"{url}/R2.2", json={"status": "done"}).status_code == 404

    db.rollback()
    kinds = set(db.scalars(select(Event.kind).where(Event.entity_type == "review_point")))
    assert {"review_point.added", "review_point.updated", "review_point.deleted"} <= kinds
    ev = db.scalar(
        select(Event).where(Event.kind == "review_point.updated").order_by(Event.seq).limit(1)
    )
    assert ev.payload["stage"] == "review"


def test_delete_submission_is_owner_only(client, login, team, db, new_client):
    login(client, team["eve"])
    s = _create(client)
    client.post(f"{BASE}/{s['id']}/points", json={"quote": "Point"})
    assert client.delete(f"{BASE}/{s['id']}").status_code == 403
    owner = login(new_client(), team["ana"])
    assert owner.delete(f"{BASE}/{s['id']}").status_code == 204
    assert db.scalar(select(Submission)) is None
    assert db.scalar(select(ReviewPoint)) is None
    assert db.scalar(select(Event).where(Event.kind == "submission.deleted")) is not None


def test_roles_and_privacy(client, login, team, new_client, anon_client):
    login(client, team["eve"])
    s = _create(client)
    sid = s["id"]
    for who in ("cid", "vic", "gus"):
        c = login(new_client(), team[who])
        assert c.get(BASE).status_code == 200, who
        assert c.get(f"{BASE}/{sid}").status_code == 200, who
        assert c.get(f"{BASE}/{sid}/rebuttal.md").status_code == 200, who
        assert c.post(BASE, json={"title": "x"}).status_code == 403, who
        assert c.patch(f"{BASE}/{sid}", json={"status": "submitted"}).status_code == 403, who
        assert c.post(f"{BASE}/{sid}/points", json={"quote": "q"}).status_code == 403, who
    outsider = login(new_client(), team["out"])
    assert outsider.get(BASE).status_code == 404
    assert outsider.get(f"{BASE}/{sid}").status_code == 404
    assert anon_client.get(BASE).status_code == 404
    assert anon_client.post(BASE, json={"title": "x"}).status_code == 404


def test_public_project_anonymous_read(client, login, make_user, make_project, anon_client):
    ana = make_user("ana@example.org", "Ana")
    make_project(ana, "public", slug="open")
    login(client, ana)
    s = client.post("/api/projects/open/submissions", json={"title": "Open paper"}).json()
    r = anon_client.get("/api/projects/open/submissions")
    assert r.status_code == 200 and r.json()["total"] == 1
    assert anon_client.get(f"/api/projects/open/submissions/{s['id']}").status_code == 200
    r = anon_client.post("/api/projects/open/submissions", json={"title": "x"})
    assert r.status_code == 401


def test_archived_project_is_read_only(client, login, team, db):
    login(client, team["eve"])
    s = _create(client)
    from cairn.db import utcnow

    team["p"].archived_at = utcnow()
    db.commit()
    assert client.get(f"{BASE}/{s['id']}").status_code == 200
    assert client.patch(f"{BASE}/{s['id']}", json={"status": "submitted"}).status_code == 409


def test_agent_actor_and_mcp_tools(client, login, team, db, make_agent_token):
    tok = make_agent_token(team["eve"])
    vtok = make_agent_token(team["vic"])
    otok = make_agent_token(team["out"])
    r = client.post(BASE, json={"title": "Agent paper", "status": "rebuttal"}, headers=tok)
    assert r.status_code == 201, r.text
    assert r.json()["created_by"]["agent"]["name"] == "claude-code"
    ev = db.scalar(select(Event).where(Event.kind == "submission.created"))
    assert ev.actor_agent_id == tok.agent_id and ev.actor_user_id == team["eve"].id

    out = run_tool("list_submissions", tok.token, project="lab")
    assert [x["title"] for x in out["submissions"]] == ["Agent paper"]
    sid = out["submissions"][0]["id"]
    assert out["submissions"][0]["ref"] == f"submission:{sid}"
    assert (
        run_tool("list_submissions", tok.token, project="lab", status="accepted")["submissions"]
        == []
    )

    pt = run_tool(
        "add_review_point",
        tok.token,
        project="lab",
        submission=sid,
        quote="Missing ablation.",
        reviewer="R3",
        category="experiment",
    )
    assert (pt["label"], pt["status"]) == ("R3.1", "todo")
    pt = run_tool(
        "draft_response",
        tok.token,
        project="lab",
        submission="agent-paper",
        point="R3.1",
        response="We added the ablation in Table 4.",
    )
    assert pt["status"] == "drafted" and "Table 4" in pt["response"]
    task = client.post("/api/projects/lab/tasks", json={"title": "Run ablation"}, headers=tok)
    tnum = task.json()["number"]
    pt = run_tool(
        "update_review_point",
        tok.token,
        project="lab",
        submission=sid,
        point="R3.1",
        status="done",
        link_to=[f"task:{tnum}"],
    )
    assert pt["status"] == "done" and pt["linked"] == [f"task:{task.json()['id']}"]
    full = run_tool("get_submission", tok.token, project="lab", submission=sid)
    assert full["progress"]["percent"] == 100 and full["points"][0]["label"] == "R3.1"

    with pytest.raises(CairnToolError, match="No review point"):
        run_tool("draft_response", tok.token, project="lab", submission=sid, point="R9.9",
                 response="x")  # fmt: skip
    with pytest.raises(CairnToolError, match="Nothing to change"):
        run_tool("update_review_point", tok.token, project="lab", submission=sid, point="R3.1")
    with pytest.raises(CairnToolError, match="No submission"):
        run_tool("get_submission", tok.token, project="lab", submission="nope")

    # a viewer's agent can read but not write
    assert run_tool("list_submissions", vtok.token, project="lab")["submissions"]
    with pytest.raises(CairnToolError):
        run_tool("add_review_point", vtok.token, project="lab", submission=sid, quote="q")
    with pytest.raises(CairnToolError, match="not found"):
        run_tool("list_submissions", otok.token, project="lab")
    db.rollback()
    ev = db.scalar(select(Event).where(Event.kind == "review_point.added"))
    assert ev.actor_agent_id == tok.agent_id


def test_search_index(client, login, team):
    login(client, team["eve"])
    s = _create(client, notes="Glacier albedo")
    client.post(f"{BASE}/{s['id']}/points", json={"quote": "Explain the albedo prior."})
    hits = client.get("/api/projects/lab/search", params={"q": "albedo"}).json()
    types = {h["type"] for h in hits["items"]}
    assert {"submission", "review_point"} <= types


def test_split_review_text():
    assert split_review_text("1. A\n2) B\n- not a new one? yes it is") == [
        "A",
        "B",
        "not a new one? yes it is",
    ]
    assert split_review_text("First para\nline two\n\nSecond para\n") == [
        "First para\nline two",
        "Second para",
    ]
    assert split_review_text("   \n") == []
    assert split_review_text("1. only one item\nand more") == ["1. only one item\nand more"]


# --------------------------------------------------------------------------- vault file


@pytest.fixture
def sub_rows(db, team, actor_for):
    p = team["p"]
    actor = actor_for(team["eve"])
    doc = Doc(project_id=p.id, title="Paper draft", slug="paper-draft", body="", version=1)
    db.add(doc)
    db.flush()
    s = Submission(
        project_id=p.id,
        slug="snow-maps",
        title="Snow maps",
        venue="Example Conf",
        track="",
        status="rebuttal",
        deadline=date(2026, 11, 20),
        decision_date=None,
        paper_doc_id=doc.id,
        arxiv_url="https://arxiv.org/abs/0000.00000",
        openreview_url="",
        notes="Notes line 1\n\n## A heading in the notes\n\n- item",
        **actor.creator_fields(),
    )
    db.add(s)
    db.flush()
    points = [
        (
            "R1",
            1,
            "experiment",
            "done",
            "Line one\n\nLine three",
            "We fixed it.\n\n## Details\n\nMore.",
        ),
        ("R1", 2, "clarity", "todo", "  indented first line", ""),
        ("R2", 1, "related_work", "wont_address", "> nested quote\nplain", "Out of scope."),
        ("AC", 1, "other", "drafted", "Meta review", "Thanks!\n\n### R9.9 looks like a head"),
    ]
    for i, (rv, n, cat, st, q, resp) in enumerate(points):
        db.add(
            ReviewPoint(
                project_id=p.id,
                submission_id=s.id,
                reviewer=rv,
                number=n,
                category=cat,
                status=st,
                quote=q,
                response=resp,
                position=float(i),
                **actor.creator_fields(),
            )
        )
    db.commit()
    return s


def _cols(s: Submission) -> dict:
    return {
        k: getattr(s, k)
        for k in (
            "title",
            "status",
            "venue",
            "track",
            "deadline",
            "decision_date",
            "paper_doc_id",
            "arxiv_url",
            "openreview_url",
            "notes",
            "id",
            "slug",
        )
    }


def _point_cols(db, s):
    return [
        {
            "id": p.id,
            "reviewer": p.reviewer,
            "number": p.number,
            "category": p.category,
            "status": p.status,
            "quote": p.quote,
            "response": p.response,
            "position": p.position,
        }
        for p in ser.sorted_points(db, s)
    ]


def test_serializer_registered():
    registry.load_serializers()
    s = registry.get_serializer("submission")
    assert s is not None and s.folder == "submissions" and s.model is Submission
    assert registry.serializer_for_path("submissions/x.md") is s
    assert registry.child_owners(ReviewPoint) is not None
    assert s.options["apply"] is ser.apply_points


def test_vault_round_trip(db, team, sub_rows):
    s = sub_rows
    assert ser.path_for(s) == "submissions/snow-maps.md"
    fm, body = ser.to_file(db, s)
    assert list(fm)[:3] == ["title", "status", "venue"]
    assert fm["paper"] == "[[paper-draft]]" and fm["deadline"] == "2026-11-20"
    assert tuple(fm) == ser.FM_KEYS  # id, cairn_type, created: added by the engine
    assert "### R1.1 · experiment · done" in body
    assert body.endswith("\n") and ser.POINTS_MARKER in body
    values = ser.from_file(db, team["p"], {**fm, "id": s.id}, body)
    points = values.pop("points")
    assert values == _cols(s)
    assert [{**p} for p in points] == _point_cols(db, s)
    # stable: same rows -> same bytes
    assert ser.to_file(db, s) == (fm, body)

    # dates as YAML dates, and the round trip through apply_points changes nothing
    fm2 = {**fm, "deadline": date(2026, 11, 20)}
    values = ser.from_file(db, team["p"], fm2, body)
    ser.apply_points(db, team["p"], s, values.pop("points"))
    db.commit()
    assert ser.to_file(db, s) == (fm, body)


def test_vault_no_points_and_tricky_notes(db, team, sub_rows):
    s = sub_rows
    for p in list(db.scalars(select(ReviewPoint))):
        db.delete(p)
    s.notes = "### R1.1 is a heading I wrote"
    db.commit()
    fm, body = ser.to_file(db, s)
    values = ser.from_file(db, team["p"], fm, body)
    assert values["points"] == [] and values["notes"] == s.notes
    s.notes = ""
    db.commit()
    fm, body = ser.to_file(db, s)
    assert body == ""
    assert ser.from_file(db, team["p"], fm, body)["notes"] == ""


def test_vault_hand_written_file(db, team, sub_rows):
    s = sub_rows
    body = (
        "Some notes.\n\n## Review points\n\n"
        "### R1.1 · Related work · won't address\n\n> Old point\n\nNot needed.\n\n"
        "### R3.2\n> New point without id\n"
    )
    values = ser.from_file(db, team["p"], {"title": "Hand made", "status": "Under review"}, body)
    assert values["status"] == "under_review" and values["notes"] == "Some notes."
    assert values["paper_doc_id"] is None and "id" not in values
    pts = values["points"]
    assert [(p["reviewer"], p["number"], p["category"], p["status"]) for p in pts] == [
        ("R1", 1, "related_work", "wont_address"),
        ("R3", 2, "other", "todo"),
    ]
    assert pts[0]["response"] == "Not needed." and pts[1]["quote"] == "New point without id"
    # apply: the old rows go, the new ones come
    ser.apply_points(db, team["p"], s, pts)
    db.commit()
    rows = ser.sorted_points(db, s)
    assert [(r.reviewer, r.number) for r in rows] == [("R1", 1), ("R3", 2)]
    # only a heading: title from the heading
    values = ser.from_file(db, team["p"], {}, "# My paper\n\nText")
    assert values["title"] == "My paper" and values["notes"] == "Text"
    assert ser.from_file(db, team["p"], {"paper": "[[doc:" + s.paper_doc_id + "]]", "title": "x"},
                         "")["paper_doc_id"] == s.paper_doc_id  # fmt: skip


@pytest.mark.parametrize(
    ("fm", "body", "msg"),
    [
        ({"title": "x", "status": "doing"}, "", "status 'doing' is unknown"),
        ({"title": "x", "deadline": "soon"}, "", "is not a date"),
        ({"title": "x", "paper": "[[nope]]"}, "", "not a doc"),
        ({}, "no title here", "title is missing"),
        ({"title": "x"}, "### R1.1 · bad-cat\n> q\n", "line 1: category"),
        ({"title": "x"}, "### R1.1\n> a\n\n### R1.1\n> b\n", "written twice"),
    ],
)
def test_vault_friendly_errors(db, team, fm, body, msg):
    with pytest.raises(ser.SubmissionFileError, match=msg):
        ser.from_file(db, team["p"], fm, body)


def test_links_are_relates(client, login, team, db):
    login(client, team["eve"])
    s = _create(client)
    client.post(f"{BASE}/{s['id']}/points", json={"quote": "q"})
    client.post(f"{BASE}/{s['id']}/points/R1.1/task", json={"title": "Fix it"})
    link = db.scalar(select(Link).where(Link.src_type == "review_point"))
    assert link.rel == "relates" and link.dst_type == "task"


def test_engine_writes_and_reads_the_file(client, login, team, db, vault_dir):
    """With the vault engine (module S): the API writes submissions/<slug>.md, and a hand edit
    of the file comes back into the DB."""
    from cairn.vault import engine

    login(client, team["eve"])
    s = _create(client, notes="Notes.")
    client.post(
        f"{BASE}/{s['id']}/points", json={"quote": "Weak baseline.", "category": "experiment"}
    )
    path = vault_dir / "lab" / "submissions" / f"{s['slug']}.md"
    if not path.exists():
        pytest.skip("the vault engine does not write files yet")
    text = path.read_text()
    assert "### R1.1 · experiment · todo" in text and "> Weak baseline." in text
    path.write_text(
        text.replace("· todo", "· done").replace(
            "> Weak baseline.", "> Weak baseline.\n\nFixed in Table 2."
        )
    )
    db.rollback()
    project = db.get(type(team["p"]), team["p"].id)
    engine.ingest_path(db, project, f"submissions/{s['slug']}.md")
    db.commit()
    db.expire_all()
    p = db.scalar(select(ReviewPoint))
    assert (p.status, p.response) == ("done", "Fixed in Table 2.")
