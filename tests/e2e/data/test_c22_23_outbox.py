"""Scenarios 22 and 23 (new): offline-safe `cairn run` + `cairn sync`.

22. Server unreachable for the whole run -> the record waits in the outbox; `cairn sync` creates
    one run (right times, step, metrics, no "Lost?"); a second sync creates nothing.
23. Server goes down mid-run (start ok, finish fails) -> the finish is queued; sync PATCHes the
    same run.

"Cairn is down" is a TCP proxy in front of the live server that is switched off (conftest
ToggleProxy, port CAIRN_E2E_PROXY_PORT, default 9135); the CLI talks to the proxy.
"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from conftest import CLI, P, Person, cli, make_repo, wait_for

TRAIN = """
import json, os, sys, time
print("epoch 1 loss 0.5", flush=True)
time.sleep(float(os.environ.get("E2E_SLEEP", "0")))
json.dump({"val_rmse": 0.31}, open(os.environ["CAIRN_METRICS_FILE"], "w"))
print("done training", flush=True)
sys.exit(int(os.environ.get("E2E_EXIT", "0")))
"""


def _ts(s: str) -> datetime:
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _env(proxy, box: Path, **extra: str) -> dict[str, str]:
    return {"CAIRN_URL": proxy.url, "CAIRN_OUTBOX": str(box), **extra}


def test_22_whole_run_offline_then_sync(owner: Person, tmp_path: Path, home: Path, proxy) -> None:
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"train.py": TRAIN})
    box = tmp_path / "outbox"
    proxy.down()
    t0 = datetime.now(UTC)
    r = cli(
        [
            "run",
            "--name",
            "offline run",
            "-m",
            "no network",
            "--group",
            "g22",
            "--",
            sys.executable,
            "train.py",
        ],
        owner.token,
        slug,
        repo,
        home,
        env=_env(proxy, box, E2E_SLEEP="1.5"),
    )
    t1 = datetime.now(UTC)
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout + r.stderr
    assert "Cairn not reachable: run saved locally" in out and "cairn sync" in out, out
    files = list((box).rglob("*.json"))
    assert files, f"no outbox files under {box}"
    assert owner.api.get(P(slug, "/runs")).json()["total"] == 0
    # the token is never written to the outbox
    for f in files:
        assert owner.token not in f.read_text(), f"token found in outbox file {f}"
    # --status lists the waiting records (no network needed)
    st = cli(["sync", "--status"], owner.token, slug, repo, home, env=_env(proxy, box))
    assert st.returncode == 0 and slug in st.stdout, st.stdout + st.stderr
    # a failing command offline keeps the child's exit code
    r3 = cli(
        ["run", "--force", "--name", "offline fail", "--", sys.executable, "train.py"],
        owner.token,
        slug,
        repo,
        home,
        env=_env(proxy, box, E2E_EXIT="3"),
    )
    assert r3.returncode == 3, (r3.returncode, r3.stderr)
    # sync while still down: stops, keeps everything
    s0 = cli(["sync"], owner.token, slug, repo, home, env=_env(proxy, box))
    assert s0.returncode != 0, s0.stdout + s0.stderr
    assert len(list(box.rglob("*.json"))) >= len(files)

    proxy.up()
    s1 = cli(["sync"], owner.token, slug, repo, home, env=_env(proxy, box))
    assert s1.returncode == 0, s1.stdout + s1.stderr
    runs = owner.api.get(P(slug, "/runs")).json()
    assert runs["total"] == 2, runs
    run = next(x for x in runs["items"] if x["name"] == "offline run")
    run = owner.api.get(P(slug, f"/runs/{run['id']}")).json()
    assert run["status"] == "done", run["status"]
    assert run["group"] == "g22"
    assert run["metrics"].get("val_rmse") == 0.31, run["metrics"]
    assert "done training" in (run["output_tail"] or "")
    assert run["code"].get("commit"), run["code"]
    started, ended = _ts(run["started_at"]), _ts(run["ended_at"])
    # real times from the compute node, not the sync time
    assert t0.replace(microsecond=0) <= started.replace(microsecond=0) + __import__(
        "datetime"
    ).timedelta(seconds=1)
    assert ended <= t1 + __import__("datetime").timedelta(seconds=1), (ended, t1)
    assert (ended - started).total_seconds() >= 1.2, (started, ended)
    assert run["lost"] is False
    assert run["source"] == "sync", run["source"]
    assert run["steps"] and run["steps"][0]["exit_code"] == 0, run["steps"]
    failed = next(x for x in runs["items"] if x["name"] == "offline fail")
    failed = owner.api.get(P(slug, f"/runs/{failed['id']}")).json()
    assert failed["status"] == "failed" and failed["steps"][0]["exit_code"] == 3, failed
    # second sync: nothing
    s2 = cli(["sync"], owner.token, slug, repo, home, env=_env(proxy, box))
    assert s2.returncode == 0 and "Nothing waits" in s2.stdout, s2.stdout + s2.stderr
    assert owner.api.get(P(slug, "/runs")).json()["total"] == 2
    left = [f for f in box.rglob(f"{slug}*/*.json") if f.name != "ids.json"]
    assert not left, left


def test_22_replay_same_files_twice_makes_no_double(
    owner: Person, tmp_path: Path, home: Path, proxy
) -> None:
    """Two login nodes syncing the same shared outbox (a copy of the files): one run only."""
    import shutil

    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"train.py": TRAIN})
    box = tmp_path / "outbox"
    r = cli(
        ["run", "--offline", "--name", "twice", "--", sys.executable, "train.py"],
        owner.token,
        slug,
        repo,
        home,
        env=_env(proxy, box),
    )
    assert r.returncode == 0, r.stderr
    copy = tmp_path / "outbox-copy"
    shutil.copytree(box, copy)
    s1 = cli(["sync"], owner.token, slug, repo, home, env=_env(proxy, box))
    assert s1.returncode == 0, s1.stdout + s1.stderr
    s2 = cli(["sync"], owner.token, slug, repo, home, env=_env(proxy, copy))
    assert s2.returncode == 0, s2.stdout + s2.stderr
    runs = owner.api.get(P(slug, "/runs")).json()
    assert runs["total"] == 1, [x["name"] for x in runs["items"]]
    steps = owner.api.get(P(slug, "/steps")).json()
    assert steps["total"] == 1, steps["total"]


def test_22_quiet_sync_on_next_command(owner: Person, tmp_path: Path, home: Path, proxy) -> None:
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"train.py": TRAIN})
    box = tmp_path / "outbox"
    r = cli(
        ["run", "--offline", "--name", "quiet", "--", sys.executable, "train.py"],
        owner.token,
        slug,
        repo,
        home,
        env=_env(proxy, box),
    )
    assert r.returncode == 0
    lg = cli(["log"], owner.token, slug, repo, home, env=_env(proxy, box))
    assert lg.returncode == 0, lg.stderr
    assert "from the local outbox" in lg.stderr, lg.stderr
    assert owner.api.get(P(slug, "/runs")).json()["total"] == 1


def test_22_offline_with_dataset_input(owner: Person, tmp_path: Path, home: Path, proxy) -> None:
    """A run on a node without network that names its data (--in dataset:x): the run must still
    be kept, and after sync it must be linked to the dataset."""
    slug = owner.project()
    ds = owner.api.post(P(slug, "/datasets"), json={"name": "Snow", "version": "v3"}).json()
    repo = make_repo(tmp_path / "repo", {"train.py": TRAIN})
    box = tmp_path / "outbox"
    proxy.down()
    r = cli(
        [
            "run",
            "--name",
            "offline data",
            "--in",
            f"dataset:{ds['slug']}",
            "--",
            sys.executable,
            "train.py",
        ],
        owner.token,
        slug,
        repo,
        home,
        env=_env(proxy, box),
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "saved locally" in r.stdout + r.stderr, r.stdout + r.stderr
    proxy.up()
    s = cli(["sync"], owner.token, slug, repo, home, env=_env(proxy, box))
    assert s.returncode == 0, s.stdout + s.stderr
    run = owner.api.get(P(slug, "/runs")).json()["items"][0]
    run = owner.api.get(P(slug, f"/runs/{run['id']}")).json()
    used = [u for u in run["data_used"] if u["type"] == "dataset"]
    assert used and used[0].get("version") == "v3", run["data_used"]


def test_23_down_mid_run_finish_queued(owner: Person, tmp_path: Path, home: Path, proxy) -> None:
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"train.py": TRAIN})
    box = tmp_path / "outbox"
    e = dict(os.environ)
    e.update(
        {
            "HOME": str(home),
            "CAIRN_CONFIG": str(home / "c.toml"),
            "CAIRN_TOKEN": owner.token,
            "CAIRN_PROJECT": slug,
            "CAIRN_URL": proxy.url,
            "CAIRN_OUTBOX": str(box),
            "E2E_SLEEP": "6",
            "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
        }
    )
    proc = subprocess.Popen(
        CLI + ["run", "--name", "mid run", "--", sys.executable, "train.py"],
        cwd=repo,
        env=e,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    rid = wait_for(
        lambda: next(iter(x["id"] for x in owner.api.get(P(slug, "/runs")).json()["items"]), None),
        timeout=30,
    )
    assert rid, "the run was not created while the server was up"
    proxy.down()
    out, err = proc.communicate(timeout=120)
    assert proc.returncode == 0, out + err
    assert "saved locally" in out + err, out + err
    run = owner.api.get(P(slug, f"/runs/{rid}")).json()
    assert run["status"] == "running", run["status"]
    proxy.up()
    s = cli(["sync"], owner.token, slug, repo, home, env=_env(proxy, box))
    assert s.returncode == 0, s.stdout + s.stderr
    runs = owner.api.get(P(slug, "/runs")).json()
    assert runs["total"] == 1, [x["name"] for x in runs["items"]]
    run = owner.api.get(P(slug, f"/runs/{rid}")).json()
    assert run["status"] == "done", run
    assert run["metrics"].get("val_rmse") == 0.31
    assert run["ended_at"] and "done training" in (run["output_tail"] or "")
    assert run["steps"] and run["steps"][0]["status"] == "done", run["steps"]
    assert run["lost"] is False
    s2 = cli(["sync"], owner.token, slug, repo, home, env=_env(proxy, box))
    assert "Nothing waits" in s2.stdout, s2.stdout + s2.stderr
