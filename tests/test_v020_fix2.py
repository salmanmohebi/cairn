"""0.2.0 review fixes (fixer 2): export with history and Home "For you" run labels.

- The README of export.zip?history=1 restores when you follow it as written (the clone goes to
  `<slug>-git/`, not into the `<slug>/` folder the .zip already has).
- `git bundle` runs without the project's git lock, so commits go on during a long download.
- Home "For you" labels a run alert by what it is ("Sweep done", "Runs failed", "Run failed", ...)
  instead of "Run failed" for every item.
"""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import threading
import zipfile
from pathlib import Path

import pytest

from cairn import export_bundle
from cairn.vault import engine, gitops

P = "/api/projects/lab"
GIT_ENV = {"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}


@pytest.fixture
def lab(client, make_user, make_project, make_user_token):
    ann = make_user("ann@example.org", "Ann")
    make_project(ann, slug="lab", name="Lab")
    h = make_user_token(ann)
    for title in ("First idea", "Second idea"):
        r = client.post(f"{P}/ideas", json={"title": title}, headers=h)
        assert r.status_code == 201, r.text
    return {"client": client, "h": h}


def _git_lab() -> Path:
    """The lab folder as a git repository with at least two commits."""
    engine.flush_commits()
    pdir = engine.project_dir("lab")
    if not (pdir / ".git").is_dir():
        gitops.init(pdir)
        gitops.commit(pdir, "Start")
    return pdir


def _restore_block(readme: str) -> list[str]:
    """The commands of the first ```sh block of the README (step 1 of Restore)."""
    m = re.search(r"## Restore.*?```sh\n(.*?)```", readme, re.S)
    assert m, readme
    return [line.strip() for line in m.group(1).splitlines() if line.strip()]


def test_readme_restore_works_as_written(lab, vault_git, tmp_path: Path) -> None:
    c, h = lab["client"], lab["h"]
    pdir = _git_lab()
    c.post(f"{P}/ideas", json={"title": "Third idea"}, headers=h)
    engine.flush_commits()
    r = c.get(f"{P}/export.zip", params={"history": 1}, headers=h)
    assert r.status_code == 200, r.text
    out = tmp_path / "unzipped"
    zipfile.ZipFile(io.BytesIO(r.content)).extractall(out)
    assert (out / "lab").is_dir() and any((out / "lab").iterdir())  # the folder copy is there
    readme = (out / "README.md").read_text()
    cmds = _restore_block(readme)
    assert cmds[0] == "git clone lab.bundle lab-git", cmds
    for cmd in cmds:  # exactly as a person would type them, in the unzipped folder
        p = subprocess.run(
            cmd, shell=True, cwd=out, capture_output=True, text=True, env=GIT_ENV, check=False
        )
        assert p.returncode == 0, (cmd, p.stderr)
    restored = out / "lab-git"
    ours = subprocess.run(
        ["git", "-C", str(pdir), "log", "--format=%H"], capture_output=True, text=True, env=GIT_ENV
    ).stdout
    theirs = subprocess.run(
        ["git", "-C", str(restored), "log", "--format=%H"],
        capture_output=True,
        text=True,
        env=GIT_ENV,
    ).stdout
    assert theirs == ours and len(ours.splitlines()) >= 2
    # step 2 imports the folder with the history, by the same name
    assert "cairn vault import ./lab-git" in readme


def test_readme_without_bundle_imports_the_zip_folder(lab) -> None:
    """git is off: no bundle, and step 2 does not promise a git history."""
    r = lab["client"].get(f"{P}/export.zip", params={"history": 1}, headers=lab["h"])
    readme = zipfile.ZipFile(io.BytesIO(r.content)).read("README.md").decode()
    assert "lab-git" not in readme
    assert "cairn vault import ./lab " in readme and "with its git history" not in readme


def test_git_dir_name_never_clashes() -> None:
    def plan(slug: str) -> export_bundle.ExportPlan:
        return export_bundle.ExportPlan("p", slug, slug, Path("."), True, "", "x")

    assert plan("snow").git_dir == "snow-git"
    assert plan("tables").git_dir == "tables-git"
    g = plan("tables-export-git").git_dir  # not the slug, not the tables folder
    assert g not in ("tables-export-git", plan("tables-export-git").tables_dir)


def test_bundle_does_not_hold_the_project_git_lock(lab, vault_git, monkeypatch) -> None:
    """While git writes the bundle, another thread can take the project's git lock (commits
    of the project go on)."""
    pdir = _git_lab()
    real_run = gitops.run
    seen: dict[str, bool] = {}

    def run(p, *args, **kw):
        if args and args[0] == "bundle":
            got: list[bool] = []

            def other() -> None:
                lk = gitops.lock(pdir)
                ok = lk.acquire(timeout=2)
                got.append(ok)
                if ok:
                    lk.release()

            t = threading.Thread(target=other)
            t.start()
            t.join()
            seen["free"] = got == [True]
        return real_run(p, *args, **kw)

    monkeypatch.setattr(gitops, "run", run)
    dest = pdir.parent / "lab-test.bundle"
    try:
        path, why = export_bundle.make_bundle(pdir, dest)
        assert path == dest and why == "", why
        assert seen == {"free": True}
    finally:
        dest.unlink(missing_ok=True)


def test_parallel_bundles_of_one_project_run_one_at_a_time(lab, vault_git, monkeypatch) -> None:
    pdir = _git_lab()
    real_run = gitops.run
    now = {"n": 0, "max": 0}
    guard = threading.Lock()

    def run(p, *args, **kw):
        if args and args[0] == "bundle":
            with guard:
                now["n"] += 1
                now["max"] = max(now["max"], now["n"])
            try:
                return real_run(p, *args, **kw)
            finally:
                with guard:
                    now["n"] -= 1
        return real_run(p, *args, **kw)

    monkeypatch.setattr(gitops, "run", run)
    out = pdir.parent / "bundles-test"
    out.mkdir(exist_ok=True)
    results: list[tuple] = []
    try:
        threads = [
            threading.Thread(
                target=lambda i=i: results.append(
                    export_bundle.make_bundle(pdir, out / f"b{i}.bundle")
                )
            )
            for i in range(3)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(results) == 3 and all(p is not None for p, _ in results), results
        assert now["max"] == 1
    finally:
        shutil.rmtree(out, ignore_errors=True)


# --------------------------------------------------------------------------- Home "For you"


@pytest.fixture
def river(client, make_user, make_project, login, make_agent_token):
    ana = make_user("ana@example.org", "Ana Arts")
    p = make_project(ana, slug="river")
    login(client, ana)
    bot = make_agent_token(ana, scopes=("read", "write"))
    return {"slug": p.slug, "bot": bot}


def _run(client, slug, name, group="", headers=None) -> dict:
    body = {"name": name, "status": "running"}
    if group:
        body["group"] = group
    r = client.post(f"/api/projects/{slug}/runs", json=body, headers=headers or {})
    assert r.status_code == 201, r.text
    return r.json()


def _end(client, slug, run, status, reason="", headers=None) -> None:
    body = {"status": status}
    if reason:
        body["end_reason"] = reason
    r = client.patch(f"/api/projects/{slug}/runs/{run['id']}", json=body, headers=headers or {})
    assert r.status_code < 400, r.text


def _home_runs(client, slug) -> list[dict]:
    r = client.get(f"/api/projects/{slug}/home-summary")
    assert r.status_code == 200, r.text
    return r.json()["needs_you"]["runs"]


def test_home_labels_a_good_sweep_as_done(client, river) -> None:
    slug, bot = river["slug"], river["bot"]
    runs = [_run(client, slug, f"seed-{i}", "offgroup", bot) for i in range(2)]
    for r in runs:
        _end(client, slug, r, "done", headers=bot)
    (item,) = _home_runs(client, slug)
    assert item["title"] == "Runs in offgroup: sweep finished: 2 done"
    assert item["label"] == "Sweep done"


def test_home_labels_failed_groups_and_single_runs(client, river) -> None:
    slug, bot = river["slug"], river["bot"]
    g = [_run(client, slug, f"lr-{i}", "lr", bot) for i in range(2)]
    _end(client, slug, g[0], "failed", "CUDA out of memory", bot)
    solo = _run(client, slug, "solo")
    _end(client, slug, solo, "failed", "exit code 1")
    labels = {i["title"]: i["label"] for i in _home_runs(client, slug)}
    assert labels == {
        'Failed run "solo": exit code 1': "Run failed",
        "Runs in lr: 1 failed: OOM; 1 still running": "Runs failed",
    }


def test_home_labels_lost_and_reproduced_runs() -> None:
    """The label follows the alert, also for alerts that are not failures."""
    from types import SimpleNamespace as NS

    from cairn.api.home import _run_alert_label

    group = {"failed": 0, "lost": 0, "finished": True}
    assert _run_alert_label(NS(kind="run.updated", payload={}), group) == "Sweep done"
    assert _run_alert_label(NS(kind="run.updated", payload={}), {**group, "lost": 1}) == (
        "Runs lost"
    )
    assert _run_alert_label(NS(kind="run.reproduced", payload={}), None) == "Reproduced"
    assert _run_alert_label(NS(kind="run.lost", payload={}), None) == "Run lost"
    assert _run_alert_label(NS(kind="run.updated", payload={"status": "lost"}), None) == (
        "Run lost"
    )
    assert _run_alert_label(NS(kind="run.updated", payload={"status": "done"}), None) == (
        "Run done"
    )
