"""Night build item 1: the CLI outbox. When Cairn cannot be reached, `cairn run` keeps the run in
local files; `cairn sync` sends them later, once, with the real times."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from typer.testing import CliRunner

from cairn import cli
from cairn.models.log import Run, Step
from cairn.outbox import Outbox

URL = "http://testserver"


class Net:
    """A switchable network: `down` refuses every call; `fail_on` gives a status for a path."""

    def __init__(self) -> None:
        self.down = False
        self.calls: list[tuple[str, str]] = []
        self.fail_on: dict[tuple[str, str], int] = {}  # (method, path suffix) -> status
        self.down_after: tuple[str, str] | None = None  # go down from this call on


@pytest.fixture
def net(app, tmp_path: Path, monkeypatch) -> Net:
    monkeypatch.setenv("CAIRN_CONFIG", str(tmp_path / "cfg" / "config.toml"))
    monkeypatch.setenv("CAIRN_OUTBOX", str(tmp_path / "outbox"))
    for var in ("CAIRN_URL", "CAIRN_TOKEN", "CAIRN_PROJECT", "CAIRN_OFFLINE", "SLURM_JOB_ID",
                "SLURM_ARRAY_JOB_ID", "CAIRN_GROUP", "VIRTUAL_ENV"):  # fmt: skip
        monkeypatch.delenv(var, raising=False)
    state = Net()
    clients: list[TestClient] = []

    class Client:
        def __init__(self, inner: TestClient) -> None:
            self.inner = inner

        def request(self, method: str, path: str, **kw):
            state.calls.append((method, path))
            if (
                state.down_after
                and method == state.down_after[0]
                and path.endswith(state.down_after[1])
            ):
                state.down = True
            if state.down:
                raise httpx.ConnectError("connection refused")
            for (m, suffix), code in state.fail_on.items():
                if m == method and path.endswith(suffix):
                    return httpx.Response(code, json={"detail": "nope"})
            return self.inner.request(method, path, **kw)

    def factory(base_url: str, headers: dict[str, str]):
        c = TestClient(app, base_url=base_url, headers=headers)
        clients.append(c)
        return Client(c)

    monkeypatch.setattr(cli, "CLIENT_FACTORY", factory)
    yield state
    for c in clients:
        c.close()


def invoke(*args: str, code: int = 0):
    res = CliRunner().invoke(cli.app, list(args))
    assert res.exit_code == code, f"exit {res.exit_code}\n{res.output}\n{res.exception!r}"
    return res


@pytest.fixture
def setup(net, make_user, make_project, make_agent_token, tmp_path, monkeypatch):
    owner = make_user("ada@example.org", "Ada Example")
    project = make_project(owner, slug="demo")
    tok = make_agent_token(owner)
    invoke("login", "--url", URL, "--token", tok.token, "--project", "demo")
    monkeypatch.chdir(tmp_path)
    net.calls.clear()
    return owner, project


def _write_metrics() -> str:
    return (
        "import json, os; p = os.environ.get('CAIRN_METRICS_FILE'); "
        "json.dump({'rmse': 0.81}, open(p, 'w')) if p else None; print('hello')"
    )


def _runs(db, project) -> list[Run]:
    db.rollback()  # end the read transaction: see what the app wrote since
    return list(db.scalars(select(Run).where(Run.project_id == project.id)))


def test_offline_run_makes_no_call_then_sync_makes_one_run(net, setup, db, tmp_path):
    _owner, project = setup
    net.down = True
    res = invoke("run", "--title", "t", "--", sys.executable, "-c", _write_metrics())
    assert "Cairn not reachable: run saved locally" in res.output
    assert "cairn sync" in res.output
    # (1) no successful server call; records in the outbox
    assert not _runs(db, project)
    box = Outbox("demo", tmp_path / "outbox")
    n = box.count()
    assert n >= 4  # run create, step start, step finish, run finish, metrics
    files = sorted((tmp_path / "outbox" / "demo").glob("*.json"))
    first = json.loads(files[0].read_text())
    assert first["path"].endswith("/runs") and first["json"]["client_key"]
    token = cli.load_config()["token"]
    assert not any(token in f.read_text() for f in files)  # records never hold the token
    started = first["json"]["started_at"]
    # (2) sync makes exactly one run, done, with metrics and the original start time
    net.down = False
    net.calls.clear()
    res = invoke("sync")
    assert "Sent" in res.output and "nothing waits" in res.output
    runs = _runs(db, project)
    assert len(runs) == 1
    run = runs[0]
    assert run.status == "done" and run.metrics == {"rmse": 0.81}
    assert run.started_at.replace(tzinfo=UTC) == datetime.fromisoformat(started)
    assert run.ended_at is not None
    steps = list(db.scalars(select(Step).where(Step.project_id == project.id)))
    assert len(steps) == 1 and steps[0].run_id == run.id and steps[0].status == "done"
    assert box.count() == 0
    # (3) a second sync makes nothing
    net.calls.clear()
    res = invoke("sync")
    assert "Nothing waits" in res.output
    assert len(_runs(db, project)) == 1
    assert not [c for c in net.calls if c[0] != "GET"]


def test_offline_env_forces_outbox_without_network(net, setup, db, monkeypatch):
    _owner, project = setup
    monkeypatch.setenv("CAIRN_OFFLINE", "1")
    res = invoke("run", "--", sys.executable, "-c", "print(1)")
    assert "saved locally" in res.output
    assert net.calls == []  # no network try at all
    assert not _runs(db, project)


def test_run_offline_flag_keeps_exit_code(net, setup, db):
    _owner, project = setup
    res = invoke("run", "--offline", "--", sys.executable, "-c", "import sys; sys.exit(3)", code=3)
    assert "saved locally" in res.output
    assert net.calls == []  # no network try at all
    # a second offline run with records waiting: still no quiet sync, no call
    invoke("run", "--offline", "--", sys.executable, "-c", "print(1)")
    assert net.calls == []
    invoke("sync")
    runs = _runs(db, project)
    assert sorted(r.status for r in runs) == ["done", "failed"]


def test_server_down_after_start_queues_only_the_finish(net, setup, db, tmp_path):
    _owner, project = setup
    # the run and the step start reach Cairn; then the server goes away
    net.down_after = ("POST", "/finish")
    invoke("run", "--title", "mid", "--", sys.executable, "-c", _write_metrics())
    runs = _runs(db, project)
    assert len(runs) == 1 and runs[0].status == "running"
    box = Outbox("demo", tmp_path / "outbox")
    recs = box.pending()
    assert recs and not any(r.path.endswith("/runs") and r.method == "POST" for r in recs)
    assert all(runs[0].id in r.path or "/steps/" in r.path for r in recs)
    net.down, net.down_after = False, None
    invoke("sync")
    runs = _runs(db, project)
    assert len(runs) == 1  # the same run was patched
    assert runs[0].status == "done" and runs[0].metrics == {"rmse": 0.81}
    assert box.count() == 0


def test_validation_error_stops_the_replay_and_keeps_the_file(net, setup, db, tmp_path):
    _owner, project = setup
    net.down = True
    invoke("run", "--", sys.executable, "-c", "print(1)")
    box = Outbox("demo", tmp_path / "outbox")
    before = box.count()
    net.down = False
    net.fail_on[("POST", "/runs")] = 422
    res = invoke("sync", code=1)
    assert "Stopped at POST" in res.output and "422" in res.output
    assert box.count() == before  # nothing was sent after the failing create
    assert not _runs(db, project)
    net.fail_on.clear()
    invoke("sync")
    assert len(_runs(db, project)) == 1 and box.count() == 0


def test_503_on_create_is_queued(net, setup, db, tmp_path):
    _owner, project = setup
    net.fail_on[("POST", "/runs")] = 503
    res = invoke("run", "--", sys.executable, "-c", "print(1)")
    assert "saved locally" in res.output
    net.fail_on.clear()
    invoke("sync")
    assert len(_runs(db, project)) == 1


def test_duplicate_replay_is_not_a_double(net, setup, db, tmp_path):
    """A record whose create already arrived (the answer was lost) makes no second run."""
    _owner, project = setup
    net.down = True
    invoke("run", "--", sys.executable, "-c", "print(1)")
    box = Outbox("demo", tmp_path / "outbox")
    first = box.pending()[0]
    # the create arrived, but the answer was lost: send it by hand with its client key
    net.down = False
    cfg = cli.load_config()
    api = cli.Api(URL, cfg["token"])
    api.send_record(first, first.data["json"], None)
    assert len(_runs(db, project)) == 1
    invoke("sync")
    assert len(_runs(db, project)) == 1 and box.count() == 0


def test_quiet_sync_before_another_command(net, setup, db, tmp_path):
    _owner, project = setup
    net.down = True
    invoke("run", "--", sys.executable, "-c", "print(1)")
    net.down = False
    res = invoke("doing")
    assert "from the local outbox" in res.output
    assert len(_runs(db, project)) == 1
    assert Outbox("demo", tmp_path / "outbox").count() == 0


def test_status_dry_run_and_doing_line(net, setup, db, tmp_path):
    _owner, project = setup
    net.down = True
    invoke("run", "--", sys.executable, "-c", "print(1)")
    res = invoke("sync", "--status")
    assert "demo:" in res.output and "record(s)" in res.output
    res = invoke("doing", code=1)  # the read fails while down, but the line shows first
    assert "records waiting in the local outbox" in res.output
    net.down = False
    res = invoke("sync", "--dry-run")
    assert "would send POST" in res.output
    assert not _runs(db, project)
    assert Outbox("demo", tmp_path / "outbox").count() >= 4


def test_records_for_another_server_are_left_alone(net, setup, db, tmp_path):
    _owner, project = setup
    box = Outbox("demo", tmp_path / "outbox")
    box.add("POST", "/api/projects/demo/steps", {"title": "x", "client_key": "k1"},
            server="https://other.example.org")  # fmt: skip
    res = invoke("sync")
    assert "made for another server" in res.output
    assert box.count() == 1


def test_heartbeats_and_reads_are_not_queued(net, setup, tmp_path):
    cfg = cli.load_config()
    api = cli.Api(URL, cfg["token"])
    net.down = True
    with pytest.raises(cli.CliError):
        api.request("PATCH", "/api/projects/demo/runs/abc", json={"heartbeat": True})
    with pytest.raises(cli.CliError):
        api.get("/api/projects/demo/runs")
    assert Outbox("demo", tmp_path / "outbox").count() == 0


def test_note_and_result_wait_offline(net, setup, db, tmp_path):
    _owner, project = setup
    net.down = True
    res = invoke("note", "Cleaned the masks\nclip at 0")
    assert "saved locally" in res.output
    net.down = False
    invoke("sync")
    db.rollback()
    steps = list(db.scalars(select(Step).where(Step.project_id == project.id)))
    assert [s.title for s in steps] == ["Cleaned the masks"]


def test_late_sync_is_not_lost(net, setup, db, tmp_path, monkeypatch):
    """A run synced a day later keeps its real end, and its last sign of life is the end."""
    _owner, project = setup
    net.down = True
    invoke("run", "--", sys.executable, "-c", "print(1)")
    box = Outbox("demo", tmp_path / "outbox")
    patch = next(r for r in box.pending() if r.method == "PATCH")
    assert patch.data["json"]["ended_at"] == patch.data["json"]["heartbeat_at"]
    net.down = False
    invoke("sync")
    (run,) = _runs(db, project)
    assert run.status == "done"
    assert datetime.now(UTC) - run.ended_at.replace(tzinfo=UTC) < timedelta(minutes=5)


def test_skip_failed_moves_refused_records_aside(net, setup, db, tmp_path):
    _owner, project = setup
    net.down = True
    invoke("run", "--", sys.executable, "-c", "print(1)")
    invoke("note", "a note that is fine")
    box = Outbox("demo", tmp_path / "outbox")
    n = box.count()
    net.down = False
    net.fail_on[("POST", "/runs")] = 422
    res = invoke("sync", "--skip-failed")
    assert "refused (moved to" in res.output
    failed = list((box.dir / "failed").glob("*.json"))
    # the run create and everything that needs its id are aside; the note was sent
    assert box.count() == 0 and len(failed) == n - 1
    assert json.loads(failed[0].read_text())["failed"]
    db.rollback()
    assert [s.title for s in db.scalars(select(Step).where(Step.project_id == project.id))] == [
        "a note that is fine"
    ]
