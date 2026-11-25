"""Scenario 48: edit a step or doc Markdown file "in Obsidian" (front matter + body) -> the
change appears in the web after the watcher picks it up; History shows it as a file edit.

Needs CAIRN_E2E_VAULT_DIR (the server's CAIRN_VAULT_DIR) and a server with
CAIRN_VAULT_WATCH=true and CAIRN_VAULT_GIT=true.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from conftest import BASE, PASSWORD, register, wait_until

VAULT = os.environ.get("CAIRN_E2E_VAULT_DIR")
pytestmark = pytest.mark.skipif(not VAULT, reason="CAIRN_E2E_VAULT_DIR not set")


def find_file(slug: str, item_id: str, sub: str = "") -> Path:
    root = Path(VAULT) / slug / sub
    for f in root.rglob("*.md"):
        if ".git" in f.parts or ".cairn" in f.parts:
            continue
        if item_id in f.read_text(encoding="utf-8", errors="replace"):
            return f
    raise AssertionError(f"no file with {item_id} under {root}")


def test_step_file_edit_reaches_web_and_history():
    ann = register("Ann Vault")
    slug = ann.project()
    base = f"/api/projects/{slug}"
    st = ann.post(
        f"{base}/steps",
        json={"title": "Original title", "why": "original why", "how": "original how"},
    ).json()
    f = wait_until(lambda: _maybe(lambda: find_file(slug, st["id"], "steps")), 10)
    assert f, "step file was not written"
    rel = str(f.relative_to(Path(VAULT) / slug))
    # wait until Cairn committed its own write
    wait_until(lambda: ann.get(f"{base}/files/history", params={"path": rel}).json()["items"], 10)
    text = f.read_text(encoding="utf-8")
    new = re.sub(r"^title: .*$", "title: Edited in Obsidian", text, count=1, flags=re.M)
    new = new.replace("original why", "why edited by hand")
    assert new != text
    f.write_text(new, encoding="utf-8")

    def changed():
        s = ann.get(f"{base}/steps/{st['id']}").json()
        return s if s["title"] == "Edited in Obsidian" else None

    s = wait_until(changed, 20)
    assert s, (
        f"the web API still shows {ann.get(f'{base}/steps/{st[chr(105) + chr(100)]}').json()['title']!r}"
    )
    assert "why edited by hand" in (s.get("why") or ""), s.get("why")
    hist = wait_until(
        lambda: (lambda h: h if len(h) >= 2 else None)(
            ann.get(f"{base}/files/history", params={"path": rel}).json()["items"]
        ),
        20,
    )
    assert hist, "no new commit for the hand edit"
    top = hist[0]
    print("history:", [(h["author"], h["message"]) for h in hist])
    assert re.search(r"outside|by hand|file|edit", top["message"] + top["author"], re.I), top

    # the web page shows the new title (Playwright)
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
            page.goto(f"{BASE}/p/{slug}/steps/{st['id']}")
            page.get_by_text("Edited in Obsidian").first.wait_for(timeout=15000)
            page.get_by_text("why edited by hand").first.wait_for(timeout=5000)
        finally:
            b.close()


def test_doc_file_edit_reaches_api():
    ann = register("Ann Doc")
    slug = ann.project()
    base = f"/api/projects/{slug}"
    d = ann.post(f"{base}/docs", json={"title": "Plan", "body": "First line.\n"}).json()
    f = wait_until(lambda: _maybe(lambda: find_file(slug, d["id"])), 10)
    assert f, "doc file was not written"
    text = f.read_text(encoding="utf-8")
    f.write_text(text.replace("First line.", "First line, edited in Obsidian."), encoding="utf-8")
    key = d.get("slug") or d["id"]
    got = wait_until(
        lambda: "edited in Obsidian" in (ann.get(f"{base}/docs/{key}").json().get("body") or ""), 20
    )
    assert got, ann.get(f"{base}/docs/{key}").json().get("body")


def _maybe(fn):
    try:
        return fn()
    except AssertionError:
        return None
