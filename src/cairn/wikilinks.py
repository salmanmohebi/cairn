"""Wikilinks in Markdown (module C).

Syntax (the same as the web Markdown component):

    [[Title]]              a doc, by title (case-insensitive) or slug
    [[issue:12]]           any entity type with a key: id, number, slug or a name/title
    [[task:#5]]            "#" before a number is allowed
    [[run:baseline-v2]]    runs, datasets, steps, ... are also found by name or title
    [[paper:2401.01234]]   papers are also found by arXiv id or DOI
    [[dataset:era5]]       datasets by slug
    [[result:3f2a...]]     aliases: result -> finding, discussion -> thread
    [[issue:12|the bug]]   text after "|" is the label shown in the UI

Wikilinks inside code (fenced blocks and `inline code`) are ignored.

`sync_mentions(...)` keeps the `mentions` links of a source entity (doc, meeting, comment, ...)
in line with its text: it adds links for new wikilinks and removes links it created earlier
that are no longer in the text. Links it creates carry note="wikilink"; links people added
by hand are never removed.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cairn.auth import Actor
from cairn.entities import REGISTRY, get_entity
from cairn.enums import ENTITY_TYPES
from cairn.links import LinkError, Ref, add_link
from cairn.models.core import Link

log = logging.getLogger(__name__)

WIKILINK_NOTE = "wikilink"

WIKILINK = re.compile(r"\[\[([^\[\]\n|]+?)(?:\|([^\[\]\n]+))?\]\]")
_TYPED = re.compile(r"^([a-z_]+):(.+)$")
_FENCED = re.compile(r"(^|\n)[ \t]*(```|~~~)[\s\S]*?(\n[ \t]*\2[^\n]*|$)")
_INLINE_CODE = re.compile(r"`[^`\n]*`")

TYPE_ALIASES = {
    "result": "finding",
    "results": "finding",
    "discussion": "thread",
    "issues": "issue",
    "tasks": "task",
    "decisions": "decision",
    "runs": "run",
    "datasets": "dataset",
    "papers": "paper",
    "ideas": "idea",
    "docs": "doc",
    # v2
    "gh": "github_issue",
    "chapters": "chapter",
    "submissions": "submission",
    "repos": "repo",
}

# Extra columns to try (case-insensitive exact match) after id / number / slug.
_NAME_COLUMNS: dict[str, tuple[str, ...]] = {
    "paper": ("arxiv_id", "doi", "title"),
    "meeting": ("title",),
}


@dataclass(frozen=True)
class WikiRef:
    """One `[[...]]` in a text. `type` is None for a plain `[[Title]]` (a doc)."""

    raw: str
    type: str | None
    key: str
    label: str | None = None

    @property
    def target_type(self) -> str:
        return self.type or "doc"


@dataclass
class SyncResult:
    targets: list[Ref] = field(default_factory=list)
    added: list[Ref] = field(default_factory=list)
    removed: list[Ref] = field(default_factory=list)
    unresolved: list[WikiRef] = field(default_factory=list)

    def as_payload(self) -> dict[str, Any]:
        """Short form for event payloads."""
        return {
            "mentions_added": [str(r) for r in self.added],
            "mentions_removed": [str(r) for r in self.removed],
            "unresolved": [w.raw for w in self.unresolved],
        }


def strip_code(md: str) -> str:
    """Remove fenced code blocks and inline code, so wikilinks inside code are ignored."""
    md = _FENCED.sub(r"\1", md or "")
    return _INLINE_CODE.sub("", md)


def normalize_type(t: str) -> str | None:
    t = t.strip().lower()
    t = TYPE_ALIASES.get(t, t)
    return t if t in ENTITY_TYPES else None


def parse_wikilinks(md: str | None) -> list[WikiRef]:
    """All wikilinks in a Markdown text, in order, without duplicates.

    `[[foo:bar]]` with an unknown type "foo" is read as a doc title "foo:bar".
    """
    out: list[WikiRef] = []
    seen: set[tuple[str | None, str]] = set()
    for m in WIKILINK.finditer(strip_code(md or "")):
        target = m.group(1).strip()
        label = (m.group(2) or "").strip() or None
        if not target:
            continue
        typed = _TYPED.match(target)
        etype = normalize_type(typed.group(1)) if typed else None
        key = typed.group(2).strip() if typed and etype else target
        if etype in ("run", "finding") and "#" in key[1:]:
            # [[run:x#rmse]] (a live value in a doc) links the run itself
            key = key.split("#", 1)[0].strip()
        if not key:
            continue
        ident = (etype, key.lower())
        if ident in seen:
            continue
        seen.add(ident)
        out.append(WikiRef(raw=m.group(0), type=etype, key=key, label=label))
    return out


def _number_key(key: str) -> str | None:
    """'#12' -> '12', 'D3' -> '3' (decision), 'T5' -> '5'. None if not that shape."""
    m = re.fullmatch(r"(?:#|[A-Za-z]{1,2}-?)(\d+)", key.strip())
    return m.group(1) if m else None


def resolve_wikilink(db: Session, project_id: str, ref: WikiRef) -> tuple[str, Any] | None:
    """Find the row a wikilink points to inside the project, or None."""
    etype = ref.target_type
    kind = REGISTRY.get(etype)
    if kind is None:
        return None
    key = ref.key.strip()
    row = get_entity(db, project_id, etype, key)
    if row is None and hasattr(kind.model, "number"):
        num = _number_key(key)
        if num:
            row = get_entity(db, project_id, etype, num)
    if row is None and etype != "project":
        model = kind.model
        cols = _NAME_COLUMNS.get(etype) or tuple(c for c in ("name", "title") if hasattr(model, c))
        for col in cols:
            column = getattr(model, col, None)
            if column is None:
                continue
            row = db.scalar(
                select(model)
                .where(model.project_id == project_id, func.lower(column) == key.lower())
                .order_by(model.created_at)
                .limit(1)
            )
            if row is not None:
                break
        if row is None and etype == "doc":
            # [[my-doc]] by slug is handled by get_entity; also try a title with dashes.
            row = db.scalar(
                select(model).where(
                    model.project_id == project_id,
                    func.lower(model.title) == key.replace("-", " ").lower(),
                )
            )
    if row is None and ref.type is None:
        row_ref = file_fallback(db, project_id, key)
        if row_ref is not None:
            return row_ref
    return (etype, row) if row is not None else None


def file_fallback(db: Session, project_id: str, key: str) -> tuple[str, Any] | None:
    """An untyped [[key]] that is no doc title: try Obsidian file names and folder/file paths of
    the project folder (SPEC-V2 S.0.1), e.g. [[0012-ps-bias-in-era5]] or [[ideas/0003-masks]]."""
    try:
        from cairn.vault.context import parse_ref
    except ImportError:  # pragma: no cover
        return None
    try:
        hit = parse_ref(db, project_id, f"[[{key}]]")
    except Exception:  # never break rendering or mention sync over the vault index
        log.debug("file fallback failed for %r", key, exc_info=True)
        return None
    if hit is None:
        return None
    etype, row_id = hit
    kind = REGISTRY.get(etype)
    row = db.get(kind.model, row_id) if kind is not None else None
    return (etype, row) if row is not None else None


def resolve_all(
    db: Session, project_id: str, md: str | None
) -> tuple[list[tuple[WikiRef, Ref]], list[WikiRef]]:
    """([(wikiref, resolved ref)], [unresolved wikirefs])."""
    found: list[tuple[WikiRef, Ref]] = []
    missing: list[WikiRef] = []
    for w in parse_wikilinks(md):
        hit = resolve_wikilink(db, project_id, w)
        if hit is None:
            missing.append(w)
        else:
            found.append((w, Ref(hit[0], hit[1].id)))
    return found, missing


def sync_mentions(
    db: Session,
    project_id: str,
    actor: Actor | None,
    src: Ref | tuple[str, str],
    *texts: str | None,
) -> SyncResult:
    """Make the auto-created `mentions` links of `src` match the wikilinks in `texts`.

    Does not record events (the caller's event, e.g. "doc.edited", carries `as_payload()`).
    """
    src = Ref(*src)
    result = SyncResult()
    wanted: dict[Ref, None] = {}
    for text in texts:
        found, missing = resolve_all(db, project_id, text)
        for _w, ref in found:
            if ref != src:
                wanted.setdefault(ref, None)
        result.unresolved.extend(missing)
    result.targets = list(wanted)

    existing = list(
        db.scalars(
            select(Link).where(
                Link.src_type == src.type, Link.src_id == src.id, Link.rel == "mentions"
            )
        )
    )
    have = {Ref(link.dst_type, link.dst_id): link for link in existing}
    for ref in wanted:
        if ref in have:
            continue
        try:
            add_link(db, project_id, actor, src, "mentions", ref, WIKILINK_NOTE, record=False)
            result.added.append(ref)
        except LinkError:
            continue
    for ref, link in have.items():
        if ref not in wanted and link.note == WIKILINK_NOTE:
            db.delete(link)
            result.removed.append(ref)
    db.flush()
    return result


def sync_mentions_safe(
    db: Session,
    project_id: str,
    actor: Actor | None,
    src: Ref | tuple[str, str],
    *texts: str | None,
) -> dict[str, Any]:
    """`sync_mentions` in a savepoint that never blocks the caller's write.

    Returns the part to merge into the caller's event payload ({} when nothing changed).
    """
    try:
        with db.begin_nested():
            res = sync_mentions(db, project_id, actor, src, *texts)
    except Exception:  # noqa: BLE001 - mentions are a convenience; never block the write
        log.exception("could not sync wikilink mentions of %s", src)
        return {}
    return res.as_payload() if res.added or res.removed else {}


# --------------------------------------------------------------------------- plain text
# PLAN B4: excerpts, cards and search snippets show readable text, never `[[dataset:era5]]`.

_NUMBERED_TYPES = frozenset({"issue", "task", "idea", "thread", "decision", "chapter"})
_PT_FENCED = re.compile(r"```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)")
_PT_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_PT_LINK = re.compile(r"\[([^\]\[]*)\]\([^)]*\)")
_PT_LIST = re.compile(r"(?m)^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?")
_PT_HEADING = re.compile(r"(?m)^\s{0,3}#{1,6}\s+")
_PT_QUOTE = re.compile(r"(?m)^\s*>+\s?")
_PT_HTML_COMMENT = re.compile(r"<!--[\s\S]*?(?:-->|$)")
_PT_EMPHASIS = re.compile(r"(\*\*|__|~~|`)")
_PT_STRAY = re.compile(r"\[\[(?:[a-z_]+:)?|\]\]")  # parts of a wikilink cut by a snippet


def _fallback_label(ref: WikiRef) -> str:
    """Readable text for a wikilink without a database lookup."""
    if ref.label:
        return ref.label
    key = ref.key.strip()
    if ref.type in _NUMBERED_TYPES:
        num = _number_key(key) or (key if key.isdigit() else None)
        if num:
            return f"#{num}"
    return key.rsplit("/", 1)[-1]


def wikilinks_to_text(
    md: str | None,
    db: Session | None = None,
    project_id: str | None = None,
    *,
    cache: dict[tuple[str | None, str], str | None] | None = None,
) -> str:
    """Replace every `[[...]]` with readable text: the label after "|", else the title of the
    item it points to (when `db` and `project_id` are given and the item exists), else a short
    form of the key ("#12" for numbered items, the file name for paths).

    `cache` (a dict the caller keeps) saves lookups when many texts are converted in one request.
    """
    if not md or "[[" not in md:
        return md or ""
    memo = cache if cache is not None else {}

    def title_of(ref: WikiRef) -> str | None:
        if db is None or project_id is None:
            return None
        ident = (ref.type, ref.key.lower())
        if ident not in memo:
            title: str | None = None
            try:
                hit = resolve_wikilink(db, project_id, ref)
                if hit is not None:
                    from cairn.entities import entity_title

                    title = entity_title(hit[0], hit[1]) or None
            except Exception:  # noqa: BLE001 - plain text must never fail a page
                log.debug("could not resolve %s for plain text", ref.raw, exc_info=True)
            memo[ident] = title
        return memo[ident]

    def repl(m: re.Match[str]) -> str:
        target = m.group(1).strip()
        label = (m.group(2) or "").strip() or None
        if not target:
            return label or ""
        typed = _TYPED.match(target)
        etype = normalize_type(typed.group(1)) if typed else None
        key = typed.group(2).strip() if typed and etype else target
        ref = WikiRef(raw=m.group(0), type=etype, key=key, label=label)
        if label:
            return label
        return title_of(ref) or _fallback_label(ref)

    return WIKILINK.sub(repl, md)


def to_plain_text(
    md: str | None,
    db: Session | None = None,
    project_id: str | None = None,
    *,
    limit: int | None = None,
    cache: dict[tuple[str | None, str], str | None] | None = None,
) -> str:
    """Short plain text of Markdown for cards, lists and search results (PLAN B4).

    - `[[a|label]]` -> "label"; `[[issue:12]]` -> the item's title when `db` is given, else "#12"
    - code blocks, images, HTML comments, headings, list and quote markers, bold/italic marks
      are removed; `[text](url)` -> "text"; whitespace is collapsed to single spaces
    - `limit`: cut to this many characters with "…"
    """
    text = md or ""
    if limit is not None:
        # Only the start is shown: do not resolve links far below the cut.
        text = text[: max(limit * 8, 2000)]
    text = _PT_FENCED.sub(" ", text)
    text = _PT_HTML_COMMENT.sub(" ", text)
    text = _INLINE_CODE.sub(lambda m: m.group(0)[1:-1], text)
    text = wikilinks_to_text(text, db, project_id, cache=cache)
    text = _PT_IMAGE.sub(" ", text)
    text = _PT_LINK.sub(r"\1", text)
    text = _PT_LIST.sub("", text)
    text = _PT_HEADING.sub("", text)
    text = _PT_QUOTE.sub("", text)
    text = _PT_EMPHASIS.sub("", text)
    text = _PT_STRAY.sub("", text)
    text = re.sub(r"(?<![\w*])[*_](?=\S)|(?<=\S)[*_](?![\w*])", "", text)  # *italic* / _italic_
    text = " ".join(text.split())
    if limit is not None and len(text) > limit:
        text = text[: max(1, limit - 1)].rstrip() + "…"
    return text
