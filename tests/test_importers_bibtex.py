"""Item 10 (functional plan 2026-11-24): BibTeX / CSL-JSON import that keeps citekeys.

`cairn import papers refs.bib` (same `papers` kind): the entry key becomes the citekey, keywords
and groups become tags, note/annote one paper note; re-import updates instead of doubling; a
malformed entry is reported and the others are imported; /papers/export.bib gives the same keys.
No network: metadata fetch is refused.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from cairn import metadata_fetch as mf
from cairn.importers import run_import
from cairn.importers.papers import latex_to_text, parse_bibtex, sniff
from cairn.models.lit import Paper

ZOTERO = r"""
@article{smith2024deep,
	title = {Deep {Learning} for {Weather}: a {Review}},
	volume = {12},
	url = {https://doi.org/10.1000/xyz123},
	doi = {10.1000/xyz123},
	journal = {Journal of Weather},
	author = {Smith, Jane and M{\"u}ller, Hans and Doe, J.},
	year = {2024},
	keywords = {weather, deep learning},
	file = {Full Text:/home/x/smith.pdf:application/pdf},
}

@misc{lee_diffusion_2023,
	title = {Diffusion models for downscaling},
	url = {http://arxiv.org/abs/2309.01234},
	publisher = {arXiv},
	author = {Lee, Kim},
	month = sep,
	year = {2023},
	note = {arXiv:2309.01234 [cs]},
	annote = {Comment: strong baseline for 2 km},
}
"""

BETTER_BIBTEX = r"""
% Better BibTeX export
@string{neurips = "Advances in Neural Information Processing Systems"}

@inproceedings{chenGraphCast2023,
  title = {{GraphCast}: Learning skillful medium-range global weather forecasting},
  booktitle = neurips # " 36",
  author = {Chen, A. and {DeepMind Team}},
  date = {2023-12-10},
  eprint = {2212.12794},
  eprinttype = {arxiv},
  keywords = {forecasting},
  groups = {Baselines; To cite},
}
"""

MENDELEY = r"""
@article{Garcia2021,
author = {Garc{\'{i}}a, Luis and O'Neil, Pat},
doi = {10.5555/abc.2021.001},
file = {:C$\backslash$:/papers/garcia.pdf:pdf},
journal = {Remote Sensing},
mendeley-groups = {Thesis},
title = {{Snow cover from space \& ground truth}},
year = {2021},
annote = {Good data section.}
}

@article{broken2020,
  title = {This entry has no end,
  year = {2020}

@article{after2019,
  title = {An entry after the broken one},
  doi = {10.5555/after},
  year = {2019}
}
"""

CSL = json.dumps(
    [
        {
            "id": "http://zotero.org/users/1/items/AB12",
            "citation-key": "wang2022snow",
            "type": "article-journal",
            "title": "Snow depth with transformers",
            "author": [{"family": "Wang", "given": "Li"}, {"literal": "ESA"}],
            "issued": {"date-parts": [[2022, 5]]},
            "container-title": "Cryosphere",
            "DOI": "10.5555/wang",
            "keyword": "snow, transformers",
            "note": "Read section 3.",
        },
        {"id": "x2", "title": "", "URL": ""},
    ]
)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("no network in tests")

    monkeypatch.setattr(mf, "http_get", boom)


@pytest.fixture
def lab(db, make_user, make_project, actor_for):
    u = make_user("ann@example.org", "Ann")
    p = make_project(u, slug="lab")
    return db, p, actor_for(u), u


def papers(db, p) -> dict[str, Paper]:
    db.flush()
    return {x.citekey: x for x in db.scalars(select(Paper).where(Paper.project_id == p.id))}


def test_sniff_and_latex():
    assert sniff(ZOTERO) == "bibtex"
    assert sniff("% comment\n\n@article{a,}") == "bibtex"
    assert sniff(CSL) == "csl-json"
    assert sniff("- https://arxiv.org/abs/2401.01234") == "list"
    assert latex_to_text(r"M{\"u}ller \& {Sons} --- {\'e}t{\'e}") == "Müller & Sons — été"


def test_zotero_import_keeps_citekeys_and_fields(lab):
    db, p, actor, _u = lab
    res = run_import(db, p, actor, "papers", ZOTERO)
    assert res.created == 2
    rows = papers(db, p)
    a = rows["smith2024deep"]
    assert a.title == "Deep Learning for Weather: a Review"
    assert a.authors == ["Jane Smith", "Hans Müller", "J. Doe"]
    assert a.year == 2024 and a.venue == "Journal of Weather" and a.doi == "10.1000/xyz123"
    assert a.tags == ["weather", "deep-learning"]
    b = rows["lee_diffusion_2023"]
    assert b.arxiv_id == "2309.01234"
    assert "strong baseline for 2 km" in b.notes


def test_better_bibtex_strings_groups_and_eprint(lab):
    db, p, actor, _u = lab
    run_import(db, p, actor, "papers", BETTER_BIBTEX)
    g = papers(db, p)["chenGraphCast2023"]
    assert g.title.startswith("GraphCast: Learning skillful")
    assert g.venue == "Advances in Neural Information Processing Systems 36"
    assert g.arxiv_id == "2212.12794" and g.year == 2023
    assert g.authors == ["A. Chen", "DeepMind Team"]
    assert g.tags == ["forecasting", "baselines", "to-cite"]


def test_mendeley_malformed_entry_is_reported_others_imported(lab):
    db, p, actor, _u = lab
    res = run_import(db, p, actor, "papers", MENDELEY)
    rows = papers(db, p)
    assert set(rows) == {"Garcia2021", "after2019"}
    assert rows["Garcia2021"].title == "Snow cover from space & ground truth"
    assert rows["Garcia2021"].authors[0] == "Luis García"
    assert rows["Garcia2021"].notes == "Good data section."
    assert any("skipped" in w for w in res.warnings)


def test_reimport_updates_not_doubles(lab):
    db, p, actor, _u = lab
    run_import(db, p, actor, "papers", ZOTERO)
    db.flush()
    n = len(papers(db, p))
    res = run_import(db, p, actor, "papers", ZOTERO)
    assert len(papers(db, p)) == n == 2
    assert res.created == 0 and res.skipped == 2


def test_citekey_clash_gets_suffix(lab):
    db, p, actor, _u = lab
    run_import(db, p, actor, "papers", ZOTERO)
    other = "@article{smith2024deep, title={A different paper entirely}, year={2020}}"
    res = run_import(db, p, actor, "papers", other)
    rows = papers(db, p)
    assert rows["smith2024deepa"].title == "A different paper entirely"
    assert any("smith2024deep" in w and "smith2024deepa" in w for w in res.warnings)


def test_csl_json(lab):
    db, p, actor, _u = lab
    res = run_import(db, p, actor, "papers", CSL)
    w = papers(db, p)["wang2022snow"]
    assert w.authors == ["Li Wang", "ESA"] and w.year == 2022 and w.venue == "Cryosphere"
    assert w.tags == ["snow", "transformers"] and w.notes == "Read section 3."
    assert any("no title" in x for x in res.warnings)


def test_parse_bibtex_unit():
    entries, warnings = parse_bibtex(MENDELEY)
    assert [e.citekey for e in entries] == ["Garcia2021", "after2019"]
    assert len(warnings) == 1 and "Line" in warnings[0]


def test_rest_import_then_export_bib_gives_the_same_keys(client, make_user, make_project, login):
    u = make_user("ann@example.org", "Ann")
    make_project(u, slug="lab")
    c = login(client, u)
    r = c.post("/api/projects/lab/import/papers", json={"text": ZOTERO + BETTER_BIBTEX})
    assert r.status_code == 200, r.text
    bib = c.get("/api/projects/lab/papers/export.bib")
    assert bib.status_code == 200
    for key in ("smith2024deep", "lee_diffusion_2023", "chenGraphCast2023"):
        assert f"{{{key}," in bib.text
