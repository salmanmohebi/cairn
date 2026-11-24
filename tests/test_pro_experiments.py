"""Lane 1 (pro: experiments): compare runs, seeds, baselines and deltas, data pinned at use,
rerun and trust (patch, output, killed and lost runs), "same run exists", running now, the
files, and the MCP tools."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from cairn import experiments as xp
from cairn.models import Dataset, Pointer, Project
from cairn.models.log import Run, Step


@pytest.fixture
def setup(db, make_user, make_project, add_member, actor_for):
    ana = make_user("ana@example.org", "Ana")
    vic = make_user("vic@example.org", "Vic")
    gus = make_user("gus@example.org", "Gus")
    p = make_project(ana, "private", slug="exp")
    add_member(p, vic, "editor")
    add_member(p, gus, "guest")
    who = actor_for(ana).creator_fields()
    ds = Dataset(project_id=p.id, name="Snow daily", slug="snow-daily", version="v2", **who)
    db.add(ds)
    db.flush()
    ptr = Pointer(
        project_id=p.id,
        owner_type="dataset",
        owner_id=ds.id,
        path="/data/snow/2020.nc",
        checksum="sha256:aaa",
        size_bytes=100,
        meta={"mtime": "2026-11-01T10:00:00Z"},
        **who,
    )
    db.add(ptr)
    db.commit()
    return {"ana": ana, "vic": vic, "gus": gus, "p": p, "ds": ds, "ptr": ptr}


def _run(client, **kw):
    body = {"name": "r", "group": "unet", "intent": "Why", "config": {"lr": 0.001}}
    body.update(kw)
    r = client.post("/api/projects/exp/runs", json=body)
    assert r.status_code == 201, r.text
    return r.json()


# ----------------------------------------------------------------- compare, seeds, baselines


def test_compare_2_to_8_runs_with_seed_folding_and_baseline(client, login, setup, vault_dir):
    login(client, setup["ana"])
    base = _run(client, name="unet-baseline", metrics={"val_rmse": 0.30, "acc": 0.70})
    seeds = [
        _run(
            client,
            name=f"unet-mask-s{s}",
            config={"lr": 0.001, "mask": True, "seed": s},
            seed=s,
            metrics={"val_rmse": v, "acc": a},
            status="done",
        )
        for s, v, a in ((1, 0.20, 0.80), (2, 0.22, 0.78), (3, 0.24, 0.79))
    ]
    other = _run(client, name="unet-wide", config={"lr": 0.01}, metrics={"val_rmse": 0.35})
    # the list says which runs differ only by seed, with mean and spread
    items = client.get("/api/projects/exp/runs").json()["items"]
    by_id = {r["id"]: r for r in items}
    sg = by_id[seeds[0]["id"]]["seed_group"]
    assert sg and all(by_id[s["id"]]["seed_group"] == sg for s in seeds)
    assert by_id[other["id"]]["seed_group"] is None
    summary = by_id[seeds[0]["id"]]["seeds"]
    assert summary["count"] == 3 and summary["seeds"] == [1, 2, 3]
    assert summary["metrics"]["val_rmse"]["mean"] == pytest.approx(0.22)
    assert summary["metrics"]["val_rmse"]["std"] == pytest.approx(0.02)
    assert xp.mean_pm(xp.MetricStat(**summary["metrics"]["val_rmse"])) == "0.22 ± 0.02 (3 seeds)"
    # the baseline: a run named "...baseline..." until one is set by hand
    assert by_id[seeds[0]["id"]]["baseline_id"] == base["id"]
    d = by_id[seeds[0]["id"]]["deltas"]["val_rmse"]
    assert d["delta"] == pytest.approx(-0.10) and d["better"] is True  # rmse: lower is better
    assert by_id[seeds[0]["id"]]["deltas"]["acc"]["better"] is True  # acc: higher is better
    assert by_id[base["id"]]["is_baseline"] is True

    ids = ",".join([base["id"], *(s["id"] for s in seeds), other["id"]])
    cmp = client.get("/api/projects/exp/runs/compare", params={"ids": ids}).json()
    assert [c["seeds"] for c in cmp["columns"]] == [1, 3, 1]
    assert cmp["columns"][1]["label"] == "unet-mask (3 seeds)"
    assert cmp["baseline"] == 0 and cmp["baseline_source"] == "group"
    row = next(r for r in cmp["metrics"] if r["key"] == "val_rmse")
    assert row["values"][1] == pytest.approx(0.22) and row["spread"][1] == pytest.approx(0.02)
    assert row["deltas"][0] is None and row["deltas"][2] == pytest.approx(0.05)
    assert row["better"] == [None, True, False] and row["best"] == 1 and row["goal"] == "min"
    assert {r["section"] for r in cmp["details"]} >= {"status", "seed"}
    # without folding: one column per run; a picked reference
    flat = client.get(
        "/api/projects/exp/runs/compare",
        params={"ids": ids, "fold_seeds": "false", "baseline": other["id"]},
    ).json()
    assert len(flat["columns"]) == 5 and flat["baseline"] == 4
    assert flat["baseline_source"] == "picked"
    # limits
    one = client.get("/api/projects/exp/runs/compare", params={"ids": base["id"]})
    assert one.status_code == 422 and "2 to 8" in one.json()["detail"]
    nine = ",".join([base["id"]] + [_run(client, name=f"x{i}")["id"] for i in range(8)])
    assert client.get("/api/projects/exp/runs/compare", params={"ids": nine}).status_code == 422
    # copy as Markdown / LaTeX / CSV
    md = client.get("/api/projects/exp/runs/compare", params={"ids": ids, "format": "md"})
    assert md.status_code == 200 and md.headers["content-type"].startswith("text/markdown")
    assert "| val_rmse |" in md.text and "**0.22 ± 0.02 (-0.08)**" in md.text
    tex = client.get("/api/projects/exp/runs/compare", params={"ids": ids, "format": "latex"})
    assert r"\toprule" in tex.text and r"\textbf{0.22 $\pm$ 0.02" in tex.text
    assert "val\\_rmse" in tex.text
    csv_text = client.get(
        "/api/projects/exp/runs/compare", params={"ids": ids, "format": "csv"}
    ).text
    assert csv_text.splitlines()[0].startswith(",unet-baseline,unet-mask (3 seeds)")

    # "Set as baseline" writes status.md (the key Home reads) and changes the deltas
    r = client.post(f"/api/projects/exp/runs/{other['id']}/baseline", json={})
    assert r.status_code == 200, r.text
    assert r.json()["is_baseline"] is True
    status_md = (vault_dir / "exp" / "status.md").read_text()
    assert "baseline:" in status_md and "unet-wide" in status_md
    items = client.get("/api/projects/exp/runs").json()["items"]
    first = next(x for x in items if x["id"] == seeds[0]["id"])
    assert first["baseline_id"] == other["id"]
    assert first["deltas"]["val_rmse"]["delta"] == pytest.approx(-0.15)
    cmp = client.get("/api/projects/exp/runs/compare", params={"ids": ids}).json()
    assert cmp["baseline"] == 2 and cmp["baseline_source"] == "group"
    # clear it again; a run without a group cannot be a baseline
    client.post(f"/api/projects/exp/runs/{other['id']}/baseline", json={"clear": True})
    items = client.get("/api/projects/exp/runs").json()["items"]
    assert next(x for x in items if x["id"] == seeds[0]["id"])["baseline_id"] == base["id"]
    lone = _run(client, name="lone", group="")
    bad = client.post(f"/api/projects/exp/runs/{lone['id']}/baseline", json={})
    assert bad.status_code == 422


# ----------------------------------------------------------------- data pinned at use


def test_data_version_is_pinned_and_a_change_shows(client, login, setup, db):
    login(client, setup["ana"])
    ptr = setup["ptr"]
    run = _run(client, inputs=["dataset:snow-daily", f"pointer:{ptr.id}"])
    used = {u["type"]: u for u in run["data_used"]}
    assert used["dataset"]["version"] == "v2" and used["dataset"]["title"] == "Snow daily"
    assert used["pointer"]["version"] == "aaa" and not run["data_changed"]
    step = client.post(
        "/api/projects/exp/steps", json={"title": "Eval", "inputs": ["dataset:snow-daily"]}
    ).json()
    assert step["data_used"][0]["version"] == "v2"
    # the data changes: a new dataset version, and the checker sees a new file
    assert (
        client.patch("/api/projects/exp/datasets/snow-daily", json={"version": "v3"}).status_code
        == 200
    )
    r = client.post(
        "/api/projects/exp/pointers/check",
        json={
            "results": [
                {
                    "id": ptr.id,
                    "status": "ok",
                    "size_bytes": 120,
                    "checksum": "sha256:bbb",
                    "meta": {"mtime": "2026-11-20T10:00:00Z"},
                }
            ]
        },
    )
    assert r.status_code == 200, r.text
    detail = client.get(f"/api/projects/exp/runs/{run['id']}").json()
    assert detail["data_changed"] is True
    used = {u["type"]: u for u in detail["data_used"]}
    assert used["dataset"]["note"] == "version v2 -> v3; the data files changed"
    assert used["dataset"]["now"] == "v3"
    assert used["pointer"]["changed"] and "checksum changed" in used["pointer"]["note"]
    assert client.get(f"/api/projects/exp/steps/{step['id']}").json()["data_changed"] is True
    listed = client.get("/api/projects/exp/runs/data-changed").json()
    assert listed["total"] == 1 and listed["items"][0]["id"] == run["id"]
    # re-saving the same inputs keeps the first pin; a new run pins the new version
    client.patch(f"/api/projects/exp/runs/{run['id']}", json={"inputs": ["dataset:snow-daily"]})
    again = client.get(f"/api/projects/exp/runs/{run['id']}").json()
    assert [u["version"] for u in again["data_used"]] == ["v2"]
    fresh = _run(client, name="fresh", inputs=["dataset:snow-daily"])
    assert fresh["data_used"][0]["version"] == "v3" and not fresh["data_changed"]
    # a file time written as "Z" or "+00:00" is the same time
    assert xp._same_time("2026-11-20T10:00:00Z", "2026-11-20T10:00:00+00:00")


# ----------------------------------------------------------------- rerun and trust


def test_patch_output_and_rerun(client, login, setup, db, new_client):
    login(client, setup["ana"])
    secret = "ghp_" + "a" * 36
    patch = (
        f"diff --git a/train.py b/train.py\n--- a/train.py\n+++ b/train.py\n+TOKEN = '{secret}'\n"
    )
    run = _run(
        client,
        name="with-patch",
        status="running",
        code={"repo": "https://github.com/x/y", "commit": "abc123def456", "dirty": True},
        environment={"lockfile": {"name": "uv.lock", "sha256": "f" * 64}},
        seed=7,
        patch=patch,
        output_tail="epoch 1\nloss 0.5\napi key " + secret,
    )
    assert run["patch_bytes"] > 0
    assert secret not in run["output_tail"] and "[secret removed]" in run["output_tail"]
    client.post(
        "/api/projects/exp/steps",
        json={
            "title": "Train",
            "stage": "train",
            "command": "python train.py --lr 0.1",
            "cwd": "/home/ana/y",
            "run_id": run["id"],
        },
    )
    r = client.get(f"/api/projects/exp/runs/{run['id']}/patch")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/x-diff")
    assert secret not in r.text and r.text.endswith("\n") and "+TOKEN" in r.text
    info = client.get(f"/api/projects/exp/runs/{run['id']}/rerun").json()
    lines = info["script"].splitlines()
    assert "git clone https://github.com/x/y" in lines and "cd y" in lines
    assert "git checkout abc123def456" in lines
    assert any(line.startswith(f"cairn rerun {run['id']} --patch | git apply") for line in lines)
    assert "uv sync --frozen" in lines and "cd /home/ana/y" in lines
    assert lines[-1] == "python train.py --lr 0.1" and "# seed: 7" in lines
    assert {i["key"]: i["ok"] for i in info["checklist"]} == {
        "commit": True,
        "clean": True,
        "environment": True,
        "seed": True,
        "command": True,
        "data": None,
    }
    # a killed run keeps its partial metrics and says why
    killed = client.patch(
        f"/api/projects/exp/runs/{run['id']}",
        json={"status": "failed", "end_reason": xp.KILLED_REASON, "metrics": {"loss": 0.4}},
    ).json()
    assert killed["end_reason"] == xp.KILLED_REASON and killed["metrics"] == {"loss": 0.4}
    # a patch over 1 MB is not kept
    big = _run(client, name="big", patch="+" + "x" * (xp.PATCH_MAX_BYTES + 10))
    assert big["patch_bytes"] == 0
    assert client.get(f"/api/projects/exp/runs/{big['id']}/patch").status_code == 404
    # a guest sees neither the output nor the patch nor the folder
    guest = new_client()
    login(guest, setup["gus"])
    g = guest.get(f"/api/projects/exp/runs/{run['id']}")
    if g.status_code == 200:  # guests see runs only when the runs part is shared
        assert g.json()["output_tail"] == ""
        assert guest.get(f"/api/projects/exp/runs/{run['id']}/patch").status_code == 404
        assert "cd /home" not in guest.get(f"/api/projects/exp/runs/{run['id']}/rerun").text


def test_lost_runs_heartbeat_and_running_now(client, login, setup, db):
    login(client, setup["ana"])
    run = _run(client, name="long", status="running")
    step = client.post(
        "/api/projects/exp/steps/start", json={"title": "Download", "why": "data"}
    ).json()
    now = client.get("/api/projects/exp/runs/now").json()
    assert [r["id"] for r in now["runs"]] == [run["id"]]
    assert now["runs"][0]["by"]["user"]["name"] == "Ana" and not now["runs"][0]["lost"]
    assert [s["id"] for s in now["steps"]] == [step["id"]]
    assert now["lost_after_hours"] == 48
    # no sign of life for 3 days: "Lost?" (computed, the status stays "running")
    old = datetime.now(UTC) - timedelta(days=3)
    row = db.get(Run, run["id"])
    row.updated_at = row.started_at = row.created_at = old
    db.commit()
    got = client.get(f"/api/projects/exp/runs/{run['id']}").json()
    assert got["lost"] is True and got["status"] == "running"
    assert client.get("/api/projects/exp/runs/now").json()["runs"][0]["lost"] is True
    # a heartbeat (from `cairn run`) brings it back, without an event
    from cairn.models import Event

    n_events = len(list(db.scalars(select(Event))))
    r = client.patch(f"/api/projects/exp/runs/{run['id']}", json={"heartbeat": True})
    assert r.status_code == 200 and r.json()["lost"] is False
    db.rollback()  # end the read snapshot of this session
    assert len(list(db.scalars(select(Event)))) == n_events
    assert db.get(Run, run["id"]).heartbeat_at is not None


# ----------------------------------------------------------------- same run exists (D3)


def test_same_run_exists(client, login, setup, db):
    login(client, setup["ana"])
    code = {"repo": "x", "commit": "c0ffee1234", "dirty": False}
    first = _run(
        client,
        name="first",
        status="done",
        code=code,
        metrics={"val_rmse": 0.81},
        inputs=["dataset:snow-daily"],
    )
    client.post(
        "/api/projects/exp/steps",
        json={"title": "t", "command": "python train.py", "run_id": first["id"]},
    )
    q = {"commit": "c0ffee1234", "command": "python  train.py", "inputs": "dataset:snow-daily"}
    same = client.get("/api/projects/exp/runs/same", params=q).json()
    assert [s["id"] for s in same] == [first["id"]]
    assert same[0]["message"].startswith("A run with the same code and data exists: run:")
    assert "val_rmse 0.81" in same[0]["message"]
    # other code, other inputs or other data: not the same
    assert client.get("/api/projects/exp/runs/same", params={**q, "commit": "dead"}).json() == []
    assert client.get("/api/projects/exp/runs/same", params={**q, "inputs": ""}).json() == []
    assert client.get("/api/projects/exp/runs/same", params={**q, "dirty": "true"}).json() == []
    # creating a run with the same code and config says so (agents read it in the answer)
    again = _run(client, name="again", code=code, inputs=["dataset:snow-daily"])
    assert [s["id"] for s in again["same_runs"]] == [first["id"]]
    # a step started with the same commit and command says so too
    st = client.post(
        "/api/projects/exp/steps/start",
        json={
            "title": "again",
            "command": "python train.py",
            "git_commit": "c0ffee1234",
            "inputs": ["dataset:snow-daily"],
        },
    ).json()
    assert [s["id"] for s in st["same_runs"]] == [first["id"]]
    # after the data changed, a new run is not a repeat
    client.patch("/api/projects/exp/datasets/snow-daily", json={"version": "v9"})
    assert client.get("/api/projects/exp/runs/same", params=q).json() == []


# ----------------------------------------------------------------- the files


def test_run_file_has_data_used_output_and_patch_and_rebuilds(client, login, setup, db, vault_dir):
    from cairn.vault import engine, reader

    login(client, setup["ana"])
    run = _run(
        client,
        name="file-run",
        status="running",
        inputs=["dataset:snow-daily"],
        patch="diff --git a/a b/a\n+x\n",
        output_tail="line 1\n```\nline 3",
    )
    client.patch(
        f"/api/projects/exp/runs/{run['id']}",
        json={"status": "failed", "end_reason": xp.KILLED_REASON},
    )
    client.post(
        "/api/projects/exp/steps", json={"title": "Use data", "inputs": ["dataset:snow-daily"]}
    )
    db.expire_all()
    pdir = engine.project_dir("exp")
    text = (pdir / "runs" / "file-run.md").read_text()
    assert "data_used:" in text and '"[[snow-daily]]"' in text and "version: v2" in text
    assert f"end_reason: {xp.KILLED_REASON}" in text
    assert "## Output (end)\n\n````text\nline 1\n```\nline 3\n````" in text
    assert "## Uncommitted changes\n\n```diff\ndiff --git a/a b/a\n+x\n```" in text
    step_file = next((pdir / "steps").rglob("*use-data.md"))
    assert "data_used:" in step_file.read_text()
    before = db.get(Run, run["id"])
    want = (before.patch, before.output_tail, before.end_reason, before.data_used, before.intent)
    step_pins = db.scalar(select(Step).where(Step.title == "Use data")).data_used
    # rebuild the project from its folder: the same values come back
    project = db.get(Project, setup["p"].id)
    report = reader.rebuild_project(db, pdir, project)
    db.commit()
    assert report["problems"] == [], report["problems"]
    db.expire_all()
    after = db.get(Run, run["id"])
    assert (after.patch, after.output_tail, after.end_reason, after.data_used, after.intent) == want
    assert db.scalar(select(Step).where(Step.title == "Use data")).data_used == step_pins
    # a hand edit of the file is read back
    edited = text.replace("line 3", "line three")
    from cairn.vault.fmt import parse_file
    from cairn.vault.registry import get_serializer

    fm, body = parse_file(edited)
    values = get_serializer("run").from_file(db, project, fm, body)
    assert values["output_tail"] == "line 1\n```\nline three"
    assert values["intent"] == "Why"


# ----------------------------------------------------------------- MCP tools


def test_mcp_compare_rerun_and_now(client, login, setup, db, make_agent_token):
    from cairn.mcp_server import run_tool

    login(client, setup["ana"])
    a = _run(client, name="a-baseline", metrics={"rmse": 0.3}, status="done")
    b = _run(client, name="b", config={"lr": 0.1}, metrics={"rmse": 0.2}, status="running")
    tok = make_agent_token(setup["ana"], scopes=["read"])
    out = run_tool("compare_runs", tok.token, project="exp", runs=[f"run:{a['id']}", "b"])
    assert out["reference"] == "a-baseline" and out["best"] == {"rmse": "b"}
    assert "| rmse |" in out["table"] and "**0.2 (-0.1)**" in out["table"]
    re_out = run_tool("get_rerun", tok.token, project="exp", run=b["id"])
    assert re_out["run"] == f"run:{b['id']}" and re_out["script"].startswith("# Rerun")
    assert {m["what"] for m in re_out["missing"]} >= {"Code version", "Command"}
    now = run_tool("runs_now", tok.token, project="exp")
    assert [r["ref"] for r in now["runs"]] == [f"run:{b['id']}"]
    assert now["runs"][0]["by"] == "Ana"
    brief = xp.briefing_runs(db, db.get(Project, setup["p"].id))
    assert brief["running_runs"][0]["ref"] == f"run:{b['id']}"


def test_mcp_compare_needs_2_to_8(setup, make_agent_token):
    from cairn.mcp_server import CairnToolError, run_tool

    tok = make_agent_token(setup["ana"], scopes=["read"])
    with pytest.raises(CairnToolError):
        run_tool("compare_runs", tok.token, project="exp", runs=["x"])


# ----------------------------------------------------------------- helpers


def test_clean_output_keeps_the_last_lines_and_progress_state():
    text = "\n".join(f"line {i}" for i in range(100)) + "\n10%\r50%\r100%\n\n"
    out = xp.clean_output(text)
    lines = out.splitlines()
    assert len(lines) == xp.OUTPUT_TAIL_LINES and lines[-1] == "100%"
    assert lines[0] == "line 61"
