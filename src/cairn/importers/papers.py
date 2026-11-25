"""Import a reading list: one paper per line, with a link (SPEC 6.H `cairn import papers`).

Accepted lines (Markdown or plain text):

    # Downscaling                      <- a heading: its text becomes a tag of the papers below
    - https://arxiv.org/abs/2401.01234
    - Diffusion for weather: https://doi.org/10.1000/xyz123   <- "Title: URL"
    - [A nice paper](https://openreview.net/forum?id=abc123) - strong baseline
    - arXiv:2402.00001
    Evaluation:                        <- a short line ending with ":" is also a heading

Text after the link is kept as "why it matters". Lines without a link are skipped.
Tags are lower case, with spaces turned into "-" ("Data Sets" -> "data-sets"). A Markdown heading
tags every paper until the next heading of the same or a higher level. A plain "Heading:" line tags
the papers below it until a blank line.

BibTeX and CSL-JSON (functional plan item 10): a text that starts with `@` (after comment lines)
is read as BibTeX; one that starts with `[` or `{` as CSL-JSON (Zotero, Better BibTeX, Mendeley,
JabRef exports). The entry key becomes the paper's citekey (kept; a clash with another paper gets
the suffix "a" and a warning), with title, authors, year, journal/booktitle, DOI, arXiv id, URL,
abstract; `keywords` and `groups` become tags; `note`/`annote` becomes one paper note; `file` is
ignored. A malformed entry is reported and the others are imported. Re-importing updates the same
papers (match on citekey, DOI, arXiv id, URL or title). With `fetch`, details are looked up only
for entries without a title.

Metadata (title, authors, year, abstract) is fetched from arXiv / Crossref / OpenAlex only when
`fetch` is on. The fetch never fails the import: without network, the paper is created from what
the line says. Re-importing does not create duplicates (match on arXiv id, DOI, URL or title); new
tags are added to existing papers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn import metadata_fetch as mf
from cairn.auth import Actor
from cairn.importers.common import ImportFormatError, ImportResult, index, record, short
from cairn.models.core import Project
from cairn.models.lit import Paper

NAME = "papers"
MAX_FETCH = 50

URL_RE = re.compile(r"https?://[^\s<>\"'`]+", re.I)
MD_LINK_RE = re.compile(r"\[([^\]]{1,500})\]\((https?://[^\s)]+)\)")
ARXIV_RE = re.compile(r"\barxiv:\s*(\d{4}\.\d{4,5}(?:v\d+)?|[a-z][a-z.\-]+/\d{7}(?:v\d+)?)", re.I)
DOI_RE = re.compile(r"(?:\bdoi:\s*|(?<![\w/.]))(10\.\d{4,9}/[^\s\"<>]+)", re.I)
BULLET_RE = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+")
HEADING_RE = re.compile(r"^\s*(#{1,6})\s+(.+?)\s*#*\s*$")
BOLD_HEADING_RE = re.compile(r"^\s*(\*\*|__)(.{1,80}?)\1\s*:?\s*$")
COLON_HEADING_RE = re.compile(r"^\s*([^:\s][^:]{0,58}):\s*$")
SEP_CHARS = " \t-–—:|,;*_\"'“”"


@dataclass
class PaperEntry:
    line: int
    raw: str
    url: str = ""
    title: str = ""
    why: str = ""
    tags: list[str] = field(default_factory=list)
    arxiv_id: str = ""
    doi: str = ""
    meta: mf.PaperMeta | None = None
    fetch_error: str = ""
    # BibTeX / CSL-JSON entries: the citekey, the note, and the metadata from the file
    citekey: str = ""
    note: str = ""
    bib: mf.PaperMeta | None = None


def _tag(text: str) -> str:
    t = re.sub(r"[*_`#\[\]]", "", text).strip().rstrip(":").strip().lower()
    t = re.sub(r"\s+", "-", t)
    return t[:60]


def _clean_url(url: str) -> str:
    url = url.rstrip(".,;:!?>]")
    while url.endswith(")") and url.count("(") < url.count(")"):
        url = url[:-1]
    return url


def parse_lines(text: str) -> tuple[list[PaperEntry], list[str]]:
    """Read the reading list. Returns (entries, warnings)."""
    entries: list[PaperEntry] = []
    warnings: list[str] = []
    md_heads: dict[int, str] = {}  # heading level -> tag
    plain_head = ""
    plain_used = False  # the plain heading has tagged at least one paper
    for n, raw in enumerate(text.replace("\r\n", "\n").split("\n"), start=1):
        line = raw.strip()
        if not line and plain_head and plain_used:
            # a blank line after a "Heading:" section ends it (Markdown headings go on)
            plain_head, plain_used = "", False
            continue
        if not line or re.match(r"^(-{3,}|\*{3,}|_{3,})$", line):
            continue
        h = HEADING_RE.match(line)
        if h and not URL_RE.search(line):
            level = len(h.group(1))
            md_heads = {k: v for k, v in md_heads.items() if k < level}
            md_heads[level] = _tag(h.group(2))
            plain_head = ""
            continue
        body = BULLET_RE.sub("", line).strip()
        has_link = URL_RE.search(body) or ARXIV_RE.search(body) or DOI_RE.search(body)
        if not has_link and (BOLD_HEADING_RE.match(body) or COLON_HEADING_RE.match(body)):
            m = BOLD_HEADING_RE.match(body) or COLON_HEADING_RE.match(body)
            assert m is not None
            plain_head, plain_used = _tag(m.group(m.lastindex or 1)), False
            continue
        if not has_link:
            if len(warnings) < 50:
                warnings.append(f"Line {n} has no link; skipped: {short(line, 60)!r}")
            continue
        e = PaperEntry(line=n, raw=line)
        md = MD_LINK_RE.search(body)
        if md:
            e.title, e.url = md.group(1).strip(), _clean_url(md.group(2))
            before, after = body[: md.start()], body[md.end() :]
        else:
            m = URL_RE.search(body)
            if m:
                e.url = _clean_url(m.group(0))
                before, after = body[: m.start()], body[m.start() + len(e.url) :]
            else:
                m = ARXIV_RE.search(body) or DOI_RE.search(body)
                assert m is not None
                before, after = body[: m.start()], body[m.end() :]
                ident = mf.parse_identifier(m.group(0).strip())
                e.url = ident.url
            if not e.title:
                e.title = before.strip(SEP_CHARS).strip()
        e.why = after.strip(SEP_CHARS + "().").strip()
        ident = mf.parse_identifier(e.url) if e.url else mf.Identifier("empty", "")
        if ident.kind == "arxiv":
            e.arxiv_id = ident.value
        elif ident.kind == "doi":
            e.doi = ident.value
        tags = [md_heads[k] for k in sorted(md_heads)]
        if plain_head:
            tags.append(plain_head)
            plain_used = True
        e.tags = [t for t in dict.fromkeys(tags) if t]
        entries.append(e)
    return entries, warnings


# --------------------------------------------------------------------------- BibTeX / CSL-JSON

BIB_KEY_RE = re.compile(r"[^A-Za-z0-9_:.\-+/]")
_ACCENTS = {
    '"': {"a": "ä", "o": "ö", "u": "ü", "A": "Ä", "O": "Ö", "U": "Ü", "e": "ë", "i": "ï"},
    "'": {"a": "á", "e": "é", "i": "í", "o": "ó", "u": "ú", "E": "É", "c": "ć", "n": "ń"},
    "`": {"a": "à", "e": "è", "i": "ì", "o": "ò", "u": "ù"},
    "^": {"a": "â", "e": "ê", "i": "î", "o": "ô", "u": "û"},
    "~": {"n": "ñ", "a": "ã", "o": "õ", "N": "Ñ"},
    "c": {"c": "ç", "C": "Ç"},
    "v": {"s": "š", "c": "č", "z": "ž", "r": "ř", "e": "ě", "S": "Š", "C": "Č", "Z": "Ž"},
}
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def sniff(text: str) -> str:
    """'bibtex', 'csl-json' or 'list' (the old reading list)."""
    for line in (text or "").lstrip("\ufeff").splitlines():
        t = line.strip()
        if not t or t.startswith("%"):
            continue
        if t.startswith("@"):
            return "bibtex"
        if t.startswith(("[", "{")):
            return "csl-json"
        return "list"
    return "list"


def latex_to_text(value: str) -> str:
    """Braces, accents and escapes of a BibTeX value as plain text ({\"o} -> ö, \\& -> &)."""
    v = value or ""

    def accent(m: re.Match[str]) -> str:
        table = _ACCENTS.get(m.group(1), {})
        return table.get(m.group(2), m.group(2))

    v = re.sub(r"\\([\"'`^~cv])\s*\{?\s*\\?([A-Za-z])\}?", accent, v)
    v = re.sub(r"\\(ss)\b\s*", "ß", v)
    v = re.sub(r"\\([&%$#_{}])", r"\1", v)
    v = re.sub(r"\\(?:textit|textbf|emph|mathrm|text)\s*", "", v)
    v = v.replace("{", "").replace("}", "").replace("~", " ")
    v = v.replace("---", "—").replace("--", "–")
    return " ".join(v.split())


def _authors_bib(value: str) -> list[str]:
    """'Smith, Jane and Doe, J. and {Google Research}' -> ['Jane Smith', 'J. Doe', 'Google Research']."""
    out: list[str] = []
    for part in re.split(r"\s+and\s+", value or "", flags=re.I):
        part = latex_to_text(part).strip()
        if not part or part.lower() == "others":
            continue
        if "," in part:
            last, first = part.split(",", 1)
            part = f"{first.strip()} {last.strip()}".strip()
        out.append(part)
    return out[:100]


class _BibReader:
    """A small tolerant BibTeX reader (braces, quotes, @string, # concatenation, comments)."""

    def __init__(self, text: str):
        self.s = text
        self.i = 0
        self.strings: dict[str, str] = {m: m.capitalize() for m in _MONTHS}

    def line_of(self, pos: int) -> int:
        return self.s.count("\n", 0, pos) + 1

    def skip_ws(self) -> None:
        while self.i < len(self.s) and self.s[self.i].isspace():
            self.i += 1

    def braced(self) -> str:
        """The text inside {...} starting at self.i (on the "{")."""
        depth = 0
        start = self.i + 1
        while self.i < len(self.s):
            c = self.s[self.i]
            if c == "\\":
                self.i += 2
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    self.i += 1
                    return self.s[start : self.i - 1]
            self.i += 1
        raise ValueError("a { has no closing }")

    def quoted(self) -> str:
        start = self.i + 1
        self.i += 1
        depth = 0
        while self.i < len(self.s):
            c = self.s[self.i]
            if c == "\\":
                self.i += 2
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
            elif c == '"' and depth == 0:
                self.i += 1
                return self.s[start : self.i - 1]
            self.i += 1
        raise ValueError('a " has no closing "')

    def value(self) -> str:
        parts: list[str] = []
        while True:
            self.skip_ws()
            if self.i >= len(self.s):
                raise ValueError("the entry ends in the middle of a value")
            c = self.s[self.i]
            if c == "{":
                parts.append(self.braced())
            elif c == '"':
                parts.append(self.quoted())
            else:
                m = re.compile(r"[A-Za-z0-9_.:+\-/]+").match(self.s, self.i)
                if not m:
                    raise ValueError(f"unexpected {c!r}")
                word = m.group(0)
                self.i = m.end()
                parts.append(word if word.isdigit() else self.strings.get(word.lower(), word))
            self.skip_ws()
            if self.i < len(self.s) and self.s[self.i] == "#":
                self.i += 1
                continue
            return "".join(parts)

    def entries(self) -> tuple[list[tuple[int, str, str, dict[str, str]]], list[str]]:
        out: list[tuple[int, str, str, dict[str, str]]] = []
        warnings: list[str] = []
        while True:
            at = self.s.find("@", self.i)
            if at < 0:
                break
            self.i = at + 1
            m = re.compile(r"\s*([A-Za-z]+)\s*([{(])").match(self.s, self.i)
            if not m:
                continue
            kind = m.group(1).lower()
            close = "}" if m.group(2) == "{" else ")"
            line = self.line_of(at)
            body_start = m.end()
            self.i = m.end() - 1
            try:
                if kind in ("comment", "preamble"):
                    if m.group(2) == "{":
                        self.braced()
                    continue
                self.i = body_start
                if kind == "string":
                    name = re.compile(r"\s*([A-Za-z][\w\-]*)\s*=").match(self.s, self.i)
                    if not name:
                        raise ValueError("bad @string")
                    self.i = name.end()
                    self.strings[name.group(1).lower()] = self.value()
                    self.skip_ws()
                    if self.i < len(self.s) and self.s[self.i] == close:
                        self.i += 1
                    continue
                km = re.compile(r"\s*([^,\s{}()]+)\s*,").match(self.s, self.i)
                if not km:
                    raise ValueError("no citation key")
                key = km.group(1)
                self.i = km.end()
                fields: dict[str, str] = {}
                while True:
                    self.skip_ws()
                    if self.i >= len(self.s):
                        raise ValueError("the entry has no end")
                    if self.s[self.i] == close:
                        self.i += 1
                        break
                    if self.s[self.i] == ",":
                        self.i += 1
                        continue
                    fm = re.compile(r"([A-Za-z][\w\-]*)\s*=").match(self.s, self.i)
                    if not fm:
                        raise ValueError(f"bad field near {self.s[self.i : self.i + 20]!r}")
                    self.i = fm.end()
                    fields[fm.group(1).lower()] = self.value()
                out.append((line, kind, key, fields))
            except ValueError as e:
                if len(warnings) < 50:
                    warnings.append(f"Line {line}: entry skipped ({e}).")
                nxt = re.compile(r"\n\s*@").search(self.s, body_start)
                self.i = nxt.start() + 1 if nxt else len(self.s)
        return out, warnings


def _arxiv_of(fields: dict[str, str]) -> str:
    prefix = (fields.get("archiveprefix") or fields.get("eprinttype") or "").lower()
    eprint = fields.get("eprint") or ""
    if eprint and (
        prefix in ("arxiv", "")
        and re.match(r"^(\d{4}\.\d{4,5}|[a-z\-.]+/\d{7})", eprint.strip(), re.I)
    ):
        return mf.normalize_arxiv_id(eprint)
    for key in ("journal", "url", "note", "howpublished"):
        m = re.search(r"arxiv[:./\s]*(?:abs/)?(\d{4}\.\d{4,5})", fields.get(key) or "", re.I)
        if m:
            return mf.normalize_arxiv_id(m.group(1))
    return ""


def _tags(*values: str) -> list[str]:
    tags: list[str] = []
    for v in values:
        for t in re.split(r"[,;]", latex_to_text(v or "")):
            tag = _tag(t)
            if tag and tag not in tags:
                tags.append(tag)
    return tags[:30]


def parse_bibtex(text: str) -> tuple[list[PaperEntry], list[str]]:
    entries, warnings = _BibReader(text or "").entries()
    out: list[PaperEntry] = []
    for line, kind, key, f in entries:
        title = latex_to_text(f.get("title", ""))
        year = None
        ym = re.search(r"\d{4}", f.get("year") or f.get("date") or "")
        if ym:
            year = int(ym.group(0))
        doi = mf.normalize_doi(f.get("doi", ""))
        arxiv = _arxiv_of(f)
        url = (f.get("url") or "").strip()
        if not url:
            url = (
                f"https://doi.org/{doi}"
                if doi
                else (f"https://arxiv.org/abs/{arxiv}" if arxiv else "")
            )
        venue = latex_to_text(f.get("journal") or f.get("journaltitle") or f.get("booktitle") or "")
        if arxiv and venue.lower().startswith("arxiv"):
            venue = "arXiv"
        meta = mf.PaperMeta(
            title=title,
            authors=_authors_bib(f.get("author") or f.get("editor") or ""),
            year=year,
            venue=venue[:300],
            url=url,
            arxiv_id=arxiv,
            doi=doi,
            abstract=latex_to_text(f.get("abstract", "")),
        )
        note = "\n\n".join(
            x
            for x in (
                latex_to_text(f.get("note", "")),
                latex_to_text(f.get("annote") or f.get("annotation") or ""),
            )
            if x
        )
        if not title and not url:
            warnings.append(f"Line {line}: @{kind}{{{key}}} has no title and no link; skipped.")
            continue
        out.append(
            PaperEntry(
                line=line,
                raw=f"@{kind}{{{key}}}",
                url=url,
                title=title,
                tags=_tags(f.get("keywords", ""), f.get("groups", "")),
                arxiv_id=arxiv,
                doi=doi,
                citekey=BIB_KEY_RE.sub("", key)[:200],
                note=note,
                bib=meta,
            )
        )
    return out, warnings


def parse_csl_json(text: str) -> tuple[list[PaperEntry], list[str]]:
    import json

    try:
        data = json.loads(text)
    except ValueError as e:
        raise ImportFormatError(f"The CSL-JSON file cannot be read: {e}.") from None
    items = (
        data
        if isinstance(data, list)
        else data.get("items", [data])
        if isinstance(data, dict)
        else []
    )
    out: list[PaperEntry] = []
    warnings: list[str] = []
    for n, it in enumerate(items, start=1):
        if not isinstance(it, dict):
            warnings.append(f"Item {n} is not an object; skipped.")
            continue
        title = " ".join(str(it.get("title") or "").split())
        authors = []
        for a in it.get("author") or []:
            if isinstance(a, dict):
                name = a.get("literal") or " ".join(
                    x for x in (a.get("given"), a.get("family")) if x
                )
                if name:
                    authors.append(" ".join(str(name).split()))
        year = None
        issued = it.get("issued") or {}
        parts = issued.get("date-parts") if isinstance(issued, dict) else None
        if parts and isinstance(parts, list) and parts[0]:
            try:
                year = int(parts[0][0])
            except (TypeError, ValueError):
                year = None
        doi = mf.normalize_doi(it.get("DOI") or "")
        url = str(it.get("URL") or "")
        arxiv = ""
        for v in (url, str(it.get("number") or ""), str(it.get("container-title") or "")):
            m = re.search(r"(\d{4}\.\d{4,5})", v) if "arxiv" in v.lower() else None
            if m:
                arxiv = mf.normalize_arxiv_id(m.group(1))
                break
        if not url:
            url = (
                f"https://doi.org/{doi}"
                if doi
                else (f"https://arxiv.org/abs/{arxiv}" if arxiv else "")
            )
        if not title and not url:
            warnings.append(f"Item {n} has no title and no link; skipped.")
            continue
        key = str(it.get("citation-key") or it.get("id") or "")
        out.append(
            PaperEntry(
                line=n,
                raw=key or title[:60],
                url=url,
                title=title,
                tags=_tags(str(it.get("keyword") or "")),
                arxiv_id=arxiv,
                doi=doi,
                citekey=BIB_KEY_RE.sub("", key)[:200] if key and not key.isdigit() else "",
                note=" ".join(str(it.get("note") or "").split()),
                bib=mf.PaperMeta(
                    title=title,
                    authors=authors[:100],
                    year=year,
                    venue=str(it.get("container-title") or "")[:300],
                    url=url,
                    arxiv_id=arxiv,
                    doi=doi,
                    abstract=str(it.get("abstract") or ""),
                ),
            )
        )
    return out, warnings


def fetch_all(entries: list[PaperEntry], limit: int = MAX_FETCH) -> list[str]:
    """Fetch metadata for arXiv/DOI/OpenReview links. Never raises. Returns warnings.

    Call this OUTSIDE a database write transaction (it uses the network)."""
    warnings: list[str] = []
    done = 0
    for e in entries:
        if not e.url or (e.bib is not None and e.bib.title):
            continue  # a BibTeX / CSL-JSON entry with a title needs no lookup
        kind = mf.parse_identifier(e.url).kind
        if kind not in ("arxiv", "doi", "openreview"):
            continue
        if done >= limit:
            warnings.append(f"Fetched details for the first {limit} papers only.")
            break
        done += 1
        try:
            res = mf.fetch_metadata(e.url)
        except Exception as exc:  # noqa: BLE001  (fetch_metadata should not raise, but be safe)
            res = None
            e.fetch_error = str(exc)
        if res is not None and res.ok:
            e.meta = res.meta
        else:
            e.fetch_error = (res.error if res is not None else e.fetch_error) or "no answer"
            warnings.append(f"Line {e.line}: could not fetch details ({short(e.fetch_error, 80)}).")
    return warnings


def prepare(text: str, fetch: bool = False) -> tuple[list[PaperEntry], list[str]]:
    kind = sniff(text)
    if kind == "bibtex":
        entries, warnings = parse_bibtex(text)
    elif kind == "csl-json":
        entries, warnings = parse_csl_json(text)
    else:
        entries, warnings = parse_lines(text)
    if fetch:
        warnings += fetch_all(entries)
    return entries, warnings


def _norm_url(url: str) -> str:
    u = re.sub(r"^https?://(www\.)?", "", (url or "").strip().lower())
    return u.rstrip("/")


def _surname(name: str) -> str:
    name = (name or "").strip()
    if "," in name:
        name = name.split(",", 1)[0]
    else:
        name = name.split()[-1] if name.split() else ""
    return mf.normalize_title(name)


def _citekey_clash(row: Paper, fields: dict[str, Any]) -> bool:
    """True when the paper with this citekey is clearly another paper: a DOI, arXiv id, URL,
    year or first author that both have and that differ. A title edited in Cairn alone is no
    clash, so a re-import of the same .bib updates the same paper."""
    if mf.normalize_title(row.title) == mf.normalize_title(fields.get("title") or ""):
        return False
    if fields.get("doi") and row.doi:
        return row.doi != fields["doi"]
    if fields.get("arxiv_id") and row.arxiv_id:
        return row.arxiv_id != fields["arxiv_id"]
    if fields.get("url") and row.url and _norm_url(row.url) != _norm_url(fields["url"]):
        return True
    if fields.get("year") and row.year and str(fields["year"]).strip() != str(row.year).strip():
        return True
    a, b = list(fields.get("authors") or []), list(row.authors or [])
    return bool(a and b and _surname(str(a[0])) != _surname(str(b[0])))


def _find_existing(
    db: Session, project: Project, fields: dict[str, Any], citekey: str = ""
) -> Paper | None:
    base = select(Paper).where(Paper.project_id == project.id)
    if citekey:
        from sqlalchemy import func

        row = db.scalar(base.where(func.lower(Paper.citekey) == citekey.lower()))
        if row is not None and not _citekey_clash(row, fields):
            return row
    if fields.get("arxiv_id"):
        row = db.scalar(base.where(Paper.arxiv_id == fields["arxiv_id"]))
        if row:
            return row
    if fields.get("doi"):
        row = db.scalar(base.where(Paper.doi == fields["doi"]))
        if row:
            return row
    url, title = _norm_url(fields.get("url", "")), mf.normalize_title(fields.get("title", ""))
    if not url and not title:
        return None
    for row in db.scalars(base):  # small tables; exact match on normalized url/title
        if url and _norm_url(row.url) == url:
            return row
        if title and len(title) > 8 and mf.normalize_title(row.title) == title:
            return row
    return None


def _fields(e: PaperEntry) -> dict[str, Any]:
    m = e.meta or mf.PaperMeta()
    if e.bib is not None:  # the file wins; a lookup only fills what it lacks
        m = mf.PaperMeta(**e.bib.as_dict()).merge_missing(m)
    title = m.title or e.title or e.url
    return {
        "title": title[:2000],
        "authors": list(m.authors or [])[:100],
        "year": m.year,
        "venue": (m.venue or "")[:300],
        "url": e.url or m.url,
        "arxiv_id": mf.normalize_arxiv_id(m.arxiv_id or e.arxiv_id),
        "doi": mf.normalize_doi(m.doi or e.doi),
        "abstract": m.abstract or "",
    }


def _index(db: Session, p: Paper) -> None:
    index(
        db,
        "paper",
        p,
        p.title,
        ", ".join(p.authors or []),
        p.venue,
        p.abstract,
        " ".join(p.tags or []),
        p.why,
        p.notes,
    )


def import_entries(
    db: Session,
    project: Project,
    actor: Actor | None,
    entries: list[PaperEntry],
    warnings: list[str] | None = None,
) -> ImportResult:
    result = ImportResult(kind=NAME)
    for w in warnings or []:
        result.warn(w)
    if not entries:
        raise ImportFormatError(
            "No papers found. Put one link per line (arXiv, DOI, OpenReview or any URL)."
        )
    from cairn.api.papers import base_citekey, unique_citekey

    taken = {
        k.lower()
        for k in db.scalars(
            select(Paper.citekey).where(Paper.project_id == project.id, Paper.citekey.is_not(None))
        )
        if k
    }
    for e in entries:
        f = _fields(e)
        row = _find_existing(db, project, f, e.citekey)
        if row is None:
            key = e.citekey
            if key and key.lower() in taken:
                wanted = key
                key = key + "a" if (key + "a").lower() not in taken else unique_citekey(key, taken)
                result.warn(
                    f'The citekey "{wanted}" is used by another paper: "{short(f["title"], 60)}" '
                    f'got "{key}".'
                )
            if not key:
                key = unique_citekey(base_citekey(f["authors"], f["year"], f["title"]), taken)
            taken.add(key.lower())
            row = Paper(
                project_id=project.id,
                **f,
                tags=e.tags,
                status="to_read",
                why=e.why,
                notes=e.note,
                citekey=key,
                **(actor.creator_fields() if actor else {}),
            )
            db.add(row)
            db.flush()
            record(
                db,
                project,
                actor,
                NAME,
                "paper.added",
                "paper",
                row.id,
                f'Added paper "{short(row.title, 100)}"',
                {
                    "title": row.title,
                    "url": row.url,
                    "tags": row.tags,
                    "fetched": e.meta is not None,
                },
            )
            _index(db, row)
            result.add(db, project, "paper", row, "created")
            continue
        changed: list[str] = []
        new_tags = [t for t in e.tags if t not in (row.tags or [])]
        if new_tags:
            row.tags = [*(row.tags or []), *new_tags]
            changed.append("tags")
        for key in ("arxiv_id", "doi", "abstract", "venue", "year", "authors"):
            if f[key] and not getattr(row, key):
                setattr(row, key, f[key])
                changed.append(key)
        if ((e.meta and e.meta.title) or (e.bib and e.bib.title)) and (
            not row.title or row.title == row.url
        ):
            row.title = f["title"]
            changed.append("title")
        if e.why and not row.why:
            row.why = e.why
            changed.append("why")
        if e.citekey and not row.citekey and e.citekey.lower() not in taken:
            row.citekey = e.citekey
            taken.add(e.citekey.lower())
            changed.append("citekey")
        if e.note and e.note not in (row.notes or ""):
            row.notes = f"{(row.notes or '').rstrip()}\n\n{e.note}".strip()
            changed.append("notes")
        if not changed:
            result.add(db, project, "paper", row, "skipped")
            continue
        db.flush()
        record(
            db,
            project,
            actor,
            NAME,
            "paper.updated",
            "paper",
            row.id,
            f'Updated paper "{short(row.title, 100)}" from a reading list',
            {"fields": changed, "tags_added": new_tags},
        )
        _index(db, row)
        result.add(db, project, "paper", row, "updated")
    return result


def import_papers(
    db: Session,
    project: Project,
    actor: Actor | None,
    text: str,
    options: dict[str, Any] | None = None,
) -> ImportResult:
    """Import a reading list. options: fetch (bool, default False). Does not commit.

    With fetch=True the network is used while `db` may hold a write lock; the API endpoint
    avoids that by calling prepare() first and then import_entries()."""
    opts = options or {}
    entries, warnings = prepare(text, fetch=bool(opts.get("fetch")))
    return import_entries(db, project, actor, entries, warnings)
