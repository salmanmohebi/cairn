"""Scenario 35: W&B project import, git import, Hydra import, manifest import, each run twice ->
the second run imports nothing new (0 new, 0 updated).

W&B: the Cairn server must be started with CAIRN_WANDB_API_URL=http://127.0.0.1:<port> (default
port 9013, env CAIRN_E2E_FAKE_WANDB_PORT). This test runs a tiny fake W&B GraphQL server there.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from conftest import WANDB_KEY, P, Person, cli, fake_wandb, git, make_repo  # noqa: F401


def _summary(out: str) -> tuple[int, int, int]:
    m = re.search(r"(\d+) new, (\d+) updated, (\d+) unchanged", out)
    assert m, out
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def _twice(
    args: list[str], owner: Person, slug: str, cwd: Path, home: Path, env: dict | None = None
) -> tuple[tuple, tuple]:
    r1 = cli(args, owner.token, slug, cwd, home, env=env)
    assert r1.returncode == 0, r1.stdout + r1.stderr
    r2 = cli(args, owner.token, slug, cwd, home, env=env)
    assert r2.returncode == 0, r2.stdout + r2.stderr
    return _summary(r1.stdout), _summary(r2.stdout)


# --------------------------------------------------------------------------- git


def test_35_git_import_twice(owner: Person, tmp_path: Path, home: Path) -> None:
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"a.py": "print(1)\n"})
    for i in range(3):
        (repo / f"f{i}.py").write_text(f"x={i}\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", f"data: step {i}")
    first, second = _twice(["import", "git", str(repo)], owner, slug, tmp_path, home)
    assert first[0] >= 4, first
    assert second[:2] == (0, 0), second
    steps = owner.api.get(P(slug, "/steps"), params={"limit": 100}).json()
    assert steps["total"] == first[0]
    # a new commit: only that one is new
    (repo / "g.py").write_text("y=1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "one more")
    r = cli(["import", "git", str(repo)], owner.token, slug, tmp_path, home)
    assert _summary(r.stdout)[0] == 1, r.stdout


# --------------------------------------------------------------------------- hydra


def _hydra_dir(root: Path) -> Path:
    for i, lr in enumerate((0.1, 0.01)):
        d = root / "multirun" / "2026-11-20" / "10-00-00" / str(i)
        (d / ".hydra").mkdir(parents=True)
        (d / ".hydra" / "config.yaml").write_text(f"model:\n  lr: {lr}\n  layers: 2\nseed: {i}\n")
        (d / ".hydra" / "overrides.yaml").write_text(f"- model.lr={lr}\n")
        (d / ".hydra" / "hydra.yaml").write_text("hydra:\n  job:\n    name: train\n")
        (d / "metrics.json").write_text(json.dumps({"val_rmse": 0.2 + i / 10}))
    return root


def test_35_hydra_import_twice(owner: Person, tmp_path: Path, home: Path) -> None:
    slug = owner.project()
    runs_dir = _hydra_dir(tmp_path / "outputs")
    first, second = _twice(["import", "hydra", str(runs_dir)], owner, slug, tmp_path, home)
    assert first[0] >= 2, first
    assert second[:2] == (0, 0), second
    runs = owner.api.get(P(slug, "/runs")).json()
    assert runs["total"] == 2
    r = runs["items"][0]
    assert r["metrics"].get("val_rmse") is not None and r["config"], r


# --------------------------------------------------------------------------- manifest

MANIFEST = """
version: 1
default_location: store
locations:
  - name: store
    kind: hpc
    root: /store/e2e
datasets:
  - name: Snow daily
    slug: snow-daily
    role: target
    version: "3"
    pointers:
      - {path: snow/daily.zarr, kind: zarr}
      - {path: snow/readme.md}
runs:
  - name: lstm-baseline
    group: lstm
    status: done
    metrics: {val_rmse: 0.21}
    config: {lr: 0.001}
    inputs: [dataset:snow-daily]
issues:
  - title: NaN borders in March tiles
    affects: [dataset:snow-daily]
"""


def test_35_manifest_import_twice(owner: Person, tmp_path: Path, home: Path) -> None:
    slug = owner.project()
    f = tmp_path / "cairn.yaml"
    f.write_text(MANIFEST)
    first, second = _twice(["import", "manifest", str(f)], owner, slug, tmp_path, home)
    assert first[0] >= 4, first
    assert second[:2] == (0, 0), second
    assert owner.api.get(P(slug, "/datasets")).json()["total"] == 1
    assert owner.api.get(P(slug, "/pointers")).json()["total"] == 2
    assert owner.api.get(P(slug, "/runs")).json()["total"] == 1
    assert owner.api.get(P(slug, "/issues")).json()["total"] == 1
    # dry-run on a changed file shows the change and saves nothing
    f.write_text(MANIFEST.replace('version: "3"', 'version: "4"'))
    r = cli(["import", "manifest", str(f), "--dry-run"], owner.token, slug, tmp_path, home)
    assert "Dry run" in r.stdout and _summary(r.stdout)[1] >= 1, r.stdout
    ds = owner.api.get(P(slug, "/datasets/snow-daily")).json()
    assert ds["version"] == "3"


# --------------------------------------------------------------------------- W&B


def test_35_wandb_import_twice(owner: Person, tmp_path: Path, home: Path, fake_wandb) -> None:
    slug = owner.project()
    env = {"WANDB_API_KEY": WANDB_KEY}
    r = cli(["import", "wandb", "team/snow"], owner.token, slug, tmp_path, home, env=env)
    if "Cannot reach W&B" in r.stdout + r.stderr:
        pytest.skip("Cairn server is not configured with CAIRN_WANDB_API_URL for the fake")
    assert r.returncode == 0, r.stdout + r.stderr
    first = _summary(r.stdout)
    assert first[0] == 3, r.stdout
    r2 = cli(["import", "wandb", "team/snow"], owner.token, slug, tmp_path, home, env=env)
    assert r2.returncode == 0, r2.stdout + r2.stderr
    second = _summary(r2.stdout)
    assert second[:2] == (0, 0), r2.stdout
    runs = owner.api.get(P(slug, "/runs")).json()
    assert runs["total"] == 3
    names = {r["name"] for r in runs["items"]}
    assert {"baseline", "bigger", "other"} <= names, names
    base = next(r for r in runs["items"] if r["name"] == "baseline")
    assert base["tracker_url"].startswith("https://wandb.ai/team/snow/runs/aaa111"), base
    # group filter: only sweep-2
    slug2 = owner.project()
    r = cli(
        ["import", "wandb", "team/snow", "--group", "sweep-2"],
        owner.token,
        slug2,
        tmp_path,
        home,
        env=env,
    )
    assert _summary(r.stdout)[0] == 1, r.stdout
