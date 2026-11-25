"""Scenario 50: `cairn vault lint` reports broken [[links]] and bad front matter without
changing files; git History / Restore brings back an old version of a file (REST, MCP twin
`file_history`, and the web History panel).

Also checks that History names the real author of an item change (AGENTS.md: "Every file
change is saved in git with you as the author").
Needs CAIRN_E2E_VAULT_DIR and CAIRN_E2E_DB_URL (lint runs on the server machine).
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from conftest import BASE, PASSWORD, Mcp, register, wait_until

SHOTS = Path(os.environ.get("CAIRN_E2E_SHOTS") or tempfile.gettempdir()) / "cairn-e2e-shots"
SHOTS.mkdir(parents=True, exist_ok=True)
VAULT = os.environ.get("CAIRN_E2E_VAULT_DIR")
DB_URL = os.environ.get("CAIRN_E2E_DB_URL")
PY = os.environ.get("CAIRN_E2E_PYTHON", sys.executable)
pytestmark = pytest.mark.skipif(not (VAULT and DB_URL), reason="needs vault dir and DB url")


def _env() -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "CAIRN_DATABASE_URL": DB_URL,
        "CAIRN_VAULT_DIR": VAULT,
        "CAIRN_VAULT_WATCH": "false",
        "CAIRN_DB_INIT": "none",
        "CAIRN_BACKGROUND_JOBS": "false",
        "CAIRN_ENV": "dev",
        "CAIRN_ATTACHMENTS_DIR": str(Path(VAULT).parent / "attachments"),
        "HOME": str(Path(VAULT).parent),
    }
    if os.environ.get("CAIRN_E2E_PYTHONPATH"):
        env["PYTHONPATH"] = os.environ["CAIRN_E2E_PYTHONPATH"]
    return env


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_lint_reports_without_changing_files():
    ann = register("Ann Lint")
    slug = ann.project()
    base = f"/api/projects/{slug}"
    ann.post(f"{base}/docs", json={"title": "Plan", "body": "ok"})
    st = ann.post(f"{base}/steps", json={"title": "Good step", "why": "w"}).json()
    time.sleep(2)
    pdir = Path(VAULT) / slug
    # a broken link in a free note, and bad front matter in an item file
    note = pdir / "notes" / "broken-link.md"
    note.parent.mkdir(exist_ok=True)
    note.write_text("# Note\n\nSee [[no-such-note-xyz]] and [[issue:999]].\n", encoding="utf-8")
    step_file = next(f for f in (pdir / "steps").rglob("*.md") if st["id"] in f.read_text())
    text = step_file.read_text(encoding="utf-8")
    step_file.write_text(text.replace("status: done", "status: banana", 1), encoding="utf-8")
    # a broken link in the front matter of an item file
    d = ann.post(f"{base}/decisions", json={"title": "Use ERA5", "decision": "x"}).json()
    time.sleep(2)
    dec_file = next((pdir / "decisions").glob("*.md"))
    dt = dec_file.read_text(encoding="utf-8")
    dec_file.write_text(
        dt.replace("\n---\n", '\nrelated: ["[[no-such-item-abc]]"]\n---\n', 1), encoding="utf-8"
    )
    assert d["number"]
    bad_yaml = pdir / "docs" / "bad-yaml.md"
    bad_yaml.write_text("---\ntitle: [unclosed\nid: x\n---\nbody\n", encoding="utf-8")
    time.sleep(3)  # the watcher reads them (and records problems)
    shas = {p: _sha(p) for p in (note, step_file, bad_yaml, dec_file)}
    p = subprocess.run(
        [PY, "-m", "cairn.cli", "vault", "lint", "-p", slug],
        env=_env(),
        capture_output=True,
        text=True,
        timeout=180,
    )
    out = p.stdout + p.stderr
    print(out)
    assert p.returncode == 1, out
    assert {q: _sha(q) for q in shas} == shas, "lint changed a file"
    problems = []
    if dec_file.name not in out:
        problems.append("broken [[link]] in front matter (related:) not reported")
    if "broken-link.md" not in out:
        problems.append("broken [[link]] in the body of a note not reported")
    if step_file.name not in out:
        problems.append("bad status value not reported")
    if "bad-yaml.md" not in out:
        problems.append("broken YAML front matter not reported")
    assert not problems, "\n".join(problems) + "\n" + out


def test_history_and_restore():
    ann = register("Ann History")
    slug = ann.project()
    base = f"/api/projects/{slug}"
    d = ann.post(f"{base}/docs", json={"title": "Methods", "body": "Version one.\n"}).json()
    key = d.get("slug") or d["id"]
    time.sleep(2)
    d2 = ann.put(
        f"{base}/docs/{key}", json={"base_version": d["version"], "body": "Version two.\n"}
    ).json()
    time.sleep(2)
    ann.put(f"{base}/docs/{key}", json={"base_version": d2["version"], "body": "Version three.\n"})
    rel = f"docs/{key}.md"
    hist = wait_until(
        lambda: (lambda h: h if len(h) >= 3 else None)(
            ann.get(f"{base}/files/history", params={"path": rel}).json()["items"]
        ),
        15,
    )
    assert hist and len(hist) >= 3, ann.get(f"{base}/files/history", params={"path": rel}).text
    oldest = hist[-1]["sha"]
    at = ann.get(f"{base}/files/at", params={"path": rel, "sha": oldest}).json()
    assert "Version one." in at["content"]
    r = ann.post(f"{base}/files/restore", json={"path": rel, "sha": oldest})
    assert r.status_code == 200, r.text
    assert "Version one." in ann.get(f"{base}/docs/{key}").json()["body"]
    assert "Version one." in (Path(VAULT) / slug / rel).read_text()
    hist2 = wait_until(
        lambda: (lambda h: h if len(h) > len(hist) else None)(
            ann.get(f"{base}/files/history", params={"path": rel}).json()["items"]
        ),
        15,
    )
    assert hist2, "restore made no new commit"
    # MCP twin: file_history sees the same commits
    m = Mcp(ann.agent(slug)["token"])
    fh = m.call("file_history", project=slug, path=rel)
    assert len(fh.get("items") or fh.get("commits") or []) >= len(hist), fh

    # web: the History view of the file lists the versions
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        try:
            page.goto(f"{BASE}/login")
            page.get_by_label(re.compile("e-?mail", re.I)).fill(ann.email)
            page.get_by_label(re.compile("password", re.I)).fill(PASSWORD)
            page.get_by_role("button", name=re.compile("log in|sign in", re.I)).click()
            page.wait_for_url(re.compile(r"^(?!.*/login).*$"), timeout=15000)
            page.goto(f"{BASE}/p/{slug}/files/{rel}?tab=history")
            versions = page.get_by_role("list", name="Versions of this file")
            versions.wait_for(timeout=15000)
            assert versions.get_by_role("button").count() >= 4
            versions.get_by_role("button").nth(1).click()  # "Version three"
            page.get_by_role("button", name="Restore this version").click()
            page.get_by_role("dialog").get_by_role("button", name="Restore").click()
            page.get_by_role("dialog").wait_for(state="hidden", timeout=10000)
            page.screenshot(path=str(SHOTS / "s50-history.png"))
        finally:
            b.close()
    body = wait_until(lambda: "Version three." in ann.get(f"{base}/docs/{key}").json()["body"], 10)
    assert body, ann.get(f"{base}/docs/{key}").json()["body"]
    if False:
        try:
            pass
        finally:
            b.close()


def test_history_names_the_real_author():
    """An agent's change to an issue file must be committed with the agent as author."""
    ann = register("Ann Author")
    slug = ann.project()
    base = f"/api/projects/{slug}"
    iss = ann.post(f"{base}/issues", json={"title": "NaN tiles", "kind": "data_bug"}).json()
    full = ann.token(ann.agent(slug)["id"], ["read", "write"], slug)
    m = Mcp(full["token"])
    time.sleep(2)
    m.call("update_issue", project=slug, issue=str(iss["number"]), status="closed")
    rel = next(
        str(f.relative_to(Path(VAULT) / slug)) for f in (Path(VAULT) / slug / "issues").glob("*.md")
    )
    hist = wait_until(
        lambda: (lambda h: h if len(h) >= 2 else None)(
            ann.get(f"{base}/files/history", params={"path": rel}).json()["items"]
        ),
        15,
    )
    assert hist, "no commit for the agent's change"
    top = hist[0]
    assert "(for Ann Author)" in top["author"], (
        f"the change is committed as {top['author']!r}: {top['message']!r}"
    )


def test_lint_reports_broken_ref_link_in_an_item_body():
    """A doc and a step whose Markdown body links to an item that does not exist
    ([[issue:999]], [[run:no-such-run]]): Cairn shows these as links, so lint should say they
    point to nothing (the free-note case above is the Obsidian [[note]] style)."""
    ann = register("Ann Lint2")
    slug = ann.project()
    base = f"/api/projects/{slug}"
    ann.post(f"{base}/docs", json={"title": "Plan", "body": "See [[issue:999]] first.\n"})
    ann.post(
        f"{base}/steps", json={"title": "Train", "why": "w", "how": "Like [[run:no-such-run]]."}
    )
    time.sleep(2)
    p = subprocess.run(
        [PY, "-m", "cairn.cli", "vault", "lint", "-p", slug],
        env=_env(),
        capture_output=True,
        text=True,
        timeout=180,
    )
    out = p.stdout + p.stderr
    print(out)
    assert "issue:999" in out and "no-such-run" in out, f"broken body links not reported:\n{out}"
