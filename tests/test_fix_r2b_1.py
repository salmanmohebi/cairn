"""Round-2 fixes, fixer 1 (functional plan 2026-11-24, checklist 30, 2, 8).

- A queued file upload whose saved .blob is gone never blocks `cairn sync`: it moves to failed/
  and the records after it (other runs too) are sent.
- `cairn step log` (and `cairn wrap-up`) while Cairn cannot be reached keep the record in the
  outbox and say so; no crash, exit 0.
- The three ways to add a file to a run (REST run files, REST /attachments, MCP get_upload_url)
  use one rule for a "log" token: the runs of its own person, never another person's run.
"""

# ruff: noqa: F811 - the fixtures imported from the outbox tests are used as arguments
from __future__ import annotations

import sys

import pytest
from sqlalchemy import select

from cairn.models.log import Run, Step
from cairn.outbox import Outbox, Record
from test_cli_outbox import invoke, net, setup  # noqa: E402, F401

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64

# --------------------------------------------------------------------------- 30: missing blob


def test_replay_parks_an_upload_whose_saved_file_is_gone(tmp_path):
    box = Outbox("demo", tmp_path / "ob")
    box.add("POST", "/api/projects/demo/runs/R1/attachments", None, server="http://s",
            upload={"name": "a.csv", "data": b"a\n1\n"})  # fmt: skip
    box.add("POST", "/api/projects/demo/runs", {"name": "later"}, "k1", server="http://s")
    for blob in box.dir.glob("*.blob"):
        blob.unlink()  # a /scratch cleaner
    sent: list[str] = []

    def send(record: Record, body, upload):
        sent.append(record.path)
        return {"id": "R2"}

    res = box.replay(send, server="http://s")  # no --skip-failed
    assert res.ok, res.error
    assert res.parked == 1 and sent == ["/api/projects/demo/runs"]
    assert box.count() == 0
    failed = list((box.dir / "failed").glob("*.json"))
    assert len(failed) == 1 and "missing" in failed[0].read_text()
    assert any("saved file missing" in line for line in res.lines)


def test_dry_run_does_not_park_a_missing_blob(tmp_path):
    box = Outbox("demo", tmp_path / "ob")
    box.add("POST", "/api/projects/demo/runs/R1/attachments", None, server="http://s",
            upload={"name": "a.csv", "data": b"a\n"})  # fmt: skip
    for blob in box.dir.glob("*.blob"):
        blob.unlink()
    res = box.replay(lambda *a: None, server="http://s", dry_run=True)
    assert res.ok and box.count() == 1 and not (box.dir / "failed").exists()


def test_cli_sync_goes_on_after_a_missing_blob(net, setup, db, tmp_path):
    _owner, project = setup
    script = "import os; os.makedirs('out', exist_ok=True); open('out/a.csv','w').write('a\\n1\\n')"
    invoke("run", "--offline", "--force", "--title", "figs", "--save", "out/*", "--",
           sys.executable, "-c", script)  # fmt: skip
    box = Outbox("demo", tmp_path / "outbox")
    blobs = list(box.dir.glob("*.blob"))
    assert blobs, "the --save file was not queued"
    for b in blobs:
        b.unlink()
    invoke("run", "--offline", "--force", "--title", "later", "--", sys.executable, "-c",
           "print(1)")  # fmt: skip
    res = invoke("sync")  # exit 0, no --skip-failed needed
    assert "saved file missing" in res.output and "nothing waits" in res.output
    db.rollback()
    runs = list(db.scalars(select(Run).where(Run.project_id == project.id)))
    assert len(runs) == 2 and all(r.status == "done" for r in runs)
    assert len(list((box.dir / "failed").glob("*.json"))) == len(blobs)


# --------------------------------------------------------------------------- 2: offline step log


def test_offline_step_log_queues_and_exits_0(net, setup, db, tmp_path):
    _owner, project = setup
    net.down = True
    res = invoke("step", "log", "-t", "cleaned the data", "--no-git")
    assert "saved locally" in res.output and "cairn sync" in res.output
    assert Outbox("demo", tmp_path / "outbox").count() == 1
    net.down = False
    invoke("sync")
    db.rollback()
    steps = list(db.scalars(select(Step).where(Step.project_id == project.id)))
    assert [s.title for s in steps] == ["cleaned the data"]


def test_offline_wrap_up_says_saved_locally(monkeypatch):
    from typer.testing import CliRunner

    from cairn import cli, cli_agent

    class FakeApi:
        def post(self, path, json=None):
            return {"offline": True, "queued": True}

    monkeypatch.setattr(cli_agent, "agent_api", lambda project, name=None: (FakeApi(), "demo"))
    res = CliRunner().invoke(cli.app, ["wrap-up", "-m", "did x; next y"])
    assert res.exit_code == 0, res.output
    assert "saved locally" in res.output and "session None" not in res.output


# --------------------------------------------------------------------------- 8: one owner rule


@pytest.fixture
def bob_lab(make_user, make_project, add_member, make_agent_token, make_user_token):
    bob = make_user("bob@example.org", "Bob")
    eve = make_user("eve@example.org", "Eve")
    p = make_project(bob, "private", slug="lab")
    add_member(p, eve, "editor")
    return {
        "p": p,
        "bob": make_user_token(bob),  # Bob himself (the CLI with a person token)
        "eve": make_user_token(eve),
        "log": make_agent_token(bob, scopes=("read", "log"), agent_name="logger"),
    }


def _run(client, headers, name):
    r = client.post("/api/projects/lab/runs", json={"name": name, "status": "done"},
                    headers=headers)  # fmt: skip
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _three_paths(client, rid, log) -> tuple[int, int, bool]:
    """(REST run files, REST /attachments, MCP get_upload_url) for the log token."""
    from cairn.mcp_server import CairnToolError, run_tool

    a = client.post(
        f"/api/projects/lab/runs/{rid}/attachments",
        files={"file": ("a.csv", b"a\n1\n", "text/csv")},
        data={"caption": "out/a.csv"},
        headers=log,
    ).status_code
    b = client.post(
        "/api/projects/lab/attachments",
        files={"file": ("fig.png", PNG, "image/png")},
        data={"target_type": "run", "target_id": rid},
        headers=log,
    ).status_code
    try:
        run_tool("get_upload_url", log.token, project="lab", target_ref=f"run:{rid}",
                 filename="loss.png")  # fmt: skip
        c = True
    except CairnToolError:
        c = False
    return a, b, c


def test_log_token_same_rule_on_all_three_upload_paths(bob_lab, anon_client):
    own = _run(anon_client, bob_lab["bob"], "bob-cli-run")  # made by Bob, not by the agent
    assert _three_paths(anon_client, own, bob_lab["log"]) == (201, 201, True)
    other = _run(anon_client, bob_lab["eve"], "eve-run")
    assert _three_paths(anon_client, other, bob_lab["log"]) == (403, 403, False)
    r = anon_client.post(
        f"/api/projects/lab/runs/{other}/attachments",
        files={"file": ("a.csv", b"a\n", "text/csv")},
        headers=bob_lab["log"],
    )
    assert "its own person's runs" in r.json()["detail"]  # the same words as the other paths


def test_log_token_still_cannot_edit_its_persons_run(bob_lab, anon_client):
    """The looser file rule does not open other writes: PATCH of Bob's own run stays refused
    for the agent's log token (only its own runs)."""
    own = _run(anon_client, bob_lab["bob"], "bob-cli-run")
    r = anon_client.patch(f"/api/projects/lab/runs/{own}", json={"status": "failed"},
                          headers=bob_lab["log"])  # fmt: skip
    assert r.status_code == 403, r.text
