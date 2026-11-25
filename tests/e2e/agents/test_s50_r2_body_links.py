"""Scenario 50, round 2: `cairn vault lint` and [[links]] in Markdown bodies, as an Obsidian user
writes them. Every broken link must be reported; good links (aliases, headings, block refs,
embeds of files that exist, doc titles, items that exist, links inside code) must not be.
Lint changes no file and exits 1 only when there is a problem.
Needs CAIRN_E2E_VAULT_DIR and CAIRN_E2E_DB_URL (lint runs on the server machine).
"""

from __future__ import annotations

import hashlib
import subprocess
import time
from pathlib import Path

import pytest
from test_s50_lint_history import DB_URL, PY, VAULT, _env

from conftest import register

pytestmark = pytest.mark.skipif(not (VAULT and DB_URL), reason="needs vault dir and DB url")


def _lint(slug: str) -> tuple[int, str]:
    p = subprocess.run(
        [PY, "-m", "cairn.cli", "vault", "lint", "-p", slug],
        env=_env(),
        capture_output=True,
        text=True,
        timeout=180,
    )
    return p.returncode, p.stdout + p.stderr


def _tree_hash(pdir: Path) -> dict[str, str]:
    return {
        str(f.relative_to(pdir)): hashlib.sha256(f.read_bytes()).hexdigest()
        for f in pdir.rglob("*")
        if f.is_file() and ".git" not in f.parts
    }


GOOD = """# Good links

- note: [[ideas-list]], [[ideas-list|my ideas]], [[ideas-list#Second]], [[ideas-list^abc123]]
- path: [[notes/ideas-list]], [[notes/ideas-list.md]]
- case: [[Ideas-List]]
- doc title: [[Plan]]
- items: [[issue:{issue}]], [[dataset:{ds}]], [[issue:{issue}|the NaN bug]]
- embed: ![[notes/figure.png]]
- self heading: [[#Good links]]

Inline code: `[[not-a-link-inline]]`

```
[[not-a-link-fenced]]
```
"""

BAD = """# Bad links

- [[missing-note-r2]]
- [[missing-note-r2b|alias]]
- [[missing-note-r2c#Heading]]
- [[issue:9999]]
- [[dataset:no-such-ds]]
- ![[notes/no-such-figure.png]]
"""


def test_body_links_good_and_bad():
    ann = register("Ann Lint r2")
    slug = ann.project()
    base = f"/api/projects/{slug}"
    ann.post(f"{base}/docs", json={"title": "Plan", "body": "plan text"})
    issue = ann.post(f"{base}/issues", json={"title": "NaN borders", "kind": "data_bug"}).json()
    ds = ann.post(f"{base}/datasets", json={"name": "snow cover"}).json()
    time.sleep(2)
    pdir = Path(VAULT) / slug
    notes = pdir / "notes"
    notes.mkdir(exist_ok=True)
    (notes / "ideas-list.md").write_text("# Ideas\n\n## Second\n\ntext ^abc123\n")
    (notes / "figure.png").write_bytes(b"\x89PNG\r\n\x1a\n0000")
    (notes / "good.md").write_text(GOOD.format(issue=issue["number"], ds=ds["slug"]))
    time.sleep(3)
    rc, out = _lint(slug)
    print(out)
    assert rc == 0 and "good.md" not in out, f"false positives on good links:\n{out}"

    (notes / "bad.md").write_text(BAD)
    # a broken link in a doc body written through the web, and in a comment
    ann.post(f"{base}/docs", json={"title": "Draft", "body": "Read [[missing-in-doc]] first."})
    ann.post(
        f"{base}/comments",
        json={"target_type": "dataset", "target_id": ds["slug"], "body": "see [[issue:8888]]"},
    )
    time.sleep(3)
    before = _tree_hash(pdir)
    rc, out = _lint(slug)
    print(out)
    assert _tree_hash(pdir) == before, "lint changed a file"
    assert rc == 1, out
    missing = [
        x
        for x in (
            "missing-note-r2]]",
            "missing-note-r2b",
            "missing-note-r2c",
            "issue:9999",
            "dataset:no-such-ds",
            "no-such-figure.png",
            "missing-in-doc",
            "issue:8888",
        )
        if x not in out
    ]
    assert not missing, f"not reported: {missing}\n{out}"
    assert "good.md" not in out, out
    assert "not-a-link" not in out, out
