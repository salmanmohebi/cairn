"""cairn-client against a real Cairn server: online runs, failures, client keys, the offline
outbox and `cairn sync` (the real CLI), Cairn going down in the middle of a run."""

from __future__ import annotations

import json
import platform
from pathlib import Path

import pytest
from conftest import PNG, cairn_cli, git

import cairn_client as cairn
from cairn_client import _outbox


def _run(person, slug: str, rid: str) -> dict:
    return person.get(f"/api/projects/{slug}/runs/{rid}")


def _only_run(person, slug: str) -> dict:
    runs = person.get(f"/api/projects/{slug}/runs")["items"]
    assert len(runs) == 1, runs
    return _run(person, slug, runs[0]["id"])


def test_online_run_records_code_settings_metrics_files(logged_in, person, repo: Path):
    slug = logged_in["project"]
    (repo / "train.py").write_text("lr = 0.2\n")  # an uncommitted change
    commit = git(repo, "rev-parse", "HEAD")
    (repo / "fig.png").write_bytes(PNG)
    with cairn.run(
        name="baseline",
        group="sweep-1",
        config={"lr": 0.2, "model": "unet"},
        seed=3,
        why="check the new loss",
    ) as r:
        assert cairn.current() is r
        assert r.url and r.url.endswith(f"/p/{slug}/runs/{r.id}")
        r.log(rmse=0.12)
        r.log({"val/rmse": 0.2}, rmse=0.11)  # a later value wins
        assert r.save("fig.png") == 1
        r.note("RMSE 0.11, better than before")
    assert cairn.current() is None
    run = _run(person, slug, r.id)
    assert run["status"] == "done"
    assert run["name"] == "baseline" and run["group"] == "sweep-1"
    assert run["intent"] == "check the new loss"
    assert run["config"] == {"lr": 0.2, "model": "unet"}
    assert run["seed"] == 3
    assert run["metrics"] == {"rmse": 0.11, "val/rmse": 0.2}
    assert run["code"]["commit"] == commit
    assert run["code"]["branch"] == "main"
    assert run["code"]["dirty"] is True and run["code"]["diff_sha256"]
    assert run["patch_bytes"] > 0
    assert run["environment"]["python"] == platform.python_version()
    assert run["environment"]["host"]
    assert run["compute"]["wall_s"] >= 0
    assert run["ended_at"] and run["end_reason"] == ""
    assert run["client_key"].startswith("nb:")
    assert [f["name"] for f in run["files"]] == ["fig.png"]
    assert len(run["steps"]) == 1
    step = run["steps"][0]
    assert step["status"] == "done" and step["exit_code"] == 0
    assert step["outcome"] == "RMSE 0.11, better than before"
    assert step["git_commit"] == commit
    patch = person.api.get(f"/api/projects/{slug}/runs/{r.id}/patch")
    assert "lr = 0.2" in patch.text


def test_exception_fails_the_run_and_goes_on(logged_in, person):
    slug = logged_in["project"]
    with pytest.raises(ValueError, match="bad batch"), cairn.run(name="crash") as r:
        r.log(loss=1.5)
        raise ValueError("bad batch")
    run = _run(person, slug, r.id)
    assert run["status"] == "failed"
    assert run["end_reason"] == "ValueError: bad batch"
    assert run["metrics"] == {"loss": 1.5}  # metrics logged before the crash are kept
    assert run["steps"][0]["status"] == "failed"
    assert run["steps"][0]["exit_code"] == 1


def test_fail_with_reason(logged_in, person):
    slug = logged_in["project"]
    with cairn.run(name="diverges") as r:
        r.fail("loss diverged")
        r.log(loss=float("nan"))  # after the end: sent at once, NaN as text
    run = _run(person, slug, r.id)
    assert run["status"] == "failed" and run["end_reason"] == "loss diverged"
    assert run["metrics"] == {"loss": "nan"}
    assert "loss diverged" in run["steps"][0]["outcome"]


def test_start_and_finish_without_with(logged_in, person):
    slug = logged_in["project"]
    r = cairn.start(name="manual", heartbeat_s=0.2)
    import time

    time.sleep(0.6)  # a few heartbeats
    r.finish()
    r.finish("failed")  # a second call does nothing
    run = _run(person, slug, r.id)
    assert run["status"] == "done" and run["heartbeat_at"]


def test_client_key_never_makes_a_second_run(logged_in, person):
    slug = logged_in["project"]
    with cairn.run(name="keyed", client_key="nb-test-key-1") as a:
        pass
    with cairn.run(name="keyed", client_key="nb-test-key-1") as b:
        pass
    assert a.id == b.id
    runs = person.get(f"/api/projects/{slug}/runs")["items"]
    assert len(runs) == 1


def test_bad_token_fails_before_the_code_runs(logged_in, monkeypatch):
    monkeypatch.setenv("CAIRN_TOKEN", "cairn_wrong")
    with pytest.raises(cairn.CairnError) as e, cairn.run(name="x"):
        raise AssertionError("never runs")
    assert e.value.status == 401


def test_config_file_like_the_cli(home, person, monkeypatch):
    slug = person.project()
    (home / "cairn.toml").write_text(
        f'url = "{person.base}"\ntoken = "{person.token}"\nproject = "{slug}"\n'
        '\n[agents]\nx = "y"\n'
    )
    with cairn.run(name="from config") as r:
        pass
    assert _run(person, slug, r.id)["status"] == "done"


def _records(box_dir: Path) -> list:
    return [
        json.loads(p.read_text()) for p in sorted(box_dir.glob("*.json")) if p.name != "ids.json"
    ]


def test_offline_outbox_then_cairn_sync(logged_in, person, monkeypatch, tmp_path):
    slug = logged_in["project"]
    monkeypatch.setenv("CAIRN_OFFLINE", "1")
    (Path.cwd() / "out").mkdir()
    (Path.cwd() / "out" / "fig.png").write_bytes(PNG)
    with cairn.run(name="offline", group="g", config={"lr": 0.1}, seed=1) as r:
        r.log(rmse=0.5)
        r.save("out/*.png")
    assert r.offline and r.url is None and r.id.startswith("local:")
    box = tmp_path / "outbox" / slug
    recs = _records(box)
    # run, step start, file, step finish, run end, metrics: in time order
    assert [(x["method"], x["path"].split(slug, 1)[1]) for x in recs] == [
        ("POST", "/runs"),
        ("POST", "/steps/start"),
        ("POST", f"/runs/{r.id}/attachments"),
        ("POST", f"/steps/{r.step_id}/finish"),
        ("PATCH", f"/runs/{r.id}"),
        ("POST", f"/runs/{r.id}/metrics"),
    ]
    first = recs[0]
    assert first["v"] == 1 and first["server"] == logged_in["url"]
    assert first["who"] == _outbox.token_who(logged_in["token"])
    assert logged_in["token"] not in json.dumps(recs)  # never the token
    assert first["local_id"] == r.id and first["client_key"] == first["json"]["client_key"]
    assert first["session"].startswith("cli-")
    assert (box / recs[2]["upload"]["blob"]).read_bytes() == PNG
    assert person.get(f"/api/projects/{slug}/runs")["items"] == []
    # the real CLI sends them
    out = cairn_cli(["sync"], {"CAIRN_OFFLINE": ""})
    assert out.returncode == 0, out.stdout + out.stderr
    assert "Sent 6 record(s)" in out.stdout, out.stdout
    run = _only_run(person, slug)
    assert run["status"] == "done" and run["source"] == "sync"
    assert run["config"] == {"lr": 0.1} and run["seed"] == 1
    assert run["metrics"] == {"rmse": 0.5}
    assert [f["name"] for f in run["files"]] == ["out/fig.png"]
    assert run["steps"][0]["status"] == "done"
    assert run["started_at"][:19] < run["ended_at"][:19] or run["started_at"] <= run["ended_at"]
    assert _records(box) == []
    again = cairn_cli(["sync"], {"CAIRN_OFFLINE": ""})
    assert again.returncode == 0 and "Nothing waits" in again.stdout
    assert len(person.get(f"/api/projects/{slug}/runs")["items"]) == 1


def test_cli_reads_the_client_records(logged_in, monkeypatch, tmp_path):
    """The CLI's own outbox reader parses the client's files (same fields and local ids)."""
    slug = logged_in["project"]
    monkeypatch.setenv("CAIRN_OFFLINE", "1")
    with cairn.run(name="format"):
        pass
    out = cairn_cli(["sync", "--status"])
    assert out.returncode == 0, out.stderr
    assert f"{slug}: 4 record(s)" in out.stdout
    dry = cairn_cli(["sync", "--dry-run"], {"CAIRN_OFFLINE": ""})
    assert dry.returncode == 0, dry.stderr
    assert "Would send 4 record(s)" in dry.stdout


def test_cairn_down_at_start_then_up(logged_in, person, proxy, monkeypatch):
    slug = logged_in["project"]
    monkeypatch.setenv("CAIRN_URL", proxy.url)  # down: nothing listens
    with cairn.run(name="no network") as r:
        r.log(acc=0.9)
    assert r.offline
    assert cairn.waiting(slug) == 5  # run, step start, step finish, run end, metrics
    proxy.up()
    out = cairn_cli(["sync"], {"CAIRN_URL": proxy.url})
    assert out.returncode == 0, out.stdout + out.stderr
    run = _only_run(person, slug)
    assert run["status"] == "done" and run["metrics"] == {"acc": 0.9}
    assert cairn.waiting(slug) == 0


def test_cairn_down_in_the_middle_python_sync(logged_in, person, proxy, monkeypatch):
    slug = logged_in["project"]
    monkeypatch.setenv("CAIRN_URL", proxy.url)
    proxy.up()
    with cairn.run(name="half online") as r:
        assert not r.offline
        proxy.down()  # the end cannot be sent
        r.log(rmse=0.3)
    assert _run(person, slug, r.id)["status"] == "running"
    assert cairn.waiting(slug) == 3  # step finish, run end, metrics
    proxy.up()
    res = cairn.sync()
    assert res.ok and res.sent == 3 and res.left == 0
    run = _run(person, slug, r.id)
    assert run["status"] == "done" and run["metrics"] == {"rmse": 0.3}
    assert run["steps"][0]["status"] == "done"


def test_next_run_sends_what_waits(logged_in, person, monkeypatch):
    slug = logged_in["project"]
    monkeypatch.setenv("CAIRN_OFFLINE", "1")
    with cairn.run(name="first"):
        pass
    monkeypatch.delenv("CAIRN_OFFLINE")
    with cairn.run(name="second"):
        pass
    names = sorted(x["name"] for x in person.get(f"/api/projects/{slug}/runs")["items"])
    assert names == ["first", "second"]
    assert cairn.waiting(slug) == 0


def test_save_skips_secrets_and_unknown_types(logged_in, person):
    slug = logged_in["project"]
    Path("notes.txt").write_text("token cairn_" + "a" * 30 + "\n")
    Path("model.bin").write_bytes(b"\x00\x01")
    Path("table.csv").write_text("a,b\n1,2\n")
    with cairn.run(name="files") as r:
        assert r.save("notes.txt") == 0
        assert r.save("model.bin") == 0
        assert r.save("table.csv", caption="tables/table.csv") == 1
    assert [f["name"] for f in _run(person, slug, r.id)["files"]] == ["tables/table.csv"]


def test_module_sync_command(logged_in, person, monkeypatch, capsys):
    from cairn_client.__main__ import main

    slug = logged_in["project"]
    monkeypatch.setenv("CAIRN_OFFLINE", "1")
    with cairn.run(name="cmd"):
        pass
    assert main(["status"]) == 0
    assert f"{slug}: 4 record(s) waiting" in capsys.readouterr().out
    monkeypatch.delenv("CAIRN_OFFLINE")
    assert main(["sync"]) == 0
    assert "sent 4 record(s); nothing waits." in capsys.readouterr().out
    assert _only_run(person, slug)["status"] == "done"
