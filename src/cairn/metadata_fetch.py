"""Module E (literature). Fetch paper metadata from arXiv / OpenAlex / Crossref / OpenReview.

All network calls go through ONE function, `http_get`, so tests can replace it
(`monkeypatch.setattr(metadata_fetch, "http_get", fake)`). It is SSRF-safe: only https, only the
hosts in `ALLOWED_HOSTS`, no redirects, short timeouts and a size limit.

Main entry points:
- `parse_identifier(text) -> Identifier`  arXiv id / DOI / OpenReview id / URL / title
- `fetch_metadata(text) -> FetchResult`    never raises; on failure `ok=False` and `meta` holds what
                                           we could read from the text itself (for a prefilled form)
- `search_arxiv(query, ...)`, `search_openalex(query, ...)`  used by the radar
- `normalize_title`, `normalize_arxiv_id`, `normalize_doi`  used for dedupe
"""

from __future__ import annotations

import difflib
import logging
import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import httpx

log = logging.getLogger(__name__)

ALLOWED_HOSTS = frozenset(
    {
        "export.arxiv.org",
        "api.openalex.org",
        "api.crossref.org",
        "api.openreview.net",
        "api2.openreview.net",
    }
)
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
MAX_BYTES = 5 * 1024 * 1024
USER_AGENT = "cairn-literature/1.0 (research collaboration tool)"


class FetchError(Exception):
    """A metadata source could not be reached or gave an unusable answer."""


@dataclass
class HttpResponse:
    status: int
    text: str

    def json(self) -> Any:
        import json

        try:
            return json.loads(self.text)
        except ValueError as e:
            raise FetchError("The answer was not valid JSON") from e


def check_url(url: str) -> None:
    """Raise FetchError unless url is https on an allowed host (no userinfo, default port)."""
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise FetchError("Only https URLs are allowed")
    if parts.username or parts.password or parts.port not in (None, 443):
        raise FetchError("This URL is not allowed")
    if (parts.hostname or "").lower() not in ALLOWED_HOSTS:
        raise FetchError(f"Host {parts.hostname!r} is not allowed")


def http_get(url: str, params: dict[str, Any] | None = None) -> HttpResponse:
    """The ONE network call of the literature module. Tests replace this function.

    Only https and ALLOWED_HOSTS; no redirects; 10 s timeout; at most MAX_BYTES of body.
    """
    check_url(url)
    try:
        with httpx.Client(
            timeout=TIMEOUT, follow_redirects=False, headers={"User-Agent": USER_AGENT}
        ) as client:
            with client.stream("GET", url, params=params) as resp:
                chunks: list[bytes] = []
                size = 0
                for chunk in resp.iter_bytes():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise FetchError("The answer is too large")
                    chunks.append(chunk)
                body = b"".join(chunks).decode(resp.encoding or "utf-8", errors="replace")
                return HttpResponse(resp.status_code, body)
    except httpx.HTTPError as e:
        raise FetchError(f"Could not reach {urlsplit(url).hostname}: {type(e).__name__}") from e


def _get(url: str, params: dict[str, Any] | None = None) -> HttpResponse:
    # Look up http_get at call time so a monkeypatched version is used.
    resp = http_get(url, params)
    if resp.status == 404:
        raise FetchError("Not found")
    if resp.status >= 400:
        raise FetchError(f"The source answered with HTTP {resp.status}")
    return resp


# --------------------------------------------------------------------------- data shapes


@dataclass
class PaperMeta:
    title: str = ""
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    venue: str = ""
    url: str = ""
    arxiv_id: str = ""
    doi: str = ""
    abstract: str = ""
    published: str = ""  # ISO date when known (used by the radar)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def merge_missing(self, other: PaperMeta) -> PaperMeta:
        """Fill empty fields from `other`."""
        for k, v in asdict(other).items():
            if v and not getattr(self, k):
                setattr(self, k, v)
        return self


@dataclass
class Identifier:
    kind: str  # arxiv | doi | openreview | url | title | empty
    value: str
    url: str = ""


@dataclass
class FetchResult:
    ok: bool
    identifier: Identifier
    meta: PaperMeta
    source: str = ""  # arxiv | crossref | openalex | openreview | ""
    error: str = ""


# --------------------------------------------------------------------------- normalizing

_ARXIV_NEW = r"\d{4}\.\d{4,5}(?:v\d+)?"
_ARXIV_OLD = r"[a-z][a-z.\-]+/\d{7}(?:v\d+)?"
_ARXIV_RE = re.compile(rf"^(?:arxiv:\s*)?({_ARXIV_NEW}|{_ARXIV_OLD})$", re.I)
_DOI_RE = re.compile(r"(10\.\d{4,9}/[^\s\"<>]+)", re.I)
_ARXIV_DOI_RE = re.compile(r"^10\.48550/arxiv\.(.+)$", re.I)


def normalize_arxiv_id(value: str | None) -> str:
    """'arXiv:2401.01234v2' -> '2401.01234' (no version, lower case)."""
    v = (value or "").strip()
    v = re.sub(r"^arxiv:\s*", "", v, flags=re.I)
    v = re.sub(r"v\d+$", "", v)
    return v.lower()


def normalize_doi(value: str | None) -> str:
    """'https://doi.org/10.1000/ABC' -> '10.1000/abc'."""
    v = (value or "").strip()
    v = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", v, flags=re.I)
    return v.rstrip(".").lower()


def normalize_title(value: str | None) -> str:
    """Lower case, no accents, only letters and digits, single spaces."""
    v = unicodedata.normalize("NFKD", value or "")
    v = "".join(c for c in v if not unicodedata.combining(c)).lower()
    v = re.sub(r"[^a-z0-9]+", " ", v)
    return " ".join(v.split())


def clean_text(value: str | None) -> str:
    """Collapse whitespace and strip simple XML/JATS tags (Crossref abstracts)."""
    v = re.sub(r"<[^>]{1,200}>", " ", value or "")
    v = re.sub(r"^\s*abstract\s+", "", " ".join(v.split()), flags=re.I)
    return v.strip()


# --------------------------------------------------------------------------- identifiers


def parse_identifier(text: str) -> Identifier:
    """Recognize an arXiv id/URL, a DOI/doi.org URL, an OpenReview URL, another URL, or a title."""
    raw = (text or "").strip()
    if not raw:
        return Identifier("empty", "")
    m = _ARXIV_RE.match(raw)
    if m:
        aid = normalize_arxiv_id(m.group(1))
        return Identifier("arxiv", aid, f"https://arxiv.org/abs/{aid}")
    if raw.lower().startswith("doi:") or raw.startswith("10."):
        return _doi_identifier(normalize_doi(raw), raw)
    parts = urlsplit(raw if "://" in raw else f"https://{raw}") if "." in raw.split()[0] else None
    if parts and parts.hostname and " " not in raw:
        host = parts.hostname.lower().removeprefix("www.")
        path = unquote(parts.path)
        if host in {"arxiv.org", "export.arxiv.org"}:
            m = re.match(
                rf"^/(?:abs|pdf|html)/({_ARXIV_NEW}|{_ARXIV_OLD})(?:\.pdf)?/?$", path, re.I
            )
            if m:
                aid = normalize_arxiv_id(m.group(1))
                return Identifier("arxiv", aid, f"https://arxiv.org/abs/{aid}")
        if host in {"doi.org", "dx.doi.org"}:
            return _doi_identifier(normalize_doi(path.lstrip("/")), raw)
        if host == "openreview.net":
            ids = parse_qs(parts.query).get("id")
            if ids and re.match(r"^[A-Za-z0-9_\-]{4,64}$", ids[0]):
                return Identifier("openreview", ids[0], f"https://openreview.net/forum?id={ids[0]}")
        m = _DOI_RE.search(path)
        if m:  # many publisher URLs contain the DOI
            doi = normalize_doi(m.group(1).rstrip("/"))
            doi = re.sub(r"(\.pdf|/full|/abstract|/pdf)$", "", doi)
            ident = _doi_identifier(doi, raw)
            ident.url = raw
            return ident
        return Identifier("url", raw, raw)
    return Identifier("title", raw)


def _doi_identifier(doi: str, raw: str) -> Identifier:
    m = _ARXIV_DOI_RE.match(doi)
    if m:
        aid = normalize_arxiv_id(m.group(1))
        return Identifier("arxiv", aid, f"https://arxiv.org/abs/{aid}")
    return Identifier("doi", doi, f"https://doi.org/{doi}")


# --------------------------------------------------------------------------- arXiv

_ATOM = {
    "a": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
    "os": "http://a9.com/-/spec/opensearch/1.1/",
}
ARXIV_API = "https://export.arxiv.org/api/query"


def _parse_arxiv_feed(xml_text: str) -> list[PaperMeta]:
    if "<!DOCTYPE" in xml_text or "<!ENTITY" in xml_text:
        raise FetchError("Unexpected XML from arXiv")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        raise FetchError("arXiv sent XML we could not read") from e
    out: list[PaperMeta] = []
    for entry in root.findall("a:entry", _ATOM):
        entry_id = (entry.findtext("a:id", "", _ATOM) or "").strip()
        title = clean_text(entry.findtext("a:title", "", _ATOM))
        if not entry_id or not title or title.lower() == "error":
            continue
        m = re.search(rf"/abs/({_ARXIV_NEW}|{_ARXIV_OLD})$", entry_id, re.I)
        aid = normalize_arxiv_id(m.group(1)) if m else ""
        published = (entry.findtext("a:published", "", _ATOM) or "")[:10]
        year = int(published[:4]) if published[:4].isdigit() else None
        out.append(
            PaperMeta(
                title=title,
                authors=[
                    clean_text(a.findtext("a:name", "", _ATOM))
                    for a in entry.findall("a:author", _ATOM)
                    if a.findtext("a:name", "", _ATOM)
                ],
                year=year,
                venue=clean_text(entry.findtext("arxiv:journal_ref", "", _ATOM)) or "arXiv",
                url=f"https://arxiv.org/abs/{aid}" if aid else entry_id,
                arxiv_id=aid,
                doi=normalize_doi(entry.findtext("arxiv:doi", "", _ATOM)),
                abstract=clean_text(entry.findtext("a:summary", "", _ATOM)),
                published=published,
            )
        )
    return out


def fetch_arxiv(arxiv_id: str) -> PaperMeta:
    resp = _get(ARXIV_API, {"id_list": arxiv_id, "max_results": 1})
    items = _parse_arxiv_feed(resp.text)
    if not items:
        raise FetchError("arXiv has no paper with this id")
    return items[0]


def _arxiv_search_query(query: str) -> str:
    q = query.strip()
    if re.search(r"\b(all|ti|abs|au|cat|co|jr):", q):
        return q  # the user wrote arXiv syntax
    words = [w for w in re.split(r"\s+", q) if w]
    phrases = re.findall(r'"([^"]+)"', q)
    if phrases:
        rest = re.sub(r'"[^"]+"', " ", q).split()
        terms = [f'all:"{p}"' for p in phrases] + [f"all:{w}" for w in rest]
    else:
        terms = [f"all:{w}" for w in words]
    return " AND ".join(terms)


def search_arxiv(query: str, max_results: int = 25) -> list[PaperMeta]:
    """Newest arXiv papers that match the query."""
    resp = _get(
        ARXIV_API,
        {
            "search_query": _arxiv_search_query(query),
            "sortBy": "submittedDate",
            "sortOrder": "descending",
            "start": 0,
            "max_results": max_results,
        },
    )
    return _parse_arxiv_feed(resp.text)


# --------------------------------------------------------------------------- OpenAlex

OPENALEX_API = "https://api.openalex.org/works"


def _openalex_abstract(inv: dict[str, list[int]] | None) -> str:
    if not inv:
        return ""
    pos: dict[int, str] = {}
    for word, places in inv.items():
        for p in places or []:
            if isinstance(p, int) and 0 <= p < 20000:
                pos[p] = word
    return " ".join(pos[i] for i in sorted(pos))


def _openalex_work(w: dict[str, Any]) -> PaperMeta:
    ids = w.get("ids") or {}
    doi = normalize_doi(w.get("doi") or ids.get("doi") or "")
    aid = ""
    m = _ARXIV_DOI_RE.match(doi)
    if m:
        aid, doi = normalize_arxiv_id(m.group(1)), ""
    for loc in w.get("locations") or []:
        landing = (loc or {}).get("landing_page_url") or ""
        mm = re.search(rf"arxiv\.org/abs/({_ARXIV_NEW}|{_ARXIV_OLD})", landing, re.I)
        if mm and not aid:
            aid = normalize_arxiv_id(mm.group(1))
    venue = ""
    primary = w.get("primary_location") or {}
    if isinstance(primary.get("source"), dict):
        venue = primary["source"].get("display_name") or ""
    url = (
        f"https://doi.org/{doi}"
        if doi
        else (f"https://arxiv.org/abs/{aid}" if aid else primary.get("landing_page_url") or "")
    )
    year = w.get("publication_year")
    return PaperMeta(
        title=clean_text(w.get("title") or w.get("display_name") or ""),
        authors=[
            clean_text((a.get("author") or {}).get("display_name") or "")
            for a in (w.get("authorships") or [])
            if (a.get("author") or {}).get("display_name")
        ],
        year=year if isinstance(year, int) else None,
        venue=clean_text(venue),
        url=url or "",
        arxiv_id=aid,
        doi=doi,
        abstract=clean_text(_openalex_abstract(w.get("abstract_inverted_index"))),
        published=str(w.get("publication_date") or "")[:10],
    )


def fetch_openalex_doi(doi: str) -> PaperMeta:
    resp = _get(f"{OPENALEX_API}/doi:{doi}")
    data = resp.json()
    if not isinstance(data, dict) or not data.get("title"):
        raise FetchError("OpenAlex has no paper with this DOI")
    return _openalex_work(data)


def search_openalex(
    query: str, *, since: date | None = None, per_page: int = 25
) -> list[PaperMeta]:
    """Newest OpenAlex works that match the query (optionally published on/after `since`)."""
    # title_and_abstract.search is stricter than the plain `search` (which also matches full text)
    terms = " ".join(query.replace(",", " ").replace('"', " ").split())
    filters = [f"title_and_abstract.search:{terms}"]
    if since:
        filters.append(f"from_publication_date:{since.isoformat()}")
    params: dict[str, Any] = {
        "filter": ",".join(filters),
        "sort": "publication_date:desc",
        "per_page": per_page,
    }
    data = _get(OPENALEX_API, params).json()
    results = data.get("results") if isinstance(data, dict) else None
    return [_openalex_work(w) for w in (results or []) if isinstance(w, dict) and w.get("title")]


TITLE_MATCH_RATIO = 0.9


def titles_match(want: str | None, got: str | None) -> bool:
    """True when two titles name the same paper: equal after normalizing, nearly equal (small
    typos), or `want` is the main title of `got` ("Title" vs "Title: a subtitle")."""
    a, b = normalize_title(want), normalize_title(got)
    if not a or not b:
        return False
    if a == b:
        return True
    if len(a.split()) >= 3 and b.startswith(a + " "):
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= TITLE_MATCH_RATIO


def search_openalex_title(title: str) -> PaperMeta:
    """The OpenAlex work with this title. Raises FetchError when no result has (nearly) the same
    title: the top search hit for an unknown title is usually an unrelated paper, and filling the
    form with its DOI and abstract would be wrong."""
    data = _get(OPENALEX_API, {"search": title.strip(), "per_page": 5}).json()
    results = (data.get("results") if isinstance(data, dict) else None) or []
    works = [w for w in results if isinstance(w, dict) and w.get("title")]
    want = normalize_title(title)
    for w in works:
        if normalize_title(w.get("title")) == want:
            return _openalex_work(w)
    for w in works:
        if titles_match(title, w.get("title")):
            return _openalex_work(w)
    raise FetchError("No paper found with this title")


# --------------------------------------------------------------------------- Crossref

CROSSREF_API = "https://api.crossref.org/works"


def fetch_crossref(doi: str) -> PaperMeta:
    data = _get(f"{CROSSREF_API}/{doi}").json()
    msg = data.get("message") if isinstance(data, dict) else None
    if not isinstance(msg, dict):
        raise FetchError("Crossref has no paper with this DOI")
    titles = msg.get("title") or []
    containers = msg.get("container-title") or []
    year = None
    for key in ("published-print", "published-online", "issued", "created"):
        parts = (msg.get(key) or {}).get("date-parts") or []
        if parts and parts[0] and isinstance(parts[0][0], int):
            year = parts[0][0]
            break
    authors = []
    for a in msg.get("author") or []:
        name = " ".join(x for x in (a.get("given"), a.get("family")) if x) or a.get("name") or ""
        if name:
            authors.append(clean_text(name))
    title = clean_text(titles[0] if titles else "")
    if not title:
        raise FetchError("Crossref has no title for this DOI")
    return PaperMeta(
        title=title,
        authors=authors,
        year=year,
        venue=clean_text(containers[0] if containers else msg.get("publisher") or ""),
        url=f"https://doi.org/{normalize_doi(msg.get('DOI') or doi)}",
        doi=normalize_doi(msg.get("DOI") or doi),
        abstract=clean_text(msg.get("abstract") or ""),
    )


# --------------------------------------------------------------------------- OpenReview


def _or_value(content: dict[str, Any], key: str) -> Any:
    v = content.get(key)
    return v.get("value") if isinstance(v, dict) else v


def fetch_openreview(note_id: str) -> PaperMeta:
    last_error: FetchError | None = None
    for base in ("https://api2.openreview.net/notes", "https://api.openreview.net/notes"):
        try:
            data = _get(base, {"id": note_id}).json()
        except FetchError as e:
            if "HTTP 403" in str(e) or "HTTP 401" in str(e):
                # OpenReview may ask for a login or a browser check; we cannot pass it.
                e = FetchError("OpenReview did not let us read this paper automatically")
            last_error = e
            continue
        notes = data.get("notes") if isinstance(data, dict) else None
        if not notes or not isinstance(notes[0], dict):
            last_error = FetchError("OpenReview has no paper with this id")
            continue
        note = notes[0]
        content = note.get("content") or {}
        ms = note.get("pdate") or note.get("cdate") or note.get("tcdate")
        year = date.fromtimestamp(ms / 1000).year if isinstance(ms, int | float) else None
        authors = _or_value(content, "authors") or []
        title = clean_text(_or_value(content, "title") or "")
        if not title:
            last_error = FetchError("OpenReview has no title for this id")
            continue
        return PaperMeta(
            title=title,
            authors=[clean_text(a) for a in authors if isinstance(a, str)],
            year=year,
            venue=clean_text(_or_value(content, "venue") or "OpenReview"),
            url=f"https://openreview.net/forum?id={note_id}",
            abstract=clean_text(_or_value(content, "abstract") or ""),
        )
    raise last_error or FetchError("OpenReview did not answer")


# --------------------------------------------------------------------------- main entry


def fetch_metadata(text: str) -> FetchResult:
    """Look up a paper from an arXiv id, DOI, OpenReview URL, URL or title. Never raises.

    On failure, `ok` is False, `error` says why in simple words and `meta` holds what the text
    itself tells us (arxiv_id, doi, url, or the title), so the UI can show a prefilled form.
    """
    ident = parse_identifier(text)
    base = PaperMeta(url=ident.url)
    if ident.kind == "arxiv":
        base.arxiv_id = ident.value
    elif ident.kind == "doi":
        base.doi = ident.value
    elif ident.kind == "title":
        base.title = ident.value
    if ident.kind == "empty":
        return FetchResult(False, ident, base, error="Please give a URL, arXiv id, DOI or title.")
    if ident.kind == "url":
        return FetchResult(
            False,
            ident,
            base,
            error="We can only read details from arXiv, DOI and OpenReview links. "
            "Please fill in the details by hand.",
        )
    errors: list[str] = []
    meta: PaperMeta | None = None
    source = ""
    try:
        if ident.kind == "arxiv":
            try:
                meta, source = fetch_arxiv(ident.value), "arxiv"
            except FetchError as e:
                errors.append(f"arXiv: {e}")
                meta = fetch_openalex_doi(f"10.48550/arxiv.{ident.value}")
                source = "openalex"
                meta.arxiv_id = ident.value
        elif ident.kind == "doi":
            try:
                meta, source = fetch_crossref(ident.value), "crossref"
            except FetchError as e:
                errors.append(f"Crossref: {e}")
            if meta is None or not meta.abstract:
                try:
                    extra = fetch_openalex_doi(ident.value)
                    if meta is None:
                        meta, source = extra, "openalex"
                    else:
                        meta.merge_missing(extra)
                except FetchError as e:
                    errors.append(f"OpenAlex: {e}")
            if meta is None:
                raise FetchError("; ".join(errors))
        elif ident.kind == "openreview":
            meta, source = fetch_openreview(ident.value), "openreview"
        elif ident.kind == "title":
            meta, source = search_openalex_title(ident.value), "openalex"
    except FetchError as e:
        msg = str(e) if not errors or str(e) in "; ".join(errors) else "; ".join([*errors, str(e)])
        return FetchResult(False, ident, base, error=f"Could not fetch the details ({msg}).")
    except Exception:  # noqa: BLE001  (a broken answer must never break the request)
        log.exception("metadata fetch failed for %s", ident)
        return FetchResult(False, ident, base, error="Could not read the details from the source.")
    assert meta is not None
    if ident.kind != "title":
        meta.merge_missing(base)
    return FetchResult(True, ident, meta, source=source)
