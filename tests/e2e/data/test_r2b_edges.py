"""Round 2b (e2e "data", HEAD fd9e995): edge cases around the round-1 and code-review fixes of
scenarios 21, 29, 30 and 31.

21a. A run made by REST with status running and no heartbeats is "Lost?" after 48 h, not before.
21b. `cairn run --offline` killed with SIGKILL: what reaches Cairn after `cairn sync`?
29a. export -> import of runs with text settings ("1.10", "null", "0", "=SUM(1)") changes nothing.
29b. A column with only placeholders (all NaN) does not crash the import.
30a. A queued upload whose blob file is gone does not block `cairn sync`.
31a. A checker who checks the result again after the redo keeps the old evidence on purpose: the
     chip no longer says "newer run available".
"""

from __future__ import annotations

import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from conftest import BASE, CLI, P, Person, cli, make_repo, run_id_from

DATA = os.environ.get("CAIRN_E2E_DATA")
LONG = "import time\nprint('started', flush=True)\ntime.sleep(120)\n"


def _db() -> sqlite3.Connection:
    return sqlite3.connect(Path(DATA) / "cairn.db", timeout=30)


def _shift_all(rid: str, minutes: float) -> None:
    t = (datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=minutes)).strftime(
        "%Y-%m-%d %H:%M:%S.%f"
    )
    con = _db()
    with con:
        con.execute(
            "update runs set started_at=?, created_at=?, updated_at=?, "
            "heartbeat_at=case when heartbeat_at is null then null else ? end where id=?",
            (t, t, t, t, rid),
        )
    con.close()


# ------------------------------------------------------------------------------------------ 21
@pytest.mark.skipif(not DATA, reason="set CAIRN_E2E_DATA")
def test_r2b_21_rest_running_lost_after_48h(owner: Person) -> None:
    slug = owner.project()
    rid = owner.api.post(
        P(slug, "/runs"), json={"name": "rest running", "intent": "x", "status": "running"}
    ).json()["id"]
    _shift_all(rid, 47 * 60)
    assert owner.api.get(P(slug, f"/runs/{rid}")).json()["lost"] is False
    _shift_all(rid, 49 * 60)
    assert owner.api.get(P(slug, f"/runs/{rid}")).json()["lost"] is True


@pytest.mark.skipif(not DATA, reason="set CAIRN_E2E_DATA")
def test_r2b_21_offline_sigkill_then_sync(owner: Person, tmp_path: Path, home: Path) -> None:
    """A compute node without network: `cairn run --offline`, then the job is SIGKILLed (OOM).
    Whatever was queued is sent later with `cairn sync` from the login node."""
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"long.py": LONG})
    box = tmp_path / "outbox"
    e = dict(
        os.environ,
        HOME=str(home),
        CAIRN_CONFIG=str(home / "cairn.toml"),
        CAIRN_URL=BASE,
        CAIRN_TOKEN=owner.token,
        CAIRN_PROJECT=slug,
        CAIRN_OUTBOX=str(box),
        NO_COLOR="1",
        GIT_CONFIG_GLOBAL=str(home / ".gitconfig"),
    )
    proc = subprocess.Popen(
        CLI
        + ["run", "--offline", "--force", "--name", "oom offline", "--", sys.executable, "long.py"],
        cwd=repo,
        env=e,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
    )
    time.sleep(4)
    os.killpg(proc.pid, signal.SIGKILL)
    proc.wait(timeout=30)
    queued = [p for p in box.rglob("*.json") if p.name != "ids.json"]
    s = cli(["sync"], owner.token, slug, repo, home, env={"CAIRN_OUTBOX": str(box)})
    print(
        "queued before sync:", [p.name for p in queued], "sync:", s.returncode, s.stdout, s.stderr
    )
    runs = owner.api.get(P(slug, "/runs")).json()["items"]
    print("runs after sync:", [(r["name"], r["status"], r.get("lost")) for r in runs])
    assert queued, "a SIGKILLed offline run leaves nothing in the outbox: the run is lost silently"
    assert s.returncode == 0, s.stdout + s.stderr
    # Since d067d6f: the run's "running" file shows the process is gone (same host), so the
    # sync records the end at once: failed, "lost (no sign of life after ...)", with the last
    # sign of life as its end. It no longer waits for the "Lost?" heartbeat rule.
    assert len(runs) == 1 and runs[0]["status"] == "failed", runs
    rid = runs[0]["id"]
    run = owner.api.get(P(slug, f"/runs/{rid}")).json()
    assert "lost" in (run.get("end_reason") or ""), run.get("end_reason")
    assert run.get("ended_at"), "a lost run must have an end time"
    assert owner.api.get(P(slug, "/runs/now")).json().get("runs", []) == [] or all(
        r["id"] != rid for r in owner.api.get(P(slug, "/runs/now")).json().get("runs", [])
    ), "the lost run still shows as running now"


# ------------------------------------------------------------------------------------------ 29
def test_r2b_29_text_settings_roundtrip(owner: Person, tmp_path: Path, home: Path) -> None:
    slug = owner.project()
    conf = {"ver": "1.10", "flag": "null", "zero": "0", "f": "=SUM(1)", "lr": 0.001, "opt": "adam"}
    for i in range(2):
        r = owner.api.post(
            P(slug, "/runs"),
            json={
                "name": f"txt {i}",
                "group": "gt",
                "seed": i,
                "status": "done",
                "config": conf,
                "metrics": {"val_rmse": 0.5 + i / 10},
            },
        )
        assert r.status_code == 201, r.text
    out = tmp_path / "runs.csv"
    r = cli(["runs", "export", "-o", str(out), "--group", "gt"], owner.token, slug, tmp_path, home)
    assert r.returncode == 0, r.stderr
    print(out.read_text())
    imp = cli(["import", "runs", str(out)], owner.token, slug, tmp_path, home)
    assert imp.returncode == 0, imp.stdout + imp.stderr
    m = re.search(r"(\d+) new, (\d+) updated, (\d+) unchanged", imp.stdout)
    assert m and (int(m.group(1)), int(m.group(2))) == (0, 0), imp.stdout
    for x in owner.api.get(P(slug, "/runs")).json()["items"]:
        got = owner.api.get(P(slug, f"/runs/{x['id']}")).json()["config"]
        assert got == conf, got


def test_r2b_29_all_placeholder_column(owner: Person, tmp_path: Path, home: Path) -> None:
    slug = owner.project()
    f = tmp_path / "s.csv"
    f.write_text("name,val_rmse,test_rmse\nr1,0.8,NaN\nr2,0.7,n/a\n")
    d = cli(["import", "runs", str(f), "--dry-run"], owner.token, slug, tmp_path, home)
    print(d.stdout, d.stderr)
    assert d.returncode == 0, d.stdout + d.stderr
    r = cli(["import", "runs", str(f)], owner.token, slug, tmp_path, home)
    assert r.returncode == 0, r.stdout + r.stderr
    runs = owner.api.get(P(slug, "/runs")).json()["items"]
    assert len(runs) == 2
    for x in runs:
        full = owner.api.get(P(slug, f"/runs/{x['id']}")).json()
        print(full["name"], full["config"], full["metrics"])
        assert "NaN" not in json.dumps(full["config"]) and "n/a" not in json.dumps(
            full["config"]
        ), full


# ------------------------------------------------------------------------------------------ 30
def test_r2b_30_missing_blob_never_blocks(owner: Person, tmp_path: Path, home: Path) -> None:
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"x.txt": "x\n"})
    box = tmp_path / "outbox"
    env = {"CAIRN_OUTBOX": str(box)}
    mk = "import os; os.makedirs('out', exist_ok=True); open('out/a.csv','w').write('a\\n1\\n')"
    r = cli(
        [
            "run",
            "--offline",
            "--force",
            "--name",
            "figs",
            "--save",
            "out/*",
            "--",
            sys.executable,
            "-c",
            mk,
        ],
        owner.token,
        slug,
        repo,
        home,
        env=env,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    rec = next(p for p in box.rglob("*.json") if '"upload"' in p.read_text())
    blob = rec.parent / json.loads(rec.read_text())["upload"]["blob"]
    assert blob.exists()
    blob.unlink()  # e.g. a cleaner on /scratch removed it
    r2 = cli(
        ["run", "--offline", "--force", "--name", "later", "--", sys.executable, "-c", "print(1)"],
        owner.token,
        slug,
        repo,
        home,
        env=env,
    )
    assert r2.returncode == 0
    s = cli(["sync"], owner.token, slug, repo, home, env=env)
    print("sync:", s.returncode, s.stdout, s.stderr)
    names = {x["name"] for x in owner.api.get(P(slug, "/runs")).json()["items"]}
    assert {"figs", "later"} <= names, (names, s.stdout + s.stderr)
    left = [f for f in box.rglob("*.json") if "failed" not in f.parts and f.name != "ids.json"]
    assert not left, (left, s.stdout + s.stderr)


# ------------------------------------------------------------------------------------------ 31
TRAIN = """
import json, os
json.dump({"val_rmse": float(os.environ.get("E2E_RMSE", "0.81"))}, open(os.environ["CAIRN_METRICS_FILE"], "w"))
"""


def test_r2b_31_recheck_after_redo_clears_newer(owner: Person, tmp_path: Path, home: Path) -> None:
    from test_c31_32_reruns import _shim

    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"train.py": TRAIN})
    r = cli(
        [
            "run",
            "--name",
            "unet seed 1",
            "--group",
            "unet",
            "--seed",
            "1",
            "--",
            "python3",
            "train.py",
        ],
        owner.token,
        slug,
        repo,
        home,
    )
    orig = run_id_from(r.stdout + r.stderr)
    f = owner.api.post(
        P(slug, "/findings"),
        json={"title": "rmse 0.81", "status": "draft", "evidence": [f"run:{orig}"]},
    ).json()
    checker = Person("Max Checker")
    owner.add_member(slug, checker, "editor")
    assert (
        checker.web.patch(
            P(slug, f"/findings/{f['id']}"), json={"status": "checked", "check_note": "ok"}
        ).status_code
        == 200
    )
    time.sleep(1.2)
    line = next(
        x["command_line"]
        for x in owner.api.get(P(slug, "/runs/rerun-plan"), params={"group": "unet"}).json()["runs"]
    )
    env = dict(
        os.environ,
        PATH=f"{_shim(tmp_path)}:{os.environ['PATH']}",
        HOME=str(home),
        CAIRN_CONFIG=str(home / "c.toml"),
        CAIRN_URL=BASE,
        CAIRN_TOKEN=owner.token,
        CAIRN_PROJECT=slug,
        GIT_CONFIG_GLOBAL=str(home / ".gitconfig"),
        E2E_RMSE="0.79",
    )
    done = subprocess.run(
        ["bash", "-c", line], env=env, capture_output=True, text=True, cwd=repo, timeout=120
    )
    assert done.returncode == 0, done.stdout + done.stderr
    lab = owner.api.get(P(slug, f"/findings/{f['id']}")).json()["trust"]["label"]
    assert "newer run available" in lab, lab
    time.sleep(1.2)
    # the checker looks at the redo and checks the result again with the old evidence
    rc = checker.web.patch(
        P(slug, f"/findings/{f['id']}"),
        json={"status": "checked", "check_note": "seen the redo; keep it"},
    )
    print("re-check:", rc.status_code, rc.text[:300])
    tr = owner.api.get(P(slug, f"/findings/{f['id']}")).json()["trust"]
    print("after re-check:", tr)
    assert "newer run" not in tr["label"], tr
    err, ent = owner.mcp().call("get_entity", project=slug, ref=f"result:{f['id']}")
    assert not err and "newer run" not in json.dumps(ent.get("trust", {})), ent


def test_r2b_30_missing_blob_skip_failed_workaround(
    owner: Person, tmp_path: Path, home: Path
) -> None:
    """The documented way out when sync stops: `cairn sync --skip-failed`."""
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"x.txt": "x\n"})
    box = tmp_path / "outbox"
    env = {"CAIRN_OUTBOX": str(box)}
    mk = "import os; os.makedirs('out', exist_ok=True); open('out/a.csv','w').write('a\\n1\\n')"
    assert (
        cli(
            [
                "run",
                "--offline",
                "--force",
                "--name",
                "figs",
                "--save",
                "out/*",
                "--",
                sys.executable,
                "-c",
                mk,
            ],
            owner.token,
            slug,
            repo,
            home,
            env=env,
        ).returncode
        == 0
    )
    rec = next(p for p in box.rglob("*.json") if '"upload"' in p.read_text())
    (rec.parent / json.loads(rec.read_text())["upload"]["blob"]).unlink()
    assert (
        cli(
            [
                "run",
                "--offline",
                "--force",
                "--name",
                "later",
                "--",
                sys.executable,
                "-c",
                "print(1)",
            ],
            owner.token,
            slug,
            repo,
            home,
            env=env,
        ).returncode
        == 0
    )
    s = cli(["sync", "--skip-failed"], owner.token, slug, repo, home, env=env)
    print("sync --skip-failed:", s.returncode, s.stdout, s.stderr)
    s2 = cli(["sync"], owner.token, slug, repo, home, env=env)
    print("sync again:", s2.returncode, s2.stdout, s2.stderr)
    runs = {x["name"]: x for x in owner.api.get(P(slug, "/runs")).json()["items"]}
    print({k: v["status"] for k, v in runs.items()})
    assert {"figs", "later"} <= set(runs), runs
    assert runs["figs"]["status"] == "done", runs["figs"]
