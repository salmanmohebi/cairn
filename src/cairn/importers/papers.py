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


def fetch_all(entries: list[PaperEntry], limit: int = MAX_FETCH) -> list[str]:
    """Fetch metadata for arXiv/DOI/OpenReview links. Never raises. Returns warnings.

    Call this OUTSIDE a database write transaction (it uses the network)."""
    warnings: list[str] = []
    done = 0
    for e in entries:
        if not e.url:
            continue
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
    entries, warnings = parse_lines(text)
    if fetch:
        warnings += fetch_all(entries)
    return entries, warnings


def _norm_url(url: str) -> str:
    u = re.sub(r"^https?://(www\.)?", "", (url or "").strip().lower())
    return u.rstrip("/")


def _find_existing(db: Session, project: Project, fields: dict[str, Any]) -> Paper | None:
    base = select(Paper).where(Paper.project_id == project.id)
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
    for e in entries:
        f = _fields(e)
        row = _find_existing(db, project, f)
        if row is None:
            row = Paper(
                project_id=project.id,
                **f,
                tags=e.tags,
                status="to_read",
                why=e.why,
                notes="",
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
        if e.meta and e.meta.title and (not row.title or row.title == row.url):
            row.title = f["title"]
            changed.append("title")
        if e.why and not row.why:
            row.why = e.why
            changed.append("why")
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
