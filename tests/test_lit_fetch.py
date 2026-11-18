"""Module E: metadata fetching (no network: http_get is replaced)."""

from __future__ import annotations

import json
from datetime import date

import pytest

from cairn import metadata_fetch as mf
from cairn import radar

ARXIV_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/{aid}v2</id>
    <published>{published}T10:00:00Z</published>
    <title>{title}</title>
    <summary>  We study   snow cover
      downscaling with diffusion models. </summary>
    <author><name>Ada Example</name></author>
    <author><name>Ben Sample</name></author>
    <arxiv:doi>10.1000/demo.{aid}</arxiv:doi>
  </entry>
</feed>"""


def arxiv_xml(
    aid: str = "2401.01234",
    title: str = "Snow Downscaling with Diffusion",
    published: str = "2024-01-03",
) -> str:
    return ARXIV_XML.format(aid=aid, title=title, published=published)


OPENALEX_WORK = {
    "title": "Alpine Snow Maps from Satellites",
    "doi": "https://doi.org/10.5555/ALPINE.1",
    "publication_year": 2023,
    "publication_date": "2023-05-01",
    "authorships": [{"author": {"display_name": "Cara Demo"}}],
    "primary_location": {"source": {"display_name": "Journal of Demo Studies"}},
    "abstract_inverted_index": {"Snow": [0], "maps": [1], "matter.": [2]},
}

CROSSREF = {
    "message": {
        "DOI": "10.5555/ALPINE.1",
        "title": ["Alpine Snow Maps from Satellites"],
        "author": [{"given": "Cara", "family": "Demo"}],
        "issued": {"date-parts": [[2023, 5]]},
        "container-title": ["Journal of Demo Studies"],
        "abstract": "<jats:p>Snow maps matter.</jats:p>",
    }
}


class FakeHttp:
    """Maps URL prefixes to responses; records calls."""

    def __init__(self) -> None:
        self.routes: list[tuple[str, int, str]] = []
        self.calls: list[tuple[str, dict]] = []

    def add(self, prefix: str, body: str | dict, status: int = 200) -> None:
        self.routes.append((prefix, status, body if isinstance(body, str) else json.dumps(body)))

    def __call__(self, url: str, params: dict | None = None) -> mf.HttpResponse:
        mf.check_url(url)  # the real guard still applies
        self.calls.append((url, dict(params or {})))
        for prefix, status, body in self.routes:
            if url.startswith(prefix):
                return mf.HttpResponse(status, body)
        raise mf.FetchError("no route in test")


@pytest.fixture
def http(monkeypatch: pytest.MonkeyPatch) -> FakeHttp:
    fake = FakeHttp()
    monkeypatch.setattr(mf, "http_get", fake)
    return fake


# --------------------------------------------------------------------------- identifiers


@pytest.mark.parametrize(
    "text,kind,value",
    [
        ("2401.01234", "arxiv", "2401.01234"),
        ("arXiv:2401.01234v3", "arxiv", "2401.01234"),
        ("https://arxiv.org/abs/2401.01234v2", "arxiv", "2401.01234"),
        ("https://arxiv.org/pdf/2401.01234.pdf", "arxiv", "2401.01234"),
        ("arxiv.org/abs/hep-th/9901001", "arxiv", "hep-th/9901001"),
        ("10.1000/ABC.123", "doi", "10.1000/abc.123"),
        ("doi:10.1000/xyz", "doi", "10.1000/xyz"),
        ("https://doi.org/10.1000/xyz", "doi", "10.1000/xyz"),
        ("https://doi.org/10.48550/arXiv.2401.01234", "arxiv", "2401.01234"),
        ("https://openreview.net/forum?id=AbC123xyz", "openreview", "AbC123xyz"),
        ("https://link.example.com/article/10.1007/s001-02", "doi", "10.1007/s001-02"),
        ("https://example.com/paper.html", "url", "https://example.com/paper.html"),
        ("Attention is all you need", "title", "Attention is all you need"),
        ("  ", "empty", ""),
    ],
)
def test_parse_identifier(text: str, kind: str, value: str) -> None:
    ident = mf.parse_identifier(text)
    assert (ident.kind, ident.value) == (kind, value)


def test_normalizers() -> None:
    assert mf.normalize_title("  Snow-Cover: A Study!  ") == "snow cover a study"
    assert mf.normalize_title("Café Über") == "cafe uber"
    assert mf.normalize_doi("https://dx.doi.org/10.1/ABC.") == "10.1/abc"
    assert mf.normalize_arxiv_id("arXiv:2401.01234v12") == "2401.01234"


# --------------------------------------------------------------------------- SSRF guard


@pytest.mark.parametrize(
    "url",
    [
        "http://export.arxiv.org/api/query",
        "https://169.254.169.254/latest/meta-data",
        "https://localhost/x",
        "https://evil.example.com/api.openalex.org",
        "https://user@api.openalex.org/works",
        "https://api.openalex.org:8443/works",
        "file:///etc/passwd",
    ],
)
def test_http_get_refuses_other_hosts(url: str) -> None:
    with pytest.raises(mf.FetchError):
        mf.http_get(url)


# --------------------------------------------------------------------------- fetch_metadata


def test_fetch_arxiv(http: FakeHttp) -> None:
    http.add(mf.ARXIV_API, arxiv_xml())
    res = mf.fetch_metadata("https://arxiv.org/abs/2401.01234")
    assert res.ok and res.source == "arxiv"
    m = res.meta
    assert m.title == "Snow Downscaling with Diffusion"
    assert m.authors == ["Ada Example", "Ben Sample"]
    assert m.year == 2024
    assert m.arxiv_id == "2401.01234"
    assert m.doi == "10.1000/demo.2401.01234"
    assert m.abstract == "We study snow cover downscaling with diffusion models."
    assert m.url == "https://arxiv.org/abs/2401.01234"
    assert http.calls[0][1]["id_list"] == "2401.01234"


def test_fetch_doi_crossref_then_openalex(http: FakeHttp) -> None:
    crossref = json.loads(json.dumps(CROSSREF))
    crossref["message"].pop("abstract")
    http.add(mf.CROSSREF_API, crossref)
    http.add(mf.OPENALEX_API, OPENALEX_WORK)
    res = mf.fetch_metadata("10.5555/alpine.1")
    assert res.ok and res.source == "crossref"
    assert res.meta.title == "Alpine Snow Maps from Satellites"
    assert res.meta.authors == ["Cara Demo"]
    assert res.meta.year == 2023
    assert res.meta.venue == "Journal of Demo Studies"
    assert res.meta.abstract == "Snow maps matter."  # filled in from OpenAlex


def test_fetch_doi_crossref_abstract_strips_tags(http: FakeHttp) -> None:
    http.add(mf.CROSSREF_API, CROSSREF)
    res = mf.fetch_metadata("https://doi.org/10.5555/ALPINE.1")
    assert res.ok and res.meta.abstract == "Snow maps matter."
    assert len(http.calls) == 1  # no need for OpenAlex


def test_fetch_doi_falls_back_to_openalex(http: FakeHttp) -> None:
    http.add(mf.CROSSREF_API, "{}", status=404)
    http.add(mf.OPENALEX_API, OPENALEX_WORK)
    res = mf.fetch_metadata("10.5555/alpine.1")
    assert res.ok and res.source == "openalex"
    assert res.meta.doi == "10.5555/alpine.1"


def test_fetch_openreview(http: FakeHttp) -> None:
    http.add(
        "https://api2.openreview.net/notes",
        {
            "notes": [
                {
                    "pdate": 1700000000000,
                    "content": {
                        "title": {"value": "Learning Snow"},
                        "authors": {"value": ["Dee Demo"]},
                        "abstract": {"value": "Short."},
                        "venue": {"value": "Demo Conference 2023"},
                    },
                }
            ]
        },
    )
    res = mf.fetch_metadata("https://openreview.net/forum?id=AbC123xyz")
    assert res.ok and res.source == "openreview"
    assert res.meta.title == "Learning Snow"
    assert res.meta.year == 2023
    assert res.meta.url == "https://openreview.net/forum?id=AbC123xyz"


def test_fetch_failure_gives_prefilled_meta(http: FakeHttp) -> None:
    http.add(mf.ARXIV_API, "<html>busy</html>", status=503)
    http.add(mf.OPENALEX_API, "{}", status=404)
    res = mf.fetch_metadata("2401.09999")
    assert not res.ok
    assert "Could not fetch" in res.error
    assert res.meta.arxiv_id == "2401.09999"
    assert res.meta.url == "https://arxiv.org/abs/2401.09999"


def test_fetch_broken_answers_never_raise(http: FakeHttp) -> None:
    http.add(mf.CROSSREF_API, "not json")
    http.add(mf.OPENALEX_API, '{"results": 5}')
    res = mf.fetch_metadata("10.1/x")
    assert not res.ok and res.meta.doi == "10.1/x"
    http.routes.clear()
    http.add(mf.ARXIV_API, "<feed><broken")
    http.add(mf.OPENALEX_API, "[]")
    assert not mf.fetch_metadata("2401.00001").ok


def test_fetch_rejects_xml_entities(http: FakeHttp) -> None:
    http.add(mf.ARXIV_API, '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><feed/>')
    http.add(mf.OPENALEX_API, "{}", status=404)
    assert not mf.fetch_metadata("2401.00001").ok


def test_fetch_other_url_is_manual(http: FakeHttp) -> None:
    res = mf.fetch_metadata("https://example.com/some/paper")
    assert not res.ok
    assert res.meta.url == "https://example.com/some/paper"
    assert http.calls == []  # we never call unknown hosts


def test_fetch_by_title(http: FakeHttp) -> None:
    http.add(mf.OPENALEX_API, {"results": [OPENALEX_WORK]})
    res = mf.fetch_metadata("alpine snow maps from satellites")
    assert res.ok and res.meta.title == "Alpine Snow Maps from Satellites"


# --------------------------------------------------------------------------- radar searches


def test_search_arxiv_builds_query(http: FakeHttp) -> None:
    http.add(mf.ARXIV_API, arxiv_xml())
    items = mf.search_arxiv('snow "diffusion model"', max_results=5)
    assert len(items) == 1
    params = http.calls[0][1]
    assert params["search_query"] == 'all:"diffusion model" AND all:snow'
    assert params["sortBy"] == "submittedDate"


def test_search_openalex_since(http: FakeHttp) -> None:
    http.add(mf.OPENALEX_API, {"results": [OPENALEX_WORK, {"title": None}]})
    items = mf.search_openalex("snow", since=date(2023, 1, 1))
    assert [i.title for i in items] == ["Alpine Snow Maps from Satellites"]
    assert http.calls[0][1]["filter"] == (
        "title_and_abstract.search:snow,from_publication_date:2023-01-01"
    )


def test_score_and_reason() -> None:
    meta = mf.PaperMeta(title="Snow Downscaling", abstract="We use diffusion models.")
    score, in_title, in_abs = radar.score_result("snow diffusion glacier", meta)
    assert in_title == ["snow"] and in_abs == ["diffusion"]
    assert 0 < score < 1
    assert "Title matches: snow" in radar.reason_for(
        "snow diffusion glacier", "arxiv", in_title, in_abs
    )


def test_fetch_openreview_blocked_is_friendly(http: FakeHttp) -> None:
    http.add("https://api2.openreview.net/notes", '{"name": "ChallengeRequiredError"}', status=403)
    http.add("https://api.openreview.net/notes", '{"name": "ChallengeRequiredError"}', status=403)
    res = mf.fetch_metadata("https://openreview.net/forum?id=AbC123xyz")
    assert not res.ok
    assert "OpenReview did not let us read" in res.error
    assert res.meta.url == "https://openreview.net/forum?id=AbC123xyz"


def test_fetch_by_title_without_a_match_is_not_found(http: FakeHttp) -> None:
    """Regression: an unknown title must not fill the form with the top (unrelated) hit."""
    unrelated = {
        **OPENALEX_WORK,
        "title": "Fictionalism and the philosophy of mathematics",
        "doi": "https://doi.org/10.1111/phpr.99999",
    }
    http.add(mf.OPENALEX_API, {"results": [unrelated]})
    res = mf.fetch_metadata("Fictional snow paper one")
    assert not res.ok
    assert "No paper found" in (res.error or "")
    assert res.meta.title == "Fictional snow paper one"
    assert not res.meta.doi and not res.meta.abstract


def test_titles_match_rules() -> None:
    assert mf.titles_match("Alpine snow maps from satellites", "Alpine Snow Maps from Satellites.")
    assert mf.titles_match("Alpine snow maps from satelites", "Alpine Snow Maps from Satellites")
    assert mf.titles_match(
        "Alpine snow maps from satellites", "Alpine snow maps from satellites: a review"
    )
    assert not mf.titles_match("Fictional snow paper two", "C.P. Snow and the two cultures")
    assert not mf.titles_match("Snow", "Snow cover mapping with deep learning")
    assert not mf.titles_match("", "Anything")
