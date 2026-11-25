"""Release 0.2.0 gate: the cross-lane parts.

- A handover survives a rebuild of the project from its folder into an empty database (the new
  assignee and owner from the item files, who answers for steps, datasets and results from the
  event log, and the Handover doc).
- MCP `register_run` sends the old status, so the last run of a group that an agent ends through
  MCP gives "sweep finished"; MCP `get_notifications` shows the folded group text.
- The new CLI commands and the MCP tool are registered.
"""

from __future__ import annotations

from sqlalchemy import select

from cairn.models.core import Project
from cairn.models.data import Issue
from cairn.models.docs import Doc
from cairn.models.ideas import Idea
from cairn.models.tasks import Task

P = "/api/projects/lab"


def test_rebuild_into_an_empty_db_keeps_the_handover(
    client, db, vault_dir, make_user, make_project, add_member, make_user_token
) -> None:
    from cairn import vault
    from cairn.vault import engine, reader

    ann = make_user("ann@example.org", "Ann")
    lena = make_user("lena@example.org", "Lena")
    tom = make_user("tom@example.org", "Tom")
    project = make_project(ann, slug="lab", name="Lab")
    add_member(project, lena, "editor")
    add_member(project, tom, "editor")
    h = {"ann": make_user_token(ann), "lena": make_user_token(lena), "tom": make_user_token(tom)}

    def post(who: str, path: str, body: dict) -> dict:
        r = client.post(f"{P}{path}", json=body, headers=h[who])
        assert r.status_code == 201, r.text
        return r.json()

    task = post("ann", "/tasks", {"title": "Clean the masks", "assignee_user_id": lena.id})
    issue = post("ann", "/issues", {"title": "NaN borders", "assignee_user_id": lena.id})
    idea = post("lena", "/ideas", {"title": "Try U-Net", "owner_user_id": lena.id})
    post("lena", "/steps/start", {"title": "Train U-Net", "why": "baseline"})
    post("lena", "/datasets", {"name": "Snow daily"})
    post("lena", "/findings", {"title": "U-Net beats the baseline"})
    # Tom has done something here: a rebuild into an empty database matches the people of
    # project.md to the actors of the event log by name (a member who never acted gets a new id)
    post("tom", "/steps", {"title": "Read the data docs", "why": "to start"})

    r = client.post(f"{P}/members/lena/handover", json={"to": "tom"}, headers=h["ann"])
    assert r.status_code == 200, r.text
    before_tom = client.get(f"{P}/members/tom/handover", headers=h["ann"]).json()["counts"]
    assert before_tom["steps"] == 1 and before_tom["datasets"] == 1 and before_tom["results"] == 1

    vault.flush_commits()
    pid = project.id
    with engine.mode(db, "off"):
        db.delete(db.get(Project, pid))
        db.commit()
    db.expire_all()
    assert db.get(Project, pid) is None
    report = reader.rebuild_project(db, vault_dir / "lab")
    db.commit()
    db.expire_all()
    assert report["problems"] == [], report["problems"]

    assert db.get(Task, task["id"]).assignee_user_id == tom.id
    assert db.get(Issue, issue["id"]).assignee_user_id == tom.id
    assert db.get(Idea, idea["id"]).owner_user_id == tom.id
    titles = [d.title for d in db.scalars(select(Doc).where(Doc.project_id == pid))]
    assert "Handover: Lena to Tom" in titles
    # who answers for the step, dataset and result: from the event log in the folder
    after_tom = client.get(f"{P}/members/tom/handover", headers=h["ann"]).json()["counts"]
    assert after_tom == before_tom
    assert client.get(f"{P}/members/lena/handover", headers=h["ann"]).json()["total"] == 0


def test_mcp_register_run_ends_a_sweep_and_get_notifications_shows_the_group(
    client, make_user, make_project, make_agent_token
) -> None:
    from cairn import mcp_server

    ana = make_user("ana@example.org", "Ana Arts")
    p = make_project(ana, slug="river")
    bot = make_agent_token(ana, scopes=("read", "write"))

    def reg(name: str, status: str, reason: str | None = None) -> None:
        mcp_server.run_tool(
            "register_run",
            bot.token,
            project=p.slug,
            name=name,
            group="lr-sweep",
            intent="find a stable lr",
            status=status,
            **({"end_reason": reason} if reason else {}),
        )

    for i in range(3):
        reg(f"lr-{i}", "running")
    reg("lr-0", "failed", "CUDA out of memory")
    out = mcp_server.run_tool("get_notifications", bot.token, project=p.slug)
    runs = [n for n in out["items"] if n["reason"] == "run"]
    assert len(runs) == 1
    assert runs[0]["title"] == "Runs in lr-sweep"
    assert runs[0]["summary"] == "1 failed: OOM; 2 still running"
    assert runs[0]["url"].endswith("/p/river/runs?group=lr-sweep")
    assert runs[0]["group"]["running"] == 2

    reg("lr-1", "done")
    reg("lr-2", "done")  # the last running run ends through MCP: "sweep finished"
    out = mcp_server.run_tool("get_notifications", bot.token, project=p.slug)
    runs = [n for n in out["items"] if n["reason"] == "run"]
    assert len(runs) == 1
    assert runs[0]["summary"].startswith("sweep finished: 2 done, 1 failed")
    assert runs[0]["group"]["finished"] is True


def test_new_commands_and_tool_are_registered() -> None:
    from typer.main import get_command

    from cairn import cli, mcp_server
    from cairn.mcp_tools import load_all

    names = set(get_command(cli.app).commands)  # type: ignore[attr-defined]
    assert {"export", "handover", "brief", "search"} <= names
    brief = get_command(cli.app).commands["brief"]  # type: ignore[attr-defined]
    assert "--primer" in {o for p in brief.params for o in p.opts}
    load_all()
    assert "handover" in mcp_server.TOOLS
    assert "handover" in mcp_server.TOOLSETS["meetings"]
    assert len(mcp_server.TOOLSETS["meetings"]) <= 40
