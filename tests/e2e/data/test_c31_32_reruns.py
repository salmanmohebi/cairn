"""Scenarios 31 and 32 (new): reruns as evidence.

31. After a data fix, `cairn rerun --affected-by issue:N` lists exactly the pre-fix runs; running
    one line makes a redo; the result shows "newer run available"; "Use the new runs" moves the
    evidence (web); MCP get_rerun gives the same plan; the issue page offers the commands.
32. `cairn rerun ID --exec` in a fresh clone ("clean machine") reproduces within tolerance and
    records "reproduced" (run page, result chip "reproduced by X"); a run that does not
    reproduce gives "differs" and the result needs a new check.
"""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

from conftest import BASE, P, Person, cli, git, make_repo, page_for, run_id_from

TRAIN = """
import json, os, pathlib, sys
shift = float(pathlib.Path("labels.txt").read_text().strip())
rmse = float(os.environ.get("E2E_RMSE", "0.81")) - shift
json.dump({"val_rmse": round(rmse, 4)}, open(os.environ["CAIRN_METRICS_FILE"], "w"))
print("val_rmse", rmse)
"""


def _shim(tmp: Path) -> Path:
    """A `cairn` on PATH (the command lines of the plan call `cairn run ...`)."""
    b = tmp / "bin"
    b.mkdir(exist_ok=True)
    s = b / "cairn"
    s.write_text(f'#!/bin/sh\nexec {sys.executable} -m cairn.cli "$@"\n')
    s.chmod(s.stat().st_mode | stat.S_IEXEC)
    return b


def _world(owner: Person, tmp_path: Path, home: Path):
    slug = owner.project()
    checker = Person("Lena Checker")
    owner.add_member(slug, checker, "editor")
    ds = owner.api.post(P(slug, "/datasets"), json={"name": "Labels", "version": "v1"}).json()
    repo = make_repo(tmp_path / "repo", {"train.py": TRAIN, "labels.txt": "0.0\n"})
    ids = {}
    for name, lr, seed in (("unet-s1", 0.001, 1), ("unet-s2", 0.001, 2), ("unet-lr", 0.01, 1)):
        r = cli(
            [
                "run",
                "--force",
                "--name",
                name,
                "--group",
                "unet",
                "--seed",
                str(seed),
                "--config",
                f"lr={lr}",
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
        )
        assert r.returncode == 0, r.stderr
        ids[name] = run_id_from(r.stdout + r.stderr)
    r = cli(
        [
            "run",
            "--force",
            "--name",
            "unrelated",
            "--group",
            "unet",
            "--",
            sys.executable,
            "train.py",
        ],
        owner.token,
        slug,
        repo,
        home,
    )
    ids["unrelated"] = run_id_from(r.stdout + r.stderr)
    return slug, checker, ds, repo, ids


def test_31_rerun_plan_after_fix_and_newer_run(
    owner: Person, tmp_path: Path, home: Path, browser
) -> None:
    slug, checker, ds, repo, ids = _world(owner, tmp_path, home)
    # a checked result on unet-s1
    f = owner.api.post(
        P(slug, "/findings"),
        json={
            "title": "UNet gets rmse 0.81",
            "status": "draft",
            "evidence": [f"run:{ids['unet-s1']}"],
        },
    ).json()
    r = checker.web.patch(
        P(slug, f"/findings/{f['id']}"), json={"status": "checked", "check_note": "ok"}
    )
    assert r.status_code == 200, r.text
    issue = owner.api.post(
        P(slug, "/issues"),
        json={
            "title": "Labels shifted by one day",
            "kind": "data_bug",
            "affects": [{"type": "dataset", "id": ds["slug"]}],
        },
    )
    assert issue.status_code == 201, issue.text
    n = issue.json()["number"]
    tr = owner.api.get(P(slug, f"/findings/{f['id']}")).json()["trust"]
    assert tr["state"] in ("needs_check", "needs-check", "stale"), tr
    # fix: new labels, commit, mark fixed
    (repo / "labels.txt").write_text("0.02\n")
    git(repo, "commit", "-qam", "fix labels")
    owner.api.patch(P(slug, f"/datasets/{ds['id']}"), json={"version": "v2"})
    fx = owner.api.patch(P(slug, f"/issues/{n}"), json={"status": "fixed"})
    assert fx.status_code == 200, fx.text
    # a run after the fix on the same data: never in the plan
    r = cli(
        [
            "run",
            "--force",
            "--name",
            "after-fix",
            "--group",
            "unet",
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
    )
    ids["after-fix"] = run_id_from(r.stdout + r.stderr)

    out = tmp_path / "commands.txt"
    plan = cli(
        ["rerun", "--affected-by", f"issue:{n}", "-o", str(out)], owner.token, slug, repo, home
    )
    assert plan.returncode == 0, plan.stdout + plan.stderr
    lines = [l for l in out.read_text().splitlines() if l.strip()]
    assert len(lines) == 3, lines
    listed = {re.search(r"--redo-of (\S+)", l).group(1) for l in lines}
    assert listed == {ids["unet-s1"], ids["unet-s2"], ids["unet-lr"]}, listed
    assert (
        "SLURM_ARRAY_TASK_ID" in plan.stderr + plan.stdout
        and "--array=1-3" in plan.stderr + plan.stdout
    )
    l1 = next(l for l in lines if ids["unet-s1"] in l)
    assert "--group unet" in l1 and "--seed 1" in l1 and "lr=0.001" in l1, l1
    # REST and MCP give the same runs
    rest = owner.api.get(P(slug, "/runs/rerun-plan"), params={"affected_by": f"issue:{n}"}).json()
    assert {x["id"] for x in rest["runs"]} == listed
    err, mp = owner.mcp().call("get_rerun", project=slug, affected_by=f"issue:{n}")
    assert not err, mp
    assert {x["run"].split(":", 1)[1] for x in mp["runs"]} == listed, mp

    # run line 1 as a user would (bash, with cairn on PATH)
    env = dict(
        os.environ,
        PATH=f"{_shim(tmp_path)}:{os.environ['PATH']}",
        HOME=str(home),
        CAIRN_CONFIG=str(home / "c.toml"),
        CAIRN_URL=BASE,
        CAIRN_TOKEN=owner.token,
        CAIRN_PROJECT=slug,
        GIT_CONFIG_GLOBAL=str(home / ".gitconfig"),
    )
    done = (
        subprocess.run(
            ["bash", "-c", f"sed -n 1p {out} | bash"],
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )
        if lines[0] == l1
        else subprocess.run(
            ["bash", "-c", l1], env=env, capture_output=True, text=True, timeout=180
        )
    )
    assert done.returncode == 0, done.stdout + done.stderr
    redo_id = run_id_from(done.stdout + done.stderr)
    redo = owner.api.get(P(slug, f"/runs/{redo_id}")).json()
    assert redo["rerun_of_id"] == ids["unet-s1"] and redo["rerun_kind"] == "redo", redo
    assert redo["group"] == "unet" and redo["seed"] == 1 and redo["config"].get("lr") == 0.001, redo
    assert abs(redo["metrics"]["val_rmse"] - 0.79) < 1e-9, redo["metrics"]
    # the plan now has 2 runs
    rest = owner.api.get(P(slug, "/runs/rerun-plan"), params={"affected_by": f"issue:{n}"}).json()
    assert {x["id"] for x in rest["runs"]} == listed - {ids["unet-s1"]}
    # the result says "newer run available"
    fr = owner.api.get(P(slug, f"/findings/{f['id']}")).json()
    trust_before_swap = fr["trust"]
    print(
        "trust before swap (chip):",
        trust_before_swap.get("label"),
        "|",
        trust_before_swap.get("reason"),
    )

    # web: issue page offers the commands; result page "Use the new runs" moves the evidence
    page = page_for(browser, owner)
    page.goto(f"/p/{slug}/issues/{n}")
    page.get_by_text(re.compile(r"2 runs? to redo")).first.wait_for()
    page.goto(f"/p/{slug}/results/{f['id']}")
    page.get_by_role("heading", name="UNet gets rmse 0.81").first.wait_for()
    page.get_by_text(re.compile("newer run available", re.I)).first.wait_for(timeout=15000)
    # the newer-runs panel loads with its own request: wait for it (no instant count())
    page.get_by_text("Newer run available").first.wait_for(timeout=15000)
    page.get_by_role("button", name="Use the new runs").first.click()
    page.wait_for_timeout(1500)
    ev = owner.api.get(P(slug, f"/findings/{f['id']}")).json()
    evtext = json.dumps(ev.get("evidence") or ev)
    assert redo_id in evtext and ids["unet-s1"] not in json.dumps(ev.get("evidence")), ev.get(
        "evidence"
    )
    after = owner.api.get(P(slug, f"/findings/{f['id']}")).json()["trust"]
    print("trust after Use the new runs:", after)
    assert after.get("reason") != "data issue", after
    # MCP twin of the result: does an agent see the newer run?
    err, ent = owner.mcp().call("get_entity", project=slug, ref=f"result:{f['id']}")
    print(
        "MCP get_entity(result) trust:", (ent or {}).get("trust") if isinstance(ent, dict) else ent
    )
    # plan item 9 acceptance: the result shows "newer run available" (with the numbers)
    text = json.dumps(trust_before_swap)
    assert "newer run available" in text and "0.79" in text, (
        "after fix + redo the result chip says: " + trust_before_swap["label"]
    )


def test_32_rerun_exec_reproduces(owner: Person, tmp_path: Path, home: Path, browser) -> None:
    slug = owner.project()
    lena = Person("Lena Repro")
    owner.add_member(slug, lena, "editor")
    repo = make_repo(tmp_path / "repo", {"train.py": TRAIN, "labels.txt": "0.0\n"})
    # an uncommitted change that matters for the number
    (repo / "labels.txt").write_text("0.01\n")
    r = cli(
        [
            "run",
            "--name",
            "orig",
            "--group",
            "g32",
            "--seed",
            "3",
            "--config",
            "lr=0.1",
            "--",
            sys.executable,
            "train.py",
        ],
        owner.token,
        slug,
        repo,
        home,
    )
    assert r.returncode == 0, r.stderr
    orig = run_id_from(r.stdout + r.stderr)
    assert owner.api.get(P(slug, f"/runs/{orig}")).json()["metrics"]["val_rmse"] == 0.8
    f = owner.api.post(
        P(slug, "/findings"),
        json={"title": "rmse 0.80", "status": "draft", "evidence": [f"run:{orig}"]},
    ).json()
    maxp = Person("Max Checker")
    owner.add_member(slug, maxp, "editor")
    ck = maxp.web.patch(
        P(slug, f"/findings/{f['id']}"), json={"status": "checked", "check_note": "ok"}
    )
    assert ck.status_code == 200, ck.text
    # "clean machine": a fresh clone elsewhere, another person, another HOME
    clone = tmp_path / "elsewhere" / "repo"
    clone.parent.mkdir()
    git(clone.parent, "clone", "-q", str(repo), str(clone))
    home2 = tmp_path / "home2"
    home2.mkdir()
    (home2 / ".gitconfig").write_text("[user]\n\tname = lena\n\temail = l@example.org\n")
    ex = cli(["rerun", orig, "--exec", "--no-setup"], lena.token, slug, clone, home2, timeout=300)
    assert ex.returncode == 0, ex.stdout + ex.stderr
    assert "Verdict: reproduced" in ex.stderr + ex.stdout, ex.stdout + ex.stderr
    runs = owner.api.get(P(slug, "/runs")).json()
    new = next(x for x in runs["items"] if x["id"] != orig)
    new = owner.api.get(P(slug, f"/runs/{new['id']}")).json()
    assert new["rerun_of_id"] == orig and new["rerun_kind"] == "reproduce", new
    assert new["metrics"]["val_rmse"] == 0.8 and new["seed"] == 3 and new["config"]["lr"] == 0.1
    o = owner.api.get(P(slug, f"/runs/{orig}")).json()
    assert "reproduced" in json.dumps(o.get("reproductions") or o), o.get("reproductions")
    fr = owner.api.get(P(slug, f"/findings/{f['id']}")).json()
    assert "reproduced by" in json.dumps(fr["trust"]).lower() and "Lena" in json.dumps(
        fr["trust"]
    ), fr["trust"]
    # the worktree is gone
    wt = subprocess.run(
        ["git", "-C", str(clone), "worktree", "list"], capture_output=True, text=True
    ).stdout
    assert len(wt.strip().splitlines()) == 1, wt
    # the run page says so; the run's person got a bell
    page = page_for(browser, owner)
    page.goto(f"/p/{slug}/runs/{orig}")
    page.get_by_role("heading", name="orig").first.wait_for()
    page.get_by_text(re.compile("Reproduced by Lena")).first.wait_for()
    notes = owner.web.get("/api/notifications", params={"project": slug}).json()
    assert orig in json.dumps(notes) or "reproduc" in json.dumps(notes).lower(), notes

    # does not reproduce: the number moved
    ex2 = cli(
        ["rerun", orig, "--exec", "--no-setup"],
        lena.token,
        slug,
        clone,
        home2,
        env={"E2E_RMSE": "0.90"},
        timeout=300,
    )
    assert "Verdict: differs" in ex2.stderr + ex2.stdout, ex2.stdout + ex2.stderr
    fr = owner.api.get(P(slug, f"/findings/{f['id']}")).json()
    assert "did not reproduce" in json.dumps(fr["trust"]).lower(), fr["trust"]


def test_32_report_reproduction_mcp(owner: Person) -> None:
    slug = owner.project()
    a = owner.api.post(
        P(slug, "/runs"),
        json={"name": "a", "intent": "x", "status": "done", "metrics": {"rmse": 0.5}},
    ).json()
    b = owner.api.post(
        P(slug, "/runs"),
        json={
            "name": "b",
            "intent": "x",
            "status": "done",
            "metrics": {"rmse": 0.502},
            "rerun_of": f"run:{a['id']}",
            "rerun_kind": "reproduce",
        },
    ).json()
    err, ans = owner.mcp().call("report_reproduction", project=slug, run=a["id"], new_run=b["id"])
    assert not err, ans
    assert "reproduced" in json.dumps(ans), ans


def test_31_newer_run_without_issue_and_mcp_swap(owner: Person) -> None:
    """A redo after a failure (no data issue): the chip says "newer run available"; the agent
    twin amend_result(swap_redo=True) moves the evidence."""
    slug = owner.project()
    chk = Person("Kim Checker")
    owner.add_member(slug, chk, "editor")
    a = owner.api.post(
        P(slug, "/runs"),
        json={"name": "a", "intent": "x", "status": "done", "metrics": {"rmse": 0.81}},
    ).json()
    f = owner.api.post(
        P(slug, "/findings"),
        json={"title": "rmse 0.81", "status": "draft", "evidence": [f"run:{a['id']}"]},
    ).json()
    assert (
        chk.web.patch(
            P(slug, f"/findings/{f['id']}"), json={"status": "checked", "check_note": "ok"}
        ).status_code
        == 200
    )
    b = owner.api.post(
        P(slug, "/runs"),
        json={
            "name": "a redo",
            "intent": "x",
            "status": "done",
            "metrics": {"rmse": 0.79},
            "rerun_of": f"run:{a['id']}",
        },
    ).json()
    tr = owner.api.get(P(slug, f"/findings/{f['id']}")).json()["trust"]
    assert "newer run available" in json.dumps(tr) and "0.79" in json.dumps(tr), tr
    m = owner.mcp(full=True)
    err, ans = m.call("amend_result", project=slug, result=f["id"], swap_redo=True)
    assert not err, ans
    ev = json.dumps(owner.api.get(P(slug, f"/findings/{f['id']}")).json().get("evidence"))
    assert b["id"] in ev and a["id"] not in ev, ev
