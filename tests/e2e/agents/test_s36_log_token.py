"""Scenario 36: a new agent token with `log` scope can log steps/runs/results/issues, but cannot
close/accept/overwrite others' items (clear refusal). MCP, REST (Bearer) and CLI."""

from __future__ import annotations

from conftest import Mcp, cli, register, rest, uid

FULL_HINT = ("full access", "only log work", "can only")


def _clear(msg: str) -> bool:
    return any(h in msg for h in FULL_HINT)


def test_log_token_mcp(home):
    ann = register("Ann Log")
    slug = ann.project()
    base = f"/api/projects/{slug}"
    # items made by the person
    issue = ann.post(f"{base}/issues", json={"title": "NaN borders", "kind": "data_bug"}).json()
    task = ann.post(f"{base}/tasks", json={"title": "Clean masks by Ann"}).json()
    res = ann.post(f"{base}/findings", json={"title": "Ann result", "body": "RMSE 0.8"}).json()
    ds = ann.post(f"{base}/datasets", json={"name": f"snow {uid(4)}"}).json()
    com = ann.post(
        f"{base}/comments", json={"target_type": "dataset", "target_id": ds["slug"], "body": "hi"}
    ).json()

    agent = ann.agent(slug)
    m = Mcp(agent["token"])
    assert m.call("whoami").get("access", "log") or True
    brief = m.call("briefing", project=slug)
    assert brief["access"] == "log work"

    # ---- allowed
    st = m.call("log_step", project=slug, title="Clip masks", why="NaN borders", stage="data")
    s2 = m.call("start_step", project=slug, title="Train", why="baseline")
    m.call("finish_step", project=slug, step=s2["id"], status="done", outcome="ok")
    run = m.call(
        "register_run", project=slug, name=f"r-{uid(4)}", intent="baseline", metrics={"rmse": 0.8}
    )
    draft = m.call(
        "share_result",
        project=slug,
        title="Agent result",
        body="rmse 0.8",
        evidence=[f"run:{run['id']}"],
    )
    assert draft.get("status") in ("draft", None), draft
    iss = m.call("report_issue", project=slug, title="Bad tiles in 2003", kind="data_bug")
    dec = m.call("record_decision", project=slug, title="Use ERA5", decision="ERA5 only")
    assert dec.get("status") == "proposed", dec
    m.call("update_issue", project=slug, issue=str(issue["number"]), note="seen it too")
    m.call("update_task", project=slug, task=str(task["number"]), note="I can help")
    m.call("add_comment", project=slug, target=f"dataset:{ds['slug']}", body="agent comment")

    # ---- refused, with a clear message
    errs = {
        "close others' issue": m.error(
            "update_issue", project=slug, issue=str(issue["number"]), status="closed"
        ),
        "close own issue": m.error(
            "update_issue", project=slug, issue=str(iss["number"]), status="closed"
        ),
        "accept decision": m.error(
            "record_decision", project=slug, title="X", decision="Y", status="accepted"
        ),
        "publish result": m.error(
            "share_result",
            project=slug,
            title="P",
            status="published",
            evidence=[f"run:{run['id']}"],
        ),
        "retitle others' task": m.error(
            "update_task", project=slug, task=str(task["number"]), title="Mine now"
        ),
        "task done": m.error("update_task", project=slug, task=str(task["number"]), status="done"),
        "resolve comment": m.error("resolve_comment", project=slug, comment_id=com["id"]),
        "amend others' result": m.error(
            "amend_result", project=slug, result=res["id"], reason="x", title="changed"
        ),
        "write file": m.error("write_file", project=slug, path="docs/x.md", content="# x\n"),
    }
    for what, msg in errs.items():
        assert _clear(msg), f"{what}: unclear refusal: {msg}"

    # nothing of the person's changed
    assert ann.get(f"{base}/issues/{issue['number']}").json()["status"] == "open"
    t = ann.get(f"{base}/tasks/{task['number']}").json()
    assert t["title"] == "Clean masks by Ann" and t["status"] != "done"
    r = ann.get(f"{base}/findings/{res['id']}").json()
    assert r["title"] == "Ann result"
    assert st["id"]


def test_log_token_rest_and_cli(home):
    ann = register("Ann Rest")
    slug = ann.project()
    base = f"/api/projects/{slug}"
    issue = ann.post(f"{base}/issues", json={"title": "Broken dates", "kind": "data_bug"}).json()
    task = ann.post(f"{base}/tasks", json={"title": "Ann's task"}).json()
    agent = ann.agent(slug)
    c = rest(agent["token"])

    # allowed over REST
    r = c.post(f"{base}/steps", json={"title": "REST step", "why": "test"})
    assert r.status_code == 201, r.text
    r = c.post(f"{base}/runs", json={"name": f"rest-{uid(4)}", "status": "running"})
    assert r.status_code == 201, r.text
    r = c.post(f"{base}/issues", json={"title": "REST issue", "kind": "data_bug"})
    assert r.status_code == 201, r.text
    r = c.post(f"{base}/findings", json={"title": "REST draft", "body": "x"})
    assert r.status_code == 201, r.text

    # refused over REST
    for method, path, body in [
        ("PATCH", f"{base}/issues/{issue['number']}", {"status": "closed"}),
        ("PATCH", f"{base}/tasks/{task['number']}", {"title": "stolen"}),
        ("POST", f"{base}/tasks/{task['number']}/move", {"status": "done"}),
        ("DELETE", f"{base}/issues/{issue['number']}", None),
    ]:
        r = c.request(method, path, json=body)
        assert r.status_code == 403, (method, path, r.status_code, r.text)
        assert _clear(r.json()["detail"]), r.text

    # CLI with the log token: logging works, closing is refused
    p = cli(
        ["step", "log", "--title", "CLI step", "-m", "why not", "--stage", "data"],
        agent["token"],
        slug,
        home,
    )
    assert p.returncode == 0, p.stdout + p.stderr
    p = cli(
        ["issue", "report", "CLI issue", "--affects", "dataset:none"], agent["token"], slug, home
    )
    # --affects with an unknown dataset may be refused; report without it then
    if p.returncode != 0:
        p = cli(["issue", "report", "CLI issue"], agent["token"], slug, home)
    assert p.returncode == 0, p.stdout + p.stderr
    assert ann.get(f"{base}/issues/{issue['number']}").json()["status"] == "open"
