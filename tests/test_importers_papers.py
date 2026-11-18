"""Module H: reading-list importer. No network: metadata fetch is mocked or offline."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn import metadata_fetch as mf
from cairn.importers import ImportFormatError, run_import
from cairn.importers.papers import parse_lines
from cairn.models.core import Event
from cairn.models.lit import Paper

LIST = """# Downscaling
## Diffusion
- https://arxiv.org/abs/2401.01234v2
- Diffusion for weather: https://doi.org/10.1000/xyz123.
- [A nice paper](https://openreview.net/forum?id=abc123) - strong baseline
Evaluation:
- arXiv:2402.00001
- some random line
- Blog post – https://example.org/post?x=1)
"""


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("no network in tests")

    monkeypatch.setattr(mf, "http_get", boom)


def test_parse_lines():
    entries, warnings = parse_lines(LIST)
    assert [e.url for e in entries] == [
        "https://arxiv.org/abs/2401.01234v2",
        "https://doi.org/10.1000/xyz123",
        "https://openreview.net/forum?id=abc123",
        "https://arxiv.org/abs/2402.00001",
        "https://example.org/post?x=1",
    ]
    assert entries[0].arxiv_id == "2401.01234" and entries[0].tags == ["downscaling", "diffusion"]
    assert entries[1].title == "Diffusion for weather" and entries[1].doi == "10.1000/xyz123"
    assert entries[2].title == "A nice paper" and entries[2].why == "strong baseline"
    assert entries[3].tags == ["downscaling", "diffusion", "evaluation"]
    assert entries[4].title == "Blog post"
    assert warnings == ["Line 8 has no link; skipped: '- some random line'"]


def test_import_offline_and_idempotent(db, make_user, make_project, actor_for):
    u = make_user("ada@example.org")
    p = make_project(u)
    res = run_import(db, p, actor_for(u), "papers", LIST)
    db.commit()
    assert res.created == 5 and res.updated == 0
    papers = {x.url: x for x in db.scalars(select(Paper).where(Paper.project_id == p.id))}
    arx = papers["https://arxiv.org/abs/2401.01234v2"]
    assert arx.title == "https://arxiv.org/abs/2401.01234v2"  # no fetch: the link is the title
    assert arx.status == "to_read" and arx.arxiv_id == "2401.01234"
    assert papers["https://openreview.net/forum?id=abc123"].why == "strong baseline"
    ev = db.scalars(select(Event).where(Event.kind == "paper.added")).all()
    assert len(ev) == 5 and all(e.payload["source"] == "import" for e in ev)

    again = run_import(db, p, actor_for(u), "papers", LIST)
    assert (again.created, again.updated, again.skipped) == (0, 0, 5)

    # same arXiv paper under a new heading: matched on the arXiv id, gets the new tag
    more = run_import(
        db, p, actor_for(u), "papers", "# Baselines\n- https://arxiv.org/pdf/2401.01234\n"
    )
    db.commit()
    assert (more.created, more.updated) == (0, 1)
    db.refresh(arx)
    assert arx.tags == ["downscaling", "diffusion", "baselines"]


def test_import_with_fetch(db, make_user, make_project, actor_for, monkeypatch):
    u = make_user("ada@example.org")
    p = make_project(u)

    def fake_fetch(text: str) -> mf.FetchResult:
        ident = mf.parse_identifier(text)
        if ident.kind == "arxiv":
            meta = mf.PaperMeta(
                title="Snow Diffusion",
                authors=["A. Writer"],
                year=2026,
                arxiv_id=ident.value,
                url=ident.url,
                abstract="We downscale snow.",
            )
            return mf.FetchResult(True, ident, meta, source="arxiv")
        return mf.FetchResult(False, ident, mf.PaperMeta(), error="offline")

    monkeypatch.setattr(mf, "fetch_metadata", fake_fetch)
    res = run_import(
        db,
        p,
        actor_for(u),
        "papers",
        "- https://arxiv.org/abs/2401.01234\n- https://doi.org/10.1000/abc\n",
        {"fetch": True},
    )
    db.commit()
    assert res.created == 2
    assert any("could not fetch" in w for w in res.warnings)
    paper = db.scalar(select(Paper).where(Paper.arxiv_id == "2401.01234"))
    assert paper.title == "Snow Diffusion" and paper.authors == ["A. Writer"]
    assert paper.year == 2026


def test_empty_list_errors(db, make_user, make_project, actor_for):
    u = make_user("ada@example.org")
    p = make_project(u)
    with pytest.raises(ImportFormatError):
        run_import(db, p, actor_for(u), "papers", "no links here\n")
