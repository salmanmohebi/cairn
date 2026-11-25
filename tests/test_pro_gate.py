"""Pro round, gate: the parts that tie the five lanes together.

- MCP register_run / start_step pin the data version and answer `same_runs`; register_run takes
  patch / output_tail / end_reason; get_entity and register_run carry the trust chip.
- MCP share_result: outcome, a claim without evidence stays a draft, a new result cannot start
  as checked.
- MCP update_task(state=...) (also for log tokens) and create_meeting_notes(follow_up_of=...).
- An agent's paper is looked up before the write gate; the tool records the verdict.
- briefing: running runs, data-changed runs, trust, what waits for the person, the last meeting
  and answered questions.
- Home "Doing now": a run with no sign of life says "lost"; agent sessions link to their card.
- Trust: a run whose input data changed since a check says "Needs a new check: data changed".
- CLI twins: `cairn doing`, `cairn missing`, `cairn result review`, one session header.
- redact: a run's output tail and patch are hidden from outsiders.
- Alembic: the pro migrations are one chain after 0012.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from typer.testing import CliRunner

from cairn import cli
from cairn.db import utcnow
from cairn.mcp_server import _PAPER_LOOKUP, CairnToolError, run_tool
from cairn.models.log import Run

P = "/api/projects/lab"
CODE = {"repo": "https://github.com/example/lab", "commit": "a" * 40, "dirty": False}


@pytest.fixture
def lab(db, new_client, make_user, make_project, add_member, login, make_agent_token):  # noqa: ANN001
    lena = make_user("lena@example.org", "Lena Novak")
    tom = make_user("tom@example.org", "Tom Berger")
    p = make_project(lena, slug="lab", name="Lab")
    add_member(p, tom, "editor")
    full = make_agent_token(lena, ("read", "write"))
    log = make_agent_token(lena, ("read", "log"), agent_name="lena-log")
    lc = login(new_client(), lena)
    ds = lc.post(f"{P}/datasets", json={"name": "Tiles", "slug": "tiles", "version": "v1"}).json()
    return {
        "p": p,
        "lena": lc,
        "tom": login(new_client(), tom),
        "full": full.token,
        "log": log.token,
        "log_agent": log.agent_id,
        "ds": ds,
    }


# --------------------------------------------------------------------------- MCP runs


def test_register_run_pins_data_and_warns_about_the_same_run(lab) -> None:  # noqa: ANN001
    args = dict(
        project="lab",
        intent="Baseline",
        config={"lr": 0.001},
        status="done",
        inputs=["dataset:tiles"],
        code=CODE,
    )
    first = run_tool("register_run", lab["full"], name="unet-a", **args)
    assert first["created"] and "same_runs" not in first
    assert first["trust"]["state"] == "agent"
    run = lab["lena"].get(f"{P}/runs/{first['id']}").json()
    assert run["data_used"] and run["data_used"][0]["version"] == "v1"
    second = run_tool(
        "register_run",
        lab["full"],
        name="unet-b",
        patch="diff --git a/x b/x\n+token = 'hf_" + "c" * 30 + "'\n",
        output_tail="epoch 1\nepoch 2\n",
        end_reason="killed (time limit or preempted)",
        **args,
    )
    assert second["same_runs"] and first["id"] in second["same_runs"][0]
    assert "Check it before you spend compute" in second["warning"]
    detail = lab["lena"].get(f"{P}/runs/{second['id']}").json()
    assert detail["end_reason"] == "killed (time limit or preempted)"
    assert detail["output_tail"] == "epoch 1\nepoch 2"
    assert detail["patch_bytes"] > 0
    patch = lab["lena"].get(f"{P}/runs/{second['id']}/patch").text
    assert "hf_" + "c" * 30 not in patch  # secrets are masked
    ent = run_tool("get_entity", lab["full"], project="lab", ref=f"run:{second['id']}")
    assert ent["trust"]["state"] in ("agent", "unchecked")


def test_start_step_pins_inputs_and_answers_same_runs(lab) -> None:  # noqa: ANN001
    run = run_tool(
        "register_run",
        lab["full"],
        project="lab",
        name="unet-a",
        intent="Baseline",
        status="done",
        inputs=["dataset:tiles"],
        code=CODE,
    )
    lab["lena"].post(
        f"{P}/steps",
        json={
            "title": "Train",
            "why": "Baseline",
            "command": "python train.py",
            "git_commit": CODE["commit"],
            "run_id": run["id"],
            "inputs": [{"type": "dataset", "id": lab["ds"]["id"]}],
        },
    )
    out = run_tool(
        "start_step",
        lab["full"],
        project="lab",
        title="Train again",
        why="Check",
        command="python train.py",
        git_commit=CODE["commit"],
        inputs=["dataset:tiles"],
    )
    step = lab["lena"].get(f"{P}/steps/{out['id']}").json()
    assert step["data_used"] and step["data_used"][0]["version"] == "v1"
    assert out.get("same_runs"), out


# --------------------------------------------------------------------------- MCP results


def test_share_result_outcome_and_draft_without_evidence(lab) -> None:  # noqa: ANN001
    run = run_tool("register_run", lab["full"], project="lab", name="r", intent="x", status="done")
    out = run_tool(
        "share_result",
        lab["full"],
        project="lab",
        title="A deeper UNet did not help",
        status="published",
        outcome="negative",
        evidence=[f"run:{run['id']}"],
    )
    f = lab["lena"].get(f"{P}/findings/{out['id']}").json()
    assert f["status"] == "published" and f["outcome"] == "negative"
    assert out["trust"]["state"] == "agent"
    bare = run_tool(
        "share_result", lab["full"], project="lab", title="No evidence", status="published"
    )
    assert lab["lena"].get(f"{P}/findings/{bare['id']}").json()["status"] == "draft"
    assert "stays a draft" in bare["warning"]
    with pytest.raises(CairnToolError, match="cannot start as checked"):
        run_tool("share_result", lab["full"], project="lab", title="Checked?", status="checked")


def test_trust_says_data_changed_after_a_check(lab) -> None:  # noqa: ANN001
    c = lab["lena"]
    run = c.post(
        f"{P}/runs",
        json={
            "name": "unet",
            "intent": "x",
            "status": "done",
            "metrics": {"rmse": 0.2},
            "inputs": [{"type": "dataset", "id": lab["ds"]["id"]}],
        },
    ).json()
    f = c.post(
        f"{P}/findings",
        json={
            "title": "The model works",
            "status": "published",
            "evidence": [{"type": "run", "id": run["id"]}],
        },
    ).json()
    r = lab["tom"].patch(f"{P}/findings/{f['id']}", json={"status": "checked", "check_note": "ok"})
    assert r.status_code == 200, r.text
    assert c.get(f"{P}/findings/{f['id']}").json()["trust"]["state"] == "checked"
    c.patch(f"{P}/datasets/tiles", json={"version": "v2"})
    chip = c.get(f"{P}/findings/{f['id']}").json()["trust"]
    assert chip["state"] == "needs_check" and chip["label"] == "Needs a new check: data changed"
    runs = c.get(f"{P}/runs").json()["items"]
    assert runs[0]["trust"]["label"] == "Needs a new check: data changed"


# --------------------------------------------------------------------------- MCP tasks, meetings


def test_update_task_state_for_a_log_token(lab) -> None:  # noqa: ANN001
    t = (
        lab["lena"]
        .post(
            f"{P}/tasks",
            json={
                "title": "Check the tiles",
                "status": "doing",
                "assignee_agent_id": lab["log_agent"],
            },
        )
        .json()
    )
    out = run_tool(
        "update_task",
        lab["log"],
        project="lab",
        task=str(t["number"]),
        state="waiting",
        state_note="Which threshold?",
    )
    assert out["state"] == "waiting" and out["state_label"]
    doing = lab["lena"].get(f"{P}/doing").json()
    assert doing["task_states"][t["id"]]["state"] == "waiting"


def test_create_meeting_notes_follow_up(lab) -> None:  # noqa: ANN001
    c = lab["lena"]
    m = c.post(
        f"{P}/meetings",
        json={"title": "Sync", "notes": "## Action items\n\n- [ ] Lena: fix the loader\n"},
    ).json()
    c.post(f"{P}/meetings/{m['id']}/extract")
    out = run_tool(
        "create_meeting_notes",
        lab["full"],
        project="lab",
        title="Sync",
        notes="",
        follow_up_of="last",
    )
    assert out["follow_up_of"] == f"meeting:{m['id']}"
    assert out["open_from_last_time"] == ["task:1"]
    new = c.get(f"{P}/meetings/{out['id']}").json()
    assert "Open from last time" in new["notes"]
    with pytest.raises(CairnToolError, match="No meeting"):
        run_tool(
            "create_meeting_notes",
            lab["full"],
            project="lab",
            title="Other",
            notes="x",
            follow_up_of="no-such-meeting",
        )


def test_agent_paper_lookup_is_recorded(lab) -> None:  # noqa: ANN001
    token = _PAPER_LOOKUP.set(
        {"found": False, "source": "", "matched_title": "", "error": "Not found."}
    )
    try:
        out = run_tool("add_paper", lab["full"], project="lab", title="A paper that does not exist")
    finally:
        _PAPER_LOOKUP.reset(token)
    assert out["lookup"] == "not_found" and out["note"] == "Not found: a person must confirm"
    states = lab["lena"].get(f"{P}/papers/lookup-states", params={"ids": out["id"]}).json()
    assert states[out["id"]] == "not_found"
    # without a pre-made lookup (scripts, tests) the tool does no network call and no record
    plain = run_tool("add_paper", lab["full"], project="lab", title="Another paper")
    assert "lookup" not in plain


# --------------------------------------------------------------------------- briefing, Home


def test_briefing_has_the_pro_parts(lab, db) -> None:  # noqa: ANN001
    c = lab["lena"]
    run_tool(
        "register_run",
        lab["full"],
        project="lab",
        name="long",
        intent="x",
        status="running",
        inputs=["dataset:tiles"],
    )
    done = c.post(
        f"{P}/runs",
        json={
            "name": "eval",
            "intent": "x",
            "status": "done",
            "inputs": [{"type": "dataset", "id": lab["ds"]["id"]}],
        },
    ).json()
    c.patch(f"{P}/datasets/tiles", json={"version": "v2"})
    run_tool(
        "record_decision",
        lab["full"],
        project="lab",
        title="Drop 2015",
        decision="Train on 2016-2020.",
        status="proposed",
    )
    m = c.post(
        f"{P}/meetings", json={"title": "Sync", "notes": "## Action items\n\n- [ ] Lena: fix it\n"}
    ).json()
    c.post(f"{P}/meetings/{m['id']}/extract")
    out = run_tool("briefing", lab["full"], project="lab")
    assert out["running_runs"][0]["title"] == "long" and out["running_runs"][0]["yours"]
    assert any(r["ref"] == f"run:{done['id']}" for r in out["data_changed_runs"])
    assert out["last_meeting"]["open_from_last_time"] == ["task:1"]
    # Lena (the agent's person) has the proposal waiting; the agent sees it as a count
    assert out["waiting_for_your_person"] >= 1
    # the doc says what to do with runs
    assert "compare_runs" in out["runs_hint"]


def test_doing_now_lost_run_and_session_rows(lab, db) -> None:  # noqa: ANN001
    out = (
        lab["lena"]
        .post(f"{P}/runs", json={"name": "stuck", "intent": "x", "status": "running"})
        .json()
    )
    old = utcnow() - timedelta(hours=60)
    db.execute(
        update(Run)
        .where(Run.id == out["id"])
        .values(updated_at=old, started_at=old, created_at=old)
    )
    db.commit()
    rows = lab["lena"].get(f"{P}/doing").json()["items"]
    stuck = [r for r in rows if r["id"] == out["id"]]
    assert stuck and stuck[0]["state"] == "lost"
    # the agent's work session shows once, linked to its card on the Agents page
    run_tool("log_step", lab["full"], project="lab", title="Look at tiles", why="Check them")
    rows = lab["lena"].get(f"{P}/doing").json()["items"]
    sessions = [r for r in rows if r["kind"] == "session"]
    assert sessions and sessions[0]["url"].startswith("/p/lab/agents?session=")
    assert sessions[0]["who"]["agent"]["name"] == "claude-code"


# --------------------------------------------------------------------------- CLI twins


@pytest.fixture
def runner(app, tmp_path: Path, monkeypatch) -> CliRunner:
    monkeypatch.setenv("CAIRN_CONFIG", str(tmp_path / "cfg" / "config.toml"))
    for var in ("CAIRN_URL", "CAIRN_TOKEN", "CAIRN_PROJECT", "VIRTUAL_ENV"):
        monkeypatch.delenv(var, raising=False)
    seen: list[dict[str, str]] = []

    def factory(base_url: str, headers: dict[str, str]) -> TestClient:
        seen.append(dict(headers))
        return TestClient(app, base_url=base_url, headers=headers)

    monkeypatch.setattr(cli, "CLIENT_FACTORY", factory)
    r = CliRunner()
    r.seen = seen  # type: ignore[attr-defined]
    return r


def _cli(runner: CliRunner, *args: str) -> str:
    res = runner.invoke(cli.app, list(args))
    assert res.exit_code == 0, f"{res.output}\n{res.exception!r}"
    return res.output


def test_cli_doing_missing_and_result_review(lab, runner) -> None:  # noqa: ANN001
    _cli(runner, "login", "--url", "http://testserver", "--token", lab["full"], "--project", "lab")
    assert all(h.get("X-Cairn-Session", "").startswith("cli-") for h in runner.seen)
    assert len({h["X-Cairn-Session"] for h in runner.seen}) == 1
    out = _cli(runner, "doing")
    assert "Nothing is going on" in out
    run_tool("start_step", lab["full"], project="lab", title="Re-cut tiles", why="Fix #1")
    out = _cli(runner, "doing")
    assert "claude-code (for Lena Novak) · Re-cut tiles" in out
    run = lab["lena"].post(f"{P}/runs", json={"name": "r", "intent": "x", "status": "done"}).json()
    out = _cli(runner, "missing", f"run:{run['id']}")
    assert f"run:{run['id']}: Missing:" in out
    f = (
        lab["lena"]
        .post(
            f"{P}/findings",
            json={
                "title": "It works",
                "status": "published",
                "evidence": [{"type": "run", "id": run["id"]}],
            },
        )
        .json()
    )
    out = _cli(runner, "result", "review", f["id"])
    assert "Trust: Not checked" in out


# --------------------------------------------------------------------------- redact, alembic


def test_outsiders_never_see_output_or_patch() -> None:
    from cairn.redact import redact
    from cairn.schemas.log import RunOut

    fields = {k: None for k in RunOut.model_fields}
    fields.update(output_tail="/home/lena/secret", patch="diff")
    obj = type("R", (), fields)()
    redact(obj, "run")
    assert obj.output_tail == "" and obj.patch == ""


def test_pro_migrations_are_one_chain() -> None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    root = Path(__file__).resolve().parents[1]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    script = ScriptDirectory.from_config(cfg)
    assert script.get_heads() == ["night_b9_reruns"]
    chain = []
    rev = script.get_revision("night_b9_reruns")
    while rev is not None and rev.revision != "0012":
        chain.append(rev.revision)
        rev = script.get_revision(rev.down_revision)
    assert chain == [
        "night_b9_reruns",
        "night_b8_run_files",
        "night_b3_run_source",
        "conn_A_stance",
        "pro_lane5",
        "pro_lane4",
        "pro_lane3",
        "pro_lane2_trust",
        "pro_lane1_experiments",
    ]


def test_late_columns_stamp_a_create_all_database(tmp_path) -> None:  # noqa: ANN001
    """A database made by create_all before the pro round lacks the new columns: the app stamps
    0012 and the migrations add them (nothing is lost)."""
    import sqlalchemy as sa

    from cairn.app import _lacks_late_columns

    eng = sa.create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with eng.begin() as con:
        con.execute(sa.text("CREATE TABLE projects (id TEXT)"))
        con.execute(sa.text("CREATE TABLE runs (id TEXT, name TEXT)"))
    assert _lacks_late_columns(eng) == "0012"
    _ = select  # keep the import list honest
