"""Lane 1 (pro: experiments): `cairn run` keeps the uncommitted diff and the end of the output,
marks a run killed by SIGTERM, asks before a repeat; `cairn rerun`; `cairn check` names runs
whose data changed."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from typer.testing import CliRunner

from cairn import cli
from cairn.experiments import KILLED_REASON
from cairn.models.data import Dataset, Pointer
from cairn.models.log import Run, Step

URL = "http://testserver"


@pytest.fixture
def runner(app, tmp_path: Path, monkeypatch) -> CliRunner:
    monkeypatch.setenv("CAIRN_CONFIG", str(tmp_path / "cfg" / "config.toml"))
    for var in ("CAIRN_URL", "CAIRN_TOKEN", "CAIRN_PROJECT", "VIRTUAL_ENV"):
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
def setup(runner, make_user, make_project, make_agent_token):
    owner = make_user("ada@example.org", "Ada Example")
    project = make_project(owner, slug="demo")
    tok = make_agent_token(owner)
    invoke(runner, "login", "--url", URL, "--token", tok.token, "--project", "demo")
    return owner, project


def _repo(tmp_path: Path, monkeypatch) -> Path:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    repo = tmp_path / "repo"
    repo.mkdir()
    for k in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"):
        monkeypatch.setenv(k, "/dev/null")
    git = ["git", "-C", str(repo), "-c", "user.name=A", "-c", "user.email=a@example.org"]
    subprocess.run([*git, "init", "-q"], check=True)
    (repo / "train.py").write_text("print('hi')\n")
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)
    monkeypatch.chdir(repo)
    return repo


def test_run_keeps_output_tail_and_patch(runner, setup, db, tmp_path, monkeypatch):
    repo = _repo(tmp_path, monkeypatch)
    secret = "hf_" + "b" * 30
    (repo / "train.py").write_text(f"print('hi')\nTOKEN = '{secret}'\n")  # uncommitted
    script = "for i in range(60): print('line', i)\nprint('token " + secret + "')"
    res = invoke(runner, "run", "--title", "tail", "--", sys.executable, "-c", script)
    assert "line 59" in res.output  # the output still reaches the terminal
    db.rollback()
    run = db.scalar(select(Run).where(Run.name == "tail"))
    lines = run.output_tail.splitlines()
    assert len(lines) == 40 and lines[-1] == "token [secret removed]"
    assert run.patch.startswith("diff --git a/train.py b/train.py")
    assert secret not in run.patch and "[secret removed]" in run.patch
    assert run.code["dirty"] is True and run.code["diff_sha256"]
    # cairn rerun prints the lines; --patch prints the saved diff for `git apply`
    out = invoke(runner, "rerun", run.id).output
    assert f"cairn rerun {run.id} --patch | git apply" in out
    patch = invoke(runner, "rerun", run.id, "--patch").output
    assert patch.startswith("diff --git") and patch.endswith("\n")
    # --no-output keeps nothing
    invoke(runner, "run", "--title", "quiet", "--no-output", "--force", "--", sys.executable,
           "-c", "print('x')")  # fmt: skip
    db.rollback()
    assert db.scalar(select(Run).where(Run.name == "quiet")).output_tail == ""


def test_run_killed_by_sigterm_is_failed_and_keeps_metrics(
    runner, setup, db, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    script = (
        "import json, os, signal; "
        "json.dump({'loss': 0.7}, open(os.environ['CAIRN_METRICS_FILE'], 'w')); "
        "os.kill(os.getpid(), signal.SIGTERM)"
    )
    res = invoke(runner, "run", "--title", "slurm", "--", sys.executable, "-c", script, code=143)
    assert "SIGTERM" in res.output
    db.rollback()
    run = db.scalar(select(Run).where(Run.name == "slurm"))
    assert run.status == "failed" and run.end_reason == KILLED_REASON
    assert run.metrics == {"loss": 0.7}
    step = db.scalar(select(Step).where(Step.run_id == run.id))
    assert step.status == "failed" and KILLED_REASON in step.outcome


def test_run_asks_before_a_repeat(runner, setup, db, tmp_path, monkeypatch):
    _repo(tmp_path, monkeypatch)
    cmd = ["--", sys.executable, "-c", "print('train')"]
    invoke(runner, "run", "--title", "first", *cmd)
    # not a terminal: a warning, and the run goes on (a batch job is never stopped)
    res = invoke(runner, "run", "--title", "second", *cmd)
    assert "A run with the same code and data exists: run:" in res.output
    assert "Running anyway" in res.output
    # in a terminal the answer "no" stops it
    monkeypatch.setattr(cli, "_is_tty", lambda stream: stream is sys.stdin)
    res = runner.invoke(cli.app, ["run", "--title", "third", *cmd], input="n\n")
    assert res.exit_code == 1 and "Not run" in res.output
    # --force skips the question
    res = invoke(runner, "run", "--title", "fourth", "--force", *cmd)
    assert "same code" not in res.output
    db.rollback()
    names = {r.name for r in db.scalars(select(Run))}
    assert names == {"first", "second", "fourth"}


def test_check_names_runs_whose_data_changed(runner, setup, db, tmp_path, monkeypatch):
    _owner, project = setup
    data = tmp_path / "data"
    data.mkdir()
    f = data / "a.nc"
    f.write_bytes(b"12345")
    ds = Dataset(project_id=project.id, name="Snow", slug="snow", version="v1")
    db.add(ds)
    db.flush()
    p = Pointer(
        project_id=project.id, owner_type="dataset", owner_id=ds.id, path=str(f), size_bytes=5
    )
    db.add(p)
    db.commit()
    monkeypatch.chdir(tmp_path)
    invoke(runner, "run", "--title", "uses-snow", "--in", f"pointer:{p.id}", "--",
           sys.executable, "-c", "pass")  # fmt: skip
    f.write_bytes(b"1234567890")  # the file changes
    res = invoke(runner, "check", "--allow-absolute")
    assert "Data changed since 1 run(s) used it" in res.output and "uses-snow" in res.output
    assert "size changed" in res.output
    json.dumps(res.output)
