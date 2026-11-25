"""Scenarios 33 and 34.

33. Dataset with pointers; `cairn check` on a login node updates sizes/mtimes (the checker has no
    checksum: hashing is on the Later list); offline `pointers export` + standalone checker +
    `check apply-report` works.
34. "Data changed since this run" appears after a version change (dataset version, or the
    pointer's files changed) for runs that used the older version; not for newer runs.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from conftest import P, Person, cli


def _setup(owner: Person, root: Path) -> tuple[str, dict, dict, list[dict]]:
    slug = owner.project()
    (root / "era5").mkdir(parents=True)
    (root / "era5" / "t2m.csv").write_text("a,b\n1,2\n")
    (root / "era5" / "precip.csv").write_text("a,b\n3,4\n")
    loc = owner.api.post(
        P(slug, "/locations"),
        json={"name": "scratch", "kind": "hpc", "root": str(root), "env_var": "E2E_DATA_ROOT"},
    )
    assert loc.status_code == 201, loc.text
    loc = loc.json()
    ds = owner.api.post(
        P(slug, "/datasets"), json={"name": "ERA5 subset", "version": "v1", "description": "e2e"}
    )
    assert ds.status_code == 201, ds.text
    ds = ds.json()
    ptrs = []
    for name in ("era5/t2m.csv", "era5/precip.csv", "era5/missing.csv"):
        r = owner.api.post(
            P(slug, "/pointers"),
            json={
                "owner_type": "dataset",
                "owner_id": ds["id"],
                "location_id": loc["id"],
                "path": name,
                "kind": "file",
            },
        )
        assert r.status_code == 201, r.text
        ptrs.append(r.json())
    return slug, loc, ds, ptrs


def _pointer(owner: Person, slug: str, pid: str) -> dict:
    return owner.api.get(P(slug, f"/pointers/{pid}")).json()


def test_33_online_check(owner: Person, tmp_path: Path, home: Path) -> None:
    root = tmp_path / "data"
    slug, loc, ds, ptrs = _setup(owner, root)
    r = cli(["check", "--root", f"scratch={root}"], owner.token, slug, tmp_path, home)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Sent to Cairn" in r.stdout, r.stdout
    p0 = _pointer(owner, slug, ptrs[0]["id"])
    assert p0["status"] == "ok", p0
    assert p0["size_bytes"] == len("a,b\n1,2\n")
    assert (p0.get("meta") or {}).get("mtime"), p0
    assert p0.get("last_checked_at"), p0
    p2 = _pointer(owner, slug, ptrs[2]["id"])
    assert p2["status"] == "missing", p2
    # change a file: the next check says "changed" with the new size
    time.sleep(1.1)
    (root / "era5" / "t2m.csv").write_text("a,b\n1,2\n5,6\n")
    r = cli(["check", "--root", f"scratch={root}"], owner.token, slug, tmp_path, home)
    assert r.returncode == 0, r.stdout + r.stderr
    p0b = _pointer(owner, slug, ptrs[0]["id"])
    assert p0b["size_bytes"] == len("a,b\n1,2\n5,6\n"), p0b
    assert p0b["meta"]["mtime"] != p0["meta"]["mtime"]
    # the env var of the location is used when set (no --root)
    r = cli(["check"], owner.token, slug, tmp_path, home, env={"E2E_DATA_ROOT": str(root)})
    assert r.returncode == 0 and "Sent to Cairn" in r.stdout, r.stdout + r.stderr


def test_33_dataset_page_shows_check(owner: Person, tmp_path: Path, home: Path, browser) -> None:
    from conftest import page_for

    root = tmp_path / "data"
    slug, loc, ds, ptrs = _setup(owner, root)
    cli(["check", "--root", f"scratch={root}"], owner.token, slug, tmp_path, home)
    page = page_for(browser, owner)
    page.goto(f"/p/{slug}/datasets/{ds['id']}")
    page.get_by_text("Where the data lives (3)").first.click()
    page.get_by_text("era5/missing.csv").first.wait_for()
    text = page.locator("main").inner_text()
    assert "missing" in text.lower(), text


def test_33_offline_export_apply(owner: Person, tmp_path: Path, home: Path) -> None:
    root = tmp_path / "data"
    slug, loc, ds, ptrs = _setup(owner, root)
    exp = tmp_path / "pointers.json"
    r = cli(["pointers", "export", "-o", str(exp)], owner.token, slug, tmp_path, home)
    assert r.returncode == 0, r.stderr
    doc = json.loads(exp.read_text())
    assert len(doc["pointers"]) == 3
    # the standalone checker, run "on the cluster" with no Cairn access
    script = tmp_path / "cairn_checker.py"
    r = cli(["check", "script", "-o", str(script)], owner.token, slug, tmp_path, home)
    assert r.returncode == 0 and script.is_file(), r.stderr
    rep = tmp_path / "report.json"
    env = {k: v for k, v in os.environ.items() if not k.startswith("CAIRN_")}
    c = subprocess.run(
        [
            sys.executable,
            "-I",
            str(script),
            "--pointers",
            str(exp),
            "--report",
            str(rep),
            "--root",
            f"scratch={root}",
        ],
        env=env,
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert c.returncode == 0, c.stdout + c.stderr
    assert rep.is_file()
    # nothing sent yet
    assert _pointer(owner, slug, ptrs[0]["id"])["status"] == "unknown"
    r = cli(["check", "apply-report", str(rep)], owner.token, slug, tmp_path, home)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Sent to Cairn" in r.stdout
    p0 = _pointer(owner, slug, ptrs[0]["id"])
    assert p0["status"] == "ok" and p0["size_bytes"] == 8 and p0["meta"].get("mtime"), p0
    assert _pointer(owner, slug, ptrs[2]["id"])["status"] == "missing"
    # applying the same (old) report again changes nothing and does not fail
    r = cli(["check", "apply-report", str(rep)], owner.token, slug, tmp_path, home)
    assert r.returncode == 0, r.stdout + r.stderr


def test_34_data_changed_since_run(owner: Person, tmp_path: Path, home: Path, browser) -> None:
    from conftest import page_for

    root = tmp_path / "data"
    slug, loc, ds, ptrs = _setup(owner, root)
    cli(["check", "--root", f"scratch={root}"], owner.token, slug, tmp_path, home)
    # run A uses the dataset (v1) and one file
    a = owner.api.post(
        P(slug, "/runs"),
        json={
            "name": "old run",
            "status": "done",
            "intent": "e2e",
            "inputs": [f"dataset:{ds['id']}", f"pointer:{ptrs[1]['id']}"],
        },
    )
    assert a.status_code == 201, a.text
    a = a.json()
    assert not a["data_changed"]
    assert {u["type"] for u in a["data_used"]} == {"dataset", "pointer"}, a["data_used"]
    # version change of the dataset
    r = owner.api.patch(P(slug, f"/datasets/{ds['id']}"), json={"version": "v2"})
    assert r.status_code == 200, r.text
    # run B made after the change uses v2
    b = owner.api.post(
        P(slug, "/runs"),
        json={
            "name": "new run",
            "status": "done",
            "intent": "e2e",
            "inputs": [f"dataset:{ds['id']}"],
        },
    )
    b = b.json()
    a2 = owner.api.get(P(slug, f"/runs/{a['id']}")).json()
    assert a2["data_changed"] is True
    du = next(u for u in a2["data_used"] if u["type"] == "dataset")
    assert du["changed"] and du["version"] == "v1" and du["now"] == "v2", du
    b2 = owner.api.get(P(slug, f"/runs/{b['id']}")).json()
    assert b2["data_changed"] is False
    page = page_for(browser, owner)
    page.goto(f"/p/{slug}/runs/{b['id']}")
    page.get_by_role("heading", name="new run").first.wait_for()
    page.wait_for_timeout(800)
    assert page.get_by_text("Data changed since this run").count() == 0
    changed = owner.api.get(P(slug, "/runs/data-changed")).json()
    ids = [i["id"] for i in changed["items"]]
    assert a["id"] in ids and b["id"] not in ids
    # files of a pointer change -> also "data changed" (via cairn check, which prints it)
    time.sleep(1.1)
    (root / "era5" / "precip.csv").write_text("a,b\n3,4\n7,8\n")
    r = cli(["check", "--root", f"scratch={root}"], owner.token, slug, tmp_path, home)
    assert "Data changed since" in r.stdout and "old run" in r.stdout, r.stdout
    a3 = owner.api.get(P(slug, f"/runs/{a['id']}")).json()
    ptr_use = next(u for u in a3["data_used"] if u["type"] == "pointer")
    assert ptr_use["changed"], a3["data_used"]
    # MCP twin: the briefing lists the run under data_changed_runs
    m = owner.mcp()
    err, br = m.call("briefing", project=slug)
    assert not err, br
    assert a["id"] in json.dumps(br), "briefing does not list the run whose data changed"
    # web: the run page shows "Data changed since this run"
    page.goto(f"/p/{slug}/runs/{a['id']}")
    page.get_by_text("Data changed since this run").first.wait_for()


def test_34_mcp_get_entity_says_data_changed(owner: Person, tmp_path: Path) -> None:
    """An agent reading one run (get_entity) should learn that its data changed, as the web
    run page and REST `data_changed` say."""
    slug = owner.project()
    ds = owner.api.post(P(slug, "/datasets"), json={"name": "d", "version": "v1"}).json()
    a = owner.api.post(
        P(slug, "/runs"),
        json={
            "name": "old run",
            "status": "done",
            "intent": "e2e",
            "inputs": [f"dataset:{ds['id']}"],
        },
    ).json()
    owner.api.patch(P(slug, f"/datasets/{ds['id']}"), json={"version": "v2"})
    assert owner.api.get(P(slug, f"/runs/{a['id']}")).json()["data_changed"] is True
    err, ent = owner.mcp().call("get_entity", project=slug, ref=f"run:{a['id']}")
    assert not err, ent
    text = json.dumps(ent)
    assert "data_changed" in text or "now v2" in text or "Data changed" in text, (
        "get_entity(run) has no data-changed signal: " + text[:600]
    )
