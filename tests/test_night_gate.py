"""Night build, gate: the parts of the three lanes work together.

- A project rebuilt from its folder keeps the new run fields: run files (sha256, produced_by,
  caption), `rerun_of` / `rerun_kind` (+ the `reruns` link), `tracker_url`, `source`, config,
  seed, heartbeat, the reproduction verdict and the "newer run available" trust chip.
- A `log` token gets over REST what the MCP log tools allow: a proposed decision, a task (never
  done), a claim of a free task, a check request, files on its own runs.
- MCP `register_run(rerun_of=...)` links the rerun and records a reproduction verdict;
  `amend_result(swap_redo=true)` is "Use the new runs".
- `![[run:ID#file:fig.png]]`: GET /live/run/{id}?file= finds the file.
- Same-run check: another config is a new sweep point, not the same run.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select

from cairn import experiments as xp
from cairn import trust
from cairn.models import Attachment, Decision, Finding, Link, Project, Run, Task

P = "/api/projects/lab"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def lab(make_user, make_project, add_member, make_agent_token, new_client, login):
    ana = make_user("ana@example.org", "Ana")
    vic = make_user("vic@example.org", "Vic")
    p = make_project(ana, "private", slug="lab")
    add_member(p, vic, "editor")
    return {
        "ana": ana,
        "vic": vic,
        "p": p,
        "tok": make_agent_token(ana),
        "log": make_agent_token(ana, scopes=("read", "log"), agent_name="logger"),
        "vic_c": login(new_client(), vic),
    }


def _run(client, **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"name": "r", "status": "done"}
    body.update(kw)
    r = client.post(f"{P}/runs", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _up(client, rid: str, name: str, data: bytes, headers: dict[str, str] | None = None):
    return client.post(
        f"{P}/runs/{rid}/attachments",
        files={"file": (name.rsplit("/", 1)[-1], data, "application/octet-stream")},
        data={"caption": name},
        headers=headers or {},
    )


def _state(db, project: Project) -> dict[str, Any]:  # noqa: ANN001
    pid = project.id
    runs = list(db.scalars(select(Run).where(Run.project_id == pid).order_by(Run.id)))
    results = list(db.scalars(select(Finding).where(Finding.project_id == pid)))
    atts = list(db.scalars(select(Attachment).where(Attachment.project_id == pid)))
    links = list(db.scalars(select(Link).where(Link.project_id == pid)))
    return {
        "runs": {
            r.id: (
                r.name,
                r.group,
                r.status,
                r.config,
                r.metrics,
                r.seed,
                r.tracker_url,
                r.source,
                r.rerun_of_id,
                r.rerun_kind,
            )
            for r in runs
        },
        "files": sorted(
            (a.id, a.filename, a.caption, a.sha256, a.size_bytes, a.produced_by_run_id)
            for a in atts
        ),
        "links": sorted((lk.src_id, lk.rel, lk.dst_id) for lk in links),
        "reproductions": {
            r.id: [
                (i["verdict"], str(i["new_run"])) for i in xp.reproductions_of(db, project, r.id)
            ]
            for r in runs
        },
        "chips": {
            k: (v.state, v.label, v.reason)
            for k, v in trust.finding_trust_states(db, project, results).items()
        },
    }


def test_rebuild_keeps_files_reruns_tracker_and_source(client, login, lab, db, vault_dir):
    from cairn import vault
    from cairn.vault import engine, reader

    login(client, lab["ana"])
    old = (datetime.now(UTC) - timedelta(hours=3)).isoformat()
    orig = _run(
        client,
        name="unet",
        group="sw-9",
        seed=3,
        config={"lr": 0.1},
        metrics={"rmse": 0.81},
        tracker_url="https://wandb.ai/team/snow/runs/abc123",
        source="sync",
        started_at=old,
        ended_at=old,
        heartbeat_at=old,
    )
    assert orig["source"] == "sync" and orig["tracker_url"].endswith("/runs/abc123")
    up = _up(client, orig["id"], "out/fig.png", PNG)
    assert up.status_code == 201, up.text
    assert _up(client, orig["id"], "tables/m.csv", b"a,b\n1,2\n").status_code == 201
    f = client.post(
        f"{P}/findings",
        json={"title": "UNet rmse 0.81", "status": "draft", "evidence": [f"run:{orig['id']}"]},
    ).json()
    assert (
        lab["vic_c"]
        .patch(f"{P}/findings/{f['id']}", json={"status": "checked", "check_note": "ok"})
        .status_code
        == 200
    )
    redo = _run(client, name="unet-redo", group="sw-9", rerun_of=orig["id"], metrics={"rmse": 0.79})
    rep = _run(client, name="unet-rep", rerun_of=f"run:{orig['id']}", rerun_kind="reproduce",
               metrics={"rmse": 0.811}, source="cli")  # fmt: skip
    assert rep["rerun_kind"] == "reproduce"
    chip = client.get(f"{P}/findings/{f['id']}").json()["trust"]
    assert chip["state"] == "needs_check" and "newer run available" in chip["reason"]
    assert (
        client.get(f"{P}/runs/{orig['id']}").json()["reproductions"][0]["verdict"] == "reproduced"
    )
    assert redo["rerun_of_id"] == orig["id"]

    vault.flush_commits()
    text = (vault_dir / "lab" / "runs" / "unet.md").read_text()
    assert "produced_by:" in text and up.json()["sha256"] in text and "wandb.ai" in text
    project = db.get(Project, lab["p"].id)
    db.expire_all()
    before = _state(db, project)
    assert len(before["files"]) == 2 and before["reproductions"][orig["id"]]

    pid = lab["p"].id
    with engine.mode(db, "off"):
        db.delete(db.get(Project, pid))
        db.commit()
    db.expire_all()
    report = reader.rebuild_project(db, vault_dir / "lab")
    db.commit()
    db.expire_all()
    assert report["problems"] == [], report["problems"]
    after = _state(db, db.get(Project, pid))
    assert after == before


def test_log_token_rest_matches_mcp_rules(client, login, lab, db):
    log = lab["log"]
    login(client, lab["ana"])
    # decisions: proposed only, never accepted or superseding
    r = client.post(f"{P}/decisions", json={"title": "Use 2020", "status": "accepted"}, headers=log)
    assert r.status_code == 403 and "only propose" in r.json()["detail"]
    r = client.post(f"{P}/decisions", json={"title": "Use 2020"}, headers=log)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "proposed"
    first = client.post(f"{P}/decisions", json={"title": "Old", "status": "accepted"}).json()
    r = client.post(f"{P}/decisions", json={"title": "New", "supersedes": first["id"]}, headers=log)
    assert r.status_code == 403
    # tasks: add (not as done), claim a free task, never someone else's
    assert (
        client.post(f"{P}/tasks", json={"title": "x", "status": "done"}, headers=log).status_code
        == 403
    )
    t = client.post(f"{P}/tasks", json={"title": "Check tiles"}, headers=log)
    assert t.status_code == 201, t.text
    r = client.post(f"{P}/tasks/{t.json()['number']}/claim", json={"start": True}, headers=log)
    assert r.status_code == 200, r.text
    vics = lab["vic_c"].post(f"{P}/tasks", json={"title": "Vic's"}).json()
    lab["vic_c"].post(f"{P}/tasks/{vics['number']}/claim", json={})
    r = client.post(f"{P}/tasks/{vics['number']}/claim", json={}, headers=log)
    assert r.status_code == 403 and "assigned to someone else" in r.json()["detail"]
    db.rollback()
    assert db.scalar(select(Task).where(Task.id == vics["id"])).assignee_user_id == lab["vic"].id
    # request a check on its own draft result
    res = client.post(
        f"{P}/findings", json={"title": "claim", "status": "draft"}, headers=log
    ).json()
    r = client.post(
        f"{P}/findings/{res['id']}/request-check",
        json={"user_ids": [lab["vic"].id], "note": "please"},
        headers=log,
    )
    assert r.status_code == 200, r.text
    # files: on the runs of its own person only (as MCP get_upload_url), never another person's
    mine = client.post(f"{P}/runs", json={"name": "mine", "status": "done"}, headers=log).json()
    assert _up(client, mine["id"], "fig.png", PNG, headers=log).status_code == 201
    other = _run(lab["vic_c"], name="vic-run")
    assert _up(client, other["id"], "fig.png", PNG, headers=log).status_code == 403
    assert db.scalar(select(Decision).where(Decision.title == "Use 2020")) is not None


def test_mcp_register_run_rerun_and_amend_swap_redo(client, login, lab):
    from cairn.mcp_server import CairnToolError, run_tool

    login(client, lab["ana"])
    tok = lab["tok"].token
    orig = _run(client, name="unet", metrics={"rmse": 0.81})
    f = client.post(
        f"{P}/findings",
        json={"title": "UNet rmse 0.81", "status": "published", "evidence": [f"run:{orig['id']}"]},
    ).json()
    out = run_tool("register_run", tok, project="lab", name="again", intent="reproduce unet",
                   status="running", rerun_of=f"run:{orig['id']}", rerun_kind="reproduce")  # fmt: skip
    rid = out["id"]
    page = client.get(f"{P}/runs/{rid}").json()
    assert page["rerun_of_id"] == orig["id"] and page["rerun_kind"] == "reproduce"
    assert page["source"] == "mcp"
    assert client.get(f"{P}/runs/{orig['id']}").json()["reproductions"] == []
    # the same name updates it: ending it records the verdict on the original
    run_tool("register_run", tok, project="lab", name="again", status="done",
             metrics={"rmse": 0.812})  # fmt: skip
    v = client.get(f"{P}/runs/{orig['id']}").json()["reproductions"]
    assert v and v[0]["verdict"] == "reproduced"
    # a redo, then "Use the new runs" through MCP
    redo = run_tool("register_run", tok, project="lab", name="unet-redo", intent="after fix",
                    status="done", metrics={"rmse": 0.7}, rerun_of=orig["id"])  # fmt: skip
    with pytest.raises(CairnToolError):
        run_tool("amend_result", tok, project="lab", result=f["id"], evidence=["run:x"],
                 swap_redo=True)  # fmt: skip
    out = run_tool("amend_result", tok, project="lab", result=f["id"], swap_redo=True)
    assert out["changed"]
    ev = client.get(f"{P}/findings/{f['id']}").json()["evidence"]
    assert [e["id"] for e in ev] == [redo["id"]]
    with pytest.raises(CairnToolError):  # nothing newer now
        run_tool("amend_result", tok, project="lab", result=f["id"], swap_redo=True)


def test_live_file_embed(client, login, lab, anon_client):
    login(client, lab["ana"])
    run = _run(client, name="fig-run", code={"commit": "1a2b3c4d5e6f7a8b"})
    att = _up(client, run["id"], "out/fig.png", PNG).json()
    r = client.get(f"{P}/live/run/{run['id']}", params={"file": "fig.png"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["file"]["id"] == att["id"] and body["file"]["image"] is True
    assert body["file"]["url"].endswith(f"/attachments/{att['id']}/download")
    assert body["commit"].startswith("1a2b3c4")
    assert client.get(f"{P}/live/run/{run['id']}", params={"file": "nope.png"}).status_code == 404
    assert anon_client.get(f"{P}/live/run/{run['id']}", params={"file": "fig.png"}).status_code in (
        401,
        403,
        404,
    )


def test_same_run_check_needs_the_same_config(client, login, lab, db):
    login(client, lab["ana"])
    code = {"commit": "abc1234", "dirty": False}
    a = _run(client, name="a", code=code, config={"lr": 0.1})
    project = db.get(Project, lab["p"].id)
    same = xp.same_runs(db, project, commit="abc1234", command="python t.py", config={"lr": 0.1})
    assert [s.id for s in same] == [a["id"]]
    assert (
        xp.same_runs(db, project, commit="abc1234", command="python t.py", config={"lr": 0.2}) == []
    )


def test_run_file_uploads_get_the_attachment_limit(settings):
    from cairn.body_limit import FORM_OVERHEAD, MB, body_limit

    att = int(settings.max_attachment_mb * MB) + FORM_OVERHEAD
    for method, path in (
        ("POST", "/api/projects/lab/attachments"),
        ("POST", "/api/projects/lab/runs/01ABC/attachments"),
        ("PUT", "/api/uploads/tok123"),
    ):
        assert body_limit(method, path, settings) == att, path
    plain = int(settings.max_body_mb * MB)
    assert body_limit("GET", "/api/uploads/tok123", settings) == plain
    assert body_limit("POST", "/api/projects/lab/runs", settings) == plain


def test_cli_in_an_agent_shell_uses_the_agent_token(monkeypatch, tmp_path):
    from cairn import cli, cli_agent

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("CAIRN_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("CAIRN_PROJECT", "lab")
    monkeypatch.setenv("CAIRN_OFFLINE", "1")
    monkeypatch.delenv("CAIRN_TOKEN", raising=False)
    monkeypatch.setattr(cli, "load_config", lambda: {"token": "person-token"})
    monkeypatch.setattr(cli, "quiet_sync", lambda *a, **k: None)
    api, slug = cli.connection()
    assert slug == "lab" and api.client.headers["Authorization"] == "Bearer person-token"
    monkeypatch.setenv("CAIRN_AGENT", "claude-code")
    monkeypatch.setattr(cli_agent, "agent_token_for", lambda url, slug: "agent-token")
    api, _ = cli.connection()
    assert api.client.headers["Authorization"] == "Bearer agent-token"
    monkeypatch.setenv("CAIRN_TOKEN", "explicit")  # an explicit token always wins
    api, _ = cli.connection()
    assert api.client.headers["Authorization"] == "Bearer explicit"
