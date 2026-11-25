"""Night build lane B, item 9: reruns as evidence. `rerun_of` / `rerun_kind` on runs (REST, file,
rebuild, the `reruns` link), the rerun plan after a fix, "newer run available" on results and
"Use the new runs", reproduction verdicts (tolerance, seed spread), the trust chip, the bell,
and the MCP tools get_rerun (plan) and report_reproduction."""

from __future__ import annotations

import shlex
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from cairn import experiments as xp
from cairn.models import Link, Notification
from cairn.models.log import Run

P = "/api/projects/lab"


@pytest.fixture
def lab(make_user, make_project, add_member, make_agent_token, new_client, login):
    ana = make_user("ana@example.org", "Ana")
    vic = make_user("vic@example.org", "Vic")
    p = make_project(ana, "private", slug="lab")
    add_member(p, vic, "editor")
    return {
        "ana": ana,
        "vic": vic,
        "p": p,
        "tok": make_agent_token(ana),
        "log": make_agent_token(ana, scopes=("read", "log"), agent_name="logger"),
        "vic_c": login(new_client(), vic),
    }


def _run(client, **kw):
    body = {"name": "r", "status": "done"}
    body.update(kw)
    r = client.post(f"{P}/runs", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _with_command(client, run, command, cwd="/work/snow"):
    r = client.post(
        f"{P}/steps",
        json={"title": f"train {run['name']}", "stage": "train", "command": command, "cwd": cwd,
              "run_id": run["id"]},
    )  # fmt: skip
    assert r.status_code == 201, r.text


# --------------------------------------------------------------------------- fields


def test_rerun_of_on_create_patch_and_in_the_file(client, login, lab, db, vault_dir):
    from cairn import vault

    login(client, lab["ana"])
    orig = _run(client, name="orig-run")
    redo = _run(client, name="redo-run", rerun_of=f"run:{orig['id']}")
    assert redo["rerun_of_id"] == orig["id"] and redo["rerun_kind"] == "redo"
    assert redo["rerun_of"]["id"] == orig["id"]
    page = client.get(f"{P}/runs/{orig['id']}").json()
    assert [r["run"]["id"] for r in page["reruns"]] == [redo["id"]]
    link = db.scalar(select(Link).where(Link.src_id == redo["id"], Link.rel == "reruns"))
    assert link is not None and link.dst_id == orig["id"] and link.note == "redo"
    # PATCH: change the kind, then clear it
    r = client.patch(f"{P}/runs/{redo['id']}", json={"rerun_kind": "reproduce"})
    assert r.json()["rerun_kind"] == "reproduce"
    vault.flush_commits()
    text = (vault_dir / "lab" / "runs" / "redo-run.md").read_text()
    assert "rerun_of: '[[orig-run]]'" in text or 'rerun_of: "[[orig-run]]"' in text
    assert "rerun_kind: reproduce" in text and "reruns:" not in text
    r = client.patch(f"{P}/runs/{redo['id']}", json={"rerun_of": ""})
    assert r.json()["rerun_of_id"] is None and r.json()["rerun_kind"] is None
    db.rollback()
    assert db.scalar(select(Link).where(Link.src_id == redo["id"], Link.rel == "reruns")) is None
    # errors
    assert client.post(f"{P}/runs", json={"name": "x", "rerun_of": "run:nope"}).status_code == 422
    r = client.patch(f"{P}/runs/{orig['id']}", json={"rerun_of": orig["id"]})
    assert r.status_code == 422


def test_rerun_fields_survive_a_rebuild(client, login, lab, db, vault_dir):
    from cairn import vault
    from cairn.models import Project
    from cairn.vault import engine, reader

    login(client, lab["ana"])
    orig = _run(client, name="orig-run")
    redo = _run(client, name="redo-run", rerun_of=orig["id"], rerun_kind="reproduce", source="cli")
    vault.flush_commits()
    pid = lab["p"].id
    with engine.mode(db, "off"):
        db.delete(db.get(Project, pid))
        db.commit()
    db.expire_all()
    report = reader.rebuild_project(db, vault_dir / "lab")
    db.commit()
    assert report["problems"] == [], report["problems"]
    db.expire_all()
    row = db.get(Run, redo["id"])
    assert row.rerun_of_id == orig["id"] and row.rerun_kind == "reproduce"
    assert row.source == "cli"
    link = db.scalar(select(Link).where(Link.src_id == redo["id"], Link.rel == "reruns"))
    assert link is not None and link.dst_id == orig["id"]


# --------------------------------------------------------------------------- plan


def _issue_world(client, lab):
    ds = client.post(f"{P}/datasets", json={"name": "Labels"}).json()
    old = datetime.now(UTC) - timedelta(days=3)
    a = _run(client, name="unet-s1", group="unet", seed=1, config={"lr": 0.001, "seed": 1},
             inputs=[f"dataset:{ds['slug']}"], started_at=old.isoformat())  # fmt: skip
    b = _run(client, name="unet-s2", group="unet", seed=2, config={"lr": 0.001, "seed": 2},
             inputs=[f"dataset:{ds['slug']}"], started_at=old.isoformat())  # fmt: skip
    c = _run(client, name="no-cmd", group="unet", inputs=[f"dataset:{ds['slug']}"],
             started_at=old.isoformat())  # fmt: skip
    _run(client, name="unrelated", group="unet", started_at=old.isoformat())
    _with_command(client, a, "python train.py --lr 0.001 seed=1")
    _with_command(client, b, "python train.py --lr 0.001 seed=2")
    r = client.post(
        f"{P}/issues",
        json={
            "title": "Labels shifted by one day",
            "affects": [{"type": "dataset", "id": ds["slug"]}],
        },
    )
    assert r.status_code == 201
    return ds, a, b, c, r.json()["number"]


def test_rerun_plan_after_a_fix_lists_only_pre_fix_runs(client, login, lab):
    login(client, lab["ana"])
    ds, a, b, c, n = _issue_world(client, lab)
    plan = client.get(f"{P}/runs/rerun-plan", params={"affected_by": f"issue:{n}"}).json()
    assert {r["name"] for r in plan["runs"]} == {"unet-s1", "unet-s2", "no-cmd"}
    assert plan["runnable"] == 2
    client.patch(f"{P}/issues/{n}", json={"status": "fixed"})
    # a run made after the fix, on the same data: not in the plan
    _run(client, name="after-fix", group="unet", inputs=[f"dataset:{ds['slug']}"])
    plan = client.get(f"{P}/runs/rerun-plan", params={"affected_by": f"issue:{n}"}).json()
    names = {r["name"] for r in plan["runs"]}
    assert names == {"unet-s1", "unet-s2", "no-cmd"}
    assert {"name": "after-fix", "why": "started after the fix"}.items() <= next(
        s for s in plan["skipped"] if s["name"] == "after-fix"
    ).items()
    line = next(r["command_line"] for r in plan["runs"] if r["name"] == "unet-s1")
    words = shlex.split(line.split(" -- ")[0].split("&&")[-1])
    assert words[:4] == ["cairn", "run", "--redo-of", a["id"]]
    assert ["--group", "unet"] == words[4:6] and ["--seed", "1"] == words[6:8]
    # the config exactly as it was (its seed key too), and no settings read from the command
    assert "--config" in words and "lr=0.001" in words and "seed=1" in words
    assert "--no-auto-config" in words
    assert line.startswith("cd /work/snow && ") and line.endswith(
        "-- python train.py --lr 0.001 seed=1"
    )
    nocmd = next(r for r in plan["runs"] if r["name"] == "no-cmd")
    assert nocmd["runnable"] is False and nocmd["command_line"].startswith("#")
    assert plan["commands_txt"].count("\n") == 2
    assert "sed -n ${SLURM_ARRAY_TASK_ID}p commands.txt | bash" in plan["sbatch_snippet"]
    assert "--array=1-2" in plan["sbatch_snippet"]
    txt = client.get(f"{P}/runs/rerun-plan", params={"affected_by": f"issue:{n}", "format": "txt"})
    assert txt.text == plan["commands_txt"]
    # a redo after the fix takes a run out of the plan
    _run(client, name="unet-s1-redo", group="unet", rerun_of=a["id"])
    plan = client.get(f"{P}/runs/rerun-plan", params={"affected_by": f"issue:{n}"}).json()
    assert {r["name"] for r in plan["runs"]} == {"unet-s2", "no-cmd"}
    # group + status, and errors
    _run(client, name="crashed", group="unet", status="failed")
    plan = client.get(f"{P}/runs/rerun-plan", params={"group": "unet", "status": "failed"}).json()
    assert [r["name"] for r in plan["runs"]] == ["crashed"]
    assert client.get(f"{P}/runs/rerun-plan").status_code == 422
    assert client.get(f"{P}/runs/rerun-plan", params={"affected_by": "issue:99"}).status_code == 422


def test_get_rerun_mcp_gives_the_plan(client, login, lab):
    from cairn.mcp_server import CairnToolError, run_tool

    login(client, lab["ana"])
    _ds, a, _b, _c, n = _issue_world(client, lab)
    out = run_tool("get_rerun", lab["tok"].token, project="lab", affected_by=f"issue:{n}")
    assert out["total"] == 3 and out["runnable"] == 2
    assert any(r["run"] == f"run:{a['id']}" for r in out["runs"])
    one = run_tool("get_rerun", lab["tok"].token, project="lab", run=a["id"])
    assert one["run"] == f"run:{a['id']}" and "script" in one and one["verdicts"] == []
    with pytest.raises(CairnToolError):
        run_tool("get_rerun", lab["tok"].token, project="lab")


# --------------------------------------------------------------------------- verdicts


def _r(metrics, status="done"):
    return Run(name="x", metrics=metrics, status=status, config={})


def test_reproduction_verdict_tolerance_and_seed_spread():
    v = xp.reproduction_verdict(_r({"rmse": 0.800}), _r({"rmse": 0.805, "other": 1}))
    assert v["verdict"] == "reproduced" and v["details"][0]["ok"] is True
    v = xp.reproduction_verdict(_r({"rmse": 0.81}), _r({"rmse": 0.86}))
    assert v["verdict"] == "differs" and v["text"] == "differs: rmse 0.81 vs 0.86"
    # the seed group's spread widens the tolerance: 2 * 0.03 = 0.06 > 0.05
    v = xp.reproduction_verdict(_r({"rmse": 0.81}), _r({"rmse": 0.86}), seed_std={"rmse": 0.03})
    assert v["verdict"] == "reproduced"
    assert xp.reproduction_verdict(_r({"rmse": 1}), _r({}, "failed"))["verdict"] == "could_not_run"
    assert xp.reproduction_verdict(_r({"a": 1}), _r({"b": 1}))["verdict"] == "not_comparable"


def _checked_result(lab, client, run_ids, title="UNet beats the baseline (rmse 0.81)"):
    r = client.post(
        f"{P}/findings",
        json={"title": title, "status": "draft", "evidence": [f"run:{i}" for i in run_ids]},
    )
    assert r.status_code == 201, r.text
    f = r.json()
    r = lab["vic_c"].patch(
        f"{P}/findings/{f['id']}", json={"status": "checked", "check_note": "ok"}
    )
    assert r.status_code == 200, r.text
    return f


def test_redo_makes_newer_run_available_and_use_the_new_runs(client, login, lab):
    login(client, lab["ana"])
    orig = _run(client, name="unet", metrics={"rmse": 0.81})
    f = _checked_result(lab, client, [orig["id"]])
    assert client.get(f"{P}/findings/{f['id']}").json()["trust"]["state"] == "checked"
    # a running redo does not count yet; a done one does
    redo = _run(client, name="unet-redo", rerun_of=orig["id"], status="running")
    assert client.get(f"{P}/findings/{f['id']}").json()["trust"]["state"] == "checked"
    client.patch(f"{P}/runs/{redo['id']}", json={"status": "done", "metrics": {"rmse": 0.79}})
    trust = client.get(f"{P}/findings/{f['id']}").json()["trust"]
    assert trust["state"] == "needs_check"
    assert trust["reason"] == 'newer run available: "unet-redo" (0.81 → 0.79)'
    ev = client.get(f"{P}/runs/reruns-of-evidence", params={"finding": f["id"]}).json()
    assert ev["newer"][0]["newer"]["id"] == redo["id"] and ev["newer"][0]["after"] == 0.79
    assert ev["evidence_after_swap"] == [f"run:{redo['id']}"]
    # "Use the new runs": one PATCH of the evidence (the existing route)
    r = client.patch(f"{P}/findings/{f['id']}", json={"evidence": ev["evidence_after_swap"]})
    assert r.status_code == 200, r.text
    assert [e["id"] for e in r.json()["evidence"]] == [redo["id"]]
    ev = client.get(f"{P}/runs/reruns-of-evidence", params={"finding": f["id"]}).json()
    assert ev["newer"] == []
    trust = client.get(f"{P}/findings/{f['id']}").json()["trust"]
    assert "newer run" not in (trust.get("reason") or "")  # now: evidence changed, re-check


def test_reproduction_report_trust_and_bell(client, login, lab, db):
    from cairn.mcp_server import run_tool

    login(client, lab["ana"])
    orig = _run(client, name="unet", metrics={"rmse": 0.81})
    f = _checked_result(lab, client, [orig["id"]])
    # Vic reproduces it: "reproduced by Vic" on the chip, a bell item for Ana
    rep = lab["vic_c"].post(f"{P}/runs", json={"name": "vic-rerun", "status": "done",
                                               "metrics": {"rmse": 0.812}}).json()  # fmt: skip
    r = lab["vic_c"].post(f"{P}/runs/{orig['id']}/reproductions", json={"new_run": rep["id"]})
    assert r.status_code == 201, r.text
    assert r.json()["verdict"] == "reproduced"
    trust = client.get(f"{P}/findings/{f['id']}").json()["trust"]
    assert trust["state"] == "checked" and trust["label"] == "Checked by Vic · reproduced by Vic"
    db.rollback()
    bell = db.scalars(select(Notification).where(Notification.user_id == lab["ana"].id)).all()
    assert any(n.event.kind == "run.reproduced" for n in bell)
    page = client.get(f"{P}/runs/{orig['id']}").json()
    assert page["reproductions"][0]["verdict"] == "reproduced"
    assert page["reproductions"][0]["by"]["user"]["name"] == "Vic"
    assert page["reruns"][0]["kind"] == "reproduce"  # report_reproduction linked the rerun
    # an agent (log token) reports a run that differs: "did not reproduce"
    bad = _run(client, name="agent-rerun", metrics={"rmse": 0.90})
    out = run_tool("report_reproduction", lab["log"].token, project="lab", run=orig["id"],
                   new_run=bad["id"])  # fmt: skip
    assert out["verdict"] == "differs" and out["text"] == "differs: rmse 0.81 vs 0.9"
    trust = client.get(f"{P}/findings/{f['id']}").json()["trust"]
    assert trust["state"] == "needs_check" and trust["reason"] == "did not reproduce"


def test_reproducing_run_records_its_verdict_when_it_ends(client, login, lab):
    login(client, lab["ana"])
    orig = _run(client, name="unet", metrics={"rmse": 0.5})
    new = _run(client, name="again", status="running", rerun_of=orig["id"], rerun_kind="reproduce")
    assert client.get(f"{P}/runs/{orig['id']}").json()["reproductions"] == []
    client.patch(f"{P}/runs/{new['id']}", json={"status": "failed"})
    v = client.get(f"{P}/runs/{orig['id']}").json()["reproductions"][0]
    assert v["verdict"] == "could_not_run" and v["new_run_id"] == new["id"]
    # a redo (not a reproduction) records no verdict
    _run(client, name="redo", rerun_of=orig["id"], metrics={"rmse": 0.1})
    assert len(client.get(f"{P}/runs/{orig['id']}").json()["reproductions"]) == 1
