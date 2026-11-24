"""Lane 1 (pro: experiments): demo data for compare, seeds, baselines, rerun and trust.

`seed(story)` is called by cairn.demo after the training part (it needs `story.ids["tiles"]`,
`story.ids["baseline"]` and `story.ids["cloudmask"]`). All names and numbers are fictional.

It adds, in the "unet" group:
- three runs of the cloud-mask model that differ only by seed (one row "0.176 ± 0.003 (3 seeds)"),
- the baseline set by hand ("Set as baseline for unet", kept in status.md),
- a run killed by the time limit, with its partial metrics, the end of its output and its
  uncommitted changes (a patch), so "How to rerun" has every line,
- a run the agent runs now ("Running now" on Experiments),
- an evaluation on station data whose version changed since ("Data changed since this run").
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

REPO = "https://github.com/example-lab/snow-demo"
COMMIT = "9c1d2e3f4a5b6c7d8e9f0a1b2c3d4e5f6a7b8c9d"
ENV = {
    "python": "3.12.7",
    "lockfile": {
        "name": "uv.lock",
        "sha256": "9b1e4c0f2a7d3e5b6c8a9f0e1d2c3b4a5f6e7d8c9b0a1f2e3d4c5b6a7f8e9d0c",
    },
    "container_image": "ghcr.io/example-lab/snow-demo:2026.11",
    "cuda": "12.6",
    "gpu": "NVIDIA A100 40GB",
}
CONFIG = {
    "model": {"name": "unet", "depth": 4, "width": 32},
    "data": {"tile": 256, "train_years": "2015-2020", "cloud_mask": True},
    "optim": {"lr": 0.001, "epochs": 40, "batch": 16},
}
PATCH = """diff --git a/snowdemo/train.py b/snowdemo/train.py
index 3f2a1c4..8b9d0e2 100644
--- a/snowdemo/train.py
+++ b/snowdemo/train.py
@@ -41,7 +41,7 @@ def train(cfg):
     model = build_model(cfg.model)
-    sched = CosineAnnealingLR(opt, T_max=cfg.optim.epochs)
+    sched = CosineAnnealingLR(opt, T_max=cfg.optim.epochs, eta_min=1e-5)
     for epoch in range(cfg.optim.epochs):
         loss = run_epoch(model, loader, opt)"""
OUTPUT = "\n".join(
    [
        f"epoch {e:02d}  train_loss {0.41 - e * 0.006:.3f}  val_rmse {0.24 - e * 0.002:.3f}"
        for e in range(14, 30)
    ]
    + ["slurmstepd: error: *** JOB 4821337 CANCELLED DUE TO TIME LIMIT ***"]
)


def _ref(t: str, i: str) -> dict[str, str]:
    return {"type": t, "id": i}


def seed(story: Any) -> None:
    lena, tom, bot = story.lena, story.tom, story.bot
    tiles = story.ids["tiles"]
    baseline = story.ids["baseline"]
    now = datetime.now(UTC)

    # 1. the same model with three seeds: one row in the lists, one column in Compare
    seeds = []
    for s, (rmse, iou, test) in zip(
        (1, 2, 3), ((0.174, 0.86, 0.181), (0.179, 0.85, 0.186), (0.176, 0.86, 0.183)), strict=True
    ):
        run = bot.post(
            "/runs",
            {
                "name": f"unet-cloudmask-s{s}",
                "group": "unet",
                "intent": "Repeat the cloud-mask model with three seeds, to see how stable the gain is.",
                "config": {**CONFIG, "seed": s},
                "seed": s,
                "status": "done",
                "started_at": (now - timedelta(hours=30 - s)).isoformat(),
                "ended_at": (now - timedelta(hours=26 - s)).isoformat(),
                "metrics": {"val_rmse": rmse, "val_iou_snow": iou, "test_rmse": test},
                "inputs": [_ref("dataset", tiles["id"])],
                "code": {"repo": REPO, "commit": COMMIT, "branch": "main", "dirty": False},
                "environment": ENV,
                "compute": {"gpu_hours": 4.1, "nodes": 1, "wall_s": 14760},
            },
        )
        bot.post(
            "/steps",
            {
                "stage": "train",
                "title": f"Train the cloud-mask U-Net, seed {s}",
                "why": "Three seeds tell us if the gain is larger than the noise.",
                "command": f"python -m snowdemo.train +run=unet-cloudmask seed={s}",
                "git_repo": REPO,
                "git_commit": COMMIT,
                "run_id": run["id"],
                "inputs": [_ref("dataset", tiles["id"])],
                "outputs": [_ref("run", run["id"])],
                "exit_code": 0,
            },
        )
        seeds.append(run)

    # 2. the group's baseline, set by hand (status.md: models.groups.unet.baseline)
    lena.post(f"/runs/{baseline['id']}/baseline", {})

    # 3. a run killed by the time limit: partial metrics, output and patch are kept
    killed = tom.post(
        "/runs",
        {
            "name": "unet-cloudmask-cosine",
            "group": "unet",
            "intent": "Does a cosine schedule with a floor help the cloud-mask model?",
            "config": {
                **CONFIG,
                "optim": {**CONFIG["optim"], "schedule": "cosine", "eta_min": 1e-5},
            },
            "status": "running",
            "started_at": (now - timedelta(hours=10)).isoformat(),
            "inputs": [_ref("dataset", tiles["id"])],
            "code": {"repo": REPO, "commit": COMMIT, "branch": "cosine", "dirty": True},
            "environment": {**ENV, "slurm_job_id": "4821337"},
            "seed": 1,
            "patch": PATCH,
        },
    )
    tom.post(
        "/steps",
        {
            "stage": "train",
            "title": "Train with a cosine schedule",
            "why": "The loss curve of the baseline is flat after epoch 25; a lower final rate may help.",
            "command": "python -m snowdemo.train +run=unet-cloudmask optim.schedule=cosine",
            "git_repo": REPO,
            "git_commit": COMMIT,
            "run_id": killed["id"],
            "inputs": [_ref("dataset", tiles["id"])],
            "status": "failed",
            "exit_code": 143,
            "outcome": "Stopped by the 6 h time limit at epoch 29. Val RMSE 0.182 so far.",
        },
    )
    tom.patch(
        f"/runs/{killed['id']}",
        {
            "status": "failed",
            "end_reason": "killed (time limit or preempted)",
            "output_tail": OUTPUT,
            "metrics": {"val_rmse": 0.182, "val_iou_snow": 0.85},
            "ended_at": (now - timedelta(hours=4)).isoformat(),
            "compute": {"gpu_hours": 6.0, "nodes": 1, "wall_s": 21600},
        },
    )

    # 4. the agent runs a bigger model now ("Running now" on Experiments)
    bot.post(
        "/runs",
        {
            "name": "unet-large-cloudmask",
            "group": "unet",
            "intent": "Does a wider network help once the cloud mask is in?",
            "config": {**CONFIG, "model": {"name": "unet", "depth": 5, "width": 64}},
            "status": "running",
            "started_at": (now - timedelta(minutes=25)).isoformat(),
            "inputs": [_ref("dataset", tiles["id"])],
            "code": {"repo": REPO, "commit": COMMIT, "branch": "main", "dirty": False},
            "environment": ENV,
            "seed": 1,
        },
    )

    # 5. station data used by an evaluation, then a new version: "Data changed since this run"
    stations = lena.post(
        "/datasets",
        {
            "name": "Station snow depth",
            "slug": "station-snow-depth",
            "description": "Daily snow depth at 312 stations, used only to check the results.",
            "role": "auxiliary",
            "version": "v1",
            "license": "CC BY 4.0",
        },
    )
    ev = bot.post(
        "/runs",
        {
            "name": "eval-stations-cloudmask",
            "group": "eval",
            "intent": "Check the cloud-mask model against station snow depth.",
            "config": {"model_run": "unet-cloudmask", "stations": "all"},
            "status": "done",
            "started_at": (now - timedelta(hours=20)).isoformat(),
            "ended_at": (now - timedelta(hours=19)).isoformat(),
            "metrics": {"station_mae_cm": 7.9, "hit_rate": 0.91},
            # the satellite labels are checked here too: the target data has a direct user
            "inputs": [
                _ref("dataset", stations["id"]),
                _ref("dataset", "satellite-snow"),
                _ref("run", seeds[0]["id"]),
            ],
            "code": {"repo": REPO, "commit": COMMIT, "branch": "main", "dirty": False},
            "environment": ENV,
            "seed": 0,
        },
    )
    bot.post(
        "/steps",
        {
            "stage": "eval",
            "title": "Compare with station snow depth",
            "why": "Stations are an independent check of the satellite labels.",
            "command": "python -m snowdemo.evaluate --stations all",
            "git_repo": REPO,
            "git_commit": COMMIT,
            "run_id": ev["id"],
            "inputs": [_ref("dataset", stations["id"])],
            "exit_code": 0,
        },
    )
    lena.patch("/datasets/station-snow-depth", {"version": "v2"})
    story.ids.update(seed_runs=seeds, killed_run=killed, station_eval=ev)
