"""A run stopped by Slurm always leaves a record (found in a real Slurm test on clariden).

Slurm stops a job (time limit, scancel, `scontrol requeue`, preemption) by sending SIGTERM to
every process of the job. In a plain bash batch script bash dies at once, and Slurm then
SIGKILLs the rest of the batch step within milliseconds. The tests here do the same to a real
`bash -c 'cairn run ... -- python long.py'`: SIGTERM to the whole process group, SIGKILL after a
short grace; SIGKILL to bash only; SIGKILL to everything without any warning. Also: an offline
requeued attempt joins its run, the duration of a requeued run is the compute time of its last
attempt, and the command gets $CAIRN_SEED and $CAIRN_CONFIG_JSON.
"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import signal
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from typer.testing import CliRunner

from cairn import cli
from cairn import outbox as ob
from cairn.experiments import KILLED_REASON
from cairn.models.log import Run, Step

URL = "http://testserver"
SLURM = {"SLURM_JOB_ID": "4030252", "SLURM_CLUSTER_NAME": "clariden",
         "SLURM_ARRAY_JOB_ID": "4030176", "SLURM_ARRAY_TASK_ID": "1",
         "SLURM_JOB_NAME": "cairntest"}  # fmt: skip

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX signals and process groups")


@pytest.fixture
def runner(app, tmp_path: Path, monkeypatch) -> CliRunner:
    monkeypatch.setenv("CAIRN_CONFIG", str(tmp_path / "cfg" / "config.toml"))
    monkeypatch.setenv("CAIRN_OUTBOX", str(tmp_path / "outbox"))
    for var in ("CAIRN_URL", "CAIRN_TOKEN", "CAIRN_PROJECT", "CAIRN_OFFLINE", "VIRTUAL_ENV",
                "SLURM_RESTART_COUNT", "CAIRN_GROUP", "CAIRN_SEED", "CAIRN_CONFIG_JSON",
                "WANDB_ENTITY", "WANDB_PROJECT", *SLURM):  # fmt: skip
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


def invoke(runner: CliRunner, *args: str, code: int = 0):
    res = runner.invoke(cli.app, list(args))
    assert res.exit_code == code, f"exit {res.exit_code}\n{res.output}\n{res.exception!r}"
    return res


@pytest.fixture
def setup(runner, make_user, make_project, make_agent_token, tmp_path, monkeypatch):
    owner = make_user("ada@example.org", "Ada Example")
    project = make_project(owner, slug="demo")
    tok = make_agent_token(owner)
    invoke(runner, "login", "--url", URL, "--token", tok.token, "--project", "demo")
    monkeypatch.chdir(tmp_path)
    return project, tok.token


LONG = """\
import json, os, signal, sys, time
if os.environ.get("LONG_IGNORE_TERM"):  # a job that saves a checkpoint on SIGTERM, goes on
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
p = os.environ["CAIRN_METRICS_FILE"]
json.dump({"loss": 0.5, "seed_env": os.environ.get("CAIRN_SEED")}, open(p, "w"))
print("epoch 1 done", flush=True)
open(os.environ["LONG_MARKER"], "w").write("started")
time.sleep(float(os.environ["LONG_SLEEP"]))
print("finished", flush=True)
"""


def _start_job(
    tmp_path: Path, token: str, sleep: float, restart: int = 0, ignore_term: bool = False
) -> subprocess.Popen:
    """`bash -c 'cairn run --seed 3 -- python long.py'` as in a plain sbatch script: offline,
    its own process group (like the job's cgroup). Returns when the command runs."""
    (tmp_path / "long.py").write_text(LONG)
    marker = tmp_path / f"started-{restart}"
    marker.unlink(missing_ok=True)
    cairn = shlex.join([sys.executable, "-c", "from cairn.cli import app; app()"])
    py = shlex.join([sys.executable, "long.py"])  # the same line in every attempt
    script = f'{cairn} run --seed 3 -- {py}\necho "== exit $?"'
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CAIRN_", "SLURM_"))}
    env.update(
        LONG_MARKER=str(marker), LONG_SLEEP=str(sleep), LONG_IGNORE_TERM="1" if ignore_term else ""
    )
    env.update(SLURM, SLURM_RESTART_COUNT=str(restart), CAIRN_OFFLINE="1", CAIRN_URL=URL,
               CAIRN_TOKEN=token, CAIRN_PROJECT="demo", CAIRN_OUTBOX=str(tmp_path / "outbox"),
               CAIRN_CONFIG=str(tmp_path / "job-cfg.toml"), HOME=str(tmp_path / "home"))  # fmt: skip
    log = open(tmp_path / f"job-{restart}.log", "wb")  # noqa: SIM115 - closed by the OS
    proc = subprocess.Popen(["bash", "-c", script], cwd=tmp_path, env=env, stdout=log,
                            stderr=subprocess.STDOUT, start_new_session=True)  # fmt: skip
    deadline = time.monotonic() + 60
    while not marker.exists():
        assert proc.poll() is None, (tmp_path / f"job-{restart}.log").read_text()
        assert time.monotonic() < deadline, "the command did not start"
        time.sleep(0.05)
    return proc


def _records(tmp_path: Path) -> list[dict]:
    return [json.loads(f.read_text()) for f in sorted((tmp_path / "outbox" / "demo").glob("*.json"))
            if f.name != "ids.json"]  # fmt: skip


def _guards(tmp_path: Path) -> list[Path]:
    return sorted((tmp_path / "outbox" / "demo" / "running").glob("*.json"))


def _wait_dead(pid: int) -> None:
    deadline = time.monotonic() + 10
    while ob._pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)


def _runs(db, project) -> list[Run]:
    db.rollback()
    return list(db.scalars(select(Run).where(Run.project_id == project.id)
                           .order_by(Run.created_at)))  # fmt: skip


def _steps(db, project) -> list[Step]:
    db.rollback()
    return list(db.scalars(select(Step).where(Step.project_id == project.id)
                           .order_by(Step.created_at)))  # fmt: skip


# --------------------------------------------------------------------------- problem 1


def test_sigterm_to_the_job_then_sigkill_leaves_the_killed_record(runner, setup, db, tmp_path):
    """Like Slurm: SIGTERM to every process (bash dies at once), SIGKILL after a short grace.
    The "killed" end is in the outbox before the signal reaches the command."""
    project, token = setup
    # the command keeps going after SIGTERM, so `cairn run` is still waiting for it at SIGKILL
    proc = _start_job(tmp_path, token, sleep=120, ignore_term=True)
    pid = json.loads(_guards(tmp_path)[0].read_text())["pid"]
    os.killpg(proc.pid, signal.SIGTERM)
    proc.wait()  # bash dies at once
    time.sleep(0.2)
    assert ob._pid_alive(pid)  # cairn run still waits for the command
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)
    _wait_dead(pid)
    recs = _records(tmp_path)
    patch = [r for r in recs if r["method"] == "PATCH" and r["json"].get("status") == "failed"]
    assert patch, [r["path"] for r in recs]
    body = patch[-1]["json"]
    assert body["end_reason"] == KILLED_REASON and body["ended_at"]
    assert "epoch 1 done" in body["output_tail"]
    finish = [r for r in recs if r["path"].endswith("/finish")]
    assert finish and finish[-1]["json"]["status"] == "failed"
    metrics = [r for r in recs if r["path"].endswith("/metrics")]
    assert metrics[-1]["json"]["metrics"] == {"loss": 0.5, "seed_env": "3"}
    assert not _guards(tmp_path)  # the record is written: no running file left
    # sent later: the run is failed (killed), the step is finished, nothing stays running
    invoke(runner, "sync")
    (run,) = _runs(db, project)
    assert run.status == "failed" and run.end_reason == KILLED_REASON
    assert run.metrics["loss"] == 0.5 and run.seed == 3
    assert [s.status for s in _steps(db, project)] == ["failed"]


def test_sigterm_with_a_grace_lets_the_command_end_and_records_its_real_end(
    runner, setup, db, tmp_path
):
    """With time to spare (srun, exec, KillWait), the record written at the signal is replaced
    by the real end: the exit code of the command, its last output."""
    project, token = setup
    proc = _start_job(tmp_path, token, sleep=120)
    cairn_pid = json.loads(_guards(tmp_path)[0].read_text())["pid"]
    os.kill(cairn_pid, signal.SIGTERM)  # only cairn (e.g. `exec cairn run` or srun)
    proc.wait(timeout=60)
    log = (tmp_path / "job-0.log").read_text()
    assert "== exit 143" in log, log
    recs = _records(tmp_path)
    patches = [r for r in recs if r["method"] == "PATCH"]
    assert len(patches) == 1  # replaced in place, not sent twice
    assert patches[0]["json"]["status"] == "failed"
    assert [r["json"]["exit_code"] for r in recs if r["path"].endswith("/finish")] == [143]
    invoke(runner, "sync")
    (run,) = _runs(db, project)
    assert run.status == "failed" and run.end_reason == KILLED_REASON


def test_sigkill_of_bash_only_still_records_the_end(runner, setup, db, tmp_path):
    project, token = setup
    proc = _start_job(tmp_path, token, sleep=1.0)
    proc.send_signal(signal.SIGKILL)  # bash only: cairn run and the command go on
    proc.wait()
    deadline = time.monotonic() + 60
    while _guards(tmp_path) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not _guards(tmp_path)
    invoke(runner, "sync")
    (run,) = _runs(db, project)
    assert run.status == "done" and run.metrics["loss"] == 0.5
    assert "finished" in run.output_tail
    assert [s.status for s in _steps(db, project)] == ["done"]


def test_sigkill_without_warning_is_recorded_as_lost_by_sync(runner, setup, db, tmp_path):
    """SIGKILL at once (no time for any record, as when Slurm kills the batch step first): the
    running file stays, and `cairn sync` turns it into a failed end. Nothing runs for ever."""
    project, token = setup
    proc = _start_job(tmp_path, token, sleep=120)
    (guard,) = _guards(tmp_path)
    pid = json.loads(guard.read_text())["pid"]
    os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()
    _wait_dead(pid)
    assert not [r for r in _records(tmp_path) if r["method"] == "PATCH"]
    res = invoke(runner, "sync")
    assert "stopped without its end" in res.output
    assert not _guards(tmp_path)
    (run,) = _runs(db, project)
    assert run.status == "failed" and run.end_reason.startswith("lost (no sign of life after")
    assert [s.status for s in _steps(db, project)] == ["failed"]


@pytest.mark.parametrize("after", [2.0, 4.5])
def test_early_sigkill_keeps_metrics_and_output(runner, setup, db, tmp_path, after):
    """`scancel` seconds after the start, under plain bash (the clariden re-test: lost with
    metrics={} and no output). The running file is saved again as soon as the command wrote a
    metric and printed a line, so the lost run keeps them, and its duration ends at the last
    sign of life."""
    project, token = setup
    proc = _start_job(tmp_path, token, sleep=120)
    (guard,) = _guards(tmp_path)
    pid = json.loads(guard.read_text())["pid"]
    time.sleep(after)
    saved = json.loads(guard.read_text())
    assert saved["metrics"]["loss"] == 0.5 and "epoch 1 done" in saved["tail"]
    os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()
    _wait_dead(pid)
    invoke(runner, "sync")
    (run,) = _runs(db, project)
    assert run.status == "failed" and run.end_reason.startswith("lost (no sign of life after")
    assert run.metrics == {"loss": 0.5, "seed_env": "3"}
    assert "epoch 1 done" in run.output_tail
    assert run.compute["wall_s"] > 0
    assert run.ended_at > run.started_at


def test_quiet_command_killed_gets_its_real_duration(runner, setup, db, tmp_path):
    """The clariden re-test: a command quiet after its first output, killed at about 13 s (the
    next full update of the running file would come at 15 s). The 5 s "alive" stamp keeps the
    end of the lost run at most about 5 s early."""
    project, token = setup
    proc = _start_job(tmp_path, token, sleep=120)
    (guard,) = _guards(tmp_path)
    g = json.loads(guard.read_text())
    started = datetime.fromisoformat(g["started"].replace("Z", "+00:00"))
    while datetime.now(UTC) < started + timedelta(seconds=13):
        time.sleep(0.05)
    killed_at = datetime.now(UTC)
    os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()
    _wait_dead(g["pid"])
    invoke(runner, "sync")
    (run,) = _runs(db, project)
    real = (killed_at - started).total_seconds()
    assert run.end_reason.startswith("lost (no sign of life after")
    assert real - 6 <= run.compute["wall_s"] <= real + 1, (run.compute, real)
    assert run.metrics["loss"] == 0.5 and "epoch 1 done" in run.output_tail


def test_a_second_signal_inside_the_handler_writes_nothing_twice(tmp_path, monkeypatch):
    """srun: the task may get SIGTERM twice; Python can run the second handler inside the
    first one. The end is written once."""
    monkeypatch.setenv("CAIRN_OUTBOX", str(tmp_path / "outbox"))
    api = cli.Api(URL, "t", offline=True)
    guard = cli._RunGuard(
        api, "demo", run_id="local:01M89K161Z34TGC7HC7THQ6KCQ", made_run=True,
        step_id="local:01M89K161Z34TGC7HC7THQ6KCR", step_body=None, started=cli._now(),
        trail={}, tail=cli._Tail(), metrics_paths=[],
    )  # fmt: skip
    guard.start()
    real_refresh = guard._refresh

    def refresh_with_a_second_signal() -> None:
        guard.on_signal(signal.SIGTERM)  # arrives while the first one runs
        real_refresh()

    guard._refresh = refresh_with_a_second_signal
    guard.on_signal(signal.SIGTERM)
    guard.on_signal(signal.SIGTERM)
    guard.stop()
    recs = _records(tmp_path)
    assert [r["method"] for r in recs] == ["PATCH", "POST"]  # the run and the step, once
    assert not _guards(tmp_path)


def test_sigkill_then_requeue_offline_joins_the_run(runner, setup, db, tmp_path, monkeypatch):
    """`scontrol requeue` as on clariden: attempt 0 is SIGKILLed without a record; attempt 1
    (offline, SLURM_RESTART_COUNT=1) finishes the step of attempt 0, joins the same run, sets
    it running again with the note "Requeued (restart 1)" (problem 2); the run's duration is
    the compute time of attempt 1, not the time since attempt 0 started (problem 3)."""
    project, token = setup
    proc = _start_job(tmp_path, token, sleep=120)
    pid = json.loads(_guards(tmp_path)[0].read_text())["pid"]
    os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()
    _wait_dead(pid)
    time.sleep(1.5)  # the job waits in the queue
    for k, v in {**SLURM, "SLURM_RESTART_COUNT": "1", "CAIRN_OFFLINE": "1",
                 "LONG_MARKER": str(tmp_path / "started-1"), "LONG_SLEEP": "0"}.items():  # fmt: skip
        monkeypatch.setenv(k, v)
    res = invoke(runner, "run", "--seed", "3", "--", sys.executable, "long.py")
    assert "Requeued job (restart 1)" in res.output
    assert "earlier attempt" in res.output
    assert not _guards(tmp_path)
    recs = _records(tmp_path)
    running = [r for r in recs if r["method"] == "PATCH" and r["json"].get("status") == "running"]
    assert running and running[0]["json"]["end_reason"] == ""
    monkeypatch.delenv("CAIRN_OFFLINE")
    invoke(runner, "sync")
    (run,) = _runs(db, project)
    assert run.status == "done" and run.end_reason == "" and run.compute["attempts"] == 2
    steps = _steps(db, project)
    assert [s.status for s in steps] == ["failed", "done"]
    assert "requeued" in steps[0].outcome and "Requeued (restart 1)" in steps[1].how
    # nothing stays running (/runs/now)
    from cairn.experiments import running_now

    now = running_now(db, project)
    assert not now.runs and not now.steps
    # problem 3: the duration is the compute time of the last attempt
    from cairn.api.runs import run_duration

    duration, elapsed = run_duration(run)
    assert duration == run.compute["wall_s"] and elapsed > duration + 1.0


# --------------------------------------------------------------------------- in-process signals


def _main_thread() -> None:
    if threading.current_thread() is not threading.main_thread():
        pytest.skip("signal handlers need the main thread")


def test_online_sigterm_writes_first_then_sends(runner, setup, db, tmp_path):
    """Online: the record goes to the outbox at the signal (no network in the handler), then is
    replaced by the real end and sent once the command ended; the outbox is empty after."""
    _main_thread()
    project, _token = setup
    script = (
        "import json, os, signal, time; "
        "json.dump({'loss': 0.4}, open(os.environ['CAIRN_METRICS_FILE'], 'w')); "
        "print('step 1', flush=True); os.kill(os.getppid(), signal.SIGTERM); time.sleep(30)"
    )
    res = invoke(runner, "run", "--title", "online", "--", sys.executable, "-c", script, code=143)
    assert "got SIGTERM" in res.output and "the end of the run is saved" in res.output
    assert signal.getsignal(signal.SIGTERM) is not signal.SIG_IGN  # restored
    (run,) = _runs(db, project)
    assert run.status == "failed" and run.end_reason == KILLED_REASON
    assert run.metrics == {"loss": 0.4} and "step 1" in run.output_tail
    assert [s.status for s in _steps(db, project)] == ["failed"]
    assert not _records(tmp_path) and not _guards(tmp_path)


def test_sigusr1_warning_then_exit_0_is_done(runner, setup, db, tmp_path):
    """`sbatch --signal=USR1@120`: the record is written at the warning, but a command that
    then ends well makes the run done."""
    _main_thread()
    project, _token = setup
    script = (
        "import os, signal, time; signal.signal(signal.SIGUSR1, lambda *a: None); "
        "os.kill(os.getppid(), signal.SIGUSR1); time.sleep(0.5)"
    )  # it saves and ends
    invoke(runner, "run", "--title", "warned", "--", sys.executable, "-c", script)
    (run,) = _runs(db, project)
    assert run.status == "done" and run.end_reason == ""
    assert not _records(tmp_path) and not _guards(tmp_path)


def test_ignored_sighup_stays_ignored(runner, setup, db, tmp_path):
    """nohup: SIGHUP was ignored when cairn started, so the command keeps ignoring it."""
    _main_thread()
    project, _token = setup
    old = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        script = ("import os, signal; print(signal.getsignal(signal.SIGHUP) == signal.SIG_IGN); "
                  "os.kill(os.getppid(), signal.SIGHUP)")  # fmt: skip
        res = invoke(runner, "run", "--title", "nohup", "--", sys.executable, "-c", script)
    finally:
        signal.signal(signal.SIGHUP, old)
    assert "True" in res.output
    (run,) = _runs(db, project)
    assert run.status == "done"


# --------------------------------------------------------------------------- running files


def _guard(**kw) -> dict:
    g = {"v": 1, "id": "01JTESTGUARD0000000000000A", "key": "cli:g", "base": "/api/projects/demo",
         "server": URL, "who": "w", "session": "s", "host": "nid001234", "pid": 4242,
         "started": "2026-11-25T14:00:00+00:00", "last_seen": "2026-11-25T14:00:00+00:00",
         "run_id": "R1", "made_run": True, "step_id": "S1", "step_body": None,
         "trail": {"environment": {"host": "nid001234"}}, "tail": "epoch 3", "metrics": {"a": 1},
         "slurm_job": "slurm:clariden:9:-", "restart": 0}  # fmt: skip
    g.update(kw)
    return g


def test_close_dead_guards_by_age_on_another_host(tmp_path):
    box = ob.Outbox("demo", tmp_path)
    now = datetime(2026, 11, 25, 15, 0, tzinfo=UTC)
    fresh = (now - timedelta(seconds=90)).isoformat()
    box.write_guard("01JTESTGUARD0000000000000A", _guard())
    box.write_guard("01JTESTGUARD0000000000000B",
                    _guard(id="01JTESTGUARD0000000000000B", last_seen=fresh))  # fmt: skip
    # an old full write, but a fresh "alive" stamp: still running
    box.write_guard("01JTESTGUARD0000000000000C", _guard(id="01JTESTGUARD0000000000000C"))
    box.touch_alive("01JTESTGUARD0000000000000C", fresh, create=True)
    closed = box.close_dead_guards(now=now)
    assert [g["id"] for g in closed] == ["01JTESTGUARD0000000000000A"]
    left = {g["id"]: g["last_seen"] for g in box.guards()}
    assert left == {"01JTESTGUARD0000000000000B": fresh, "01JTESTGUARD0000000000000C": fresh}
    box.drop_guard("01JTESTGUARD0000000000000C")
    assert not list(box.guard_dir.glob("01JTESTGUARD0000000000000C*"))
    with pytest.raises(OSError):  # a removed stamp is never made again
        box.touch_alive("01JTESTGUARD0000000000000C", fresh)
    recs = [r.data for r in box.pending()]
    assert [(r["method"], r["path"]) for r in recs] == [
        ("PATCH", "/api/projects/demo/runs/R1"),
        ("POST", "/api/projects/demo/steps/S1/finish"),
        ("POST", "/api/projects/demo/runs/R1/metrics"),
    ]
    run = recs[0]["json"]
    assert run["status"] == "failed" and run["ended_at"] == "2026-11-25T14:00:00+00:00"
    assert run["end_reason"] == "lost (no sign of life after 2026-11-25 14:00 UTC)"
    assert run["output_tail"] == "epoch 3"
    assert recs[0]["who"] == "w" and recs[0]["server"] == URL


def test_close_dead_guards_uses_the_recorded_end(tmp_path):
    """The command had ended (done) and the process died while it sent the end."""
    box = ob.Outbox("demo", tmp_path)
    end = {"ended_at": "2026-11-25T14:05:00+00:00", "status": "done", "exit_code": 0,
           "end_reason": "", "outcome": "", "wall_s": 300.0}  # fmt: skip
    box.write_guard("01JTESTGUARD0000000000000A", _guard(end=end))
    box.close_dead_guards(now=datetime(2026, 11, 26, tzinfo=UTC))
    run = box.pending()[0].data["json"]
    assert run["status"] == "done" and run["compute"]["wall_s"] == 300.0
    assert run["end_reason"] == ""


def test_requeue_match_only_finishes_the_step(tmp_path):
    box = ob.Outbox("demo", tmp_path)
    box.write_guard("01JTESTGUARD0000000000000A", _guard(last_seen=datetime.now(UTC).isoformat()))
    closed = box.close_dead_guards(match=lambda g: g["restart"] < 1, requeued="1")
    assert len(closed) == 1
    (rec,) = [r.data for r in box.pending()]
    assert rec["path"].endswith("/steps/S1/finish") and rec["json"]["status"] == "failed"
    assert "requeued (restart 1)" in rec["json"]["outcome"]


# --------------------------------------------------------------------------- problem 4


def test_command_gets_seed_and_config(runner, setup, db, tmp_path, monkeypatch):
    project, _token = setup
    monkeypatch.setenv("CAIRN_SEED", "99")  # from an outer run: never passed on as is
    script = tmp_path / "train.py"
    script.write_text(
        "import json, os\n"
        "json.dump({'seed': os.environ.get('CAIRN_SEED'), "
        "'config': json.loads(os.environ.get('CAIRN_CONFIG_JSON', 'null'))}, "
        "open(os.environ['CAIRN_METRICS_FILE'], 'w'))\n"
    )
    invoke(runner, "run", "--seed", "7", "--", sys.executable, "train.py", "--lr", "0.1")
    invoke(runner, "run", "--force", "--title", "noseed", "--", sys.executable, "train.py")
    first, second = _runs(db, project)
    assert first.seed == 7 and first.metrics == {"seed": "7", "config": {"lr": 0.1}}
    assert second.metrics == {"seed": None, "config": None}
