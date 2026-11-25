"""Scenario 44 (new): a shell-only agent completes
`brief -> step start -> cairn run -> step finish -> result add -> wrap-up` with no MCP, and the
session card shows all of it.

The agent has only a log token (CAIRN_TOKEN) and a session key (CAIRN_SESSION), like a Codex
sandbox or a Slurm script. Every command runs through bash in a git repo, as the agent would.
"""

from __future__ import annotations

import json
import re
import subprocess

from agentkit import AgentBox, session_detail, sessions_of

from conftest import register, uid


def test_shell_only_full_loop(tmp_path):
    ann = register("Ann Shell")
    slug = ann.project()
    base = f"/api/projects/{slug}"
    ann.put(f"{base}/agent-rules", json={"agent_rules": "Always log the seed."})
    ag = ann.agent(slug)  # log + read
    box = AgentBox(tmp_path / "box")
    (box.repo / "train.py").write_text(
        "import json, sys\nprint('epoch 1 loss 0.5')\n"
        "json.dump({'val_rmse': 0.81}, open('metrics.json', 'w'))\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=box.repo, env=box.env(), check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=box.repo, env=box.env(), check=True)
    key = f"codex-{uid()}"
    env = {
        "CAIRN_URL": box.url,
        "CAIRN_TOKEN": ag["token"],
        "CAIRN_PROJECT": slug,
        "CAIRN_SESSION": key,
    }
    stepfile = tmp_path / "step.env"

    def sh(script: str) -> subprocess.CompletedProcess:
        p = box.sh(script, **env)
        assert p.returncode == 0, f"{script}\n{p.stdout}\n{p.stderr}"
        return p

    b = sh("cairn brief --short")
    assert "Always log the seed." in b.stdout and key in b.stdout, b.stdout
    s = sh(
        f"cairn step start 'Train baseline' -m 'first baseline for the paper' "
        f"--json --env-file {stepfile}"
    )
    step = json.loads(s.stdout)
    assert f"CAIRN_STEP={step['id']}" in stepfile.read_text()
    r = sh(
        f"source {stepfile}; cairn run --name base-{uid(4)} -m 'baseline run' "
        f"--metrics metrics.json --seed 1 -- python3 train.py"
    )
    m = re.search(r"/runs/([0-9A-Z]{26})", r.stdout + r.stderr)
    assert m, f"cairn run printed no run link:\n{r.stdout}\n{r.stderr}"
    run_id = m.group(1)
    run = ann.get(f"{base}/runs/{run_id}").json()
    assert run["status"] == "done" and run["metrics"].get("val_rmse") == 0.81, run
    sh(
        f"source {stepfile}; cairn step finish --last --status done --outcome 'val_rmse 0.81' "
        f"--out run:{run_id}"
    )
    st = ann.get(f"{base}/steps/{step['id']}").json()
    assert st["status"] == "done" and "0.81" in (st.get("outcome") or ""), st
    res = json.loads(
        sh(
            f"cairn result add 'Baseline reaches val_rmse 0.81' --evidence run:{run_id} --json"
        ).stdout
    )
    rid = res.get("id")
    f = ann.get(f"{base}/findings/{rid}").json()
    assert f["status"] == "draft", f["status"]
    assert run_id in json.dumps(f), "the result has no run evidence"
    sh(f"cairn wrap-up -m 'Baseline done: val_rmse 0.81.' --next 'Try seed 2' --check result:{rid}")

    cards = sessions_of(ann, slug)
    assert len(cards) == 1, [(c["id"], c["counts_text"]) for c in cards]
    card = cards[0]
    assert card["note"] == "Baseline done: val_rmse 0.81.", card["note"]
    assert card["who"].startswith(ag["name"]), card["who"]
    d = session_detail(ann, slug, card["id"])
    types = sorted({i["type"] for i in d["items"]})
    print(card["counts_text"], types)
    assert {"step", "run", "finding"} <= set(types) or {"step", "run", "result"} <= set(types), (
        types,
        card["counts_text"],
    )
    left = {
        x["kind"] for x in (ann.get(f"{base}/agent-sessions/{card['id']}/check").json()["items"])
    }
    assert not left & {"step_running", "no_wrap_up"}, left


def test_docs_cli_md_shell_loop_verbatim(tmp_path):
    """The loop exactly as docs/cli.md "Daily commands" shows it (python -> python3; the run id
    is read from `cairn run`'s output)."""
    ann = register("Ann Docs Loop")
    slug = ann.project()
    base = f"/api/projects/{slug}"
    ag = ann.agent(slug)
    box = AgentBox(tmp_path / "box")
    (box.repo / "train.py").write_text(
        "import json, sys\nlr = float(sys.argv[sys.argv.index('--lr') + 1])\n"
        "json.dump({'val_rmse': 0.9 - lr}, open('metrics.json', 'w'))\nprint('done')\n",
        encoding="utf-8",
    )
    env = {
        "CAIRN_URL": box.url,
        "CAIRN_TOKEN": ag["token"],
        "CAIRN_PROJECT": slug,
        "CAIRN_SESSION": f"codex-{uid()}",
    }
    script = """set -e
cairn brief --short
export CAIRN_STEP=$(cairn step start "Sweep lr" -m "find a stable lr")
echo "STEP=$CAIRN_STEP"
cairn run --group lr-sweep --metrics metrics.json -- python3 train.py --lr 0.01 2>&1 | tee run1.txt
cairn run --group lr-sweep --metrics metrics.json -- python3 train.py --lr 0.05 2>&1 | tee run2.txt
RID=$(grep -o 'runs/[0-9A-Z]\\{26\\}' run1.txt | head -1 | cut -d/ -f2)
cairn step finish --outcome "lr 0.01 is best" --out run:$RID
cairn result add "lr 0.05 gives the lowest RMSE" --group lr-sweep --best val_rmse
cairn wrap-up -m "Swept lr; result shared as a draft"
"""
    p = box.sh(script, **env)
    print(p.stdout[-3000:], p.stderr[-3000:])
    assert p.returncode == 0, p.stdout[-2000:] + p.stderr[-2000:]
    step_id = re.search(r"STEP=(\S+)", p.stdout).group(1)
    assert re.fullmatch(r"[0-9A-Z]{26}", step_id), f"step start printed more than the id: {step_id}"
    st = ann.get(f"{base}/steps/{step_id}").json()
    assert st["status"] == "done", st["status"]
    runs = ann.get(f"{base}/runs", params={"group": "lr-sweep"}).json()["items"]
    assert len(runs) == 2, runs
    # config from the command (item 3a): lr is a setting of each run
    assert sorted(r["config"].get("lr") for r in runs) == [0.01, 0.05], [r["config"] for r in runs]
    best = min(runs, key=lambda r: r["metrics"]["val_rmse"])
    fs = ann.get(f"{base}/findings").json()["items"]
    assert len(fs) == 1, fs
    assert best["id"] in json.dumps(ann.get(f"{base}/findings/{fs[0]['id']}").json()), (
        "result evidence is not the best run of the group"
    )
    cards = sessions_of(ann, slug)
    assert len(cards) == 1 and cards[0]["note"] == "Swept lr; result shared as a draft", cards
