# ruff: noqa: F811 - pytest fixtures imported from other test modules
"""Review fixes (round 3), the `cairn run` / `cairn rerun` / `cairn step` side:

- a Slurm job with a seed loop (or the same line twice) keeps one run per call; a requeue still
  joins its run;
- `cairn run` does not pass its step as $CAIRN_STEP to the command (CAIRN_PARENT_STEP instead);
- `cairn step finish` without an id finishes the step started in the same job / task, never one
  of another job that shares $HOME;
- the W&B fallback never takes another job's run from the shared `latest-run`;
- `cairn rerun --exec` records the verdict once;
- a run made here always sends end_reason ("" when it ended well);
- a short connect timeout, and after a SIGTERM the rest goes to the outbox after one failure;
- a NaN metric does not crash `cairn run`.
"""

from __future__ import annotations

import json
import os
import sys

import httpx
import pytest
from sqlalchemy import select

from cairn import cli, cli_daily
from cairn.models import Event
from test_cli_sweeps import URL, _repo, _runs, _script, invoke, runner, setup  # noqa: E402, F401

P = "/api/projects/demo"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in ("CAIRN_STEP", "CAIRN_PARENT_STEP", "CAIRN_SESSION", "SLURM_JOB_ID",
                "SLURM_ARRAY_TASK_ID", "SLURM_CLUSTER_NAME", "SLURM_RESTART_COUNT",
                "WANDB_DIR", "WANDB_ENTITY", "WANDB_PROJECT"):  # fmt: skip
        monkeypatch.delenv(var, raising=False)


def _slurm(monkeypatch, job="777", task="3"):
    monkeypatch.setenv("SLURM_JOB_ID", job)
    monkeypatch.setenv("SLURM_CLUSTER_NAME", "daint")
    monkeypatch.setenv("SLURM_ARRAY_TASK_ID", task)


# --------------------------------------------------------------------------- Slurm client_key


def test_seed_loop_in_one_slurm_job_makes_one_run_per_seed(runner, setup, db, tmp_path,
                                                           monkeypatch):  # fmt: skip
    _owner, project = setup
    _script(tmp_path, "print('ok')")
    _slurm(monkeypatch)
    for s in (1, 2, 3):
        res = invoke(runner, "run", "--force", "--seed", str(s), "--", sys.executable, "train.py")
        assert "Requeued" not in res.output
    runs = _runs(db, project)
    assert sorted(r.seed for r in runs) == [1, 2, 3]
    assert all(r.status == "done" for r in runs)


def test_same_line_twice_in_one_attempt_is_two_runs_and_a_requeue_still_joins(
    runner, setup, db, tmp_path, monkeypatch
):
    _owner, project = setup
    _script(tmp_path, "print('ok')")
    _slurm(monkeypatch, job="888")
    # `SEED=$s cairn run -- python train.py` in a loop: the same words each time
    invoke(runner, "run", "--force", "--", sys.executable, "train.py")
    invoke(runner, "run", "--force", "--", sys.executable, "train.py")
    assert len(_runs(db, project)) == 2
    # the job is requeued: it runs the same two lines again; each joins its own run
    monkeypatch.setenv("SLURM_RESTART_COUNT", "1")
    for _ in range(2):
        res = invoke(runner, "run", "--force", "--", sys.executable, "train.py")
        assert "Requeued job (restart 1)" in res.output
    assert len(_runs(db, project)) == 2


def test_a_duplicate_key_in_the_first_attempt_never_overwrites_a_run(
    runner, setup, db, tmp_path, monkeypatch
):
    """The call counter may not be shared (another node): the server's duplicate answer in the
    first attempt makes a new run, it never sets the done run back to running."""
    _owner, project = setup
    _script(tmp_path, "print('ok')")
    _slurm(monkeypatch, job="999")
    monkeypatch.setattr(cli, "_slurm_ordinal", lambda *_a, **_k: 1)
    invoke(runner, "run", "--force", "--", sys.executable, "train.py")
    res = invoke(runner, "run", "--force", "--", sys.executable, "train.py")
    assert "Requeued" not in res.output
    runs = _runs(db, project)
    assert len(runs) == 2 and all(r.status == "done" for r in runs)


def test_client_key_includes_seed_config_name_group(monkeypatch, tmp_path):
    monkeypatch.setenv("CAIRN_OUTBOX", str(tmp_path / "outbox"))
    _slurm(monkeypatch)
    k = lambda **kw: cli.slurm_client_key_for("python t.py", count=False, **kw)  # noqa: E731
    keys = {k(seed=1), k(seed=2), k(config={"lr": 0.1}), k(name="a"), k(group="g"), k()}
    assert len(keys) == 6


# --------------------------------------------------------------------------- CAIRN_STEP


def test_run_passes_its_step_as_parent_step_not_cairn_step(runner, setup, db, tmp_path,
                                                           monkeypatch):  # fmt: skip
    _owner, _project = setup
    monkeypatch.setenv("CAIRN_STEP", "outer-step")
    _script(
        tmp_path,
        "import json, os\n"
        "json.dump({'step': os.environ.get('CAIRN_STEP'),"
        " 'parent': os.environ.get('CAIRN_PARENT_STEP')}, open('env.json', 'w'))\n",
    )
    invoke(runner, "run", "--", sys.executable, "train.py")
    seen = json.loads((tmp_path / "env.json").read_text())
    assert seen["step"] is None
    assert seen["parent"] and seen["parent"] != "outer-step"
    # inside the command, `cairn step start` / `finish` use the run's scope
    monkeypatch.setenv("CAIRN_PARENT_STEP", seen["parent"])
    assert cli_daily.step_scope() == f"run:{seen['parent']}"


# --------------------------------------------------------------------------- last step


def test_step_finish_without_id_takes_the_step_of_this_slurm_task(monkeypatch, tmp_path):
    monkeypatch.setenv("CAIRN_OUTBOX", str(tmp_path / "outbox"))
    _slurm(monkeypatch, job="50", task="7")
    cli_daily._remember_step("demo", "step-of-task-7")
    _slurm(monkeypatch, job="50", task="49")
    cli_daily._remember_step("demo", "step-of-task-49")
    _slurm(monkeypatch, job="50", task="7")
    assert cli_daily._last_step("demo") == "step-of-task-7"
    _slurm(monkeypatch, job="50", task="49")
    assert cli_daily._last_step("demo") == "step-of-task-49"
    # a job that started no step does not guess (unless --last)
    _slurm(monkeypatch, job="51", task="1")
    assert cli_daily._last_step("demo") is None
    monkeypatch.delenv("SLURM_JOB_ID")
    assert cli_daily._last_step("demo", anywhere=True) in ("step-of-task-7", "step-of-task-49")


# --------------------------------------------------------------------------- W&B fallback


def _wandb_run(root, rid: str, args: list[str], host: str = "") -> None:
    d = root / "wandb" / f"run-20261124_101010-{rid}" / "files"
    d.mkdir(parents=True)
    (d / "wandb-metadata.json").write_text(json.dumps({"args": args, "host": host}))


def test_wandb_fallback_never_takes_another_jobs_run(tmp_path, monkeypatch):
    monkeypatch.setenv("WANDB_ENTITY", "team")
    monkeypatch.setenv("WANDB_PROJECT", "snow")
    _wandb_run(tmp_path, "mine0001", ["--seed", "1"])
    _wandb_run(tmp_path, "other002", ["--seed", "2"])
    # the shared latest-run points to the other task's run
    (tmp_path / "wandb" / "latest-run").symlink_to("run-20261124_101010-other002")
    got = cli.wandb_url_from_files(tmp_path, 0, ["python", "train.py", "--seed", "1"])
    assert got == "https://wandb.ai/team/snow/runs/mine0001"
    # two runs that cannot be told apart: no link rather than a wrong one
    assert cli.wandb_url_from_files(tmp_path, 0, ["python", "train.py"]) is None
    # a run of another host does not count
    _wandb_run(tmp_path / "h", "far00003", [], host="another-node")
    assert cli.wandb_url_from_files(tmp_path / "h", 0, ["python", "x.py"]) is None


# --------------------------------------------------------------------------- rerun --exec


def test_rerun_exec_records_the_verdict_once(runner, setup, db, tmp_path):
    _owner, project = setup
    _script(
        tmp_path,
        "import json, os\njson.dump({'rmse': 0.5}, open(os.environ['CAIRN_METRICS_FILE'], 'w'))\n",
    )
    _repo(tmp_path)
    invoke(runner, "run", "--", sys.executable, "train.py")
    (orig,) = _runs(db, project)
    res = invoke(runner, "rerun", orig.id, "--exec", "--workdir", str(tmp_path / "wt"))
    assert "Verdict: reproduced" in res.output
    db.rollback()
    events = db.scalars(
        select(Event).where(Event.entity_id == orig.id, Event.kind == "run.reproduced")
    ).all()
    # the server records it when the run ends (and again only when the metrics change it);
    # the CLI does not post the same verdict a second time
    verdicts = [(e.payload or {}).get("verdict") for e in events]
    assert verdicts.count("reproduced") == 1, verdicts


# --------------------------------------------------------------------------- end_reason


def test_offline_finish_of_a_run_made_here_always_sends_end_reason(runner, setup, tmp_path,
                                                                   monkeypatch):  # fmt: skip
    _script(tmp_path, "print('ok')")
    invoke(runner, "run", "--offline", "--", sys.executable, "train.py")
    recs = [
        json.loads(f.read_text()) for f in sorted((tmp_path / "outbox" / "demo").glob("*.json"))
    ]
    finish = [r for r in recs if r["method"] == "PATCH" and "/runs/" in r["path"]
              and (r.get("json") or {}).get("status") == "done"]  # fmt: skip
    assert finish and finish[-1]["json"]["end_reason"] == ""


# --------------------------------------------------------------------------- timeouts


def test_connect_timeout_is_short_and_hurry_queues_after_one_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("CAIRN_OUTBOX", str(tmp_path / "outbox"))
    monkeypatch.setattr(cli, "CLIENT_FACTORY", None)
    api = cli.Api("http://127.0.0.1:9", "tok")
    assert api.client.timeout.connect <= 10 and api.client.timeout.read == 120
    calls: list[str] = []

    class Down:
        timeout = None

        def request(self, method, path, **kw):
            calls.append(path)
            raise httpx.ConnectTimeout("dropped")

    api.client = Down()
    api.hurry()
    a = api.request("PATCH", f"{P}/runs/r1", json={"status": "done"})
    b = api.request("POST", f"{P}/runs/r1/metrics", json={"metrics": {"x": 1}})
    assert a["queued"] and b["queued"]
    assert len(calls) == 1  # the second write went to the outbox without a network call


# --------------------------------------------------------------------------- NaN


def test_nan_metric_does_not_crash_run(runner, setup, db, tmp_path):
    _owner, project = setup
    _script(
        tmp_path,
        "import json, os\n"
        "json.dump({'loss': float('nan'), 'acc': 0.5, 'top': float('inf')},"
        " open(os.environ['CAIRN_METRICS_FILE'], 'w'))\n",
    )
    res = invoke(runner, "run", "--", sys.executable, "train.py", "--clip", "Infinity")
    assert "NaN or Infinity" in res.output
    (run,) = _runs(db, project)
    assert run.status == "done"
    assert run.metrics["acc"] == 0.5 and run.metrics["loss"] == "nan"
    assert not list((tmp_path / "outbox").glob("*/*.json"))  # nothing stuck in the outbox
    assert os.environ.get("CAIRN_STEP") is None
