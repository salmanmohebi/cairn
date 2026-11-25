"""Review fixes (rfix-2, 2026-11-25) for runs, run files, the runs table and git push.

- A reproduction's verdict is computed again when the run's metrics arrive after its status
  (`cairn run --reproduces R` PATCHes status=done, then POSTs the metrics).
- The background W&B fetch after a tracker_url change uses the key of the person who set the
  URL, never the run creator's key (no confused deputy).
- report_reproduction (REST and MCP): a personal "log" token does not relink another person's
  run.
- CSV export -> import keeps text settings that look like numbers or JSON ("1.10", "0", "null").
- Every upload path refuses a text run file that holds a secret (as `cairn run --save` does).
- A push scans the commits the remote does not have yet, not only HEAD; the scan of the folder
  runs outside the folder's git lock and a slow scan is a GitError, not a 500.
"""

from __future__ import annotations

import gzip
import subprocess
import threading
import time

import pytest

from cairn.models.log import Run

P = "/api/projects/lab"
TOKEN = "ghp_" + "A1b2C3d4E5" * 4  # looks like a GitHub token


@pytest.fixture
def lab(make_user, make_project, add_member, make_user_token, new_client, login):
    ana = make_user("ana@example.org", "Ana")
    vic = make_user("vic@example.org", "Vic")
    p = make_project(ana, "private", slug="lab")
    add_member(p, vic, "editor")
    return {
        "ana": ana,
        "vic": vic,
        "p": p,
        "ana_c": login(new_client(), ana),
        "vic_c": login(new_client(), vic),
        "vic_log": make_user_token(vic, ("read", "log")),
    }


def _run(c, **kw):
    body = {"name": "r", "status": "done"}
    body.update(kw)
    r = c.post(f"{P}/runs", json=body)
    assert r.status_code == 201, r.text
    return r.json()


# --------------------------------------------------------------------------- reproductions


def test_verdict_is_computed_again_when_metrics_come_after_the_status(lab):
    c = lab["ana_c"]
    orig = _run(c, name="unet", metrics={"rmse": 0.5})
    new = _run(c, name="again", status="running", rerun_of=orig["id"], rerun_kind="reproduce")
    # the CLI: first the status ...
    c.patch(f"{P}/runs/{new['id']}", json={"status": "done"})
    first = c.get(f"{P}/runs/{orig['id']}").json()["reproductions"]
    assert first[0]["verdict"] == "not_comparable"
    # ... then the metrics
    r = c.post(f"{P}/runs/{new['id']}/metrics", json={"metrics": {"rmse": 0.501}})
    assert r.status_code == 200, r.text
    reps = c.get(f"{P}/runs/{orig['id']}").json()["reproductions"]
    assert len(reps) == 1 and reps[0]["verdict"] == "reproduced"
    # the same numbers again: no second event
    c.post(f"{P}/runs/{new['id']}/metrics", json={"metrics": {"rmse": 0.501}})
    events = c.get(f"{P}/runs/{orig['id']}").json()["reproductions"]
    assert events[0]["verdict"] == "reproduced"
    # a PATCH of metrics only (no status change) also updates the verdict
    c.patch(f"{P}/runs/{new['id']}", json={"metrics": {"rmse": 0.9}})
    reps = c.get(f"{P}/runs/{orig['id']}").json()["reproductions"]
    assert reps[0]["verdict"] == "differs"


def test_personal_log_token_does_not_relink_another_persons_run(lab, client, db):
    from cairn.mcp_server import run_tool

    c = lab["ana_c"]
    orig = _run(c, name="unet", metrics={"rmse": 0.5})
    anas = _run(c, name="ana-other", metrics={"rmse": 0.5})
    h = dict(lab["vic_log"])
    r = client.post(f"{P}/runs/{orig['id']}/reproductions", json={"new_run": anas["id"]},
                    headers=h)  # fmt: skip
    assert r.status_code == 201, r.text
    db.rollback()
    assert db.get(Run, anas["id"]).rerun_of_id is None  # Ana's run is not changed
    run_tool("report_reproduction", lab["vic_log"].token, project="lab", run=orig["id"],
             new_run=anas["id"])  # fmt: skip
    db.rollback()
    assert db.get(Run, anas["id"]).rerun_of_id is None
    # Vic's own run (made with the same log token) is linked
    mine = client.post(f"{P}/runs", json={"name": "vic-run", "status": "done",
                                          "metrics": {"rmse": 0.5}}, headers=h)  # fmt: skip
    assert mine.status_code == 201, mine.text
    client.post(f"{P}/runs/{orig['id']}/reproductions", json={"new_run": mine.json()["id"]},
                headers=h)  # fmt: skip
    db.rollback()
    assert db.get(Run, mine.json()["id"]).rerun_of_id == orig["id"]


# --------------------------------------------------------------------------- W&B fetch


def test_background_wandb_fetch_uses_the_key_of_who_set_the_url(lab, db, monkeypatch):
    from cairn import wandb_client
    from cairn.models import UserSecret
    from cairn.secrets import encrypt

    db.add(UserSecret(user_id=lab["ana"].id, kind="wandb", ciphertext=encrypt("ana-wandb-key"),
                      meta={}))  # fmt: skip
    db.commit()
    used: list[str] = []

    class FakeRun:
        summary = {"private_metric": 0.99}
        config = {"private_lr": 0.1}

    class FakeClient:
        def __init__(self, key, *a, **kw):
            used.append(key)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

        def get_run(self, *args):
            return FakeRun()

    monkeypatch.setattr(wandb_client, "WandbClient", FakeClient)
    run = _run(lab["ana_c"], name="ana-run", metrics={"rmse": 0.5})
    url = "https://wandb.ai/ana-private/secret-proj/runs/abc123"
    # Vic (an editor, no W&B key) points Ana's run at Ana's private W&B run
    r = lab["vic_c"].patch(f"{P}/runs/{run['id']}", json={"tracker_url": url})
    assert r.status_code == 200, r.text
    assert used == []  # Ana's key is not used for Vic's change
    db.rollback()
    row = db.get(Run, run["id"])
    assert "private_metric" not in (row.metrics or {}) and "private_lr" not in (row.config or {})
    # Ana sets it herself: her own key is used
    lab["ana_c"].patch(f"{P}/runs/{run['id']}", json={"tracker_url": url + "x"})
    assert used == ["ana-wandb-key"]
    db.rollback()
    assert db.get(Run, run["id"]).metrics["private_metric"] == 0.99


# --------------------------------------------------------------------------- runs table


def test_csv_round_trip_keeps_text_settings(lab, db):
    c = lab["ana_c"]
    cfg = {"version": "1.10", "gpu": "0", "tag": "null", "flag": "true", "lst": "[1, 2]",
           "neg": "-x", "lr": 0.001, "layers": 4}  # fmt: skip
    run = _run(c, name="text-cfg", config=cfg, metrics={"rmse": 0.5})
    csv_text = c.get(f"{P}/runs", params={"format": "csv"}).text
    r = c.post(f"{P}/import/runs", json={"text": csv_text, "options": {"filename": "runs.csv"}})
    assert r.status_code == 200, r.text
    db.rollback()
    row = db.get(Run, run["id"])
    assert row.config == cfg, row.config
    out = r.json()
    assert not any(i.get("status") == "updated" for i in out.get("items", [])), out
    # an edited text setting stays text
    edited = csv_text.replace("1.10", "1.20")
    c.post(f"{P}/import/runs", json={"text": edited, "options": {"filename": "runs.csv"}})
    db.rollback()
    assert db.get(Run, run["id"]).config["version"] == "1.20"


# --------------------------------------------------------------------------- run files


def test_every_upload_path_refuses_a_text_file_with_a_secret(lab):
    c = lab["ana_c"]
    run = _run(c, name="files")
    url = f"{P}/runs/{run['id']}/attachments"
    bad = f"step 1 loss 0.5\nexport GITHUB_TOKEN={TOKEN}\n".encode()
    r = c.post(url, files={"file": ("train.log", bad, "text/plain")}, data={"caption": "train.log"})
    assert r.status_code == 422 and "secret" in r.json()["detail"], r.text
    gz = gzip.compress(b'{"step": 1}\n{"token": "' + TOKEN.encode() + b'"}\n')
    r = c.post(url, files={"file": ("m.jsonl.gz", gz, "application/gzip")})
    assert r.status_code == 422, r.text
    ok = c.post(url, files={"file": ("train.log", b"step 1 loss 0.5\n", "text/plain")})
    assert ok.status_code == 201, ok.text
    # attachments on other things too (the same save_attachment)
    from cairn import attachments as atts

    with pytest.raises(atts.AttachmentError) as e:
        atts.refuse_secret("notes.md", "text/markdown", TOKEN.encode())
    assert e.value.status == 422
    atts.refuse_secret("fig.png", "image/png", TOKEN.encode())  # images are not scanned


# --------------------------------------------------------------------------- git push


def _git(pdir, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=T", "-c", "user.email=t@x", "-C", str(pdir), *args],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip


@pytest.fixture
def folder(vault_git, lab, tmp_path):
    from cairn.vault import engine, flush_commits

    vault_git.vault_local_remotes = True
    lab["ana_c"].post(f"{P}/ideas", json={"title": "First"})
    flush_commits()
    pdir = engine.project_dir("lab")
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    return pdir, remote


def test_push_refuses_a_secret_in_an_earlier_unpushed_commit(folder):
    from cairn.vault import gitops

    pdir, remote = folder
    (pdir / "notes").mkdir(exist_ok=True)
    (pdir / "notes" / "setup.md").write_text(f"token: {TOKEN}\n")
    _git(pdir, "add", "notes/setup.md")
    _git(pdir, "commit", "-q", "-m", "add setup")
    bad = _git(pdir, "rev-parse", "--short", "HEAD").strip()
    (pdir / "notes" / "setup.md").write_text("token: (removed)\n")
    _git(pdir, "commit", "-q", "-am", "remove the token")
    assert gitops.rescan_secrets(pdir) == []  # HEAD and the folder are clean
    with pytest.raises(gitops.SecretBlocked) as e:
        gitops.push(pdir, str(remote))
    assert bad in str(e.value) and "notes/setup.md" in str(e.value)
    assert _git(remote, "for-each-ref").strip() == ""  # nothing was pushed


def test_push_of_a_history_the_remote_already_has_is_allowed(folder):
    from cairn.vault import gitops

    pdir, remote = folder
    (pdir / "notes").mkdir(exist_ok=True)
    (pdir / "notes" / "old.md").write_text(f"token: {TOKEN}\n")
    _git(pdir, "add", "notes/old.md")
    _git(pdir, "commit", "-q", "-m", "old secret")
    (pdir / "notes" / "old.md").write_text("clean\n")
    _git(pdir, "commit", "-q", "-am", "cleaned")
    branch = _git(pdir, "rev-parse", "--abbrev-ref", "HEAD").strip()
    _git(pdir, "push", "-q", str(remote), f"HEAD:{branch}")  # pushed before this check existed
    (pdir / "notes" / "new.md").write_text("new and clean\n")
    _git(pdir, "add", "notes/new.md")
    _git(pdir, "commit", "-q", "-m", "new")
    assert gitops.push(pdir, str(remote)) == branch
    assert "new" in _git(remote, "log", "--format=%s", branch)
    # the next push only looks at what is new
    (pdir / "notes" / "newer.md").write_text("newer\n")
    _git(pdir, "add", "notes/newer.md")
    _git(pdir, "commit", "-q", "-m", "newer")
    assert gitops.push(pdir, str(remote)) == branch


def test_scan_runs_outside_the_git_lock_and_a_slow_scan_is_a_git_error(folder, monkeypatch):
    from cairn.vault import gitops

    pdir, remote = folder
    gitops._head_scans.pop(str(pdir), None)
    free: list[bool] = []
    real = gitops.has_secret

    def probe(data: bytes) -> bool:
        def other() -> None:
            got = gitops.lock(pdir).acquire(timeout=2)
            free.append(got)
            if got:
                gitops.lock(pdir).release()

        t = threading.Thread(target=other)
        t.start()
        t.join()
        return real(data)

    monkeypatch.setattr(gitops, "has_secret", probe)
    gitops._head_secrets(pdir)
    assert free and all(free)  # another thread could take the lock while the scan ran
    # a scan that takes too long: a GitError (the API answers 502 / shows the known list)
    gitops._head_scans.pop(str(pdir), None)
    monkeypatch.setattr(gitops, "_SCAN_TIMEOUT_S", 0.2, raising=False)

    def slow(data: bytes) -> bool:
        time.sleep(0.5)
        return False

    monkeypatch.setattr(gitops, "has_secret", slow)
    with pytest.raises(gitops.GitError, match="too long"):
        gitops.push(pdir, str(remote))


def test_head_scan_reads_only_the_changed_blobs(folder, monkeypatch):
    from cairn.vault import gitops

    pdir, _remote = folder
    gitops._head_scans.pop(str(pdir), None)
    gitops._head_secrets(pdir)  # the full scan once
    seen: list[bytes] = []
    real = gitops.has_secret

    def count(data: bytes) -> bool:
        seen.append(data)
        return real(data)

    monkeypatch.setattr(gitops, "has_secret", count)
    (pdir / "notes").mkdir(exist_ok=True)
    (pdir / "notes" / "a.md").write_text(f"x {TOKEN}\n")
    _git(pdir, "add", "notes/a.md")
    _git(pdir, "commit", "-q", "-m", "a")
    assert "notes/a.md" in gitops._head_secrets(pdir)
    assert len(seen) == 1  # only the new blob
    _git(pdir, "rm", "-q", "notes/a.md")
    _git(pdir, "commit", "-q", "-m", "rm a")
    assert "notes/a.md" not in gitops._head_secrets(pdir)


def test_a_git_call_that_times_out_is_a_git_error(folder, monkeypatch):
    """A slow git command (push, fetch, rev-list) raises GitError, which the vault routes turn
    into a clear message, not subprocess.TimeoutExpired (a 500)."""
    from cairn.vault import gitops

    pdir, _remote = folder
    real = subprocess.run

    def too_slow(cmd, *a, **kw):
        if "rev-list" in cmd:
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout") or 1)
        return real(cmd, *a, **kw)

    monkeypatch.setattr(gitops.subprocess, "run", too_slow)
    with pytest.raises(gitops.GitError, match="too long"):
        gitops.run(pdir, "rev-list", "HEAD", check=False)
