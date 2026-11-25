"""Release 0.2.0, lane B: hand over the open work of a member who leaves (cairn/handover.py,
api/projects.py members, MCP `handover`, CLI `cairn handover`)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from typer.testing import CliRunner

from cairn.models.core import ApiToken, Event, Follow, Membership, Notification
from cairn.models.data import Dataset, Issue
from cairn.models.docs import Doc
from cairn.models.ideas import Idea
from cairn.models.log import Finding, Step
from cairn.models.tasks import Task

P = "/api/projects/lab"


@pytest.fixture
def team(client, db, make_user, make_project, add_member, make_user_token, make_agent_token):
    ann = make_user("ann@example.org", "Ann")
    lena = make_user("lena@example.org", "Lena")
    tom = make_user("tom@example.org", "Tom")
    vic = make_user("vic@example.org", "Vic")
    gus = make_user("gus@example.org", "Gus")
    project = make_project(ann, slug="lab", name="Lab")
    other = make_project(ann, slug="other", name="Other")
    add_member(project, lena, "editor")
    add_member(project, tom, "editor")
    add_member(project, vic, "viewer")
    m = add_member(project, gus, "guest")
    m.scopes = ["tasks"]
    db.commit()
    add_member(other, lena, "editor")
    h = {
        "ann": make_user_token(ann),
        "lena": make_user_token(lena),
        "tom": make_user_token(tom),
        "vic": make_user_token(vic),
        "gus": make_user_token(gus),
    }
    # Lena's agent: one token for all projects, one only for this project
    agent_all = make_agent_token(lena)
    agent_one = make_agent_token(lena)
    row = db.scalar(select(ApiToken).where(ApiToken.id == _token_id(db, agent_one.token)))
    row.project_ids = [project.id]
    db.commit()
    h["lena_agent"] = agent_all

    def post(who: str, path: str, body: dict) -> dict:
        r = client.post(f"{P}{path}", json=body, headers=h[who])
        assert r.status_code == 201, r.text
        return r.json()

    t1 = post("ann", "/tasks", {"title": "Clean the masks", "assignee_user_id": lena.id})
    post("ann", "/tasks", {"title": "Old work", "assignee_user_id": lena.id, "status": "done"})
    t3 = post(
        "lena",
        "/tasks",
        {"title": "Agent task", "assignee_agent_id": agent_all.agent_id},
    )
    post("ann", "/tasks", {"title": "Tom's task", "assignee_user_id": tom.id})
    issue = post("ann", "/issues", {"title": "NaN borders", "assignee_user_id": lena.id})
    idea = post("lena", "/ideas", {"title": "Try U-Net", "owner_user_id": lena.id})
    step = post("lena", "/steps/start", {"title": "Train U-Net", "why": "baseline"})
    post("lena", "/steps", {"title": "Done step", "why": "x"})
    ds = post("lena", "/datasets", {"name": "Snow daily"})
    res = post("lena", "/findings", {"title": "U-Net beats the baseline"})
    return {
        "client": client,
        "db": db,
        "h": h,
        "ann": ann,
        "lena": lena,
        "tom": tom,
        "vic": vic,
        "gus": gus,
        "project": project,
        "other": other,
        "agent_one": agent_one,
        "agent_all": agent_all,
        "t1": t1,
        "t3": t3,
        "issue": issue,
        "idea": idea,
        "step": step,
        "ds": ds,
        "res": res,
    }


def _token_id(db, raw: str) -> str:
    from cairn.auth import sha256_hex as hash_token

    return db.scalar(select(ApiToken.id).where(ApiToken.token_hash == hash_token(raw)))


def test_open_work_lists_every_kind(team) -> None:
    c, h, lena = team["client"], team["h"], team["lena"]
    r = c.get(f"{P}/members/{lena.id}/handover", headers=h["ann"])
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["counts"] == {
        "tasks": 2,
        "issues": 1,
        "ideas": 1,
        "steps": 1,
        "datasets": 1,
        "results": 1,
        "tokens": 2,
    }
    assert out["total"] == 9
    titles = {i["title"] for i in out["items"]["tasks"]}
    assert titles == {"Clean the masks", "Agent task"}
    assert out["items"]["steps"][0]["title"] == "Train U-Net"
    assert out["items"]["datasets"][0]["ref"] == "dataset:snow-daily"
    assert len(out["items"]["tokens"]) == 2 and out["can_hand_over"] is True
    assert {t["name"] for t in out["targets"]} == {"Ann", "Tom"}  # owners and editors only
    assert "2 open tasks" in out["summary"] and "2 agent tokens" in out["summary"]
    # a handle and an email work as well as the user id
    assert c.get(f"{P}/members/lena@example.org/handover", headers=h["ann"]).json()["total"] == 9
    # another member sees the list, but not the token names
    seen = c.get(f"{P}/members/{lena.id}/handover", headers=h["vic"]).json()
    assert seen["counts"]["tokens"] == 2 and seen["items"]["tokens"] == []
    assert seen["can_hand_over"] is False
    # guests see nothing
    assert c.get(f"{P}/members/{lena.id}/handover", headers=h["gus"]).status_code == 403


def test_remove_with_open_work_is_409_with_the_list(team) -> None:
    c, h, lena, db = team["client"], team["h"], team["lena"], team["db"]
    r = c.delete(f"{P}/members/{lena.id}", headers=h["ann"])
    assert r.status_code == 409, r.text
    body = r.json()
    assert "Lena has open work here" in body["detail"]
    assert body["open_items"]["tasks"] == 2 and body["open_items"]["tokens"] == 2
    assert body["handover"]["total"] == 9
    db.expire_all()
    assert db.scalar(select(Membership).where(Membership.user_id == lena.id).limit(1))
    # leaving yourself: the same
    r = c.delete(f"{P}/members/{lena.id}", headers=h["lena"])
    assert r.status_code == 409 and r.json()["detail"].startswith("You have open work")


def test_remove_with_skip_keeps_items_as_they_are(team) -> None:
    c, h, lena, db, project = (team[k] for k in ("client", "h", "lena", "db", "project"))
    r = c.delete(f"{P}/members/{lena.id}", params={"handover": "skip"}, headers=h["ann"])
    assert r.status_code == 204, r.text
    db.expire_all()
    assert (
        db.scalar(
            select(Membership).where(
                Membership.project_id == project.id, Membership.user_id == lena.id
            )
        )
        is None
    )
    assert db.get(Task, team["t1"]["id"]).assignee_user_id == lena.id
    r = c.delete(f"{P}/members/{lena.id}", params={"handover": "nope"}, headers=h["ann"])
    assert r.status_code == 422


def test_last_owner_check_comes_first(team) -> None:
    c, h, ann = team["client"], team["h"], team["ann"]
    c.post(f"{P}/tasks", json={"title": "Mine", "assignee_user_id": ann.id}, headers=h["ann"])
    r = c.delete(f"{P}/members/{ann.id}", headers=h["ann"])
    assert r.status_code == 400 and r.json()["detail"] == "A project needs at least one owner"
    r = c.post(
        f"{P}/members/{ann.id}/handover", json={"to": "tom", "remove": True}, headers=h["ann"]
    )
    assert r.status_code == 400
    assert team["db"].get(Task, team["t1"]["id"]).assignee_user_id == team["lena"].id


def test_hand_over_and_remove_moves_everything(team, vault_dir: Path) -> None:
    c, h, db = team["client"], team["h"], team["db"]
    lena, tom, project = team["lena"], team["tom"], team["project"]
    r = c.delete(f"{P}/members/{lena.id}", params={"handover_to": tom.email}, headers=h["ann"])
    assert r.status_code == 204, r.text
    db.expire_all()
    # removed
    assert (
        db.scalar(
            select(Membership).where(
                Membership.project_id == project.id, Membership.user_id == lena.id
            )
        )
        is None
    )
    # tasks, issues, ideas: the new person
    t1, t3 = db.get(Task, team["t1"]["id"]), db.get(Task, team["t3"]["id"])
    assert (t1.assignee_user_id, t1.assignee_agent_id) == (tom.id, None)
    assert (t3.assignee_user_id, t3.assignee_agent_id) == (tom.id, None)
    assert db.get(Issue, team["issue"]["id"]).assignee_user_id == tom.id
    assert db.get(Idea, team["idea"]["id"]).owner_user_id == tom.id
    # steps, datasets, results keep their author; Tom follows them
    step = db.get(Step, team["step"]["id"])
    assert step.status == "running" and step.created_by_user_id == lena.id
    assert db.get(Dataset, team["ds"]["id"]).created_by_user_id == lena.id
    assert db.get(Finding, team["res"]["id"]).created_by_user_id == lena.id
    follows = {
        (f.target_type, f.target_id)
        for f in db.scalars(select(Follow).where(Follow.user_id == tom.id))
    }
    assert {
        ("step", team["step"]["id"]),
        ("dataset", team["ds"]["id"]),
        ("finding", team["res"]["id"]),
    } <= follows
    # tokens: the one for this project only is revoked; the one for all projects stays so
    # (Lena left: it stops working here and still works in projects she joins later)
    one = db.get(ApiToken, _token_id(db, team["agent_one"].token))
    every = db.get(ApiToken, _token_id(db, team["agent_all"].token))
    assert one.revoked_at is not None
    assert every.revoked_at is None and every.project_ids is None
    assert c.get(f"{P}/tasks", headers=team["agent_all"]).status_code == 404
    assert c.get("/api/projects/other/tasks", headers=team["agent_all"]).status_code == 200
    # events: one per item and one summary; Tom gets one notification for it
    kinds = [e.kind for e in db.scalars(select(Event).where(Event.project_id == project.id))]
    assert kinds.count("task.handed_over") == 2
    for k in ("issue", "idea", "step", "dataset", "finding"):
        assert f"{k}.handed_over" in kinds
    assert "member.handed_over" in kinds and "member.removed" in kinds
    summary = db.scalar(select(Event).where(Event.kind == "member.handed_over"))
    assert summary.payload["to_user_id"] == tom.id and summary.payload["counts"]["tasks"] == 2
    assert {t["action"] for t in summary.payload["tokens"]} == {"revoked", "other projects only"}
    notes = list(
        db.scalars(
            select(Notification).where(
                Notification.user_id == tom.id, Notification.event_id == summary.id
            )
        )
    )
    assert len(notes) == 1
    # the Handover doc lists the items and has the human sections
    doc = db.get(Doc, summary.entity_id)
    assert doc.title == "Handover: Lena to Tom"
    for needle in ("[[task:1|", "[[issue:1|", "[[dataset:snow-daily|", "## Known quirks"):
        assert needle in doc.body
    # the files: assignee and owner are written to the front matter
    from cairn.vault import context as vctx

    tom_handle = vctx.handle_of(db, project.id, tom.id)
    task_file = next((vault_dir / "lab" / "tasks").glob("0001-*.md")).read_text()
    front = task_file.split("---")[1]
    assert any(line.startswith("assignee:") and tom_handle in line for line in front.splitlines())
    idea_file = next((vault_dir / "lab" / "ideas").glob("0001-*.md")).read_text()
    front = idea_file.split("---")[1]
    assert any(line.startswith("owner:") and tom_handle in line for line in front.splitlines())
    assert any("handover" in p.name for p in (vault_dir / "lab" / "docs").glob("*.md"))


def test_rebuild_from_the_folder_keeps_the_handover(team) -> None:
    c, h, db, tom = team["client"], team["h"], team["db"], team["tom"]
    r = c.post(f"{P}/members/lena/handover", json={"to": "tom"}, headers=h["ann"])
    assert r.status_code == 200, r.text
    assert c.post(f"{P}/vault/rebuild", headers=h["ann"]).status_code == 200
    db.expire_all()
    assert db.get(Task, team["t1"]["id"]).assignee_user_id == tom.id
    assert db.get(Idea, team["idea"]["id"]).owner_user_id == tom.id
    assert db.get(Issue, team["issue"]["id"]).assignee_user_id == tom.id
    # who answers for the step, dataset and result comes from the event log: kept too
    counts = c.get(f"{P}/members/tom/handover", headers=h["ann"]).json()["counts"]
    assert counts["steps"] == 1 and counts["datasets"] == 1 and counts["results"] == 1
    assert c.get(f"{P}/members/lena/handover", headers=h["ann"]).json()["total"] == 0


def test_post_handover_keeps_the_member_and_can_stop_steps(team) -> None:
    c, h, db, lena = team["client"], team["h"], team["db"], team["lena"]
    r = c.post(
        f"{P}/members/@lena/handover", json={"to": "Tom", "stop_steps": True}, headers=h["ann"]
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["moved"]["tasks"] == 2 and out["steps_stopped"] == 1
    assert out["tokens_revoked"] == 1 and out["tokens_narrowed"] == 1
    assert out["removed"] is False and out["doc"]["title"] == "Handover: Lena to Tom"
    assert out["message"].startswith("Handed over 2 open tasks")
    db.expire_all()
    step = db.get(Step, team["step"]["id"])
    assert step.status == "abandoned" and "Stopped at the handover" in step.outcome
    assert step.created_by_user_id == lena.id
    assert db.scalar(select(Membership).where(Membership.user_id == lena.id).limit(1))
    # nothing open any more: a second handover changes nothing and makes no doc
    again = c.post(f"{P}/members/{lena.id}/handover", json={"to": "tom"}, headers=h["ann"])
    assert again.status_code == 200 and again.json()["doc"] is None
    assert again.json()["message"] == "Lena had nothing open."
    # the member can be removed now without a handover
    assert c.delete(f"{P}/members/{lena.id}", headers=h["ann"]).status_code == 204


def test_handed_over_items_become_the_new_persons_open_work(team) -> None:
    c, h, ann, tom = team["client"], team["h"], team["ann"], team["tom"]
    before = c.get(f"{P}/members/tom/handover", headers=h["ann"]).json()
    assert before["counts"]["tasks"] == 1 and before["counts"]["steps"] == 0
    assert (
        c.post(f"{P}/members/lena/handover", json={"to": "tom"}, headers=h["ann"]).status_code
        == 200
    )
    lena = c.get(f"{P}/members/lena/handover", headers=h["ann"]).json()
    assert lena["total"] == 0 and lena["summary"] == "nothing open"
    now = c.get(f"{P}/members/tom/handover", headers=h["ann"]).json()["counts"]
    assert now == {
        "tasks": 3, "issues": 1, "ideas": 1, "steps": 1, "datasets": 1, "results": 1, "tokens": 0
    }  # fmt: skip
    # Tom leaves too: everything goes on to Ann, and the author is still Lena
    r = c.delete(f"{P}/members/{tom.id}", params={"handover_to": ann.id}, headers=h["ann"])
    assert r.status_code == 204, r.text
    ann_work = c.get(f"{P}/members/ann/handover", headers=h["ann"]).json()["counts"]
    assert ann_work["steps"] == 1 and ann_work["datasets"] == 1 and ann_work["results"] == 1
    db = team["db"]
    db.expire_all()
    assert db.get(Step, team["step"]["id"]).created_by_user_id == team["lena"].id
    titles = [d.title for d in db.scalars(select(Doc).where(Doc.title.like("Handover:%")))]
    assert sorted(titles) == ["Handover: Lena to Tom", "Handover: Tom to Ann"]


def test_who_may_hand_over(team) -> None:
    c, h, lena, tom = team["client"], team["h"], team["lena"], team["tom"]
    url = f"{P}/members/{lena.id}/handover"
    # an editor cannot hand over someone else
    assert c.post(url, json={"to": "tom"}, headers=h["tom"]).status_code == 403
    # a viewer cannot take over work; nor can the person themselves or a stranger
    assert c.post(url, json={"to": "vic"}, headers=h["ann"]).status_code == 422
    assert c.post(url, json={"to": "lena"}, headers=h["ann"]).status_code == 422
    assert c.post(url, json={"to": "nobody"}, headers=h["ann"]).status_code == 422
    # an agent token never hands over
    r = c.post(url, json={"to": "tom"}, headers=team["agent_all"])
    assert r.status_code == 403 and "Agent tokens cannot" in r.json()["detail"]
    # the person leaves and hands over in one call
    r = c.delete(f"{P}/members/{lena.id}", params={"handover_to": tom.id}, headers=h["lena"])
    assert r.status_code == 204, r.text
    assert c.get(f"{P}/members/{lena.id}/handover", headers=h["ann"]).status_code == 404


@pytest.fixture
def handover_tool():
    """The MCP tool. Until mcp_tools/__init__.py lists the module, import it here and take it
    away again, so the toolset tests of other files see the same tools as before."""
    import importlib
    import sys

    from cairn import mcp_server, mcp_tools

    listed = "cairn.mcp_tools.handover" in (*mcp_tools.MODULES, *mcp_tools.OPTIONAL_MODULES)
    had = "handover" in mcp_server.TOOLS
    importlib.import_module("cairn.mcp_tools.handover")
    yield mcp_server
    if not listed and not had:
        mcp_server.TOOLS.pop("handover", None)
        sys.modules.pop("cairn.mcp_tools.handover", None)


def test_mcp_handover_is_read_only(team, handover_tool) -> None:
    mcp_server = handover_tool

    out = mcp_server.run_tool("handover", team["agent_all"].token, project="lab", person="me")
    assert out["total"] == 9 and out["person"]["name"] == "Lena"
    assert any(i["ref"] == "task:1" for i in out["items"])
    assert any(i["kind"] == "tokens" for i in out["items"])  # its own person: token names
    assert "cairn handover" in out["how_to_hand_over"]
    spec = mcp_server.TOOLS["handover"]
    assert spec.write is False


def test_mcp_handover_for_another_member_hides_token_names(
    team, make_agent_token, handover_tool
) -> None:
    mcp_server = handover_tool

    vic_agent = make_agent_token(team["vic"], scopes=("read",), agent_name="codex", kind="codex")
    out = mcp_server.run_tool("handover", vic_agent.token, project="lab", person="lena")
    assert out["counts"]["tokens"] == 2
    assert not any(i["kind"] == "tokens" for i in out["items"])


# --------------------------------------------------------------------------- CLI


@pytest.fixture
def cli_env(app, tmp_path: Path, monkeypatch):
    from cairn import cli

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CAIRN_CONFIG", str(tmp_path / "cfg" / "config.toml"))
    monkeypatch.setenv("CAIRN_OUTBOX", str(tmp_path / "outbox"))
    for var in ("CAIRN_AGENT", "CAIRN_OFFLINE", "CAIRN_RUN_ID", "CAIRN_STEP", "CAIRN_SESSION"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CAIRN_URL", "http://testserver")
    monkeypatch.setenv("CAIRN_PROJECT", "lab")
    clients: list[TestClient] = []

    def factory(base_url: str, headers: dict[str, str]):
        c = TestClient(app, base_url=base_url, headers=headers)
        clients.append(c)
        return c

    monkeypatch.setattr(cli, "CLIENT_FACTORY", factory)
    yield monkeypatch
    for c in clients:
        c.close()


def _cli_app():
    import typer

    from cairn import cli_export

    app = typer.Typer()
    cli_export.register(app)

    @app.callback()
    def _root() -> None:  # a group, so the command name is part of the call
        pass

    return app


def test_cli_handover_lists_and_hands_over(team, cli_env) -> None:
    cli_env.setenv("CAIRN_TOKEN", team["h"]["ann"].token)
    runner = CliRunner()
    app = _cli_app()
    res = runner.invoke(app, ["handover", "lena"])
    assert res.exit_code == 0, res.output
    assert "Lena has 2 open tasks" in res.output and "task:1" in res.output
    assert "Can take over: Ann, Tom" in res.output
    res = runner.invoke(app, ["handover", "lena", "--to", "tom", "--yes"])
    assert res.exit_code == 0, res.output
    assert "Handed over 2 open tasks" in res.output and "Handover doc:" in res.output
    db = team["db"]
    db.expire_all()
    assert db.get(Task, team["t1"]["id"]).assignee_user_id == team["tom"].id
    # without --yes it asks; "n" stops it
    res = runner.invoke(app, ["handover", "tom", "--to", "ann"], input="n\n")
    assert res.exit_code != 0
    assert db.get(Task, team["t1"]["id"]).assignee_user_id == team["tom"].id


def test_cli_handover_json_and_remove(team, cli_env) -> None:
    import json

    cli_env.setenv("CAIRN_TOKEN", team["h"]["lena"].token)
    app = _cli_app()
    res = CliRunner().invoke(app, ["handover", "me", "--json"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["total"] == 9
    res = CliRunner().invoke(app, ["handover", "me", "--to", "tom", "--remove", "--yes"])
    assert res.exit_code == 0, res.output
    assert "You left the project." in res.output
