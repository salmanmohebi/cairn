"""The share/scope item picker searches with types chapter, submission, repo and file: all of them
must be in the search index (and come back from /search with a title and a URL)."""

from __future__ import annotations

import httpx
import pytest

from cairn import github as gh

P = "/api/projects/lab"


@pytest.fixture
def no_github(monkeypatch) -> None:  # noqa: ANN001
    """GitHub is never reached in tests: every call answers 404."""
    monkeypatch.setattr(
        gh, "TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(404, json={}))
    )


def test_picker_types_are_searchable(db, make_user, make_project, new_client, login, no_github):  # noqa: ANN001
    lena = make_user("lena@example.org", "Lena")
    make_project(lena, slug="lab", name="Snow lab")
    c = login(new_client(), lena)

    r = c.post(f"{P}/story/chapters", json={"title": "Glacier masks", "stage": "data"})
    assert r.status_code == 201, r.text
    r = c.post(f"{P}/repos", json={"repo": "example-lab/glacier-code", "sync": False})
    assert r.status_code == 201, r.text
    r = c.put(
        f"{P}/files/raw",
        json={"path": "notes/glacier-notes.md", "content": "# Glacier notes\n\nSome text.\n"},
    )
    assert r.status_code == 200, r.text
    r = c.post(f"{P}/submissions", json={"title": "Glacier paper", "venue": "Example conf"})
    assert r.status_code == 201, r.text

    r = c.get(f"{P}/search", params={"q": "glacier", "types": "chapter,submission,repo,file"})
    assert r.status_code == 200, r.text
    hits = r.json()["items"]
    found = {h["type"] for h in hits}
    assert {"chapter", "repo", "file", "submission"} <= found, hits
    assert all(h["title"] and h["url"] for h in hits)
