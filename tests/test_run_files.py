"""Night build lane B, item 8: run files. Safe download-only types (CSV, JSON, logs, notebooks,
parquet, ...), POST /runs/{id}/attachments with the sha256, a one-time signed upload URL for
agents (MCP get_upload_url + PUT), the run's Files list, the `#file:` resolver, and the vault
round trip of `produced_by`."""

from __future__ import annotations

import gzip
import hashlib
import time

import pytest

from cairn import attachments as atts
from cairn.models import Attachment
from cairn.models.log import Run

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def lab(make_user, make_project, add_member, make_agent_token):
    ana = make_user("ana@example.org", "Ana")
    vic = make_user("vic@example.org", "Vic")
    p = make_project(ana, "private", slug="lab")
    add_member(p, vic, "viewer")
    return {
        "ana": ana,
        "vic": vic,
        "p": p,
        "tok": make_agent_token(ana),
        "log": make_agent_token(ana, scopes=("read", "log"), agent_name="logger"),
    }


def _run(client, headers=None, **kw):
    body = {"name": "r1", "status": "done"}
    body.update(kw)
    r = client.post("/api/projects/lab/runs", json=body, headers=headers or {})
    assert r.status_code == 201, r.text
    return r.json()


def _up(client, rid, name, data, caption="", headers=None):
    return client.post(
        f"/api/projects/lab/runs/{rid}/attachments",
        files={"file": (name.rsplit("/", 1)[-1], data, "application/octet-stream")},
        data={"caption": caption or name},
        headers=headers or {},
    )


# --------------------------------------------------------------------------- types


@pytest.mark.parametrize(
    ("name", "data", "ok"),
    [
        ("metrics.csv", b"a,b\n1,2\n", True),
        ("table.tsv", b"a\tb\n", True),
        ("cfg.json", b'{"a": 1}', True),
        ("train.log", "épochs ok\n".encode(), True),
        ("notes.md", b"# hi", True),
        ("conf.yaml", b"a: 1", True),
        ("conf.yml", b"a: 1", True),
        ("nb.ipynb", b'{"cells": []}', True),
        ("out.txt", b"plain", True),
        ("page.html", b"<html></html>", True),
        ("data.parquet", b"PAR1" + b"\x00" * 20 + b"PAR1", True),
        ("rows.jsonl.gz", gzip.compress(b'{"a":1}\n', mtime=0), True),
        ("fig.png", PNG, True),
        ("bad.txt", b"\xff\xfe\x00binary", False),  # not UTF-8 text
        ("bad.csv", b"a,b\x00", False),  # a NUL byte
        ("bad.parquet", b"NOTPARQUET", False),
        ("bad.jsonl.gz", b"not gzip", False),
        ("tool.exe", b"MZ", False),
        ("x.sh", b"echo hi", False),
    ],
)
def test_types(name, data, ok):
    if ok:
        atts.detect_type(name, data)
    else:
        with pytest.raises(atts.AttachmentError) as e:
            atts.detect_type(name, data)
        assert e.value.status == 415


def test_run_file_upload_hash_headers_and_files_list(client, login, lab, db):
    login(client, lab["ana"])
    run = _run(client)
    csv_bytes = b"epoch,loss\n1,0.5\n"
    r = _up(client, run["id"], "out/metrics.csv", csv_bytes)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["sha256"] == hashlib.sha256(csv_bytes).hexdigest()
    assert out["size"] == len(csv_bytes) and out["name"] == "out/metrics.csv"
    assert {"id", "name", "sha256", "size"} <= set(out)
    # the same bytes under the same name again: no second file
    again = _up(client, run["id"], "out/metrics.csv", csv_bytes)
    assert again.json()["id"] == out["id"] and again.json()["duplicate"] is True
    assert _up(client, run["id"], "fig.png", PNG).status_code == 201
    # a download-only type is always a download, with nosniff and the sandbox
    d = client.get(out["url"])
    assert d.status_code == 200 and d.content == csv_bytes
    assert d.headers["content-disposition"].startswith("attachment;")
    assert d.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in d.headers["content-security-policy"]
    row = db.get(Attachment, out["id"])
    assert row.produced_by_run_id == run["id"] and row.sha256 == out["sha256"]
    # the run's files: on the run page and its own route
    files = client.get(f"/api/projects/lab/runs/{run['id']}").json()["files"]
    assert {f["name"] for f in files} == {"out/metrics.csv", "fig.png"}
    png = next(f for f in files if f["name"] == "fig.png")
    assert png["preview"] is True and len(png["sha256"]) == 64
    assert client.get(f"/api/projects/lab/runs/{run['id']}/files").json() == files
    # blocked types and a viewer
    assert _up(client, run["id"], "x.exe", b"MZ").status_code == 415
    viewer = login(client.__class__(client.app), lab["vic"])
    assert _up(viewer, run["id"], "a.csv", b"a\n").status_code == 403


def test_resolve_run_file(client, login, lab, db):
    from cairn.api.runs import resolve_run_file

    login(client, lab["ana"])
    run = _run(client)
    _up(client, run["id"], "out/fig.png", PNG)
    p = lab["p"]
    db.expire_all()
    assert resolve_run_file(db, p, run["id"], "out/fig.png").filename == "fig.png"
    assert resolve_run_file(db, p, run["id"], "fig.png") is not None
    assert resolve_run_file(db, p, run["id"], "nope.png") is None


def test_quota_applies(client, login, lab, settings):
    login(client, lab["ana"])
    run = _run(client)
    settings.max_user_storage_mb = 0.00001
    r = _up(client, run["id"], "big.csv", b"a,b\n" * 100)
    assert r.status_code == 413
    settings.max_user_storage_mb = 0


def test_log_token_adds_files_to_its_own_runs_only(
    client, login, lab, anon_client, make_user, add_member
):
    mine = _run(anon_client, headers=lab["log"], name="agent-run")
    r = _up(anon_client, mine["id"], "a.csv", b"a\n", headers=lab["log"])
    assert r.status_code == 201, r.text
    # a run of another person: refused (a run of its own person is allowed, as in
    # POST /attachments and MCP get_upload_url; see test_fix_r2b_1)
    eve = make_user("eve@example.org", "Eve")
    add_member(lab["p"], eve, "editor")
    login(client, eve)
    other = _run(client, name="eve-run")
    r = _up(anon_client, other["id"], "a.csv", b"a\n", headers=lab["log"])
    assert r.status_code == 403


# --------------------------------------------------------------------------- upload URL


def test_signed_upload_url_works_once_and_expires(client, lab, anon_client, db):
    from cairn.mcp_server import CairnToolError, run_tool

    run = _run(anon_client, headers=lab["log"], name="agent-run")
    out = run_tool(
        "get_upload_url", lab["log"].token, project="lab", target_ref=f"run:{run['id']}",
        filename="loss.png",
    )  # fmt: skip
    assert out["method"] == "PUT" and "curl -sS -T loss.png" in out["curl"]
    path = out["url"].split("http://testserver", 1)[-1]
    r = anon_client.put(path, content=PNG)
    assert r.status_code == 201, r.text
    assert r.json()["sha256"] == hashlib.sha256(PNG).hexdigest()
    att = db.get(Attachment, r.json()["id"])
    assert att.target_type == "run" and att.produced_by_run_id == run["id"]
    assert att.created_by_agent_id == lab["log"].agent_id
    # once only
    again = anon_client.put(path, content=PNG)
    assert again.status_code == 410 and "used already" in again.json()["detail"]
    # a changed token is refused
    bad = path[:-3] + ("AAA" if not path.endswith("AAA") else "BBB")
    assert anon_client.put(bad, content=PNG).status_code == 403
    # an expired token
    token, _att, _exp = atts.sign_upload(
        project_id=lab["p"].id, target_type="run", target_id=run["id"], filename="x.png",
        user_id=lab["ana"].id, agent_id=None, now=time.time() - 3600,
    )  # fmt: skip
    r = anon_client.put(f"/api/uploads/{token}", content=PNG)
    assert r.status_code == 410 and "expired" in r.json()["detail"]
    # a bad type is refused when the URL is asked for, and the content is checked on PUT
    with pytest.raises(CairnToolError, match="not allowed"):
        run_tool("get_upload_url", lab["log"].token, project="lab",
                 target_ref=f"run:{run['id']}", filename="x.exe")  # fmt: skip
    out = run_tool("get_upload_url", lab["log"].token, project="lab",
                   target_ref=f"run:{run['id']}", filename="fake.png")  # fmt: skip
    r = anon_client.put(out["url"].split("http://testserver", 1)[-1], content=b"not a png")
    assert r.status_code == 415


def test_upload_url_refused_for_viewer_and_after_role_change(
    client, lab, anon_client, db, make_agent_token
):
    from cairn.mcp_server import CairnToolError, run_tool
    from cairn.models import Membership

    run = _run(anon_client, headers=lab["tok"])
    vic_tok = make_agent_token(lab["vic"])
    with pytest.raises(CairnToolError):
        run_tool("get_upload_url", vic_tok.token, project="lab",
                 target_ref=f"run:{run['id']}", filename="a.png")  # fmt: skip
    # the person is an editor when the URL is made, a viewer when it is used
    from sqlalchemy import select

    m = db.scalar(select(Membership).where(Membership.user_id == lab["vic"].id))
    m.role = "editor"
    db.commit()
    out = run_tool("get_upload_url", vic_tok.token, project="lab",
                   target_ref=f"run:{run['id']}", filename="a.png")  # fmt: skip
    m.role = "viewer"
    db.commit()
    r = anon_client.put(out["url"].split("http://testserver", 1)[-1], content=PNG)
    assert r.status_code == 403


# --------------------------------------------------------------------------- vault


def test_vault_round_trip_keeps_run_files(client, login, lab, db, vault_dir):
    from cairn import vault
    from cairn.models import Project
    from cairn.vault import engine, reader

    login(client, lab["ana"])
    run = _run(client, name="fig-run")
    up = _up(client, run["id"], "out/fig.png", PNG).json()
    vault.flush_commits()
    text = (vault_dir / "lab" / "runs" / "fig-run.md").read_text()
    assert "produced_by:" in text and up["sha256"] in text
    pid = lab["p"].id
    db.expire_all()
    with engine.mode(db, "off"):
        db.delete(db.get(Project, pid))
        db.commit()
    db.expire_all()
    report = reader.rebuild_project(db, vault_dir / "lab")
    db.commit()
    db.expire_all()
    assert report["problems"] == [], report["problems"]
    att = db.get(Attachment, up["id"])
    assert att is not None and att.produced_by_run_id == run["id"]
    assert att.sha256 == up["sha256"] and att.caption == "out/fig.png"
    assert db.get(Run, run["id"]) is not None
