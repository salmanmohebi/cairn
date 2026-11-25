"""Night build items 3, 8 (CLI) and 9 (CLI): `cairn run` for real sweeps (settings from the
command, Slurm group and requeue, tracker link, same-run check with settings), `--save`,
`--redo-of` / `--reproduces` and `cairn rerun --affected-by`."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from typer.testing import CliRunner

from cairn import cli
from cairn.models.log import Run

URL = "http://testserver"


# --------------------------------------------------------------------------- pure helpers


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (["python", "train.py", "--lr", "0.1", "--wd=0.01"], {"lr": 0.1, "wd": 0.01}),
        (
            ["python", "train.py", "model.lr=0.001", "+x=1", "++y=true"],
            {"model.lr": 0.001, "x": 1, "y": True},
        ),  # fmt: skip
        (
            ["python", "train.py", "--fp16", "seed=3", "--epochs", "-1", "opt=adam"],
            {"fp16": True, "epochs": -1, "opt": "adam"},
        ),  # fmt: skip
        (["torchrun", "--nproc_per_node", "4", "train.py", "--lr", "1e-3"], {"lr": 0.001}),
        (["python", "-m", "pkg.train", "data=era5", "--config-name", "base"], {"data": "era5"}),
        (["bash", "-c", "python3 train.py --lr 0.2 opt=adam"], {"lr": 0.2, "opt": "adam"}),
        (["SEED=1", "./run_exp", "--lr", "0.3"], {"lr": 0.3}),
        (
            [
                "python",
                "train.py",
                "--output-dir",
                "o",
                "--log_every",
                "5",
                "--seed",
                "4",
                "--api-token",
                "x",
                "hydra.run.dir=x",
            ],
            {},
        ),  # fmt: skip
    ],
)
def test_config_from_command(command, expected):
    assert cli.config_from_command(command) == expected


def test_config_from_command_skips_paths_and_caps(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "cfg.yaml").write_text("a: 1")
    got = cli.config_from_command(
        ["python", "train.py", "--data", "data/", "--cfg", "cfg.yaml", "--name", "unet"]
    )
    assert got == {"name": "unet"}
    many = ["python", "t.py", *[f"k{i}={i}" for i in range(80)]]
    assert len(cli.config_from_command(many)) == cli.MAX_AUTO_CONFIG


def test_default_group_from_env(monkeypatch):
    for v in ("CAIRN_GROUP", "SLURM_ARRAY_JOB_ID", "SLURM_JOB_NAME"):
        monkeypatch.delenv(v, raising=False)
    assert cli.default_group("") == ""
    assert cli.default_group("given") == "given"
    monkeypatch.setenv("SLURM_ARRAY_JOB_ID", "9")
    monkeypatch.setenv("SLURM_JOB_NAME", "sw")
    assert cli.default_group("") == "sw-9"
    monkeypatch.setenv("CAIRN_GROUP", "mine")
    assert cli.default_group("") == "mine"


def test_link_scanner_finds_wandb_and_mlflow():
    found: list[str] = []
    s = cli._LinkScanner(found.append)
    s.feed(b"epoch 1\nwandb: \x1b[34m\x1b[1mView run at \x1b[0m\x1b[34mhttps://wandb.ai/te")
    s.feed(b"am/snow/runs/abc123XY\x1b[0m\nmore\n")
    assert found == ["https://wandb.ai/team/snow/runs/abc123XY"]
    m = cli._LinkScanner()
    m.feed(
        b"\xf0\x9f\x8f\x83 View run bright-owl at: http://mlflow.local:5000/#/experiments/1/runs/9f"
    )
    m.flush()
    assert m.url == "http://mlflow.local:5000/#/experiments/1/runs/9f"


def test_tracker_env_sets_only_what_is_unset():
    env = {"WANDB_NOTES": "mine", "WANDB_TAGS": "a,b"}
    cli.tracker_env(env, "sw-9", "http://x/p/demo/runs/1")
    assert env["WANDB_RUN_GROUP"] == "sw-9" and env["WANDB_NOTES"] == "mine"
    assert env["WANDB_TAGS"] == "a,b,cairn"


def test_wandb_url_from_files(tmp_path, monkeypatch):
    run_dir = tmp_path / "wandb" / "run-20261124_101010-ab12cd34"
    (run_dir / "files").mkdir(parents=True)
    (run_dir / "files" / "wandb-metadata.json").write_text("{}")
    (tmp_path / "wandb" / "latest-run").symlink_to(run_dir.name)
    monkeypatch.delenv("WANDB_DIR", raising=False)
    monkeypatch.setenv("WANDB_ENTITY", "team")
    monkeypatch.setenv("WANDB_PROJECT", "snow")
    assert cli.wandb_url_from_files(tmp_path, 0) == "https://wandb.ai/team/snow/runs/ab12cd34"
    monkeypatch.delenv("WANDB_PROJECT")
    assert cli.wandb_url_from_files(tmp_path, 0) is None


# --------------------------------------------------------------------------- against the app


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
    return owner, project


def _runs(db, project) -> list[Run]:
    db.rollback()
    return list(
        db.scalars(select(Run).where(Run.project_id == project.id).order_by(Run.created_at))
    )


def _script(tmp_path: Path, body: str) -> Path:
    p = tmp_path / "train.py"
    p.write_text(body)
    return p


def test_slurm_array_run_gets_group_settings_and_seed(runner, setup, db, tmp_path, monkeypatch):
    _owner, project = setup
    _script(tmp_path, "print('ok')")
    monkeypatch.setenv("SLURM_ARRAY_JOB_ID", "9")
    monkeypatch.setenv("SLURM_JOB_NAME", "sw")
    res = invoke(runner, "run", "--", sys.executable, "train.py", "--lr", "0.1", "seed=3")
    assert "Settings: lr=0.1" in res.output
    (run,) = _runs(db, project)
    assert run.group == "sw-9" and run.config == {"lr": 0.1} and run.seed == 3
    steps_env = run.environment or {}
    assert isinstance(steps_env, dict)


def test_explicit_config_wins_and_auto_can_be_off(runner, setup, db, tmp_path):
    _owner, project = setup
    _script(tmp_path, "print('ok')")
    invoke(runner, "run", "--config", "lr=0.5", "--", sys.executable, "train.py", "--lr", "0.1",
           "--wd", "0.01")  # fmt: skip
    invoke(runner, "run", "--no-auto-config", "--", sys.executable, "train.py", "--lr", "0.2")
    first, second = _runs(db, project)
    assert first.config == {"lr": 0.5, "wd": 0.01}
    assert second.config == {}


def test_requeued_slurm_job_joins_its_run(runner, setup, db, tmp_path, monkeypatch):
    _owner, project = setup
    _script(tmp_path, "print('ok')")
    monkeypatch.setenv("SLURM_JOB_ID", "4242")
    monkeypatch.setenv("SLURM_CLUSTER_NAME", "daint")
    monkeypatch.setenv("SLURM_ARRAY_TASK_ID", "3")
    invoke(runner, "run", "--", sys.executable, "train.py")
    monkeypatch.setenv("SLURM_RESTART_COUNT", "1")
    res = invoke(runner, "run", "--", sys.executable, "train.py")
    assert "Requeued job (restart 1)" in res.output
    (run,) = _runs(db, project)
    assert run.client_key.startswith("slurm:daint:4242:3:")
    assert run.status == "done"
    # a different command in the same job is its own run
    invoke(runner, "run", "--", sys.executable, "train.py", "--eval")
    assert len(_runs(db, project)) == 2


def test_wandb_url_in_output_sets_tracker_url(runner, setup, db, tmp_path):
    _owner, project = setup
    _script(
        tmp_path,
        "import os\n"
        "assert 'cairn' in os.environ['WANDB_TAGS']\n"
        "assert os.environ['WANDB_NOTES'].startswith('cairn: ')\n"
        "print('wandb: View run at https://wandb.ai/team/snow/runs/abc123')\n",
    )
    invoke(runner, "run", "--group", "g1", "--", sys.executable, "train.py")
    (run,) = _runs(db, project)
    assert run.tracker_url == "https://wandb.ai/team/snow/runs/abc123"
    invoke(
        runner, "run", "--no-tracker-link", "--", sys.executable, "train.py", "--x", "1", code=1
    )  # fmt: skip  (the script asserts WANDB_TAGS, which is not set then)
    assert _runs(db, project)[1].tracker_url == ""


def _repo(tmp_path: Path) -> None:
    if shutil.which("git") is None:
        pytest.skip("git not available")
    for args in (["init", "-q"], ["config", "user.email", "a@b.c"], ["config", "user.name", "A"]):
        subprocess.run(["git", *args], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "train.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)


def test_same_run_warning_with_config(runner, setup, db, tmp_path):
    _owner, project = setup
    _script(tmp_path, "print('ok')")
    _repo(tmp_path)
    invoke(runner, "run", "--config", "lr=0.1", "--", sys.executable, "train.py")
    res = invoke(runner, "run", "--config", "lr=0.1", "--", sys.executable, "train.py")
    assert "same code and data" in res.output and "Running anyway" in res.output
    # another seed is a new repeat, not the same run
    res = invoke(runner, "run", "--config", "lr=0.1", "--seed", "7", "--", sys.executable,
                 "train.py")  # fmt: skip
    assert "Running anyway" not in res.output


def test_save_uploads_files_and_skips_secrets(runner, setup, db, tmp_path):
    _owner, project = setup
    _script(
        tmp_path,
        "open('a.png','wb').write(b'\\x89PNG\\r\\n\\x1a\\n' + b'0'*64)\n"
        "open('b.png','wb').write(b'\\x89PNG\\r\\n\\x1a\\n' + b'1'*64)\n"
        "open('notes.txt','w').write('key ghp_' + 'a'*36 + '\\n')\n",
    )
    res = invoke(runner, "run", "--save", "*.png", "--save", "notes.txt", "--", sys.executable,
                 "train.py")  # fmt: skip
    assert "Saved 2 files" in res.output
    assert "notes.txt looks like it holds a secret" in res.output
    (run,) = _runs(db, project)
    from cairn.models.core import Attachment  # noqa: PLC0415

    db.rollback()
    names = sorted(a.filename for a in db.scalars(select(Attachment)))
    assert names == ["a.png", "b.png"]


def test_redo_of_is_sent(runner, setup, db, tmp_path):
    _owner, project = setup
    _script(tmp_path, "print('ok')")
    invoke(runner, "run", "--", sys.executable, "train.py")
    (orig,) = _runs(db, project)
    invoke(runner, "run", "--redo-of", orig.id, "--force", "--", sys.executable, "train.py")
    new = _runs(db, project)[1]
    assert new.rerun_of_id == orig.id and new.rerun_kind == "redo"
    invoke(runner, "run", "--redo-of", orig.id, "--reproduces", orig.id, "--", "true", code=1)


def test_rerun_plan_for_a_group(runner, setup, db, tmp_path):
    _owner, project = setup
    _script(tmp_path, "import sys; sys.exit(1)")
    invoke(runner, "run", "--group", "sw", "--", sys.executable, "train.py", code=1)
    out = tmp_path / "commands.txt"
    res = invoke(runner, "rerun", "--group", "sw", "--status", "failed", "-o", str(out))
    assert "--redo-of" in res.output
    assert "--redo-of" in out.read_text()
    assert "SLURM_ARRAY_TASK_ID" in res.output
    invoke(runner, "rerun", code=1)


def test_rerun_exec_reproduces_in_a_worktree(runner, setup, db, tmp_path):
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
    runs = _runs(db, project)
    assert len(runs) == 2 and runs[1].rerun_kind == "reproduce"
    assert runs[1].rerun_of_id == orig.id
    # the worktree is removed afterwards
    assert not list((tmp_path / "wt").glob("run-*"))


def test_import_runs_table_twice_makes_no_doubles(runner, setup, db, tmp_path):
    _owner, project = setup
    csv = tmp_path / "past.csv"
    csv.write_text("name,group,seed,lr,val_rmse\nbase,sw,1,0.1,0.81\nbase,sw,2,0.1,0.83\n")
    res = invoke(runner, "import", "runs", str(csv), "--dry-run")
    assert "Dry run" in res.output
    assert not _runs(db, project)
    res = invoke(runner, "import", "runs", str(csv))
    assert "Imported 2 new" in res.output
    res = invoke(runner, "import", "runs", str(csv))
    assert "0 new" in res.output
    assert len(_runs(db, project)) == 2
    xlsx = tmp_path / "past.xlsx"
    xlsx.write_bytes(b"PK")
    assert "Save the sheet as CSV" in invoke(runner, "import", "runs", str(xlsx), code=1).output
