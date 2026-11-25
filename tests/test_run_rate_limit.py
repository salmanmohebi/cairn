"""The agent write limit (30 a minute) for REST never refuses run capture: a Slurm sweep that
starts 100 runs in one minute with one agent token keeps every run (no 429, nothing waits in
the outbox), while other agent writes are still limited."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from typer.testing import CliRunner

from cairn import agent_safety as safety
from cairn import cli
from cairn.models.log import Run, Step


@pytest.fixture(autouse=True)
def _fresh_limiter():
    safety.RATE_LIMITER.reset()
    yield
    safety.RATE_LIMITER.reset()


def test_rest_write_kind():
    k = safety.rest_write_kind
    assert k("POST", "/api/projects/lab/runs") == "run"
    assert k("POST", "/api/projects/lab/steps/start") == "run"
    assert k("POST", "/api/projects/lab/steps/01ABC/finish") == "run"
    assert k("PATCH", "/api/projects/lab/runs/01ABC") is None
    assert k("POST", "/api/projects/lab/runs/01ABC/metrics") is None
    assert k("POST", "/api/projects/lab/runs/01ABC/attachments") is None
    # everything else is a normal write; deleting a run is not run capture
    assert k("DELETE", "/api/projects/lab/runs/01ABC") == "write"
    assert k("POST", "/api/projects/lab/steps") == "write"
    assert k("PATCH", "/api/projects/lab/steps/01ABC") == "write"
    assert k("POST", "/api/projects/lab/issues") == "write"
    assert k("POST", "/auth/login") is None


def test_100_runs_in_a_minute_with_one_agent_token(
    client, make_user, make_project, make_agent_token
):
    ann = make_user("ann@example.org", "Ann")
    make_project(ann, slug="lab")
    tok = make_agent_token(ann)
    base = "/api/projects/lab"
    for i in range(100):
        # what `cairn run` sends for one job of a sweep
        run = client.post(
            f"{base}/runs",
            json={"name": f"sweep-{i}", "status": "running", "client_key": f"job-{i}"},
            headers=tok,
        )
        assert run.status_code == 201, (i, run.text)
        rid = run.json()["id"]
        step = client.post(
            f"{base}/steps/start",
            json={"title": f"sweep-{i}", "why": "lr sweep", "run_id": rid, "source": "cli"},
            headers=tok,
        )
        assert step.status_code == 201, (i, step.text)
        assert (
            client.post(f"{base}/runs/{rid}/metrics", json={"metrics": {"loss": i}}, headers=tok)
        ).status_code == 200
        fin = client.post(
            f"{base}/steps/{step.json()['id']}/finish",
            json={"status": "done", "exit_code": 0},
            headers=tok,
        )
        assert fin.status_code == 200, (i, fin.text)
        done = client.patch(f"{base}/runs/{rid}", json={"status": "done"}, headers=tok)
        assert done.status_code == 200, (i, done.text)
    # chatty agent writes are still limited per minute, and run capture did not use their budget
    codes = [
        client.post(f"{base}/steps", json={"title": f"s{i}", "why": "w"}, headers=tok).status_code
        for i in range(31)
    ]
    assert codes[:30] == [201] * 30 and codes[30] == 429, codes


def test_run_capture_has_its_own_daily_cap(
    client, make_user, make_project, make_agent_token, monkeypatch
):
    monkeypatch.setattr(safety, "RUN_LIMITS", [(3, 86400)])
    ann = make_user("ann@example.org", "Ann")
    make_project(ann, slug="lab")
    tok = make_agent_token(ann)
    codes = [
        client.post("/api/projects/lab/runs", json={"name": f"r{i}"}, headers=tok).status_code
        for i in range(4)
    ]
    assert codes == [201, 201, 201, 429], codes


# --------------------------------------------------------------------------- the real CLI


@pytest.fixture
def runner(app, tmp_path: Path, monkeypatch) -> CliRunner:
    monkeypatch.setenv("CAIRN_CONFIG", str(tmp_path / "cfg" / "config.toml"))
    monkeypatch.setenv("CAIRN_OUTBOX", str(tmp_path / "outbox"))
    for var in ("CAIRN_URL", "CAIRN_TOKEN", "CAIRN_PROJECT", "CAIRN_OFFLINE", "VIRTUAL_ENV",
                "SLURM_JOB_ID", "SLURM_ARRAY_JOB_ID", "SLURM_ARRAY_TASK_ID", "SLURM_JOB_NAME",
                "SLURM_RESTART_COUNT", "SLURM_CLUSTER_NAME", "CAIRN_GROUP", "WANDB_ENTITY",
                "WANDB_PROJECT", "WANDB_DIR"):  # fmt: skip
        monkeypatch.delenv(var, raising=False)
    clients: list[TestClient] = []

    def factory(base_url: str, headers: dict[str, str]) -> TestClient:
        c = TestClient(app, base_url=base_url, headers=headers)
        clients.append(c)
        return c

    monkeypatch.setattr(cli, "CLIENT_FACTORY", factory)
    yield CliRunner()
    for c in clients:
        c.close()


def test_cairn_run_sweep_of_40_jobs_is_never_queued(
    runner, db, make_user, make_project, make_agent_token, tmp_path, monkeypatch
):
    owner = make_user("ada@example.org", "Ada")
    project = make_project(owner, slug="demo")
    tok = make_agent_token(owner)
    res = runner.invoke(
        cli.app, ["login", "--url", "http://testserver", "--token", tok.token, "--project", "demo"]
    )
    assert res.exit_code == 0, res.output
    monkeypatch.chdir(tmp_path)
    (tmp_path / "train.py").write_text("print('ok')")
    monkeypatch.setenv("SLURM_ARRAY_JOB_ID", "77")
    monkeypatch.setenv("SLURM_JOB_NAME", "sweep")
    for i in range(40):
        monkeypatch.setenv("SLURM_ARRAY_TASK_ID", str(i))
        monkeypatch.setenv("SLURM_JOB_ID", str(1000 + i))
        res = runner.invoke(cli.app, ["run", "--", sys.executable, "train.py", "--lr", str(i)])
        assert res.exit_code == 0, (i, res.output)
        assert "outbox" not in res.output.lower() and "429" not in res.output, (i, res.output)
    db.rollback()
    runs = list(db.scalars(select(Run).where(Run.project_id == project.id)))
    assert len(runs) == 40 and all(r.status == "done" for r in runs)
    steps = list(db.scalars(select(Step).where(Step.project_id == project.id)))
    assert len(steps) == 40
    outbox = tmp_path / "outbox"
    assert not outbox.exists() or not any(outbox.rglob("*.json")), list(outbox.rglob("*"))
