# ruff: noqa: F811 - pytest fixtures imported from other test modules
"""Review fixes (round 3), the outbox side:

- a record keeps who wrote it (a token fingerprint, never the token): only that token sends it,
  so an agent's record is never sent as its person (and the reverse);
- a NaN / Infinity value never blocks the outbox;
- the local -> server id pairs of two replays at once are never lost (no "needs local:X"
  forever).
"""

from __future__ import annotations

import json
import math
import sys
from typing import Any

from sqlalchemy import select

from cairn import cli
from cairn.models.log import Step
from cairn.outbox import Outbox, new_local_id, token_who
from test_cli_outbox import URL, invoke, net, setup  # noqa: E402, F401


def _steps(db, project) -> list[Step]:
    db.rollback()
    return list(db.scalars(select(Step).where(Step.project_id == project.id)))


# --------------------------------------------------------------------------- who


def test_agent_record_is_never_sent_with_the_persons_token(
    net, setup, db, tmp_path, monkeypatch, make_agent_token
):
    owner, project = setup
    other = make_agent_token(owner, agent_name="night-agent").token
    net.down = True
    monkeypatch.setenv("CAIRN_TOKEN", other)
    invoke("note", "written by the night agent")
    box = Outbox("demo", tmp_path / "outbox")
    (rec,) = box.pending()
    assert rec.data["who"] == token_who(other) and other not in rec.file.read_text()
    # the login token (another agent here) runs a command: its quiet sync leaves it alone
    monkeypatch.delenv("CAIRN_TOKEN")
    net.down = False
    invoke("sync", "--status")
    assert box.count() == 1 and not _steps(db, project)
    res = invoke("sync")
    assert "written with a token this machine does not have" in res.output
    assert box.count() == 1 and not _steps(db, project)
    # with its own token it goes, as that agent
    monkeypatch.setenv("CAIRN_TOKEN", other)
    invoke("sync")
    (step,) = _steps(db, project)
    assert step.title == "written by the night agent"
    from cairn.models.core import Agent

    assert db.get(Agent, step.created_by_agent_id).name == "night-agent"


def test_sync_as_me_sends_records_of_a_lost_token(net, setup, db, tmp_path, monkeypatch,
                                                  make_agent_token):  # fmt: skip
    owner, project = setup
    gone = make_agent_token(owner, agent_name="gone").token
    net.down = True
    monkeypatch.setenv("CAIRN_TOKEN", gone)
    invoke("note", "an old note")
    monkeypatch.delenv("CAIRN_TOKEN")
    net.down = False
    invoke("sync", "--as-me")
    assert [s.title for s in _steps(db, project)] == ["an old note"]


def test_replay_skips_records_of_another_who(tmp_path):
    box = Outbox("demo", tmp_path)
    box.add("POST", "/api/projects/demo/steps", {"title": "a"}, "k1", server=URL, who="agent")
    box.add("POST", "/api/projects/demo/steps", {"title": "b"}, "k2", server=URL, who="person")
    box.add("POST", "/api/projects/demo/steps", {"title": "c"}, "k3", server=URL)  # older record
    sent: list[str] = []
    res = box.replay(lambda r, body, up: sent.append(body["title"]), server=URL, who="person")
    assert sorted(sent) == ["b", "c"] and res.other_who == 1 and box.count() == 1


# --------------------------------------------------------------------------- NaN


def _strict(text: str) -> Any:
    def bad(x: str) -> Any:
        raise ValueError(f"not JSON: {x}")

    return json.loads(text, parse_constant=bad)


def test_nan_record_is_valid_json_and_is_sent(net, setup, db, tmp_path):
    box = Outbox("demo", tmp_path / "outbox")
    box.add("POST", "/api/projects/demo/steps",
            {"title": "diverged", "metrics": {"loss": math.nan, "x": [math.inf, -math.inf]}},
            "k-nan", server=URL)  # fmt: skip
    (rec,) = box.pending()
    body = _strict(rec.file.read_text())["json"]
    assert body["metrics"] == {"loss": "nan", "x": ["inf", "-inf"]}
    res = invoke("sync")
    assert "Sent 1" in res.output and box.count() == 0


def test_nan_in_an_old_record_does_not_block_the_outbox(net, setup, db, tmp_path):
    """A record written before the fix (raw NaN in the file) is sent with the NaN as text."""
    _owner, project = setup
    box = Outbox("demo", tmp_path / "outbox")
    box.add("POST", "/api/projects/demo/steps", {"title": "old"}, "k-old", server=URL)
    (rec,) = box.pending()
    data = json.loads(rec.file.read_text())
    data["json"]["outcome_metrics"] = float("nan")
    rec.file.write_text(json.dumps(data))  # json.dumps writes NaN
    invoke("note", "after it")
    res = invoke("sync")
    assert box.count() == 0, res.output
    assert {s.title for s in _steps(db, project)} == {"old", "after it"}


def test_api_request_with_nan_does_not_raise(net, setup, db, tmp_path):
    _owner, project = setup
    api = cli.Api(URL, cli.load_config()["token"])
    out = api.post("/api/projects/demo/steps", json={"title": "x", "env": {"clip": math.inf}})
    assert out["id"] and box_empty(tmp_path)
    net.down = True
    out = api.post("/api/projects/demo/steps", json={"title": "y", "env": {"clip": math.nan}})
    assert out["queued"]
    (rec,) = Outbox("demo", tmp_path / "outbox").pending()
    _strict(rec.file.read_text())


def box_empty(tmp_path) -> bool:
    return Outbox("demo", tmp_path / "outbox").count() == 0


# --------------------------------------------------------------------------- ids


def test_two_replays_at_once_never_lose_an_id_pair(tmp_path):
    """Replay B starts with only create Y. While B sends it, the job queues create X and
    replay A (another node, no flock) sends X and saves its pair. Then B saves its own pair:
    A's pair must survive, so the later PATCH of X is sent (not "needs local:X" for ever)."""
    root = tmp_path / "box"
    a, b = Outbox("demo", root), Outbox("demo", root)
    P = "/api/projects/demo"
    X, Y = new_local_id(), new_local_id()
    b.add("POST", f"{P}/runs", {"name": "y"}, "ky", server=URL, local_id=Y)
    inner_done = {"v": False}

    def answer(rec):
        return {"id": "srv-" + rec.data["local_id"].split(":")[1]}

    def send_b(rec, body, up):
        if not inner_done["v"]:
            inner_done["v"] = True
            a.add("POST", f"{P}/runs", {"name": "x"}, "kx", server=URL, local_id=X)
            a.replay(lambda r, _b, _u: answer(r), server=URL)  # another process, meanwhile
        return answer(rec)

    res_b = b.replay(send_b, server=URL)
    assert res_b.error is None
    # now the job queues the finish of X and of Y with the placeholders
    a.add("PATCH", f"{P}/runs/{X}", {"status": "done"}, None, server=URL)
    a.add("PATCH", f"{P}/runs/{Y}", {"status": "done"}, None, server=URL)
    paths: list[str] = []
    res = Outbox("demo", root).replay(lambda r, body, up: paths.append(r.path), server=URL)
    assert res.error is None, res.error
    sx, sy = "srv-" + X.split(":")[1], "srv-" + Y.split(":")[1]
    assert sorted(paths) == sorted([f"{P}/runs/{sx}", f"{P}/runs/{sy}"])


def test_replay_reads_ids_saved_by_another_process_before_giving_up(tmp_path):
    root = tmp_path / "box"
    box = Outbox("demo", root)
    P = "/api/projects/demo"
    Z = new_local_id()
    box.add("PATCH", f"{P}/runs/{Z}", {"status": "done"}, None, server=URL)
    paths: list[str] = []

    def send(rec, body, up):
        paths.append(rec.path)

    # the replay began (ids read), then another process sends the create of Z and saves it
    real_ids = box.ids
    calls = {"n": 0}

    def ids_then_other():
        calls["n"] += 1
        if calls["n"] == 1:
            out = real_ids()
            Outbox("demo", root)._save_id(Z, "srv-Z9")
            return out
        return real_ids()

    box.ids = ids_then_other  # type: ignore[method-assign]
    res = box.replay(send, server=URL)
    assert res.error is None and paths == [f"{P}/runs/srv-Z9"]


def test_offline_run_then_sync_still_works(net, setup, db, tmp_path):
    _owner, project = setup
    net.down = True
    invoke("run", "--", sys.executable, "-c", "print(1)")
    net.down = False
    invoke("sync")
    assert Outbox("demo", tmp_path / "outbox").count() == 0
    assert (tmp_path / "outbox" / "demo" / "ids.d").is_dir()
