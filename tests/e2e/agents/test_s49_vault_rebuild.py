"""Scenario 49: `cairn vault rebuild` on a copy of the project folder recreates the database:
same entities, links, runs and trust state.

Builds a rich project through the API (people and an agent), copies its folder, runs
`cairn vault rebuild` into an empty database, and compares a snapshot of both databases
(tools/vault_snapshot.py). Needs CAIRN_E2E_VAULT_DIR and CAIRN_E2E_DB_URL (same machine).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import Mcp, join, register, uid

VAULT = os.environ.get("CAIRN_E2E_VAULT_DIR")
DB_URL = os.environ.get("CAIRN_E2E_DB_URL")
PY = os.environ.get("CAIRN_E2E_PYTHON", sys.executable)
pytestmark = pytest.mark.skipif(not (VAULT and DB_URL), reason="needs vault dir and DB url")
TOOLS = Path(__file__).parent / "tools"

# tables that are not kept in the files on purpose (personal state, caches, sessions)
NOT_IN_FILES = {
    "notifications",
    "follows",
    "vault_files",
    "vault_problems",
    "member_progress",
    "notify_prefs",
    "project_pins",
    "invites",
    "shares",
    "api_tokens",
    "calendar_feeds",
    "sessions",
    "user_secrets",
    "radar_queries",
    "gh_items",
    "gh_commits",
    "repos",
    "search_index",
    "search_fts",
}


def _env(db_url: str, vault: str) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "CAIRN_DATABASE_URL": db_url,
        "CAIRN_VAULT_DIR": vault,
        "CAIRN_VAULT_WATCH": "false",
        "CAIRN_VAULT_GIT": "true",
        "CAIRN_BACKGROUND_JOBS": "false",
        "CAIRN_DB_INIT": "migrate",
        "CAIRN_ENV": "dev",
        "CAIRN_ATTACHMENTS_DIR": str(Path(vault).parent / "attachments"),
        "HOME": str(Path(vault).parent),
    }
    if os.environ.get("CAIRN_E2E_PYTHONPATH"):
        env["PYTHONPATH"] = os.environ["CAIRN_E2E_PYTHONPATH"]
    return env


def snapshot(db_url: str, vault: str, slug: str, *extra: str) -> dict:
    p = subprocess.run(
        [PY, str(TOOLS / "vault_snapshot.py"), db_url, vault, slug, *extra],
        env=_env(db_url, vault),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert p.returncode == 0, p.stderr[-3000:]
    return json.loads(p.stdout.strip().splitlines()[-1])


def build_project():
    ann = register("Ann Rebuild")
    slug = ann.project()
    base = f"/api/projects/{slug}"
    tom = join(ann, slug, "editor", name="Tom Rebuild")
    ds = ann.post(f"{base}/datasets", json={"name": f"ERA5 {uid(4)}"}).json()
    ann.post(
        f"{base}/pointers",
        json={"owner_type": "dataset", "owner_id": ds["slug"], "path": "/data/era5.zarr"},
    )
    run1 = ann.post(
        f"{base}/runs",
        json={
            "name": f"unet-{uid(4)}",
            "status": "done",
            "group": "unet",
            "config": {"lr": 0.001},
            "metrics": {"rmse": 0.81},
            "inputs": [f"dataset:{ds['slug']}"],
        },
    ).json()
    run2 = ann.post(
        f"{base}/runs",
        json={
            "name": f"cnn-{uid(4)}",
            "status": "failed",
            "group": "cnn",
            "metrics": {"rmse": 0.9},
        },
    ).json()
    ann.post(
        f"{base}/steps",
        json={
            "title": "Train UNet",
            "why": "baseline",
            "inputs": [f"dataset:{ds['slug']}"],
            "outputs": [f"run:{run1['id']}"],
        },
    )
    res = ann.post(
        f"{base}/findings",
        json={"title": "UNet beats CNN", "body": "rmse 0.81", "evidence": [f"run:{run1['id']}"]},
    ).json()
    r = tom.patch(
        f"{base}/findings/{res['id']}", json={"status": "checked", "check_note": "reran it"}
    )
    assert r.status_code == 200, r.text
    res2 = ann.post(
        f"{base}/findings",
        json={
            "title": "CNN is worse",
            "body": "x",
            "outcome": "negative",
            "evidence": [f"run:{run2['id']}"],
        },
    ).json()
    iss = ann.post(f"{base}/issues", json={"title": "NaN tiles", "kind": "data_bug"}).json()
    ann.post(f"{base}/issues/{iss['number']}/affects", json={"ref": f"dataset:{ds['slug']}"})
    ann.post(f"{base}/decisions", json={"title": "Use ERA5", "decision": "ERA5 only"})
    t = ann.post(f"{base}/tasks", json={"title": "Clean masks"}).json()
    ann.post(f"{base}/tasks/{t['number']}/move", json={"status": "doing"})
    idea = ann.post(f"{base}/ideas", json={"title": "Try transformers", "body": "maybe"}).json()
    ann.post(f"{base}/ideas/{idea['number']}/evidence", json={"ref": f"finding:{res2['id']}"})
    ann.post(
        f"{base}/comments",
        json={"target_type": "dataset", "target_id": ds["slug"], "body": "Looks fine @tom"},
    )
    ann.post(f"{base}/docs", json={"title": "Plan", "body": "See [[issue:1]]."})
    # night build (items 8, 9): run files with sha256, a redo and a reproduction of run1
    up = ann.post(
        f"{base}/runs/{run1['id']}/attachments",
        files={"file": ("metrics.csv", b"epoch,rmse\n1,0.9\n2,0.81\n", "text/csv")},
        data={"caption": "out/metrics.csv"},
    )
    assert up.status_code == 201, up.text
    assert len(up.json().get("sha256", "")) == 64, up.json()
    redo = ann.post(
        f"{base}/runs",
        json={
            "name": f"unet-redo-{uid(4)}",
            "status": "done",
            "group": "unet",
            "config": {"lr": 0.001},
            "metrics": {"rmse": 0.79},
            "rerun_of": f"run:{run1['id']}",
            "rerun_kind": "redo",
        },
    )
    assert redo.status_code == 201, redo.text
    rep = tom.post(
        f"{base}/runs",
        json={
            "name": f"unet-repro-{uid(4)}",
            "status": "done",
            "group": "unet",
            "metrics": {"rmse": 0.812},
            "rerun_of": run1["id"],
            "rerun_kind": "reproduce",
        },
    )
    assert rep.status_code == 201, rep.text
    m = Mcp(ann.agent(slug)["token"])
    m.call(
        "log_step",
        project=slug,
        title="Agent clip",
        why="borders",
        inputs=[f"dataset:{ds['slug']}"],
    )
    m.call(
        "register_run",
        project=slug,
        name=f"agent-run-{uid(4)}",
        intent="check",
        metrics={"rmse": 0.85},
        config={"lr": 0.01},
        group="unet",
    )
    m.call(
        "share_result", project=slug, title="Agent draft", body="x", evidence=[f"run:{run1['id']}"]
    )
    m.call("wrap_up_session", project=slug, note="done")
    return ann, slug


def test_rebuild_recreates_database(tmp_path):
    ann, slug = build_project()
    time.sleep(4)  # let the debounced git commits and file writes finish
    before = snapshot(DB_URL, VAULT, slug)

    vault2 = tmp_path / "vault"
    vault2.mkdir()
    shutil.copytree(Path(VAULT) / slug, vault2 / slug)
    db2 = f"sqlite:///{tmp_path / 'rebuilt.db'}"
    p = subprocess.run(
        [PY, "-m", "cairn.cli", "vault", "rebuild"],
        env=_env(db2, str(vault2)),
        capture_output=True,
        text=True,
        timeout=300,
    )
    print(p.stdout[-2000:], p.stderr[-2000:])
    assert p.returncode == 0, p.stdout + p.stderr
    after = snapshot(db2, str(vault2), slug)
    # agent sessions: the table is an index the Agents page builds from the event lines
    # (agent_sessions.ensure_index), so compare after that step
    s_before = snapshot(DB_URL, VAULT, slug, "--sessions")["sessions"]
    s_after = snapshot(db2, str(vault2), slug, "--sessions")["sessions"]

    problems = []
    if s_before != s_after:
        problems.append(f"agent sessions differ: {s_before} vs {s_after}")
    for t, n in before["counts"].items():
        if t in NOT_IN_FILES or t == "agent_sessions":
            continue
        m = after["counts"].get(t)
        if m != n:
            problems.append(f"table {t}: {n} before, {m} after rebuild")
    bl, al = {tuple(x) for x in before["links"]}, {tuple(x) for x in after["links"]}
    if bl != al:
        problems.append(f"links lost: {sorted(bl - al)[:10]}; new: {sorted(al - bl)[:10]}")
    if before["runs"] != after["runs"]:
        diff = {
            k: (before["runs"].get(k), after["runs"].get(k))
            for k in set(before["runs"]) | set(after["runs"])
            if before["runs"].get(k) != after["runs"].get(k)
        }
        problems.append(f"runs differ: {diff}")
    if before.get("files") != after.get("files"):
        problems.append(f"run files differ: {before.get('files')} vs {after.get('files')}")
    reruns = [r for r in before["runs"].values() if r.get("rerun_of")]
    if len(reruns) != 2:
        problems.append(f"setup: expected 2 reruns before the rebuild, got {reruns}")
    if before["trust"] != after["trust"]:
        diff = {
            k: (before["trust"].get(k), after["trust"].get(k))
            for k in set(before["trust"]) | set(after["trust"])
            if before["trust"].get(k) != after["trust"].get(k)
        }
        problems.append(f"trust differs: {diff}")
    if before["items"] != after["items"]:
        problems.append(
            "item fields differ: "
            + str(
                {
                    k: (before["items"].get(k), after["items"].get(k))
                    for k in before["items"]
                    if before["items"].get(k) != after["items"].get(k)
                }
            )
        )
    assert not problems, "\n".join(problems)
    # the source folder is unchanged by the rebuild of the copy (nothing written there)
    assert (Path(VAULT) / slug / "project.md").exists()
