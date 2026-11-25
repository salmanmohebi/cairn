"""Scenario 51: export.zip opens in Obsidian with working wikilinks; "Push now" to a git remote
works and never pushes secrets (the secret scan blocks them).

The push uses a local bare repo, so the server needs CAIRN_VAULT_LOCAL_REMOTES=true and must
run on this machine (skipped otherwise).
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import time
import zipfile
from pathlib import Path

import pytest

from conftest import Mcp, register, uid

WIKILINK = re.compile(r"\[\[([^\]|#]+)(?:[#|][^\]]*)?\]\]")
FAKE_GH = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"


def rich_project():
    ann = register("Ann Export")
    slug = ann.project()
    base = f"/api/projects/{slug}"
    ds = ann.post(f"{base}/datasets", json={"name": f"ERA5 {uid(4)}"}).json()
    run = ann.post(
        f"{base}/runs",
        json={"name": f"unet-{uid(4)}", "status": "done", "inputs": [f"dataset:{ds['slug']}"]},
    ).json()
    ann.post(
        f"{base}/steps",
        json={
            "title": "Train",
            "why": "w",
            "inputs": [f"dataset:{ds['slug']}"],
            "outputs": [f"run:{run['id']}"],
        },
    )
    res = ann.post(
        f"{base}/findings",
        json={"title": "UNet wins", "body": "x", "evidence": [f"run:{run['id']}"]},
    ).json()
    iss = ann.post(f"{base}/issues", json={"title": "NaN tiles", "kind": "data_bug"}).json()
    ann.post(f"{base}/issues/{iss['number']}/affects", json={"ref": f"dataset:{ds['slug']}"})
    ann.post(
        f"{base}/docs",
        json={
            "title": "Plan",
            "body": f"See [[issue:{iss['number']}]] and "
            f"[[result:{res['id']}]] and [[run:{run['name']}]].",
        },
    )
    ann.post(
        f"{base}/decisions",
        json={"title": "Use ERA5", "decision": "ok", "related": [f"issue:{iss['number']}"]},
    )
    return ann, slug


CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)
REF = re.compile(r"^[a-z_]+:[^/]+$")  # Cairn refs such as issue:1, run:<name>


def _export_links():
    ann, slug = rich_project()
    time.sleep(2)
    r = ann.get(f"/api/projects/{slug}/export.zip")
    assert r.status_code == 200, r.text
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    assert any(n.endswith("project.md") for n in names), names[:20]
    stems = {Path(n).stem.lower() for n in names} | {Path(n).name.lower() for n in names}
    links = []  # (file, target, resolves)
    for n in (x for x in names if x.endswith(".md")):
        text = CODE.sub("", z.read(n).decode("utf-8", "replace"))  # Obsidian ignores code
        for target in WIKILINK.findall(text):
            t = target.strip().lower()
            ok = t in stems or Path(t).stem in stems or t.split("/")[-1] in stems
            links.append((n, target, ok))
    return links


def test_export_file_links_resolve():
    """Links to file names (front matter: inputs, evidence, mentions...) open in Obsidian."""
    links = _export_links()
    file_links = [x for x in links if not REF.match(x[1].strip())]
    assert len(file_links) >= 5, f"only {len(file_links)} file links in the export"
    bad = [(n, t) for n, t, ok in file_links if not ok]
    assert not bad, f"file links that Obsidian cannot open: {bad}"


def test_export_body_ref_links_open_in_obsidian():
    """[[issue:1]] / [[run:<name>]] typed in a body (the style AGENTS.md asks agents to use)
    are links in Cairn; in Obsidian they point to no file (":" is not allowed in file names)."""
    links = _export_links()
    bad = [(n.split("/", 1)[-1], t) for n, t, ok in links if REF.match(t.strip()) and not ok]
    assert not bad, f"body links that are dead in Obsidian: {bad}"


def _git(*a, cwd=None):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, timeout=60)


def test_push_now_and_secret_scan(tmp_path):
    ann, slug = rich_project()
    base = f"/api/projects/{slug}"
    bare = tmp_path / "remote.git"
    assert _git("init", "--bare", "-b", "main", str(bare)).returncode == 0
    r = ann.put(f"{base}/vault/remote", json={"remote": str(bare)})
    if r.status_code == 400 and "CAIRN_VAULT_LOCAL_REMOTES" in r.text:
        pytest.skip("server does not allow local remotes")
    if r.status_code == 400:
        r = ann.put(f"{base}/vault/remote", json={"remote": f"file://{bare}"})
    assert r.status_code == 200, r.text
    time.sleep(2)
    r = ann.post(f"{base}/vault/push", json={})
    assert r.status_code == 200, r.text
    log = _git("--git-dir", str(bare), "log", "--all", "--oneline")
    assert log.returncode == 0 and log.stdout.strip(), log.stderr
    n1 = len(log.stdout.splitlines())

    # a secret enters the folder three ways: a person's doc (REST), an agent (MCP), a hand edit
    ann.post(f"{base}/docs", json={"title": "Keys", "body": f"token {FAKE_GH} for the API"})
    m = Mcp(ann.agent(slug)["token"])
    m.call("log_step", project=slug, title="Fetch", why="w", how=f"used {FAKE_GH}")
    vault = os.environ.get("CAIRN_E2E_VAULT_DIR")
    if vault:
        (Path(vault) / slug / "notes").mkdir(exist_ok=True)
        (Path(vault) / slug / "notes" / "creds.md").write_text(
            f"# creds\n\nAWS AKIAABCDEFGHIJKLMNOP and {FAKE_GH}\n", encoding="utf-8"
        )
    ann.post(f"{base}/steps", json={"title": "Clean step", "why": "after the secret"})
    time.sleep(4)
    r = ann.post(f"{base}/vault/push", json={})
    print("second push:", r.status_code, r.text[:300])
    # either the push is refused with a clear reason, or it goes out without the secret
    if r.status_code != 200:
        assert "secret" in r.text.lower(), r.text
        st = ann.get(f"{base}/vault/status").json()
        assert "secret" in str(st).lower(), st
    pushed_ok = r.status_code == 200
    grep = _git(
        "--git-dir",
        str(bare),
        "grep",
        "-l",
        "ghp_A1b2",
        *_git("--git-dir", str(bare), "rev-list", "--all").stdout.split(),
    )
    assert FAKE_GH not in grep.stdout and not grep.stdout.strip(), (
        f"a secret reached the remote: {grep.stdout[:500]}"
    )
    grep2 = _git(
        "--git-dir",
        str(bare),
        "grep",
        "-l",
        "AKIAABCDEFGHIJKLMNOP",
        *_git("--git-dir", str(bare), "rev-list", "--all").stdout.split(),
    )
    assert not grep2.stdout.strip(), f"AWS key reached the remote: {grep2.stdout[:300]}"
    if not pushed_ok:
        # remove the secrets, then Push now works again and the remote never saw them
        docs = ann.get(f"{base}/docs").json()["items"]
        keys = next(d for d in docs if d["title"] == "Keys")
        full = ann.get(f"{base}/docs/{keys.get('slug') or keys['id']}").json()
        r = ann.put(
            f"{base}/docs/{keys.get('slug') or keys['id']}",
            json={"base_version": full["version"], "body": "token removed"},
        )
        assert r.status_code == 200, r.text
        if vault:
            (Path(vault) / slug / "notes" / "creds.md").unlink()
        time.sleep(4)
        r = ann.post(f"{base}/vault/push", json={})
        assert r.status_code == 200, f"push after removing the secrets: {r.text}"
        revs = _git("--git-dir", str(bare), "rev-list", "--all").stdout.split()
        g = _git("--git-dir", str(bare), "grep", "-l", "ghp_A1b2", *revs)
        assert not g.stdout.strip(), f"the secret is in the pushed history: {g.stdout[:400]}"
        log2 = _git("--git-dir", str(bare), "log", "--all", "--oneline")
        assert len(log2.stdout.splitlines()) > n1, "nothing new was pushed"


def test_hand_added_secret_never_reaches_the_remote(tmp_path):
    """A note with a secret saved in the folder by hand (Obsidian), then deleted again: the
    secret must not be in the local git history nor in the remote after Push now.

    At 029f0a8 the note is committed to the local history; Push now is refused only by an
    in-memory list, so after a server restart Push now sent the secret to the remote (fixed)."""
    vault = os.environ.get("CAIRN_E2E_VAULT_DIR")
    if not vault:
        pytest.skip("CAIRN_E2E_VAULT_DIR not set")
    ann = register("Ann Secret")
    slug = ann.project()
    base = f"/api/projects/{slug}"
    bare = tmp_path / "remote.git"
    assert _git("init", "--bare", "-b", "main", str(bare)).returncode == 0
    r = ann.put(f"{base}/vault/remote", json={"remote": str(bare)})
    if r.status_code == 400:
        pytest.skip(f"local remotes not allowed: {r.text}")
    time.sleep(2)
    assert ann.post(f"{base}/vault/push", json={}).status_code == 200
    pdir = Path(vault) / slug
    (pdir / "notes").mkdir(exist_ok=True)
    note = pdir / "notes" / "creds.md"
    note.write_text(f"# creds\n\nGitHub {FAKE_GH}\n", encoding="utf-8")
    time.sleep(5)  # watcher + commit
    local = _git("log", "-p", "--all", cwd=pdir).stdout
    in_local = FAKE_GH in local
    note.unlink()
    time.sleep(5)
    r = ann.post(f"{base}/vault/push", json={})
    revs = _git("--git-dir", str(bare), "rev-list", "--all").stdout.split()
    remote = _git("--git-dir", str(bare), "log", "-p", "--all").stdout
    assert FAKE_GH not in remote, (
        f"the secret reached the remote (push answer {r.status_code}); {len(revs)} commits"
    )
    assert not in_local, "the secret was committed to the local git history of the folder"
