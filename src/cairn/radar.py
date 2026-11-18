"""Module E (literature). Literature radar and dedupe.

The radar runs saved queries (arXiv, OpenAlex) on a schedule and on demand. New results go to the
suggestion queue; results we already know (same arXiv id, DOI or normalized title as a paper or
any earlier suggestion, also rejected ones) are skipped.

Network calls go through `cairn.metadata_fetch.http_get` (tests replace it). Fetching happens
OUTSIDE the database write transaction (`fetch_for_query`), storing happens inside it
(`store_results`), so a slow source never blocks other writers.

Background scheduler: `scheduler(settings)` is an async context manager for the app lifespan. It
only starts when CAIRN_RADAR_ENABLED=true (default false) and background jobs are on. Hook in
cairn/app.py lifespan:

    async with mcp.session_manager.run(), radar.scheduler(settings):
        yield
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn import metadata_fetch as mf
from cairn import search
from cairn.db import session_scope, utcnow
from cairn.events import record_event
from cairn.models.core import Project
from cairn.models.lit import Paper, RadarQuery, Suggestion

log = logging.getLogger(__name__)

SOURCES = ("arxiv", "openalex")
SOURCE_LABELS = {"arxiv": "arXiv", "openalex": "OpenAlex"}
PER_SOURCE = 25
FIRST_RUN_DAYS = 60
_STOP = {
    "the", "and", "for", "with", "from", "into", "onto", "that", "this", "are", "via", "using",
    "use", "based", "towards", "toward", "not", "all", "any", "its", "our", "their", "new",
}  # fmt: skip


# --------------------------------------------------------------------------- dedupe


def keys_of(arxiv_id: str | None, doi: str | None, title: str | None) -> list[str]:
    """Dedupe keys of a paper: 'arxiv:<id>', 'doi:<doi>', 'title:<normalized title>'."""
    out = []
    if a := mf.normalize_arxiv_id(arxiv_id):
        out.append(f"arxiv:{a}")
    if d := mf.normalize_doi(doi):
        out.append(f"doi:{d}")
    t = mf.normalize_title(title)
    if len(t) >= 8:  # very short titles are too weak to match on
        out.append(f"title:{t}")
    return out


class DedupeIndex:
    """All known papers (and suggestions) of a project, by dedupe key.

    suggestions: "all" (radar: never bring back a rejected one), "pending" (user suggestions),
    or "none".
    """

    def __init__(self, db: Session, project_id: str, suggestions: str = "all"):
        self._map: dict[str, tuple[str, str]] = {}
        for p in db.scalars(select(Paper).where(Paper.project_id == project_id)):
            self.add("paper", p.id, p.arxiv_id, p.doi, p.title)
        if suggestions != "none":
            stmt = select(Suggestion).where(Suggestion.project_id == project_id)
            if suggestions == "pending":
                stmt = stmt.where(Suggestion.status == "pending")
            for s in db.scalars(stmt):
                self.add("suggestion", s.id, s.arxiv_id, s.doi, s.title)

    def add(self, kind: str, row_id: str, arxiv_id: str, doi: str, title: str) -> None:
        for k in keys_of(arxiv_id, doi, title):
            # a paper always wins over a suggestion with the same key
            if k not in self._map or (kind == "paper" and self._map[k][0] != "paper"):
                self._map[k] = (kind, row_id)

    def match(self, arxiv_id: str, doi: str, title: str) -> tuple[str, str] | None:
        """('paper' | 'suggestion', id) of the first known row with the same key, else None."""
        hits = [self._map[k] for k in keys_of(arxiv_id, doi, title) if k in self._map]
        for h in hits:
            if h[0] == "paper":
                return h
        return hits[0] if hits else None


# --------------------------------------------------------------------------- scoring


def query_terms(query: str) -> list[str]:
    q = re.sub(r"\b(all|ti|abs|au|cat|co|jr):", " ", query.lower())
    q = re.sub(r"\b(and|or|andnot)\b", " ", q)
    terms = [t for t in re.findall(r"[a-z0-9][a-z0-9\-]+", q) if len(t) >= 3 and t not in _STOP]
    return list(dict.fromkeys(terms))


def score_result(query: str, meta: mf.PaperMeta) -> tuple[float, list[str], list[str]]:
    """Simple relevance in [0, 1]: share of query terms in title + abstract (title counts more).

    Returns (score, terms found in the title, terms found only in the abstract).
    """
    terms = query_terms(query)
    if not terms:
        return 0.5, [], []
    title = mf.normalize_title(meta.title)
    abstract = mf.normalize_title(meta.abstract)

    def has(text: str, term: str) -> bool:
        return re.search(rf"\b{re.escape(mf.normalize_title(term))}", text) is not None

    in_title = [t for t in terms if has(title, t)]
    in_abs = [t for t in terms if t not in in_title and has(abstract, t)]
    raw = (1.5 * len(in_title) + 1.0 * len(in_abs)) / (1.5 * len(terms))
    return round(min(1.0, raw), 3), in_title, in_abs


def reason_for(query: str, source: str, in_title: list[str], in_abs: list[str]) -> str:
    label = SOURCE_LABELS.get(source, source)
    parts = [f'Radar query "{query}" on {label}.']
    if in_title:
        parts.append("Title matches: " + ", ".join(in_title) + ".")
    if in_abs:
        parts.append("Abstract matches: " + ", ".join(in_abs) + ".")
    return " ".join(parts)


# --------------------------------------------------------------------------- one run


@dataclass
class Fetched:
    """What one radar run fetched (no database involved)."""

    results: list[tuple[str, mf.PaperMeta]] = field(default_factory=list)  # (source, meta)
    errors: list[str] = field(default_factory=list)


@dataclass
class RunOutcome:
    fetched: int
    added: int
    duplicates: int
    not_relevant: int
    errors: list[str]
    suggestion_ids: list[str]


def since_for(last_run_at: datetime | None, now: datetime | None = None) -> date:
    now = now or utcnow()
    if last_run_at is None:
        return (now - timedelta(days=FIRST_RUN_DAYS)).date()
    return (last_run_at - timedelta(days=2)).date()


def fetch_for_query(query: str, sources: Iterable[str], since: date | None) -> Fetched:
    """Ask every source for new results. Never raises: errors are collected per source."""
    out = Fetched()
    for source in sources:
        try:
            if source == "arxiv":
                items = mf.search_arxiv(query, max_results=PER_SOURCE)
                if since:
                    items = [
                        m for m in items if not m.published or m.published >= since.isoformat()
                    ]
            elif source == "openalex":
                items = mf.search_openalex(query, since=since, per_page=PER_SOURCE)
            else:
                out.errors.append(f"Unknown source {source!r}")
                continue
            out.results.extend((source, m) for m in items if m.title)
        except mf.FetchError as e:
            out.errors.append(f"{SOURCE_LABELS.get(source, source)}: {e}")
        except Exception as e:  # noqa: BLE001  (a broken answer must not stop the run)
            log.exception("radar fetch failed (%s)", source)
            out.errors.append(f"{SOURCE_LABELS.get(source, source)}: {type(e).__name__}")
    return out


def store_results(
    db: Session, project: Project, rq: RadarQuery, fetched: Fetched, actor: Any = None
) -> RunOutcome:
    """Add new results as pending suggestions, update the query and record one `radar.ran`
    event. Flushes; the caller commits. `actor` is None for scheduled runs."""
    index = DedupeIndex(db, project.id, suggestions="all")
    added: list[Suggestion] = []
    duplicates = 0
    not_relevant = 0
    has_terms = bool(query_terms(rq.query))
    for source, meta in fetched.results:
        if index.match(meta.arxiv_id, meta.doi, meta.title):
            duplicates += 1
            continue
        score, in_title, in_abs = score_result(rq.query, meta)
        if has_terms and score <= 0:
            not_relevant += 1  # no query word in the title or abstract
            continue
        s = Suggestion(
            project_id=project.id,
            title=meta.title[:1000],
            authors=meta.authors[:200],
            year=meta.year,
            venue=meta.venue[:300],
            url=meta.url,
            arxiv_id=mf.normalize_arxiv_id(meta.arxiv_id)[:50],
            doi=mf.normalize_doi(meta.doi)[:200],
            abstract=meta.abstract,
            source="radar",
            radar_query_id=rq.id,
            reason=reason_for(rq.query, source, in_title, in_abs),
            score=score,
            status="pending",
            created_by_user_id=actor.user_id if actor else None,
            created_by_agent_id=actor.agent_id if actor else None,
        )
        db.add(s)
        db.flush()
        index.add("suggestion", s.id, s.arxiv_id, s.doi, s.title)
        search.index_entity(db, project.id, "suggestion", s.id, s.title, _suggestion_body(s))
        added.append(s)
    rq.last_run_at = utcnow()
    rq.last_result = {
        "fetched": len(fetched.results),
        "added": len(added),
        "duplicates": duplicates,
        "not_relevant": not_relevant,
        "errors": fetched.errors,
    }
    if added:
        summary = (
            f'Radar found {len(added)} new paper{"s" if len(added) != 1 else ""} for "{rq.query}"'
        )
    elif fetched.errors and not fetched.results:
        summary = f'Radar could not search for "{rq.query}"'
    else:
        summary = f'Radar found no new papers for "{rq.query}"'
    record_event(
        db,
        project.id,
        actor,
        "radar.ran",
        "project",
        project.id,
        summary,
        {
            "radar_query_id": rq.id,
            "query": rq.query,
            "fetched": len(fetched.results),
            "added": len(added),
            "duplicates": duplicates,
            "not_relevant": not_relevant,
            "errors": fetched.errors,
            "suggestion_ids": [s.id for s in added][:100],
            "scheduled": actor is None,
        },
    )
    return RunOutcome(
        fetched=len(fetched.results),
        added=len(added),
        duplicates=duplicates,
        not_relevant=not_relevant,
        errors=fetched.errors,
        suggestion_ids=[s.id for s in added],
    )


def _suggestion_body(s: Suggestion) -> str:
    return "\n".join([", ".join(s.authors or []), s.abstract or "", s.reason or ""])


# --------------------------------------------------------------------------- scheduled runs


def next_run_at(rq: RadarQuery) -> datetime | None:
    if not rq.active:
        return None
    if rq.last_run_at is None:
        return rq.created_at
    return rq.last_run_at + timedelta(days=rq.interval_days)


def is_due(rq: RadarQuery, now: datetime | None = None) -> bool:
    nxt = next_run_at(rq)
    return nxt is not None and nxt <= (now or utcnow())


def run_query_by_id(query_id: str, actor: Any = None) -> RunOutcome | None:
    """Run one saved query outside a request: read, fetch (no lock), then store and commit."""
    with session_scope() as db:
        rq = db.get(RadarQuery, query_id)
        if rq is None:
            return None
        query, sources, since = rq.query, list(rq.sources or SOURCES), since_for(rq.last_run_at)
    fetched = fetch_for_query(query, sources, since)
    with session_scope(write=True) as db:
        rq = db.get(RadarQuery, query_id)
        project = db.get(Project, rq.project_id) if rq else None
        if rq is None or project is None:
            return None
        return store_results(db, project, rq, fetched, actor)


def run_due_queries(now: datetime | None = None, limit: int = 50) -> dict[str, RunOutcome]:
    """Run every active query whose interval has passed. Returns {query_id: outcome}."""
    with session_scope() as db:
        rows = db.scalars(select(RadarQuery).where(RadarQuery.active.is_(True)))
        due = [rq.id for rq in rows if is_due(rq, now)][:limit]
    out: dict[str, RunOutcome] = {}
    for qid in due:
        try:
            res = run_query_by_id(qid)
        except Exception:  # noqa: BLE001  (one bad query must not stop the others)
            log.exception("radar query %s failed", qid)
            continue
        if res is not None:
            out[qid] = res
    return out


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def radar_enabled(settings: Any = None) -> bool:
    """True only when CAIRN_RADAR_ENABLED=true (or settings.radar_enabled) and background jobs
    are on (settings.background_jobs, which tests turn off)."""
    if settings is not None and getattr(settings, "background_jobs", True) is False:
        return False
    flag = getattr(settings, "radar_enabled", None) if settings is not None else None
    return bool(flag) if flag is not None else _env_flag("CAIRN_RADAR_ENABLED", False)


def tick_seconds(settings: Any = None) -> float:
    value = getattr(settings, "radar_tick_seconds", None) if settings is not None else None
    if value is None:
        try:
            value = float(os.environ.get("CAIRN_RADAR_TICK_SECONDS", "3600"))
        except ValueError:
            value = 3600.0
    return max(30.0, float(value))


async def _loop(interval: float, first_delay: float) -> None:
    await asyncio.sleep(first_delay)
    while True:
        try:
            done = await asyncio.to_thread(run_due_queries)
            if done:
                log.info("radar: ran %d queries", len(done))
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("radar: scheduled run failed")
        await asyncio.sleep(interval)


def start_scheduler(settings: Any = None) -> asyncio.Task[None] | None:
    """Start the radar loop on the running event loop. Returns the task, or None when the radar
    is turned off (CAIRN_RADAR_ENABLED is not true)."""
    if not radar_enabled(settings):
        return None
    interval = tick_seconds(settings)
    log.info("radar: scheduler started (every %.0f s)", interval)
    return asyncio.get_running_loop().create_task(_loop(interval, 30.0), name="cairn-radar")


@contextlib.asynccontextmanager
async def scheduler(settings: Any = None) -> AsyncIterator[asyncio.Task[None] | None]:
    """Async context manager for the app lifespan: starts the loop (when enabled), stops it on exit."""
    task = start_scheduler(settings)
    try:
        yield task
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
