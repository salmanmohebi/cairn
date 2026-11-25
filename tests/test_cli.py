"""Module H: the `cairn` CLI, run with Typer's CliRunner against the app (no real server)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from typer.testing import CliRunner

from cairn import cli
from cairn.models.core import Event
from cairn.models.data import Dataset, Issue, Location, Pointer
from cairn.models.docs import Meeting
from cairn.models.log import Step

URL = "http://testserver"


@pytest.fixture
def runner(app, tmp_path: Path, monkeypatch) -> CliRunner:
    cfg = tmp_path / "cfg" / "config.toml"
    monkeypatch.setenv("CAIRN_CONFIG", str(cfg))
    for var in ("CAIRN_URL", "CAIRN_TOKEN", "CAIRN_PROJECT"):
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
def setup(runner, make_user, make_project, make_agent_token, tmp_path):
    owner = make_user("ada@example.org", "Ada Example")
    project = make_project(owner, slug="demo")
    tok = make_agent_token(owner)
    invoke(runner, "login", "--url", URL, "--token", tok.token, "--project", "demo")
    return owner, project, tok


def test_login_whoami_use_logout(runner, setup, make_project, tmp_path):
    owner, _project, tok = setup
    cfg_file = tmp_path / "cfg" / "config.toml"
    cfg = tomllib.loads(cfg_file.read_text())
    assert cfg == {"url": URL, "token": tok.token, "project": "demo"}
    assert oct(cfg_file.stat().st_mode & 0o777) == "0o600"
    res = invoke(runner, "whoami")
    assert "Ada Example <ada@example.org>" in res.output
    assert "agent: claude-code" in res.output and "project: demo" in res.output
    make_project(owner, slug="other")
    invoke(runner, "use", "other")
    assert tomllib.loads(cfg_file.read_text())["project"] == "other"
    res = invoke(runner, "use", "missing", code=1)
    assert "404" in res.output
    invoke(runner, "logout")
    assert "token" not in tomllib.loads(cfg_file.read_text())
    res = invoke(runner, "whoami", code=1)
    assert "Not logged in" in res.output


def test_login_bad_token(runner, make_user):
    make_user("ada@example.org")
    res = invoke(runner, "login", "--url", URL, "--token", "cairn_wrong", code=1)
    assert "401" in res.output


def test_step_log_and_timeline(runner, setup, db):
    _owner, project, tok = setup
    res = invoke(
        runner,
        "step",
        "log",
        "--title",
        "Cleaned the snow masks",
        "--stage",
        "data",
        "-m",
        "Masks had NaN borders",
        "--in",
        "some/local/file.nc",
        "--no-git",
    )
    assert "Logged step: Cleaned the snow masks" in res.output
    step = db.scalar(select(Step).where(Step.project_id == project.id))
    assert step.source == "cli" and step.stage == "data" and step.why == "Masks had NaN borders"
    assert "some/local/file.nc" in step.how
    assert step.created_by_agent_id == tok.agent_id
    res = invoke(runner, "log")
    assert "Cleaned the snow masks" in res.output or "Logged step" in res.output
    res = invoke(runner, "log", "--json")
    assert "days" in json.loads(res.output)
    invoke(runner, "step", "log", "--title", "x", "--stage", "nope", code=1)


def test_run_logs_step_with_exit_code(runner, setup, db, tmp_path, monkeypatch):
    _owner, project, _tok = setup
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SLURM_JOB_ID", "12345")
    monkeypatch.setenv("MY_API_TOKEN", "should-not-be-recorded")
    res = runner.invoke(
        cli.app,
        [
            "run",
            "-m",
            "Check the loader",
            "--stage",
            "code",
            "--env",
            "MY_API_TOKEN",
            "--",
            sys.executable,
            "-c",
            "import sys; sys.exit(3)",
        ],
    )
    assert res.exit_code == 3, res.output
    assert "Not recording $MY_API_TOKEN" in res.output
    step = db.scalar(select(Step).where(Step.project_id == project.id))
    assert step.status == "failed" and step.exit_code == 3
    assert step.why == "Check the loader" and step.source == "cli"
    assert step.command.endswith("-c 'import sys; sys.exit(3)'")
    assert step.cwd == str(tmp_path)
    assert step.env["SLURM_JOB_ID"] == "12345" and "MY_API_TOKEN" not in step.env
    assert step.started_at is not None and step.ended_at is not None
    ok = runner.invoke(cli.app, ["run", "--title", "true", "--", sys.executable, "-c", "pass"])
    assert ok.exit_code == 0
    db.rollback()
    titles = {s.title: s.status for s in db.scalars(select(Step))}
    assert titles["true"] == "done"


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_run_records_git(runner, setup, db, tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    git = ["git", "-C", str(repo), "-c", "user.name=A", "-c", "user.email=a@example.org"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run(
        [*git, "remote", "add", "origin", "https://u:p@git.example.org/x/y.git"], check=True
    )
    (repo / "f.txt").write_text("1")
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)
    (repo / "f.txt").write_text("2")  # dirty
    monkeypatch.chdir(repo)
    invoke(runner, "run", "--", sys.executable, "-c", "pass")
    step = db.scalar(select(Step))
    assert step.git_repo == "https://git.example.org/x/y.git" and len(step.git_commit) == 40
    assert step.env["git_dirty"] is True and "uncommitted" in step.how


def test_issue_report(runner, setup, db):
    _owner, project, _tok = setup
    ds = Dataset(project_id=project.id, name="Snow", slug="snow")
    db.add(ds)
    db.commit()
    res = invoke(
        runner,
        "issue",
        "report",
        "Zero snow over glaciers",
        "-m",
        "All values are 0 in 2003.",
        "--severity",
        "high",
        "--affects",
        "dataset:snow",
    )
    assert "Reported issue #1" in res.output and "/p/demo/issues/1" in res.output
    issue = db.scalar(select(Issue))
    assert issue.severity == "high" and issue.body == "All values are 0 in 2003."
    invoke(runner, "issue", "report", "x", "--affects", "snow", code=1)


def test_import_minutes_file(runner, setup, db, tmp_path):
    _owner, project, _tok = setup
    f = tmp_path / "minutes.md"
    f.write_text("Date\nNov 3, 2026\nNotes\nHi\nAction items\n- Get data - Ada\n")
    res = invoke(runner, "import", "minutes", str(f), "--dry-run")
    assert "Dry run" in res.output
    assert db.scalar(select(Meeting)) is None
    res = invoke(runner, "import", "minutes", str(f))
    assert "Imported 2 new, 0 updated, 0 unchanged." in res.output
    assert "created  task" in res.output
    res = invoke(runner, "import", "minutes", str(f))
    assert "Imported 0 new, 0 updated, 2 unchanged." in res.output
    db.rollback()
    ev = db.scalar(select(Event).where(Event.kind == "import.completed"))
    assert ev.payload["source"] == "import"
    invoke(runner, "import", "excel", str(f), code=1)
    invoke(runner, "import", "minutes", str(tmp_path / "missing.md"), code=1)
    bad = tmp_path / "bad.md"
    bad.write_text("no dates")
    res = invoke(runner, "import", "minutes", str(bad), code=1)
    assert "No meetings found" in res.output


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_import_git_and_hydra(runner, setup, db, tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    repo = tmp_path / "r"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=A", "-c", "user.email=a@example.org"]
    subprocess.run([*git, "init", "-q"], check=True)
    (repo / "data").mkdir()
    (repo / "data" / "get.py").write_text("x")
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "Get data"], check=True)
    res = invoke(runner, "import", "git", str(repo))
    assert "Imported 1 new" in res.output
    assert db.scalar(select(Step)).stage == "data"

    run_dir = tmp_path / "outputs" / "2026-11-03" / "10-00-00"
    (run_dir / ".hydra").mkdir(parents=True)
    (run_dir / ".hydra" / "config.yaml").write_text("lr: 0.1\n")
    res = invoke(runner, "import", "hydra", str(tmp_path / "outputs"))
    assert "Imported 2 new" in res.output  # run + folder pointer


def _seed_pointers(db, project, root: Path) -> Location:
    loc = Location(
        project_id=project.id, name="store", kind="hpc", root="/not/here", env_var="DEMO_DATA_ROOT"
    )
    ds = Dataset(project_id=project.id, name="Snow", slug="snow")
    db.add_all([loc, ds])
    db.flush()
    for path in ("a.csv", "b.csv"):
        db.add(
            Pointer(
                project_id=project.id,
                owner_type="dataset",
                owner_id=ds.id,
                location_id=loc.id,
                path=path,
            )
        )
    db.commit()
    (root / "a.csv").write_text("hello")
    return loc


def test_check_online(runner, setup, db, tmp_path, monkeypatch):
    _owner, project, _tok = setup
    root = tmp_path / "data"
    root.mkdir()
    _seed_pointers(db, project, root)
    monkeypatch.setenv("DEMO_DATA_ROOT", str(root))
    res = invoke(runner, "check", "--dry-run")
    assert "Dry run" in res.output
    res = invoke(runner, "check", "--location", "store")
    assert "1 ok" in res.output and "1 missing" in res.output
    assert "Sent to Cairn: 2 updated, 2 changed status." in res.output
    db.rollback()
    status = {p.path: p.status for p in db.scalars(select(Pointer))}
    assert status == {"a.csv": "ok", "b.csv": "missing"}


def test_check_offline_flow(runner, setup, db, tmp_path, monkeypatch):
    _owner, project, _tok = setup
    root = tmp_path / "data"
    root.mkdir()
    _seed_pointers(db, project, root)
    export = tmp_path / "pointers.json"
    invoke(runner, "pointers", "export", "-o", str(export))
    doc = json.loads(export.read_text())
    assert doc["format"] == "cairn-pointers" and len(doc["pointers"]) == 2
    assert doc["pointers"][0]["location"]["env_var"] == "DEMO_DATA_ROOT"
    # on the "cluster": the standalone script, with a local root
    script = tmp_path / "cairn_checker.py"
    invoke(runner, "check", "script", "-o", str(script))
    report = tmp_path / "report.json"
    out = subprocess.run(
        [
            sys.executable,
            str(script),
            "--pointers",
            str(export),
            "--report",
            str(report),
            "--root",
            f"store={root}",
        ],
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert out.returncode == 0, out.stderr
    assert "1 ok" in out.stdout
    # back on the laptop
    res = invoke(runner, "check", "apply-report", str(report))
    assert "Sent to Cairn: 2 updated" in res.output
    db.rollback()
    status = {p.path: p.status for p in db.scalars(select(Pointer))}
    assert status == {"a.csv": "ok", "b.csv": "missing"}
    bad = tmp_path / "bad.json"
    bad.write_text("{}")
    invoke(runner, "check", "apply-report", str(bad), code=1)


def test_commands_need_login_and_project(runner, make_user, make_agent_token):
    res = invoke(runner, "log", code=1)
    assert "Not logged in" in res.output
    u = make_user("ada@example.org")
    tok = make_agent_token(u)
    invoke(runner, "login", "--url", URL, "--token", tok.token)
    res = invoke(runner, "log", code=1)
    assert "No project" in res.output


def test_run_makes_a_run_with_status_metrics_and_python(runner, setup, db, tmp_path, monkeypatch):
    """`cairn run` registers a run (shown in Experiments), links its step, sets done/failed from
    the exit code, saves the metrics the command writes, and records the command's Python."""
    from cairn.models.log import Run

    _owner, project, _tok = setup
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    script = (
        "import json, os, sys; "
        "json.dump({'rmse': 0.81}, open(os.environ['CAIRN_METRICS_FILE'], 'w')); "
        "print(sys.version_info[:2])"
    )
    res = runner.invoke(
        cli.app,
        ["run", "-m", "Baseline", "--title", "baseline", "--", sys.executable, "-c", script],
    )
    assert res.exit_code == 0, res.output
    db.rollback()
    run = db.scalar(select(Run).where(Run.project_id == project.id))
    assert run is not None and run.name == "baseline" and run.intent == "Baseline"
    assert run.status == "done" and run.started_at is not None and run.ended_at is not None
    assert run.metrics == {"rmse": 0.81}
    want = ".".join(str(x) for x in sys.version_info[:3])
    assert run.environment["python"] == want
    step = db.scalar(select(Step).where(Step.project_id == project.id))
    assert step.run_id == run.id and step.status == "done" and step.env["python"] == want
    assert f"/p/demo/runs/{run.id}" in res.output

    # a failing command: the run is failed; --metrics reads a file the command wrote
    out = tmp_path / "m.json"
    script = f"import json, sys; json.dump({{'loss': 2.5}}, open({str(out)!r}, 'w')); sys.exit(2)"
    res = runner.invoke(
        cli.app,
        ["run", "--title", "bad", "--metrics", str(out), "--", sys.executable, "-c", script],
    )
    assert res.exit_code == 2, res.output
    db.rollback()
    bad = db.scalar(select(Run).where(Run.name == "bad"))
    assert bad.status == "failed" and bad.metrics == {"loss": 2.5}
    assert bad.end_reason == "exit code 2"  # the run says why it failed (scenario 20)


def test_run_no_run_only_logs_a_step(runner, setup, db, tmp_path, monkeypatch):
    from cairn.models.log import Run

    monkeypatch.chdir(tmp_path)
    invoke(runner, "run", "--no-run", "--title", "prep", "--", sys.executable, "-c", "pass")
    db.rollback()
    assert db.scalar(select(Run)) is None
    step = db.scalar(select(Step).where(Step.title == "prep"))
    assert step.run_id is None and step.stage == "other" and step.status == "done"
    invoke(runner, "run", "--no-run", "--run", "x", "--", "true", code=1)


def test_experiment_python_prefers_the_project_env(tmp_path, monkeypatch):
    """The Python of the experiment, not the CLI's: the command's interpreter, then .venv, then
    .python-version."""
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    want = ".".join(str(x) for x in sys.version_info[:3])
    assert cli.experiment_python(tmp_path, [sys.executable, "x.py"]) == want
    venv = tmp_path / ".venv" / "bin"
    venv.mkdir(parents=True)
    fake = venv / "python"
    fake.write_text("#!/bin/sh\necho 'Python 3.9.18'\n")
    fake.chmod(0o755)
    assert cli.experiment_python(tmp_path, ["uv", "run", "train.py"]) == "3.9.18"
    other = tmp_path / "other"
    other.mkdir()
    (other / ".python-version").write_text("3.11\n")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert cli.experiment_python(other, ["bash", "train.sh"]) == "3.11"
    assert cli.experiment_python(tmp_path / "missing", ["bash", "x"]) is None


def test_run_attached_to_an_existing_run_keeps_its_status(runner, setup, db, tmp_path, monkeypatch):
    from cairn.models.log import Run

    _owner, project, _tok = setup
    monkeypatch.chdir(tmp_path)
    row = Run(project_id=project.id, name="sweep-1", status="running")
    db.add(row)
    db.commit()
    script = "import json, os; json.dump({'acc': 0.9}, open(os.environ['CAIRN_METRICS_FILE'], 'w'))"
    invoke(runner, "run", "--run", row.id, "--", sys.executable, "-c", script)
    db.rollback()
    db.expire_all()
    run = db.get(Run, row.id)
    assert run.status == "running" and run.metrics == {"acc": 0.9}
    assert db.scalar(select(Step).where(Step.run_id == row.id)) is not None
    assert db.scalar(select(func.count()).select_from(Run)) == 1  # no second run


def test_run_with_a_wrong_run_id_fails_before_the_command(runner, setup, db, tmp_path, monkeypatch):
    """A wrong --run id used to lose the step and still print a green success line."""
    monkeypatch.chdir(tmp_path)
    marker = tmp_path / "ran"
    res = invoke(runner, "run", "--run", "NOPE", "--", "touch", str(marker), code=1)
    assert "Run NOPE was not found" in res.output
    assert not marker.exists()  # the command did not run
    db.rollback()
    assert db.scalar(select(func.count()).select_from(Step)) == 0


def test_experiment_python_looks_inside_wrapper_commands(tmp_path, monkeypatch):
    """`bash -c "python3 train.py"`, `srun python train.py` and console scripts like torchrun
    record the Python they run, not the project's .venv."""
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    venv = tmp_path / ".venv" / "bin"
    venv.mkdir(parents=True)
    (venv / "python").write_text("#!/bin/sh\necho 'Python 3.12.15'\n")
    (venv / "python").chmod(0o755)
    other = tmp_path / "sys" / "bin"
    other.mkdir(parents=True)
    (other / "python3").write_text("#!/bin/sh\necho 'Python 3.9.6'\n")
    (other / "python3").chmod(0o755)
    (other / "torchrun").write_text(f"#!{other / 'python3'}\nprint('hi')\n")
    (other / "torchrun").chmod(0o755)
    monkeypatch.setenv("PATH", f"{other}:/usr/bin:/bin")
    assert cli.experiment_python(tmp_path, ["bash", "-c", "python3 ../train.py"]) == "3.9.6"
    assert cli.experiment_python(tmp_path, ["srun", "-n", "4", "python3", "train.py"]) == "3.9.6"
    assert cli.experiment_python(tmp_path, ["torchrun", "train.py"]) == "3.9.6"
    # `uv run` runs in the project's environment
    assert cli.experiment_python(tmp_path, ["uv", "run", "python3", "train.py"]) == "3.12.15"
    # an active conda env comes before the project's .venv
    conda = tmp_path / "conda"
    (conda / "bin").mkdir(parents=True)
    (conda / "bin" / "python").write_text("#!/bin/sh\necho 'Python 3.10.4'\n")
    (conda / "bin" / "python").chmod(0o755)
    monkeypatch.setenv("CONDA_PREFIX", str(conda))
    assert cli.experiment_python(tmp_path, ["bash", "train.sh"]) == "3.10.4"
