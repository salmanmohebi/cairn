"""Night build item 7: the daily CLI commands (note, search, task, result add, decide,
step start/finish, open) against the app, with the request each one sends."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from typer.testing import CliRunner

from cairn import cli
from cairn.models.log import Finding, Run, Step
from cairn.models.tasks import Decision, Task

URL = "http://testserver"


class Recorder:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def last(self, method: str, suffix: str) -> dict:
        for c in reversed(self.calls):
            if c["method"] == method and c["path"].split("?")[0].endswith(suffix):
                return c
        raise AssertionError(
            f"no {method} ...{suffix} in {[(c['method'], c['path']) for c in self.calls]}"
        )


@pytest.fixture
def rec(app, tmp_path: Path, monkeypatch) -> Recorder:
    monkeypatch.setenv("CAIRN_CONFIG", str(tmp_path / "cfg" / "config.toml"))
    monkeypatch.setenv("CAIRN_OUTBOX", str(tmp_path / "outbox"))
    for var in ("CAIRN_URL", "CAIRN_TOKEN", "CAIRN_PROJECT", "CAIRN_OFFLINE", "CAIRN_RUN_ID",
                "CAIRN_STEP", "CAIRN_SESSION"):  # fmt: skip
        monkeypatch.delenv(var, raising=False)
    r = Recorder()
    clients: list[TestClient] = []

    class Client:
        def __init__(self, inner: TestClient, headers: dict[str, str]) -> None:
            self.inner, self.headers = inner, headers

        def request(self, method: str, path: str, **kw):
            r.calls.append({"method": method, "path": path, "json": kw.get("json"),
                            "params": kw.get("params"), "headers": dict(self.headers)})  # fmt: skip
            return self.inner.request(method, path, **kw)

    def factory(base_url: str, headers: dict[str, str]):
        c = TestClient(app, base_url=base_url, headers=headers)
        clients.append(c)
        return Client(c, headers)

    monkeypatch.setattr(cli, "CLIENT_FACTORY", factory)
    yield r
    for c in clients:
        c.close()


def invoke(*args: str, code: int = 0):
    res = CliRunner().invoke(cli.app, list(args))
    assert res.exit_code == code, f"exit {res.exit_code}\n{res.output}\n{res.exception!r}"
    return res


@pytest.fixture
def team(rec, db, make_user, make_project, make_agent_token, make_user_token, tmp_path,
         monkeypatch):  # fmt: skip
    from cairn.models.core import Membership

    ada = make_user("ada@example.org", "Ada Example")
    tom = make_user("tom@example.org", "Tom Lee")
    project = make_project(ada, slug="demo")
    db.add(Membership(project_id=project.id, user_id=tom.id, role="editor"))
    db.commit()
    agent = make_agent_token(ada)
    log_agent = make_agent_token(ada, scopes=("log",), agent_name="codex", kind="codex")
    person = make_user_token(ada)
    monkeypatch.chdir(tmp_path)
    return {"ada": ada, "tom": tom, "project": project, "agent": agent, "log": log_agent,
            "person": person}  # fmt: skip


def login(token) -> None:
    invoke("login", "--url", URL, "--token", token.token, "--project", "demo")


def _fresh(db):
    db.rollback()
    return db


def test_note_carries_commit_and_run(team, rec, db, tmp_path, monkeypatch):
    if shutil.which("git") is None:
        pytest.skip("git not available")
    login(team["agent"])
    for args in (["init", "-q"], ["config", "user.email", "a@b.c"], ["config", "user.name", "A"]):
        subprocess.run(["git", *args], cwd=tmp_path, check=True)
    (tmp_path / "x.txt").write_text("x")
    subprocess.run(["git", "add", "x.txt"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp_path, capture_output=True,
                            text=True, check=True).stdout.strip()  # fmt: skip
    monkeypatch.setenv("CAIRN_SESSION", "claude-abc")
    res = invoke("note", "Clipped the masks\nat 0 and 1", "--stage", "data", "--json")
    out = json.loads(res.stdout)
    call = rec.last("POST", "/api/projects/demo/steps")
    assert call["json"]["git_commit"] == commit and call["json"]["status"] == "done"
    assert call["json"]["title"] == "Clipped the masks" and call["json"]["how"] == "at 0 and 1"
    assert call["json"]["client_key"].startswith("cli:")
    step = _fresh(db).get(Step, out["id"])
    assert step.stage == "data" and step.git_commit == commit
    # inside cairn run: linked to the run
    run = Run(project_id=team["project"].id, name="r", status="running")
    db.add(run)
    db.commit()
    monkeypatch.setenv("CAIRN_RUN_ID", run.id)
    invoke("note", "epoch 3 looks odd")
    assert rec.last("POST", "/steps")["json"]["run_id"] == run.id


def test_search_finds_a_note(team, rec):
    login(team["agent"])
    invoke("note", "Glacier pixels are zero in 2003")
    res = invoke("search", "glacier", "--type", "step")
    assert "Glacier pixels are zero" in res.output
    call = rec.last("GET", "/search")
    assert call["params"]["types"] == "step" and call["params"]["q"] == "glacier"
    data = json.loads(invoke("search", "glacier", "--json").stdout)
    assert data["items"]
    assert "Nothing found" in invoke("search", "zzzqqq").output


def test_task_loop(team, rec, db):
    login(team["person"])
    res = invoke("task", "add", "Rerun the baseline", "--assign", "@tom", "--due", "2026-12-01",
                 "--json")  # fmt: skip
    task = json.loads(res.stdout)
    body = rec.last("POST", "/tasks")["json"]
    assert body["assignee_user_id"] == team["tom"].id and body["due_date"] == "2026-12-01"
    assert task["number"] == 1
    res = invoke("task", "ls")
    assert "#1" in res.output and "Rerun the baseline" in res.output
    assert rec.last("GET", "/tasks")["params"]["status"] == "backlog,todo,doing,review"
    invoke("task", "claim", "1")
    assert _fresh(db).scalar(select(Task)).status == "doing"
    invoke("task", "done", "#1", "--note", "done on daint")
    assert _fresh(db).scalar(select(Task)).status == "done"
    assert rec.last("POST", "/comments")["json"]["body"] == "done on daint"
    assert "No tasks" in invoke("task", "ls").output
    invoke("task", "add", "x", "--assign", "@nobody", code=1)


def test_result_add_with_best_run_and_check_request(team, rec, db):
    login(team["agent"])
    p = team["project"]
    for name, rmse in (("a", 0.9), ("b", 0.7), ("c", 0.8)):
        db.add(Run(project_id=p.id, name=name, group="sw", status="done", metrics={"rmse": rmse}))
    db.commit()
    res = invoke("result", "add", "The new loss helps", "--group", "sw", "--best", "rmse",
                 "--request-check", "@tom", "--json")  # fmt: skip
    out = json.loads(res.stdout)
    body = rec.last("POST", "/findings")["json"]
    best = _fresh(db).scalar(select(Run).where(Run.name == "b"))
    assert body["evidence"] == [{"type": "run", "id": best.id}] and body["status"] == "draft"
    assert rec.last("POST", "/request-check")["json"]["user_ids"] == [team["tom"].id]
    assert out["check_requested"] is True
    f = _fresh(db).get(Finding, out["id"])
    assert f.status == "draft"
    invoke("result", "add", "x", "--group", "sw", code=1)  # --best missing


def test_decide_from_an_agent_is_proposed(team, rec, db):
    login(team["agent"])
    res = invoke("decide", "Use the 2020 split", "-m", "2021 has cloud gaps")
    assert "proposed: waits in To approve" in res.output
    assert rec.last("POST", "/decisions")["json"]["status"] == "proposed"
    d = _fresh(db).scalar(select(Decision).order_by(Decision.number.desc()))
    assert d.status == "proposed" and d.context == "2021 has cloud gaps"


def test_decide_with_log_token_is_proposed(team, rec, db):
    login(team["log"])
    res = invoke("decide", "Use the 2020 split", "-m", "2021 has cloud gaps")
    assert "proposed: waits in To approve" in res.output


def test_log_token_can_add_and_claim_task_but_not_done(team, rec, db):
    login(team["log"])
    out = json.loads(invoke("task", "add", "Check the 2021 tiles", "--json").stdout)
    assert out["status"] != "done"
    invoke("task", "claim", str(out["number"]))


def test_log_token_can_note_step_and_draft_result(team, rec, db):
    login(team["log"])
    invoke("note", "a note")
    sid = invoke("step", "start", "x").stdout.strip().splitlines()[0]
    invoke("step", "finish", sid)
    out = json.loads(invoke("result", "add", "claim", "--json").stdout)
    assert out["status"] == "draft"


def test_decide_as_person_is_accepted(team, rec, db):
    login(team["person"])
    out = json.loads(invoke("decide", "Mask glaciers", "-m", "zeros", "--json").stdout)
    assert out["status"] == "accepted"


def test_step_start_and_finish(team, rec, db, tmp_path):
    login(team["agent"])
    env_file = tmp_path / "env.sh"
    res = invoke("step", "start", "Train the unet", "-m", "baseline", "--env-file", str(env_file))
    sid = res.stdout.strip().splitlines()[0]
    assert env_file.read_text() == f"export CAIRN_STEP={sid}\n"
    assert rec.last("POST", "/steps/start")["json"]["why"] == "baseline"
    assert _fresh(db).get(Step, sid).status == "running"
    out = json.loads(invoke("step", "finish", "--last", "--outcome", "RMSE 0.81", "--json").stdout)
    assert out["status"] == "done"
    assert rec.last("POST", f"/steps/{sid}/finish")["json"]["outcome"] == "RMSE 0.81"
    invoke("step", "finish", "--status", "weird", code=1)


def test_open_prints_url(team, rec, db):
    login(team["agent"])
    out = json.loads(invoke("note", "A note", "--json").stdout)
    res = invoke("open", f"step:{out['id']}")
    assert res.output.strip() == f"{URL}/p/demo/steps/{out['id']}"
    invoke("open", "nonsense", code=1)
    invoke("open", "step:missing", code=1)


def test_session_header_from_env(team, rec, monkeypatch):
    monkeypatch.setattr(cli, "SESSION_ID", "claude-xyz")
    login(team["agent"])
    invoke("note", "hi")
    assert rec.last("POST", "/steps")["headers"]["X-Cairn-Session"] == "claude-xyz"
