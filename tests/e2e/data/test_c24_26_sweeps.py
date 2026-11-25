"""Scenarios 24, 25, 26 (new parts): `cairn run` for real sweeps.

24. Slurm array of 20 tasks -> one group `<job>-<array id>`, settings parsed from the command,
    requeue reuses the run.
25. W&B script prints a run URL -> tracker_url set; summary metrics pulled when the person has a
    W&B key (fake W&B server, conftest; the Cairn server runs with CAIRN_WANDB_API_URL).
26. Same-run warning also with --config / --seed and with settings read from the command.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from conftest import WANDB_KEY, P, Person, cli, fake_wandb, make_repo, run_id_from, wait_for  # noqa: F401

TRAIN = """
import json, os, sys
args = sys.argv[1:]
json.dump({"val_rmse": 0.2 + len(args) / 100}, open(os.environ["CAIRN_METRICS_FILE"], "w"))
print("env", json.dumps({k: os.environ.get(k, "") for k in
      ("WANDB_RUN_GROUP", "WANDB_NOTES", "WANDB_TAGS")}))
print(os.environ.get("E2E_PRINT", ""))
"""

LRS = [0.1, 0.03, 0.01, 0.003, 0.001]


def _slurm(task: int, job: int, restart: int = 0) -> dict[str, str]:
    return {
        "SLURM_JOB_ID": str(job),
        "SLURM_ARRAY_JOB_ID": "9000",
        "SLURM_ARRAY_TASK_ID": str(task),
        "SLURM_JOB_NAME": "sw",
        "SLURM_CLUSTER_NAME": "e2ecluster",
        "SLURM_RESTART_COUNT": str(restart),
        "SLURM_JOB_PARTITION": "normal",
    }


def test_24_slurm_array_of_20(owner: Person, tmp_path: Path, home: Path) -> None:
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"train.py": TRAIN})

    def task(i: int):
        lr = LRS[i % 5]
        seed = i // 5
        return cli(
            [
                "run",
                "-m",
                "lr sweep",
                "--",
                sys.executable,
                "train.py",
                "--lr",
                str(lr),
                "--wd=0.01",
                "--fp16",
                f"seed={seed}",
                "model.layers=4",
            ],
            owner.token,
            slug,
            repo,
            home,
            env=_slurm(i, 9100 + i),
        )

    with ThreadPoolExecutor(5) as ex:
        res = list(ex.map(task, range(20)))
    for i, r in enumerate(res):
        assert r.returncode == 0, (i, r.stdout + r.stderr)
    assert "Settings:" in res[0].stdout + res[0].stderr, res[0].stderr
    runs = owner.api.get(P(slug, "/runs"), params={"limit": 100}).json()
    assert runs["total"] == 20, runs["total"]
    groups = {r["group"] for r in runs["items"]}
    assert groups == {"sw-9000"}, groups
    full = [owner.api.get(P(slug, f"/runs/{r['id']}")).json() for r in runs["items"]]
    for r in full:
        cfg = r["config"]
        assert cfg.get("lr") in LRS, cfg
        assert cfg.get("wd") == 0.01 and cfg.get("fp16") is True, cfg
        assert cfg.get("model.layers") == 4 or (cfg.get("model") or {}).get("layers") == 4, cfg
        assert "seed" not in cfg, cfg
        assert r["seed"] in (0, 1, 2, 3), r["seed"]
        st = owner.api.get(P(slug, f"/steps/{r['steps'][0]['id']}")).json()
        r["_step_env"] = st.get("env") or {}
        assert r["_step_env"].get("SLURM_ARRAY_TASK_ID") is not None, st
    # seeds fold: 5 settings x 4 seeds
    cmp = owner.api.get(
        P(slug, "/runs/compare"),
        params={
            "ids": ",".join(
                r["id"] for r in full if r["seed"] in (0, 1) and r["config"]["lr"] in LRS[:4]
            )
        },
    )
    assert cmp.status_code == 200, cmp.text
    assert len(cmp.json()["columns"]) == 4, cmp.json()["columns"]

    # requeue of task 3: same job id, restart count 1 -> the same run, running again then done
    rid3 = next(r["id"] for r in full if r["_step_env"].get("SLURM_ARRAY_TASK_ID") == "3")
    rq = cli(
        [
            "run",
            "-m",
            "lr sweep",
            "--",
            sys.executable,
            "train.py",
            "--lr",
            str(LRS[3]),
            "--wd=0.01",
            "--fp16",
            "seed=0",
            "model.layers=4",
        ],
        owner.token,
        slug,
        repo,
        home,
        env=_slurm(3, 9103, restart=1),
    )
    assert rq.returncode == 0, rq.stdout + rq.stderr
    assert owner.api.get(P(slug, "/runs")).json()["total"] == 20
    assert run_id_from(rq.stdout + rq.stderr) == rid3, rq.stderr
    r3 = owner.api.get(P(slug, f"/runs/{rid3}")).json()
    assert r3["status"] == "done"
    assert len(r3["steps"]) == 2, r3["steps"]
    assert any("equeue" in json.dumps(s) for s in r3["steps"]), r3["steps"]
    # CAIRN_GROUP wins over the Slurm default
    cg = cli(
        ["run", "--force", "--", sys.executable, "train.py"],
        owner.token,
        slug,
        repo,
        home,
        env={**_slurm(1, 9201), "CAIRN_GROUP": "mine"},
    )
    assert (
        owner.api.get(P(slug, f"/runs/{run_id_from(cg.stdout + cg.stderr)}")).json()["group"]
        == "mine"
    )


def test_24_requeue_two_lines_in_one_job_stay_two(
    owner: Person, tmp_path: Path, home: Path
) -> None:
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"train.py": TRAIN})
    env = _slurm(0, 9300)
    a = cli(
        ["run", "--", sys.executable, "train.py", "--lr", "0.1"],
        owner.token,
        slug,
        repo,
        home,
        env=env,
    )
    b = cli(
        ["run", "--", sys.executable, "train.py", "--lr", "0.2"],
        owner.token,
        slug,
        repo,
        home,
        env=env,
    )
    assert a.returncode == 0 and b.returncode == 0
    assert owner.api.get(P(slug, "/runs")).json()["total"] == 2


def test_25_tracker_url_and_wandb_fetch(
    owner: Person, tmp_path: Path, home: Path, fake_wandb
) -> None:
    r = owner.web.put("/api/me/wandb", json={"api_key": WANDB_KEY})
    if r.status_code != 200:
        pytest.skip(f"server not set up with the fake W&B: {r.text}")
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"train.py": TRAIN})
    line = "wandb: View run baseline at: https://wandb.ai/team/snow/runs/aaa111"
    out = cli(
        ["run", "--group", "g25", "--", sys.executable, "train.py"],
        owner.token,
        slug,
        repo,
        home,
        env={"E2E_PRINT": line},
    )
    assert out.returncode == 0, out.stderr
    rid = run_id_from(out.stdout + out.stderr)
    run = owner.api.get(P(slug, f"/runs/{rid}")).json()
    assert run["tracker_url"] == "https://wandb.ai/team/snow/runs/aaa111", run["tracker_url"]
    # the env the command saw
    envline = next(l for l in run["output_tail"].splitlines() if l.startswith("env "))
    env = json.loads(envline[4:])
    assert env["WANDB_RUN_GROUP"] == "g25", env
    assert rid in env["WANDB_NOTES"], env
    assert "cairn" in env["WANDB_TAGS"], env
    # summary metrics pulled in the background; Cairn's own val_rmse wins
    got = wait_for(
        lambda: "val/rmse" in owner.api.get(P(slug, f"/runs/{rid}")).json()["metrics"], timeout=15
    )
    run = owner.api.get(P(slug, f"/runs/{rid}")).json()
    assert got, f"W&B summary not pulled: metrics={run['metrics']}"
    assert run["metrics"]["val/rmse"] == 0.42
    assert abs(run["metrics"]["val_rmse"] - 0.20) < 1e-9
    # --no-tracker-link: nothing set
    out2 = cli(
        ["run", "--force", "--no-tracker-link", "--", sys.executable, "train.py"],
        owner.token,
        slug,
        repo,
        home,
        env={"E2E_PRINT": line},
    )
    r2 = owner.api.get(P(slug, f"/runs/{run_id_from(out2.stdout + out2.stderr)}")).json()
    assert not r2["tracker_url"], r2["tracker_url"]
    assert '"WANDB_RUN_GROUP": ""' in r2["output_tail"], r2["output_tail"]


def test_25_mlflow_link(owner: Person, tmp_path: Path, home: Path) -> None:
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"train.py": TRAIN})
    line = "🏃 View run gentle-cat-12 at: http://mlflow.example.org/#/experiments/1/runs/abc123"
    out = cli(
        ["run", "--", sys.executable, "train.py"],
        owner.token,
        slug,
        repo,
        home,
        env={"E2E_PRINT": line},
    )
    run = owner.api.get(P(slug, f"/runs/{run_id_from(out.stdout + out.stderr)}")).json()
    assert run["tracker_url"] == "http://mlflow.example.org/#/experiments/1/runs/abc123", run[
        "tracker_url"
    ]


def test_26_same_run_with_config_and_seed(owner: Person, tmp_path: Path, home: Path) -> None:
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"train.py": TRAIN})
    base = ["run", "--seed", "1", "--config", "lr=0.1", "--", sys.executable, "train.py"]
    r1 = cli(base, owner.token, slug, repo, home)
    assert r1.returncode == 0 and "running anyway" not in r1.stderr.lower(), r1.stderr
    r2 = cli(base, owner.token, slug, repo, home)
    low = (r2.stdout + r2.stderr).lower()
    assert "same code" in low or "same run" in low, r2.stderr
    # another seed is a new repeat, not the same run
    r3 = cli(
        ["run", "--seed", "2", "--config", "lr=0.1", "--", sys.executable, "train.py"],
        owner.token,
        slug,
        repo,
        home,
    )
    assert "same code" not in (r3.stdout + r3.stderr).lower(), r3.stderr
    # another setting: not the same run
    r4 = cli(
        ["run", "--seed", "1", "--config", "lr=0.2", "--", sys.executable, "train.py"],
        owner.token,
        slug,
        repo,
        home,
    )
    assert "same code" not in (r4.stdout + r4.stderr).lower(), r4.stderr
    # settings read from the command: same line twice warns, other lr does not
    c1 = cli(
        ["run", "--", sys.executable, "train.py", "--lr", "0.5", "seed=7"],
        owner.token,
        slug,
        repo,
        home,
    )
    c2 = cli(
        ["run", "--", sys.executable, "train.py", "--lr", "0.5", "seed=7"],
        owner.token,
        slug,
        repo,
        home,
    )
    c3 = cli(
        ["run", "--", sys.executable, "train.py", "--lr", "0.6", "seed=7"],
        owner.token,
        slug,
        repo,
        home,
    )
    assert "same code" not in (c1.stdout + c1.stderr).lower()
    assert "same code" in (c2.stdout + c2.stderr).lower(), c2.stderr
    assert "same code" not in (c3.stdout + c3.stderr).lower(), c3.stderr
    # in a terminal "no" stops with exit 1 (stdin given -> the CLI may treat it as no TTY)


def test_24_acceptance_line(owner: Person, tmp_path: Path, home: Path) -> None:
    """Plan item 3 acceptance: `SLURM_ARRAY_JOB_ID=9 SLURM_JOB_NAME=sw cairn run -- python
    train.py --lr 0.1 seed=3` -> group sw-9, config {lr: 0.1}, seed 3; again -> warns."""
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"train.py": TRAIN})
    env = {"SLURM_ARRAY_JOB_ID": "9", "SLURM_JOB_NAME": "sw"}
    r = cli(
        ["run", "--", sys.executable, "train.py", "--lr", "0.1", "seed=3"],
        owner.token,
        slug,
        repo,
        home,
        env=env,
    )
    assert r.returncode == 0, r.stderr
    run = owner.api.get(P(slug, f"/runs/{run_id_from(r.stdout + r.stderr)}")).json()
    assert run["group"] == "sw-9" and run["config"] == {"lr": 0.1} and run["seed"] == 3, (
        run["group"],
        run["config"],
        run["seed"],
    )
    r2 = cli(
        ["run", "--", sys.executable, "train.py", "--lr", "0.1", "seed=3"],
        owner.token,
        slug,
        repo,
        home,
        env=env,
    )
    assert "same" in (r2.stdout + r2.stderr).lower(), r2.stderr
