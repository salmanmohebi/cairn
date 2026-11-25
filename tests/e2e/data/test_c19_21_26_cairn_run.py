"""Scenarios 19, 20, 21 (SIGTERM part), 26 (plain repeat): `cairn run` end to end.

19. success -> run done with commit, patch, env, metrics file, output tail; step linked
20. failing command -> run failed, exit code kept, end reason, bell for the run's person
21. SIGTERM -> run marked killed (failed + end_reason "killed ...")
26. same-run warning for a plain repeat
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from conftest import BASE, CLI, P, Person, cli, make_repo

TRAIN = """
import json, os, sys
print("epoch 1 loss 0.5")
print("epoch 2 loss 0.25")
with open(os.environ["CAIRN_METRICS_FILE"], "w") as f:
    json.dump({"val_rmse": 0.18, "loss": 0.25}, f)
sys.exit(int(os.environ.get("E2E_EXIT", "0")))
"""


def _run_id(stderr: str) -> str:
    for line in stderr.splitlines():
        if "/runs/" in line:
            return line.split("/runs/")[1].split()[0].strip().rstrip(":")
    raise AssertionError(f"no run url in output:\n{stderr}")


def test_19_run_success(owner: Person, tmp_path: Path, home: Path) -> None:
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"train.py": TRAIN, "uv.lock": "# lock\n"})
    # an uncommitted change so a patch is saved
    (repo / "train.py").write_text(TRAIN + "\n# tweak lr\n")
    r = cli(
        ["run", "-m", "baseline", "--group", "g19", "--", sys.executable, "train.py"],
        owner.token,
        slug,
        repo,
        home,
    )
    assert r.returncode == 0, r.stderr
    rid = _run_id(r.stderr)
    run = owner.api.get(P(slug, f"/runs/{rid}")).json()
    assert run["status"] == "done"
    assert run["code"]["commit"] and len(run["code"]["commit"]) >= 7
    assert run["code"]["dirty"] is True
    assert run["patch_bytes"] > 0
    patch = owner.api.get(P(slug, f"/runs/{rid}/patch")).text
    assert "tweak lr" in patch
    assert run["environment"]["host"]
    assert run["environment"].get("python")
    assert run["environment"].get("lockfile")
    assert run["metrics"] == {"val_rmse": 0.18, "loss": 0.25}
    assert "epoch 2 loss 0.25" in run["output_tail"]
    assert run["steps"] and run["steps"][0]["status"] == "done"
    assert run["steps"][0]["exit_code"] == 0
    assert run["started_at"] and run["ended_at"]
    # twins: MCP get_entity and CLI log show the same run / step
    m = owner.mcp()
    err, ent = m.call("get_entity", project=slug, ref=f"run:{rid}")
    assert not err, ent
    assert "done" in str(ent) and "val_rmse" in str(ent)
    out = cli(["log"], owner.token, slug, repo, home)
    assert out.returncode == 0, out.stderr
    assert "train.py" in out.stdout


def test_20_run_failure(owner: Person, tmp_path: Path, home: Path) -> None:
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"train.py": TRAIN})
    r = cli(
        ["run", "--force", "--", sys.executable, "train.py"],
        owner.token,
        slug,
        repo,
        home,
        env={"E2E_EXIT": "3"},
    )
    assert r.returncode == 3, (r.returncode, r.stderr)
    rid = _run_id(r.stderr)
    run = owner.api.get(P(slug, f"/runs/{rid}")).json()
    assert run["status"] == "failed"
    assert run["steps"][0]["exit_code"] == 3
    assert run["metrics"].get("val_rmse") == 0.18  # metrics written before the failure kept
    # bell for the run's person (a failed run reaches its own person)
    deadline = time.time() + 5
    found = []
    while time.time() < deadline and not found:
        notes = owner.web.get("/api/notifications", params={"project": slug}).json()
        items = notes["items"] if isinstance(notes, dict) else notes
        found = [n for n in items if rid in str(n)]
        time.sleep(0.3)
    assert found, f"no bell item for failed run {rid}: {items}"
    # end reason / exit code visible on the run itself (scenario says "end reason")
    assert run["end_reason"], (
        "failed run has no end_reason; exit code only on the step: "
        f"end_reason={run['end_reason']!r}"
    )


def test_21_sigterm_marks_killed(owner: Person, tmp_path: Path, home: Path) -> None:
    slug = owner.project()
    repo = make_repo(
        tmp_path / "repo",
        {
            "long.py": (
                "import json, os, time\n"
                "json.dump({'step': 1}, open(os.environ['CAIRN_METRICS_FILE'], 'w'))\n"
                "print('started', flush=True)\n"
                "time.sleep(60)\n"
            )
        },
    )
    e = dict(
        os.environ,
        HOME=str(home),
        CAIRN_CONFIG=str(home / "c.toml"),
        CAIRN_URL=BASE,
        CAIRN_TOKEN=owner.token,
        CAIRN_PROJECT=slug,
    )
    proc = subprocess.Popen(
        CLI + ["run", "--force", "--", sys.executable, "long.py"],
        cwd=repo,
        env=e,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    # wait until the run is registered and the child is running
    deadline = time.time() + 30
    rid = None
    while time.time() < deadline and rid is None:
        runs = owner.api.get(P(slug, "/runs")).json()["items"]
        rid = runs[0]["id"] if runs else None
        time.sleep(0.5)
    assert rid
    time.sleep(2)
    proc.send_signal(signal.SIGTERM)
    out, err = proc.communicate(timeout=60)
    assert proc.returncode != 0
    run = owner.api.get(P(slug, f"/runs/{rid}")).json()
    assert run["status"] == "failed", run["status"]
    assert "killed" in run["end_reason"], run["end_reason"]
    assert run["metrics"].get("step") == 1


def test_26_same_run_warning(owner: Person, tmp_path: Path, home: Path) -> None:
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"train.py": TRAIN})
    r1 = cli(["run", "--", sys.executable, "train.py"], owner.token, slug, repo, home)
    assert r1.returncode == 0, r1.stderr
    assert "same" not in r1.stderr.lower()
    r2 = cli(["run", "--", sys.executable, "train.py"], owner.token, slug, repo, home)
    assert r2.returncode == 0, r2.stderr
    low = r2.stderr.lower()
    assert "same code" in low or "same run" in low or "already" in low, r2.stderr
    assert "running anyway" in low
    # --force skips the check
    r3 = cli(["run", "--force", "--", sys.executable, "train.py"], owner.token, slug, repo, home)
    assert "running anyway" not in r3.stderr.lower()
    # REST twin: GET /runs/same finds the earlier runs
    rid = _run_id(r1.stderr)
    run = owner.api.get(P(slug, f"/runs/{rid}")).json()
    same = owner.api.get(
        P(slug, "/runs/same"),
        params={"commit": run["code"]["commit"], "command": f"{sys.executable} train.py"},
    ).json()
    assert same, "GET /runs/same found nothing"
    # MCP twin: register_run answers same_runs for the same code and command
    m = owner.mcp()
    # (MCP runs carry no command, so the repeat is found through the same config + code)
    for i in range(2):
        err, ans = m.call(
            "register_run",
            project=slug,
            name=f"mcp twin {i}",
            intent="repeat check",
            config={"lr": 0.1},
            code={"commit": run["code"]["commit"]},
        )
        assert not err, ans
    assert ans.get("same_runs"), f"register_run gave no same_runs: {ans}"


def test_19_run_page_web(owner: Person, tmp_path: Path, home: Path, browser) -> None:
    from conftest import page_for

    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"train.py": TRAIN})
    r = cli(
        ["run", "--title", "web check run", "--", sys.executable, "train.py"],
        owner.token,
        slug,
        repo,
        home,
    )
    assert r.returncode == 0, r.stderr
    rid = _run_id(r.stderr)
    commit = owner.api.get(P(slug, f"/runs/{rid}")).json()["code"]["commit"]
    page = page_for(browser, owner)
    page.goto(f"/p/{slug}/runs/{rid}")
    page.get_by_role("heading", name="web check run").first.wait_for()
    main = page.locator("main")
    main.get_by_text("val_rmse").first.wait_for()
    text = main.inner_text()
    assert "Done" in text, text[:500]
    assert "0.18" in text
    # output tail and how to rerun (with the commit) are on the page
    page.get_by_text("Output (end)").first.click()
    page.get_by_text("epoch 2 loss 0.25").first.wait_for()
    page.get_by_text("How to rerun").first.click()
    page.get_by_text(commit[:7]).first.wait_for()
