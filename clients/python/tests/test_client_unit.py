"""Unit checks without a server: settings, the TOML fallback, the outbox file format."""

from __future__ import annotations

import json
import re

import pytest

import cairn_client as cairn
from cairn_client import _config, _outbox
from cairn_client._ids import new_id


def test_ids_sort_and_match_the_local_id_pattern():
    ids = [new_id() for _ in range(200)]
    assert ids == sorted(ids) and len(set(ids)) == 200
    assert all(_outbox.LOCAL_ID_RE.fullmatch(f"local:{i}") for i in ids)


def test_settings_order(home, monkeypatch):
    (home / "cairn.toml").write_text('url = "https://a.example/"\ntoken = "t1"\nproject = "p1"\n')
    s = _config.settings()
    assert (s.url, s.token, s.project) == ("https://a.example", "t1", "p1")
    monkeypatch.setenv("CAIRN_PROJECT", "p2")
    assert _config.settings().project == "p2"
    assert _config.settings(project="p3").project == "p3"


def test_not_logged_in(home):
    with pytest.raises(cairn.CairnError, match="Not logged in"):
        cairn.run(name="x").start()


def test_toml_fallback_parser():
    text = (
        '# comment\nurl = "https://x.example/a\\"b"  # trailing\ntoken = \'lit\'\n'
        'project = "p"\n[agents.x]\nproject = "no"\n'
    )
    assert _config._parse_toml_top(text) == {
        "url": 'https://x.example/a"b',
        "token": "lit",
        "project": "p",
    }


def test_outbox_record_shape(tmp_path):
    box = _outbox.Outbox("my/proj", root=tmp_path)
    assert box.dir.name == "my_proj"
    lid = _outbox.new_local_id()
    f = box.add(
        "post",
        "/api/projects/my/proj/runs",
        {"x": float("inf")},
        "k1",
        server="https://c.example/",
        session="cli-abc",
        who="w",
        local_id=lid,
        upload={"name": "a.png", "data": b"123", "form": {"caption": "a.png"}},
    )
    assert re.fullmatch(r"\d{8}T\d{12}Z-[0-9A-Z]{26}\.json", f.name)
    rec = json.loads(f.read_text())
    assert rec["v"] == 1 and rec["method"] == "POST" and rec["server"] == "https://c.example"
    assert rec["json"] == {"x": "inf"} and rec["local_id"] == lid
    assert set(rec) >= {"client_key", "session", "who", "project", "host", "created", "upload"}
    assert (box.dir / rec["upload"]["blob"]).read_bytes() == b"123"
    assert oct(f.stat().st_mode & 0o777) == "0o600"
    assert box.count() == 1 and box.count(server="https://other") == 0


def test_cli_outbox_reads_client_files(tmp_path):
    """Same check as the live sync test, in-process, when the server package is importable."""
    cli_outbox = pytest.importorskip("cairn.outbox")
    box = _outbox.Outbox("p", root=tmp_path)
    lid = _outbox.new_local_id()
    box.add(
        "POST",
        "/api/projects/p/runs",
        {"name": "r"},
        "k",
        server="https://c",
        session="cli-1",
        who="w",
        local_id=lid,
    )
    box.add(
        "PATCH",
        f"/api/projects/p/runs/{lid}",
        {"status": "done"},
        None,
        server="https://c",
        session="cli-1",
        who="w",
    )
    theirs = cli_outbox.Outbox("p", root=tmp_path)
    sent = []

    def send(rec, body, upload):
        sent.append((rec.method, rec.path, body))
        return {"id": "RUN1"} if rec.method == "POST" else {}

    res = theirs.replay(send, server="https://c", who="w")
    assert res.ok and res.sent == 2
    assert sent[0][2]["source"] == "sync"
    assert sent[1][1] == "/api/projects/p/runs/RUN1"
