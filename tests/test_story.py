"""Module M (SPEC-V2 M): story chapters, story levels, automatic groups, suggestions, assign,
permissions (viewer, commenter, guest, anonymous, private), agents over MCP."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from cairn.db import utcnow
from cairn.events import verify_chain
from cairn.mcp_server import CairnToolError, run_tool
from cairn.models import Chapter, Decision, Event, Finding, Issue, Link, Meeting, Run, Step, Task

URL = "/api/projects/lab/story"


def _ago(days: float) -> datetime:
    return utcnow() - timedelta(days=days)


@pytest.fixture
def lab(db, make_user, make_project, add_member, actor_for):
    ana = make_user("ana@example.org", "Ana")  # owner
    eve = make_user("eve@example.org", "Eve")  # editor
    cid = make_user("cid@example.org", "Cid")  # commenter
    vic = make_user("vic@example.org", "Vic")  # viewer
    sam = make_user("sam@example.org", "Sam")  # not a member
    p = make_project(ana, "private", slug="lab", name="Lab")
    add_member(p, eve, "editor")
    add_member(p, cid, "commenter")
    add_member(p, vic, "viewer")
    who = actor_for(ana).creator_fields()

    def step(title: str, stage: str, days: float, status: str = "done") -> Step:
        s = Step(
            project_id=p.id, title=title, stage=stage, status=status, started_at=_ago(days), **who
        )
        db.add(s)
        return s

    steps = {
        # data: two bursts, 40 days apart
        "d1": step("Download inputs", "data", 120),
        "d2": step("Clean inputs", "data", 118),
        "d3": step("Fix station ids", "data", 80),
        "d4": step("Regrid inputs", "data", 78),
        # train: one burst
        "t1": step("Train baseline", "train", 50),
        "t2": step("Train bigger model", "train", 48),
        # eval: recent, one still running
        "e1": step("Evaluate on test set", "eval", 5),
        "e2": step("Evaluate per region", "eval", 3, status="running"),
    }
    db.flush()
    decision = Decision(
        project_id=p.id,
        number=1,
        title="Use a 1 km grid",
        status="accepted",
        decided_on=_ago(79).date(),
        **who,
    )
    issue = Issue(
        project_id=p.id, number=1, title="Missing values in region B", stage="eval", **who
    )
    finding = Finding(project_id=p.id, title="Model beats baseline", stage="eval", **who)
    db.add_all([decision, issue, finding])
    db.commit()
    return {
        "ana": ana,
        "eve": eve,
        "cid": cid,
        "vic": vic,
        "sam": sam,
        "p": p,
        "steps": steps,
        "decision": decision,
        "issue": issue,
        "finding": finding,
    }


def _events(db, project_id: str, kind: str) -> list[Event]:
    db.rollback()
    return list(
        db.scalars(
            select(Event)
            .where(Event.project_id == project_id, Event.kind == kind)
            .order_by(Event.seq)
        )
    )


# --------------------------------------------------------------------------- chapters CRUD


def test_chapter_crud_numbers_events_and_search(client, login, lab, db):
    login(client, lab["eve"])
    r = client.post(
        f"{URL}/chapters",
        json={
            "title": "  Data  cleaning ",
            "stage": "data",
            "summary": "We clean the inputs. More.",
        },
    )
    assert r.status_code == 201, r.text
    c1 = r.json()
    assert c1["number"] == 1 and c1["title"] == "Data cleaning" and c1["status"] == "planned"
    assert c1["url"] == "/p/lab/story?chapter=1"
    assert c1["created_by"]["user"]["name"] == "Eve"
    c2 = client.post(f"{URL}/chapters", json={"title": "Training", "stage": "train"}).json()
    assert c2["number"] == 2 and c2["position"] > c1["position"]

    r = client.patch(f"{URL}/chapters/1", json={"status": "active", "start_date": "2026-09-01"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "active" and r.json()["start_date"] == "2026-09-01"
    # end before start
    r = client.patch(f"{URL}/chapters/1", json={"end_date": "2026-08-01"})
    assert r.status_code == 422
    assert client.get(f"{URL}/chapters/{c1['id']}").json()["number"] == 1
    assert client.get(f"{URL}/chapters/99").status_code == 404
    assert [c["number"] for c in client.get(f"{URL}/chapters").json()] == [1, 2]

    hits = client.get("/api/projects/lab/search", params={"q": "inputs"}).json()
    assert any(h["type"] == "chapter" for h in hits["items"])

    assert client.delete(f"{URL}/chapters/2").status_code == 204
    assert client.get(f"{URL}/chapters/2").status_code == 404
    kinds = [e.kind for e in _events(db, lab["p"].id, "chapter.created")]
    assert kinds == ["chapter.created", "chapter.created"]
    updated = _events(db, lab["p"].id, "chapter.updated")
    assert "is now active" in updated[0].summary and updated[0].stage == "data"
    assert len(_events(db, lab["p"].id, "chapter.deleted")) == 1
    assert verify_chain(db, lab["p"].id)["ok"]


def test_chapter_validation(client, login, lab):
    login(client, lab["eve"])
    assert client.post(f"{URL}/chapters", json={"title": "  "}).status_code == 422
    assert client.post(f"{URL}/chapters", json={"title": "X", "stage": "nope"}).status_code == 422
    assert client.post(f"{URL}/chapters", json={"title": "X", "status": "doing"}).status_code == 422
    r = client.post(
        f"{URL}/chapters",
        json={"title": "X", "start_date": "2026-10-02", "end_date": "2026-10-01"},
    )
    assert r.status_code == 422
    r = client.post(f"{URL}/chapters", json={"title": "X", "items": ["dataset:abc"]})
    assert r.status_code == 422 and "cannot be part of a chapter" in r.json()["detail"]
    r = client.post(f"{URL}/chapters", json={"title": "X", "items": ["step:nope"]})
    assert r.status_code == 422 and "not found" in r.json()["detail"]
    assert client.get(f"{URL}/chapters").json() == []  # nothing half-created


# --------------------------------------------------------------------------- story levels


def test_level1_path_automatic_mode(client, login, lab):
    login(client, lab["vic"])
    r = client.get(URL)
    assert r.status_code == 200, r.text
    story = r.json()
    stages = {s["stage"]: s for s in story["stages"]}
    assert [s["stage"] for s in story["stages"]] == [
        "data",
        "design",
        "code",
        "train",
        "eval",
        "write",
        "submit",
        "review",
        "release",
    ]  # "other" only when it has items
    assert stages["data"]["status"] == "done"
    assert stages["design"]["status"] == "not_started"
    assert stages["design"]["abstract"] == "Not started yet."
    assert stages["eval"]["status"] == "active"
    assert stages["eval"]["here"] is True and story["here"] == "eval"
    assert sum(1 for s in story["stages"] if s["here"]) == 1
    # the decision has no stage: it goes to the stage the project was in at that time (data)
    assert stages["data"]["counts"]["by_type"] == {"step": 4, "decision": 1}
    assert stages["data"]["abstract"].startswith("4 steps, 1 decision since")
    assert stages["eval"]["counts"]["open_issues"] == 1
    assert "1 open issue" in stages["eval"]["abstract"]
    assert stages["data"]["start_date"] == _ago(120).date().isoformat()
    assert story["chapters"] == 0 and story["unsorted"] == 11
    assert story["counts"]["total"] == 11


def test_level2_unsorted_groups_per_month_and_level3_items(client, login, lab):
    login(client, lab["vic"])
    view = client.get(f"{URL}/stages/data").json()
    assert view["chapters"] == []
    groups = view["unsorted"]
    assert sum(g["counts"]["total"] for g in groups) == 5
    for g in groups:
        assert g["kind"] == "unsorted" and g["key"].startswith("unsorted:data:")
        assert g["stage"] == "data"
    months = {g["key"] for g in groups}
    expected = {f"unsorted:data:{_ago(d).strftime('%Y-%m')}" for d in (120, 118, 80, 79, 78)}
    assert months == expected

    key = sorted(months)[0]
    items = client.get(f"{URL}/groups/{key}").json()["items"]
    whens = [i["when"] for i in items]
    assert whens == sorted(whens)  # oldest first
    assert all(i["stage"] == "data" for i in items)

    assert client.get(f"{URL}/stages/nope").status_code == 404
    assert client.get(f"{URL}/groups/unsorted:data:1999-01").status_code == 404
    assert client.get(f"{URL}/groups/unsorted:bad").status_code == 404
    assert client.get(f"{URL}/groups/42").status_code == 404


def test_chapters_items_and_stage_status(client, login, lab):
    login(client, lab["eve"])
    s = lab["steps"]
    r = client.post(
        f"{URL}/chapters",
        json={
            "title": "Global evaluation",
            "stage": "eval",
            "status": "active",
            "summary": "We test the model on **all** regions. Then we compare.",
            "items": [
                f"step:{s['e1'].id}",
                f"step:{s['e2'].id}",
                f"finding:{lab['finding'].id}",
                "issue:1",
            ],
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["item_count"] == 4
    story = client.get(URL).json()
    ev = next(x for x in story["stages"] if x["stage"] == "eval")
    assert ev["abstract"] == "We test the model on all regions."
    assert ev["chapters"] == 1 and ev["unsorted"] == 0 and ev["here"]

    view = client.get(f"{URL}/stages/eval").json()
    card = view["chapters"][0]
    assert card["kind"] == "chapter" and card["key"] == "1" and card["status"] == "active"
    assert card["counts"]["by_type"] == {"step": 2, "finding": 1, "issue": 1}
    key_types = [k["type"] for k in card["key_items"]]
    assert key_types == ["finding", "issue"]  # decisions and results first
    assert card["start_date"] == _ago(5).date().isoformat()
    assert view["unsorted"] == []

    items = client.get(f"{URL}/groups/1").json()["items"]
    assert [i["type"] for i in items][-1] in ("finding", "issue")
    assert {i["ref"] for i in items} >= {"issue:1", f"step:{s['e1'].id}"}
    assert next(i for i in items if i["type"] == "issue")["key"] is True

    # a done chapter in data makes the data stage done; a train item put in a data chapter
    # follows the chapter's stage
    client.post(
        f"{URL}/chapters",
        json={
            "title": "Inputs",
            "stage": "data",
            "status": "done",
            "items": [f"step:{s['d1'].id}", f"step:{s['t1'].id}"],
        },
    )
    story = client.get(URL).json()
    data_stage = next(x for x in story["stages"] if x["stage"] == "data")
    assert data_stage["status"] == "done" and data_stage["chapters"] == 1
    assert data_stage["counts"]["by_type"]["step"] == 5


def test_assign_move_unassign_and_item_endpoint(client, login, lab, db):
    login(client, lab["eve"])
    s = lab["steps"]
    a = client.post(f"{URL}/chapters", json={"title": "A", "stage": "data"}).json()
    b = client.post(f"{URL}/chapters", json={"title": "B", "stage": "data"}).json()
    refs = [f"step:{s['d1'].id}", f"step:{s['d2'].id}", "decision:1"]
    r = client.post(f"{URL}/assign", json={"refs": refs, "chapter": "1"})
    assert r.status_code == 200, r.text
    assert r.json() == {
        "chapter": {**r.json()["chapter"], "number": 1},
        "assigned": 3,
        "moved": 0,
        "unchanged": 0,
    }
    # again: nothing changes
    assert (
        client.post(f"{URL}/assign", json={"refs": refs, "chapter": "1"}).json()["unchanged"] == 3
    )
    # move one to B: an item is in one chapter at a time
    r = client.post(f"{URL}/assign", json={"refs": [refs[0]], "chapter": b["id"]})
    assert r.json()["moved"] == 1
    info = client.get(f"{URL}/item", params={"type": "step", "id": s["d1"].id}).json()
    assert info["in_story"] and [c["number"] for c in info["chapters"]] == [2]
    info = client.get(f"{URL}/item", params={"type": "decision", "id": lab["decision"].id}).json()
    assert [c["title"] for c in info["chapters"]] == ["A"]
    assert (
        client.get(f"{URL}/item", params={"type": "dataset", "id": "x"}).json()["in_story"] is False
    )
    assert client.get(f"{URL}/item", params={"type": "step", "id": "nope"}).status_code == 404
    # take out of every chapter
    r = client.post(f"{URL}/assign", json={"refs": refs, "chapter": None})
    assert r.json()["moved"] == 3
    db.rollback()
    assert db.scalars(select(Link).where(Link.rel == "part_of")).all() == []
    added = _events(db, lab["p"].id, "chapter.items_added")
    removed = _events(db, lab["p"].id, "chapter.items_removed")
    assert len(added) == 2 and len(removed) == 3
    assert added[0].entity_id == a["id"] and added[0].stage == "data"
    assert "Added 3 items" in added[0].summary
    # bad refs
    assert client.post(f"{URL}/assign", json={"refs": ["step"], "chapter": "1"}).status_code == 422
    assert client.post(f"{URL}/assign", json={"refs": refs, "chapter": "9"}).status_code == 422
    assert client.post(f"{URL}/assign", json={"refs": [], "chapter": "1"}).status_code == 422


def test_delete_chapter_makes_items_unsorted(client, login, lab):
    login(client, lab["eve"])
    s = lab["steps"]
    client.post(
        f"{URL}/chapters",
        json={
            "title": "T",
            "stage": "train",
            "items": [f"step:{s['t1'].id}", f"step:{s['t2'].id}"],
        },
    )
    assert (
        next(x for x in client.get(URL).json()["stages"] if x["stage"] == "train")["unsorted"] == 0
    )
    client.delete(f"{URL}/chapters/1")
    train = next(x for x in client.get(URL).json()["stages"] if x["stage"] == "train")
    assert train["unsorted"] == 2 and train["chapters"] == 0


def test_tasks_and_ideas_only_show_in_chapters(client, login, lab, db, actor_for):
    t = Task(
        project_id=lab["p"].id,
        number=1,
        title="Write report",
        stage="write",
        **actor_for(lab["ana"]).creator_fields(),
    )
    db.add(t)
    db.commit()
    login(client, lab["eve"])
    write = next(x for x in client.get(URL).json()["stages"] if x["stage"] == "write")
    assert write["counts"]["total"] == 0  # tasks are plans, not part of the automatic log
    client.post(f"{URL}/chapters", json={"title": "Paper", "stage": "write", "items": ["task:1"]})
    write = next(x for x in client.get(URL).json()["stages"] if x["stage"] == "write")
    assert write["counts"]["by_type"] == {"task": 1}


# --------------------------------------------------------------------------- suggestions


def test_suggestions_are_deterministic_and_split_on_gaps(client, login, lab):
    login(client, lab["eve"])
    one = client.get(f"{URL}/suggestions").json()
    assert one == client.get(f"{URL}/suggestions").json()
    by_stage: dict[str, list] = {}
    for sug in one:
        by_stage.setdefault(sug["stage"], []).append(sug)
    # data: two bursts (gap of ~38 days) -> two suggestions; train one; eval one
    assert len(by_stage["data"]) == 2
    assert len(by_stage["train"]) == 1 and len(by_stage["eval"]) == 1
    second_data = by_stage["data"][1]
    assert second_data["title"] == "Use a 1 km grid"  # named after its decision
    assert len(second_data["refs"]) == 3
    assert by_stage["train"][0]["title"].startswith("Train work, ")
    assert by_stage["train"][0]["status"] == "done"
    assert by_stage["eval"][0]["status"] == "active"
    assert by_stage["eval"][0]["title"] == "Model beats baseline"
    starts = [sug["start_date"] for sug in one]
    assert starts == sorted(starts)


def test_accept_suggestions(client, login, lab, db):
    login(client, lab["eve"])
    sugs = client.get(f"{URL}/suggestions").json()
    keys = [sug["key"] for sug in sugs]
    r = client.post(f"{URL}/suggestions/accept", json={"keys": keys})
    assert r.status_code == 201, r.text
    created = r.json()
    assert [c["number"] for c in created] == list(range(1, len(sugs) + 1))
    assert sum(c["item_count"] for c in created) == sum(len(s["refs"]) for s in sugs)
    story = client.get(URL).json()
    assert story["chapters"] == len(sugs)
    assert client.get(f"{URL}/suggestions").json() == []
    # a stale key
    r = client.post(f"{URL}/suggestions/accept", json={"keys": keys[:1]})
    assert r.status_code == 409


# --------------------------------------------------------------------------- permissions


def test_roles(client, login, lab, new_client):
    for user, read, write in (
        ("ana", 200, 201),
        ("eve", 200, 201),
        ("cid", 200, 403),  # commenter
        ("vic", 200, 403),  # viewer
        ("sam", 404, 404),  # not a member of a private project
    ):
        c = login(new_client(), lab[user])
        assert c.get(URL).status_code == read, user
        assert c.get(f"{URL}/stages/eval").status_code == read, user
        r = c.post(f"{URL}/chapters", json={"title": f"by {user}"})
        assert r.status_code == write, (user, r.text)
    vic = login(new_client(), lab["vic"])
    assert vic.post(f"{URL}/assign", json={"refs": ["issue:1"], "chapter": "1"}).status_code == 403
    assert vic.patch(f"{URL}/chapters/1", json={"title": "x"}).status_code == 403
    assert vic.delete(f"{URL}/chapters/1").status_code == 403
    assert vic.post(f"{URL}/suggestions/accept", json={"keys": ["x"]}).status_code == 403


def test_anonymous_reads_public_story_only(lab, anon_client, db, make_project):
    assert anon_client.get(URL).status_code == 404  # private
    open_p = make_project(lab["ana"], "public", slug="open")
    db.add(Chapter(project_id=open_p.id, number=1, title="Open chapter", stage="data"))
    db.commit()
    r = anon_client.get("/api/projects/open/story")
    assert r.status_code == 200 and r.json()["chapters"] == 1
    assert anon_client.get("/api/projects/open/story/chapters").json()[0]["title"] == "Open chapter"
    r = anon_client.post("/api/projects/open/story/chapters", json={"title": "x"})
    assert r.status_code == 401


def test_private_isolation(client, login, lab, db, make_project, actor_for):
    other = make_project(lab["ana"], "private", slug="other")
    secret = Step(
        project_id=other.id,
        title="Secret step",
        stage="data",
        **actor_for(lab["ana"]).creator_fields(),
    )
    db.add(secret)
    db.commit()
    login(client, lab["eve"])
    client.post(f"{URL}/chapters", json={"title": "A"})
    # a ref from another project is not found here
    r = client.post(f"{URL}/assign", json={"refs": [f"step:{secret.id}"], "chapter": "1"})
    assert r.status_code == 422
    assert client.get("/api/projects/other/story").status_code == 404
    titles = [
        i["title"]
        for g in client.get(f"{URL}/stages/data").json()["unsorted"]
        for i in client.get(f"{URL}/groups/{g['key']}").json()["items"]
    ]
    assert "Secret step" not in titles


def test_guest_with_story_scope(lab, db, make_user, add_member, login, new_client):
    gus = make_user("gus@example.org", "Gus")
    m = add_member(lab["p"], gus, "guest")
    m.scopes = ["story"]
    db.commit()
    c = login(new_client(), gus)
    assert c.get(URL).status_code == 200
    assert c.get("/api/projects/lab/story/chapters").status_code == 200
    assert c.post(f"{URL}/chapters", json={"title": "x"}).status_code in (403, 404)


def test_archived_project_is_read_only(client, login, lab, db):
    lab["p"].archived_at = utcnow()
    db.commit()
    login(client, lab["eve"])
    assert client.get(URL).status_code == 200
    assert client.post(f"{URL}/chapters", json={"title": "x"}).status_code == 409


# --------------------------------------------------------------------------- MCP (agent actor)


def test_mcp_tools_agent(lab, make_agent_token, db):
    tok = make_agent_token(lab["eve"])
    s = lab["steps"]
    out = run_tool(
        "create_chapter",
        tok.token,
        project="lab",
        title="Training runs",
        stage="train",
        status="active",
        start_date=_ago(50).date().isoformat(),
        items=[f"step:{s['t1'].id}"],
    )
    assert out["ref"] == "chapter:1" and out["url"].startswith("http://testserver/p/lab/story")
    out = run_tool(
        "assign_to_chapter", tok.token, project="lab", refs=[f"step:{s['t2'].id}"], chapter="1"
    )
    assert out["assigned"] == 1
    out = run_tool(
        "update_chapter",
        tok.token,
        project="lab",
        chapter="1",
        summary="Two models were trained. The bigger one is better.",
        status="done",
    )
    assert out["status"] == "done"
    one = run_tool("get_story", tok.token, project="lab")
    assert one["level"] == 1 and one["chapters"] == 1
    train = next(x for x in one["stages"] if x["stage"] == "train")
    assert train["abstract"] == "Two models were trained."
    two = run_tool("get_story", tok.token, project="lab", level=2, stage="train")
    assert two["chapters"][0]["url"].startswith("http://testserver/")
    three = run_tool("get_story", tok.token, project="lab", level=3, chapter="1")
    assert [i["title"] for i in three["items"]] == ["Train baseline", "Train bigger model"]
    sug = run_tool("suggest_chapters", tok.token, project="lab")
    assert sug["total"] >= 1 and all(x["stage"] != "train" for x in sug["suggestions"])

    ev = _events(db, lab["p"].id, "chapter.created")[0]
    assert ev.actor_agent_id == tok.agent_id and ev.actor_user_id == lab["eve"].id
    with pytest.raises(CairnToolError):
        run_tool("get_story", tok.token, project="lab", level=2)
    with pytest.raises(CairnToolError):
        run_tool("update_chapter", tok.token, project="lab", chapter="7", title="x")
    with pytest.raises(CairnToolError):
        run_tool("assign_to_chapter", tok.token, project="lab", refs=["dataset:x"], chapter="1")


def test_mcp_viewer_and_read_only_token(lab, make_agent_token):
    vic = make_agent_token(lab["vic"])
    assert run_tool("get_story", vic.token, project="lab")["level"] == 1
    with pytest.raises(CairnToolError):
        run_tool("create_chapter", vic.token, project="lab", title="x")
    ro = make_agent_token(lab["eve"], scopes=("read",), agent_name="reader")
    with pytest.raises(CairnToolError):
        run_tool("create_chapter", ro.token, project="lab", title="x")


# --------------------------------------------------------------------------- wikilinks / entity


def test_chapter_entity_resolves(client, login, lab):
    login(client, lab["eve"])
    client.post(f"{URL}/chapters", json={"title": "Global evaluation", "stage": "eval"})
    r = client.get("/api/projects/lab/entities/chapter/1")
    assert r.status_code == 200 and r.json()["title"] == "Global evaluation"
    assert r.json()["url"] == "/p/lab/story?chapter=1"


def test_meeting_and_run_stage_inference(client, login, lab, db, actor_for):
    who = actor_for(lab["ana"]).creator_fields()
    db.add(Meeting(project_id=lab["p"].id, date=_ago(49).date(), title="Training sync", **who))
    db.add(Run(project_id=lab["p"].id, name="r1", started_at=_ago(4), **who))
    db.commit()
    login(client, lab["vic"])
    stages = {s["stage"]: s for s in client.get(URL).json()["stages"]}
    assert stages["train"]["counts"]["by_type"].get("meeting") == 1
    # a run without steps counts as training work
    assert stages["train"]["counts"]["by_type"].get("run") == 1


def test_first_sentence_and_auto_line():
    from cairn.api.story import CountsOut, auto_line, first_sentence

    assert first_sentence("## Big *goal*\n\nmore") == "Big goal"
    assert first_sentence("See [the doc](http://x). Next.") == "See the doc."
    assert first_sentence("") == ""
    line = auto_line(
        CountsOut(by_type={"step": 9, "decision": 2, "issue": 1}, open_issues=1), date(2020, 9, 1)
    )
    assert line == "9 steps, 2 decisions, 1 open issue since Sep 2020"


def test_stage_is_done_when_a_later_stage_started(client, login, lab, db, actor_for):
    who = actor_for(lab["ana"]).creator_fields()
    p = lab["p"]
    # recent work in "code", then "write" started after it: code is done (work moved on);
    # an open step keeps a stage active
    db.add(Step(project_id=p.id, title="Refactor", stage="code", started_at=_ago(2.5), **who))
    db.add(Step(project_id=p.id, title="Outline", stage="write", started_at=_ago(1), **who))
    db.add(
        Step(
            project_id=p.id,
            title="Plan",
            stage="design",
            status="planned",
            started_at=_ago(9),
            **who,
        )
    )
    db.commit()
    login(client, lab["vic"])
    stages = {s["stage"]: s for s in client.get(URL).json()["stages"]}
    assert stages["code"]["status"] == "done"
    assert stages["design"]["status"] == "active"
    assert stages["write"]["status"] == "active"


def test_planned_chapter_does_not_start_a_stage(client, login, lab, db, actor_for):
    """A stage whose only chapter is planned is "not started", also when the chapter holds an
    open task; done chapters stay done with left-over tasks (only open issues keep them active)."""
    who = actor_for(lab["ana"]).creator_fields()
    p = lab["p"]
    plan = Task(project_id=p.id, number=1, title="Write the report", status="todo", **who)
    left = Task(project_id=p.id, number=2, title="Tidy the data code", status="todo", **who)
    db.add_all([plan, left])
    db.commit()
    login(client, lab["eve"])
    client.post(f"{URL}/chapters", json={"title": "Report", "stage": "write"})
    r = client.post(f"{URL}/assign", json={"refs": ["task:1"], "chapter": "1"})
    assert r.status_code == 200, r.text
    s = lab["steps"]
    client.post(f"{URL}/chapters", json={"title": "Inputs", "stage": "data", "status": "done"})
    refs = [f"step:{s[k].id}" for k in ("d1", "d2", "d3", "d4")] + ["task:2"]
    assert client.post(f"{URL}/assign", json={"refs": refs, "chapter": "2"}).status_code == 200
    story = client.get(URL).json()
    stages = {x["stage"]: x for x in story["stages"]}
    assert stages["write"]["status"] == "not_started"
    assert stages["data"]["status"] == "done"
    assert story["here"] != "write"


def test_suggestion_title_for_a_long_run_of_steps(client, login, lab, db, actor_for):
    """One result at the end of many steps does not name the whole group (after a git import
    most steps are in one stage); the title says the stage, the time and the step count."""
    who = actor_for(lab["ana"]).creator_fields()
    p = lab["p"]
    for k in range(8):
        db.add(
            Step(
                project_id=p.id,
                title=f"Scaffold part {k}",
                stage="code",
                started_at=_ago(30 - k * 0.1),
                **who,
            )
        )
    db.add(
        Finding(
            project_id=p.id,
            title="Loss with stations works",
            stage="code",
            created_at=_ago(29),
            **who,
        )
    )
    db.commit()
    login(client, lab["eve"])
    code = [s for s in client.get(f"{URL}/suggestions").json() if s["stage"] == "code"]
    assert len(code) == 1
    assert code[0]["title"].startswith("Code work, ") and code[0]["title"].endswith("(8 steps)")
