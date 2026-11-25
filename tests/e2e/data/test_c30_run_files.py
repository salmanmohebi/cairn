"""Scenario 30 (new): `cairn run --save` keeps figures/tables with sha256; a secret inside a .txt
is not uploaded. Also: the run page Files list, the vault run file `files:`, the live embed
`![[run:ID#file:fig.png]]` in a doc, and --save while Cairn is down (outbox + sync).
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import time
from pathlib import Path

from conftest import PNG_BYTES, P, Person, cli, make_repo, page_for, run_id_from

MAKE = """
import os, json, pathlib
out = pathlib.Path("out"); out.mkdir(exist_ok=True)
png = bytes.fromhex(os.environ["E2E_PNG"])
(out / "loss.png").write_bytes(png)
(out / "acc.png").write_bytes(png + b"")
(out / "deep").mkdir(exist_ok=True)
(out / "deep" / "conf.png").write_bytes(png)
pathlib.Path("metrics.csv").write_text("epoch,loss\\n1,0.5\\n2,0.25\\n")
pathlib.Path("notes.txt").write_text("token for later: ghp_" + "A" * 36 + "\\n")
pathlib.Path("clean.txt").write_text("all fine\\n")
pathlib.Path("tool.exe").write_bytes(b"MZ\\x90\\x00binary")
pathlib.Path("table.parquet").write_bytes(b"not really parquet")
print("made files")
"""


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _run(owner, slug, repo, home, extra_env=None, args=None):
    env = {"E2E_PNG": PNG_BYTES.hex(), **(extra_env or {})}
    return cli(
        [
            "run",
            "--force",
            "--name",
            "figs",
            "--save",
            "out/*.png",
            "--save",
            "metrics.csv",
            "--save",
            "notes.txt",
            "--save",
            "clean.txt",
            "--save",
            "tool.exe",
            "--save",
            "table.parquet",
            *(args or []),
            "--",
            sys.executable,
            "make.py",
        ],
        owner.token,
        slug,
        repo,
        home,
        env=env,
    )


def test_30_save_files_with_sha(owner: Person, tmp_path: Path, home: Path, browser) -> None:
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"make.py": MAKE})
    r = _run(owner, slug, repo, home)
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout + r.stderr
    assert re.search(r"Saved 4 files", out), out
    assert "notes.txt" in out and "secret" in out.lower(), out
    assert "tool.exe" in out, out  # refused with a reason
    assert "table.parquet" in out, out  # not a real parquet: refused with a reason
    rid = run_id_from(out)
    run = owner.api.get(P(slug, f"/runs/{rid}")).json()
    files = {f["filename"]: f for f in run["files"]}
    assert set(files) == {"loss.png", "acc.png", "metrics.csv", "clean.txt"}, files
    for name, local in (("loss.png", repo / "out/loss.png"), ("metrics.csv", repo / "metrics.csv")):
        f = files[name]
        assert f["sha256"] == _sha(local), (name, f)
        assert f["size"] == local.stat().st_size
    # out/*.png is not recursive: out/deep/conf.png is not saved (glob semantics)
    # downloads give the same bytes; text types come as attachment with nosniff
    for name, local in (("loss.png", repo / "out/loss.png"), ("metrics.csv", repo / "metrics.csv")):
        url = (
            files[name].get("url")
            or f"/api/projects/{slug}/attachments/{files[name]['id']}/download"
        )
        d = owner.web.get(url)
        assert d.status_code == 200 and d.content == local.read_bytes(), (name, d.status_code)
        if name.endswith(".csv"):
            assert "attachment" in d.headers.get("content-disposition", ""), d.headers
            assert d.headers.get("x-content-type-options") == "nosniff", d.headers
    # the secret file is not on the server in any form
    atts = owner.web.get(P(slug, "/attachments"), params={"target_type": "run", "target_id": rid})
    assert "notes.txt" not in atts.text
    # vault run file lists files with sha256 (written in bursts)
    vault = (
        Path(os.environ["CAIRN_E2E_DATA"]) / "vault" if os.environ.get("CAIRN_E2E_DATA") else None
    )
    if vault is not None:
        deadline = time.time() + 15
        text = ""
        while time.time() < deadline:
            hits = [
                p
                for p in (vault / slug).rglob("*.md")
                if rid in p.read_text(errors="ignore") and "sha256:" in p.read_text(errors="ignore")
            ]
            if hits:
                text = hits[0].read_text()
                break
            time.sleep(0.5)
        assert text, f"no run file with sha256 of its files under {vault / slug}"
        assert files["loss.png"]["sha256"] in text and "metrics.csv" in text, text[:1500]
    # web: Files list with names, short sha and download
    page = page_for(browser, owner)
    page.goto(f"/p/{slug}/runs/{rid}")
    page.get_by_role("heading", name="figs").first.wait_for()
    page.get_by_text("metrics.csv").first.wait_for()
    main = page.locator("main").inner_text()
    assert files["metrics.csv"]["sha256"][:7] in main, main[:2000]
    assert "notes.txt" not in main


def test_30_live_embed_in_doc(owner: Person, tmp_path: Path, home: Path, browser) -> None:
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"make.py": MAKE})
    r = _run(owner, slug, repo, home)
    rid = run_id_from(r.stdout + r.stderr)
    commit = owner.api.get(P(slug, f"/runs/{rid}")).json()["code"]["commit"]
    doc = owner.api.post(
        P(slug, "/docs"),
        json={
            "title": "Figure doc",
            "body": f"# Fig\n\n![[run:{rid}#file:loss.png]]\n\n![[run:{rid}#file:nope.png]]\n",
        },
    )
    assert doc.status_code == 201, doc.text
    doc = doc.json()
    page = page_for(browser, owner)
    page.goto(f"/p/{slug}/docs/{doc.get('slug') or doc['id']}")
    fig = page.get_by_role("figure", name=re.compile("loss.png"))
    fig.first.wait_for()
    img = fig.first.locator("img")
    assert img.count() == 1
    page.wait_for_function("img => img.complete && img.naturalWidth > 0", arg=img.element_handle())
    assert commit[:7] in fig.first.inner_text(), fig.first.inner_text()
    page.get_by_text("was not found").first.wait_for()


def test_30_save_offline_then_sync(owner: Person, tmp_path: Path, home: Path) -> None:
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"make.py": MAKE})
    box = tmp_path / "outbox"
    r = _run(owner, slug, repo, home, extra_env={"CAIRN_OUTBOX": str(box)}, args=["--offline"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "local outbox" in r.stdout + r.stderr, r.stdout + r.stderr
    # a second offline run later in the same outbox
    r2 = cli(
        [
            "run",
            "--offline",
            "--force",
            "--name",
            "later run",
            "--",
            sys.executable,
            "-c",
            "print(2)",
        ],
        owner.token,
        slug,
        repo,
        home,
        env={"CAIRN_OUTBOX": str(box)},
    )
    assert r2.returncode == 0, r2.stderr
    s = cli(["sync"], owner.token, slug, repo, home, env={"CAIRN_OUTBOX": str(box)})
    names_now = [x["name"] for x in owner.api.get(P(slug, "/runs")).json()["items"]]
    assert s.returncode == 0 and "later run" in names_now, (
        "one refused --save file (tool.exe / fake parquet, refused online with a clear line) "
        "stops cairn sync and keeps every later record of the project waiting: "
        f"runs on the server={names_now}; sync said:\n{s.stdout}{s.stderr}"
    )
    run = next(x for x in owner.api.get(P(slug, "/runs")).json()["items"] if x["name"] == "figs")
    run = owner.api.get(P(slug, f"/runs/{run['id']}")).json()
    names = {f["filename"] for f in run["files"]}
    assert names == {"loss.png", "acc.png", "metrics.csv", "clean.txt"}, (names, s.stdout)
    f = next(x for x in run["files"] if x["filename"] == "loss.png")
    assert f["sha256"] == _sha(repo / "out/loss.png")


def test_30_rest_upload_to_run(owner: Person, tmp_path: Path) -> None:
    """POST /runs/{id}/attachments (multipart, caption) -> {id, name, sha256, size}."""
    slug = owner.project()
    rid = owner.api.post(
        P(slug, "/runs"), json={"name": "r", "intent": "x", "status": "done"}
    ).json()["id"]
    ok = owner.api.post(
        P(slug, f"/runs/{rid}/attachments"),
        files={"file": ("table.tsv", b"a\tb\n1\t2\n", "text/tab-separated-values")},
        data={"caption": "out/table.tsv"},
    )
    assert ok.status_code in (200, 201), ok.text
    body = ok.json()
    assert body["sha256"] == hashlib.sha256(b"a\tb\n1\t2\n").hexdigest() and body["size"] == 8, body
    bad = owner.api.post(
        P(slug, f"/runs/{rid}/attachments"),
        files={"file": ("x.txt", b"\xff\xfe\x00bad", "text/plain")},
    )
    assert bad.status_code in (400, 415, 422), bad.text
    pq = owner.api.post(
        P(slug, f"/runs/{rid}/attachments"),
        files={"file": ("t.parquet", b"PAR1....PAR1", "application/octet-stream")},
    )
    assert pq.status_code in (200, 201), pq.text
    exe = owner.api.post(
        P(slug, f"/runs/{rid}/attachments"),
        files={"file": ("x.sh", b"#!/bin/sh\necho hi\n", "text/x-sh")},
    )
    assert exe.status_code in (400, 415, 422), exe.text


def test_30_offline_bad_file_skip_failed_workaround(
    owner: Person, tmp_path: Path, home: Path
) -> None:
    """The documented way out: cairn sync --skip-failed parks the refused upload and sends the
    rest (later runs included)."""
    slug = owner.project()
    repo = make_repo(tmp_path / "repo", {"make.py": MAKE})
    box = tmp_path / "outbox"
    env = {"CAIRN_OUTBOX": str(box)}
    _run(owner, slug, repo, home, extra_env=env, args=["--offline"])
    cli(
        [
            "run",
            "--offline",
            "--force",
            "--name",
            "later run",
            "--",
            sys.executable,
            "-c",
            "print(2)",
        ],
        owner.token,
        slug,
        repo,
        home,
        env=env,
    )
    s = cli(["sync", "--skip-failed"], owner.token, slug, repo, home, env=env)
    assert s.returncode == 0, s.stdout + s.stderr
    names = {x["name"] for x in owner.api.get(P(slug, "/runs")).json()["items"]}
    assert names == {"figs", "later run"}, (names, s.stdout)
    # round-1 fix: a file the server would refuse is checked before it is queued ("Not saved"),
    # so nothing waits in the outbox and failed/ stays empty
    assert not list((box).rglob("failed/*.json")), "a refused file was queued"
    left = [f for f in box.rglob("*.json") if "failed" not in f.parts and f.name != "ids.json"]
    assert not left, left
