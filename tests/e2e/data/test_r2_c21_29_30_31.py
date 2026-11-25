"""Round 2 (e2e "data"): deeper checks on the round-1 fixes of scenarios 21, 29, 30 and 31.

21. A run created by `cairn run` has heartbeat_at from the start; a run made by REST/MCP without
    heartbeats (register_run, import) must NOT get a heartbeat_at (else it would be "Lost?" after
    30 min although nothing ever sends heartbeats).
29. `cairn import runs`: usual real-world headers ("Run name") and placeholders in a metric
    column of a crashed run ("NaN", "n/a", "-") keep the column a metric.
30. An outbox that already holds a refused upload (queued by an older CLI, or refused for size or
    quota) never blocks `cairn sync` or the quiet sync before a command; it is parked in failed/.
31. The redo made from a `cairn rerun` line is named after the original run, so the result chip
    "newer run available: ..." names something a person recognises (not the command path).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import BASE, P, Person, cli, make_repo, run_id_from

DATA = os.environ.get("CAIRN_E2E_DATA")


# ------------------------------------------------------------------------------------------ 21
@pytest.mark.skipif(not DATA, reason="set CAIRN_E2E_DATA (the live server's data dir)")
def test_r2_21_runs_without_heartbeats_get_no_heartbeat(owner: Person) -> None:
    import sqlite3

    slug = owner.project()
    rest = owner.api.post(
        P(slug, "/runs"), json={"name": "rest running", "intent": "x", "status": "running"}
    ).json()
    err, mc = owner.mcp().call(
        "register_run", project=slug, name="mcp running", status="running", intent="x"
    )
    assert not err, mc
    con = sqlite3.connect(Path(DATA) / "cairn.db", timeout=30)
    rows = con.execute(
        "select r.name, r.heartbeat_at from runs r join projects p on "
        "p.id = r.project_id where p.slug = ?",
        (slug,),
    ).fetchall()
    assert len(rows) == 2, rows
    con.close()
    for name, hb in rows:
        assert hb is None, f"{name}: heartbeat_at={hb} although nothing sends heartbeats"


# ------------------------------------------------------------------------------------------ 29
SHEET = """{name},Group,Seed,lr,val RMSE,W&B
exp-01,unet,1,0.001,0.81,https://wandb.ai/t/p/runs/a1
exp-02,unet,2,0.001,0.80,https://wandb.ai/t/p/runs/a2
exp-03,unet,3,0.001,{missing},https://wandb.ai/t/p/runs/a3
"""


@pytest.mark.parametrize("name", ["Run name", "Run Name", "run-name"])
def test_r2_29_run_name_header(owner: Person, tmp_path: Path, home: Path, name: str) -> None:
    slug = owner.project()
    f = tmp_path / "s.csv"
    f.write_text(SHEET.format(name=name, missing="0.79"))
    r = cli(["import", "runs", str(f), "--dry-run"], owner.token, slug, tmp_path, home)
    assert r.returncode == 0, f"header {name!r} refused: {r.stdout}{r.stderr}"


@pytest.mark.parametrize("missing", ["", "NaN", "nan", "n/a", "NA", "-"])
def test_r2_29_missing_metric_placeholder(
    owner: Person, tmp_path: Path, home: Path, missing: str
) -> None:
    slug = owner.project()
    f = tmp_path / "s.csv"
    f.write_text(SHEET.format(name="name", missing=missing))
    r = cli(["import", "runs", str(f), "--dry-run"], owner.token, slug, tmp_path, home)
    assert r.returncode == 0, r.stdout + r.stderr
    m = re.search(r"val RMSE -> ([^;\n]*)", r.stdout + r.stderr)
    assert m and m.group(1).startswith("metric"), (
        f"one crashed run with {missing!r} turns the metric column into a setting: "
        f"'val RMSE -> {m.group(1) if m else '?'}'"
    )


# ------------------------------------------------------------------------------------------ 30
def _env(box: Path) -> dict[str, str]:
    return {"CAIRN_OUTBOX": str(box)}


def _forge_refused(box: Path) -> Path:
    """Turn the queued upload record of a.csv into a .exe (as queued by an older CLI)."""
    rec = next(
        p for p in box.rglob("*.json") if "failed" not in p.parts and '"upload"' in p.read_text()
    )
    d = json.loads(rec.read_text())
    d["upload"]["name"] = "tool.exe"
    d["upload"]["content_type"] = "application/octet-stream"
    d["upload"]["form"] = {"caption": "out/tool.exe"}
    rec.write_text(json.dumps(d))
    (rec.parent / d["upload"]["blob"]).write_bytes(b"MZ\x90\x00")
    return rec


MAKE = (
    "import os; os.makedirs('out', exist_ok=True); open('out/a.csv','w').write('a,b\\n1,2\\n'); "
    "open('out/tool.exe','wb').write(b'MZ'); open('out/w.npy','wb').write(b'\\x93NUMPY')"
)


@pytest.mark.parametrize("how", ["sync", "quiet"])
def test_r2_30_old_refused_record_never_blocks(
    owner: Person, tmp_path: Path, home: Path, how: str
) -> None:
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"x.txt": "x\n"})
    box = tmp_path / "outbox"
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
            MAKE,
        ],
        owner.token,
        slug,
        repo,
        home,
        env=_env(box),
    )
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout + r.stderr
    assert "Not saved: out/tool.exe" in out and "Not saved: out/w.npy" in out, out
    assert "Kept 1 file in the local outbox" in out, out
    _forge_refused(box)
    r2 = cli(
        [
            "run",
            "--offline",
            "--force",
            "--name",
            "later run",
            "--",
            sys.executable,
            "-c",
            "print(2)",
        ],
        owner.token,
        slug,
        repo,
        home,
        env=_env(box),
    )
    assert r2.returncode == 0, r2.stderr
    if how == "sync":
        s = cli(["sync"], owner.token, slug, repo, home, env=_env(box))
        assert s.returncode == 0, s.stdout + s.stderr
        assert "refused" in s.stdout + s.stderr and "tool.exe" in s.stdout + s.stderr, s.stdout
    else:
        # any online command first replays the outbox quietly
        s = cli(
            ["run", "--force", "--name", "online", "--", sys.executable, "-c", "print(3)"],
            owner.token,
            slug,
            repo,
            home,
            env=_env(box),
        )
        assert s.returncode == 0, s.stdout + s.stderr
        assert "refused by Cairn" in s.stderr, s.stderr
    names = {x["name"] for x in owner.api.get(P(slug, "/runs")).json()["items"]}
    assert {"figs", "later run"} <= names, names
    assert list(box.rglob("failed/*.json")), "refused record not parked in failed/"
    left = [f for f in box.rglob("*.json") if "failed" not in f.parts and f.name != "ids.json"]
    assert not left, left
    st = cli(["sync", "--status"], owner.token, slug, repo, home, env=_env(box))
    print("sync --status:", st.returncode, st.stdout, st.stderr)


# ------------------------------------------------------------------------------------------ 31
TRAIN = """
import json, os
json.dump({"val_rmse": float(os.environ.get("E2E_RMSE", "0.81"))}, open(os.environ["CAIRN_METRICS_FILE"], "w"))
"""


def test_r2_31_redo_is_named_after_the_original(owner: Person, tmp_path: Path, home: Path) -> None:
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
    assert r.returncode == 0, r.stderr
    orig = run_id_from(r.stdout + r.stderr)
    f = owner.api.post(
        P(slug, "/findings"),
        json={"title": "rmse 0.81", "status": "draft", "evidence": [f"run:{orig}"]},
    ).json()
    checker = Person("Max Checker")
    owner.add_member(slug, checker, "editor")
    ck = checker.web.patch(
        P(slug, f"/findings/{f['id']}"), json={"status": "checked", "check_note": "ok"}
    )
    assert ck.status_code == 200, ck.text
    plan = cli(
        ["rerun", "--group", "unet", "-o", str(tmp_path / "c.txt")], owner.token, slug, repo, home
    )
    line = (tmp_path / "c.txt").read_text().splitlines()[0] if (tmp_path / "c.txt").exists() else ""
    if not line:  # the plan by group may need a status; use the run's own rerun line
        line = next(
            x["command_line"]
            for x in owner.api.get(P(slug, "/runs/rerun-plan"), params={"group": "unet"}).json()[
                "runs"
            ]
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
    assert done.returncode == 0, (line, plan.stdout, done.stdout + done.stderr)
    rid = re.search(r"Run started: \S*/runs/([0-9A-Z]{20,})", done.stdout + done.stderr).group(1)
    redo = owner.api.get(P(slug, f"/runs/{rid}")).json()
    print("orig", orig, "redo", redo["id"], "line:", line, "OUT:", done.stdout + done.stderr)
    assert redo["id"] != orig and redo.get("rerun_of_id") == orig, redo
    label = owner.api.get(P(slug, f"/findings/{f['id']}")).json()["trust"]["label"]
    print("redo name:", redo["name"], "| chip:", label)
    assert "newer run available" in label, label
    assert "unet seed 1" in redo["name"] or "unet seed 1" in label, (
        f"the redo is named {redo['name']!r}; the chip says {label!r}"
    )
