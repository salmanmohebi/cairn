"""Module E (literature): papers and the suggestion queue.

Registered in cairn/app.py with prefix "/api/projects/{slug}".

Papers
  GET    /papers                 list (?q=&tag=a,b&status=read,used&sort=new|updated|title|year)
  GET    /papers/facets          counts per status and tag, pending suggestions
  GET    /papers/export.bib      BibTeX of the library (?status=&tag= like the list; keys = citekeys)
  GET    /papers/lookup?q=       fetch metadata for a URL / arXiv id / DOI / OpenReview URL / title
                                 (editor only: it calls outside services); never fails on a bad
                                 source: ok=false + prefilled `meta`
  GET    /papers/lookup-states?ids=  Lane 2 trust: found / not_found / confirmed per paper
  POST   /papers/{id}/confirm    a person confirms a paper an agent added that was not found
  POST   /papers                 add (fields, or only `identifier` -> server fetches details)
  GET    /papers/{id}            paper + backlinks (runs, docs, meetings ... that link to it)
  PATCH  /papers/{id}            edit (status, tags, why, notes, ...)
  DELETE /papers/{id}
Suggestions
  GET    /suggestions            (?status=pending|accepted|rejected|all&source=&radar_query_id=&sort=score|new)
  POST   /suggestions            suggest a paper (source = agent when an agent token is used)
  GET    /suggestions/{id}
  POST   /suggestions/{id}/accept   -> creates the paper (or links the existing one)
  POST   /suggestions/{id}/reject   {reason}
  POST   /suggestions/{id}/reopen   rejected -> pending

Every write: permission check -> change -> record_event -> index_entity -> commit.
Network calls (metadata lookup) happen while the database write lock is released.

Service functions for other modules (MCP tools): create_paper, update_paper, create_suggestion,
accept_suggestion, reject_suggestion, paper_out, suggestions_out. They flush but do not commit.
Duplicates raise DuplicateError.

Lane 2 trust: papers (and suggestions) that an agent adds are looked up in the paper indexes
(`agent_lookup`, network, no write lock held: call it BEFORE the write). `record_lookup` writes
the event `paper.looked_up` {found, source, matched_title}; a paper that was not found shows
"Not found: a person must confirm" until a person confirms it (`paper.confirmed`).
`paper_lookup_states` reads the state from the events (they are in the project folder too).
"""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any, get_args

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from sqlalchemy import String, case, cast, func, or_, select
from sqlalchemy.orm import Session

from cairn import entities, search
from cairn import metadata_fetch as mf
from cairn.auth import Actor
from cairn.db import PageParams, get_or_404, page_params, released_write_lock, utcnow
from cairn.enums import PaperStatus
from cairn.events import record_event
from cairn.links import Ref, links_of, remove_links_of
from cairn.lit_dedupe import DedupeIndex, suggestion_body
from cairn.models.core import Project, User
from cairn.models.lit import Paper, RadarQuery, Suggestion
from cairn.permissions import (
    ProjectContext,
    project_dep,
    require_project_role,
)
from cairn.schemas.core import EntityInfoOut, Page, UserRef
from cairn.schemas.lit import (
    AcceptIn,
    AcceptOut,
    Backlink,
    FacetsOut,
    LookupOut,
    PaperDetailOut,
    PaperIn,
    PaperOut,
    PaperPatch,
    RejectIn,
    SuggestionBrief,
    SuggestionIn,
    SuggestionOut,
    TagCount,
)

router = APIRouter(tags=["lit"])

PAPER_STATUSES: tuple[str, ...] = get_args(PaperStatus)
STATUS_WORDS = {
    "to_read": "to read",
    "reading": "reading",
    "read": "read",
    "relevant": "relevant",
    "used": "used",
    "not_relevant": "not relevant",
}


class DuplicateError(Exception):
    """The paper is already in the library (or already waiting in the queue)."""

    def __init__(self, kind: str, row_id: str, title: str):
        self.kind, self.row_id, self.title = kind, row_id, title
        where = "in the library" if kind == "paper" else "in the suggestion queue"
        super().__init__(f'This paper is already {where}: "{title}"')


def _duplicate_response(e: DuplicateError) -> JSONResponse:
    return JSONResponse(
        {"detail": str(e), "existing_type": e.kind, "existing_id": e.row_id}, status_code=409
    )


# --------------------------------------------------------------------------- output helpers


def paper_out(p: Paper) -> PaperOut:
    return PaperOut.model_validate(p)


def _paper_body(p: Paper) -> str:
    return "\n".join(
        [
            ", ".join(p.authors or []),
            " ".join(str(x) for x in (p.venue, p.year or "", p.arxiv_id, p.doi) if x),
            " ".join(p.tags or []),
            p.abstract or "",
            p.why or "",
            p.notes or "",
        ]
    )


def _index_paper(db: Session, p: Paper) -> None:
    search.index_entity(db, p.project_id, "paper", p.id, p.title, _paper_body(p))


def suggestions_out(db: Session, rows: list[Suggestion]) -> list[SuggestionOut]:
    user_ids = {s.decided_by_user_id for s in rows if s.decided_by_user_id}
    query_ids = {s.radar_query_id for s in rows if s.radar_query_id}
    users = (
        {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids)))} if user_ids else {}
    )
    queries = (
        {q.id: q.query for q in db.scalars(select(RadarQuery).where(RadarQuery.id.in_(query_ids)))}
        if query_ids
        else {}
    )
    out = []
    for s in rows:
        o = SuggestionOut.model_validate(s)
        u = users.get(s.decided_by_user_id or "")
        o.decided_by = UserRef(id=u.id, name=u.name) if u else None
        o.radar_query = queries.get(s.radar_query_id or "")
        out.append(o)
    return out


def _like_json_item(col: Any, value: str) -> Any:
    """`value` is one item of the JSON list in `col` (matches how SQLAlchemy stores JSON)."""
    needle = json.dumps(value).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return cast(col, String).like(f"%{needle}%", escape="\\")


# --------------------------------------------------------------------------- services


def _merge(data: dict[str, Any], meta: mf.PaperMeta | None) -> dict[str, Any]:
    """Given fields win; empty ones are filled from fetched metadata."""
    if meta is None:
        return data
    for k in ("title", "authors", "year", "venue", "url", "arxiv_id", "doi", "abstract"):
        if not data.get(k) and getattr(meta, k):
            data[k] = getattr(meta, k)
    return data


# --------------------------------------------------------------------------- citekeys + BibTeX
# PLAN C5: every paper gets a BibTeX key "author + year + first word" (smith2024deep), unique per
# project; people can change it (PATCH citekey).

_STOP_WORDS = frozenset(
    "a an the on of in for to and with from by at is are towards toward via using".split()
)


def _ascii_word(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "", text).lower()


def _last_name(author: str) -> str:
    author = (author or "").strip()
    if "," in author:
        return author.split(",", 1)[0]
    parts = author.split()
    return parts[-1] if parts else ""


def base_citekey(authors: list[str] | None, year: int | None, title: str | None) -> str:
    """ "smith2024deep": first author's last name + year + first real word of the title."""
    name = _ascii_word(_last_name((authors or [""])[0])) if authors else ""
    word = ""
    for w in re.split(r"[\s\-:/]+", title or ""):
        clean = _ascii_word(w)
        if clean and clean not in _STOP_WORDS:
            word = clean
            break
    key = f"{name}{year or ''}{word}"[:60]
    return key or "paper"


def unique_citekey(base: str, taken: set[str]) -> str:
    """base, else base + b, c, ... z, then base + 2, 3, ... (case-insensitive)."""
    low = {t.lower() for t in taken}
    if base.lower() not in low:
        return base
    for ch in "bcdefghijklmnopqrstuvwxyz":
        if (base + ch).lower() not in low:
            return base + ch
    n = 2
    while f"{base}{n}".lower() in low:
        n += 1
    return f"{base}{n}"


def _taken_citekeys(db: Session, project_id: str, exclude_id: str | None = None) -> set[str]:
    stmt = select(Paper.citekey).where(Paper.project_id == project_id, Paper.citekey.is_not(None))
    if exclude_id:
        stmt = stmt.where(Paper.id != exclude_id)
    return {k for k in db.scalars(stmt) if k}


def new_citekey(db: Session, project_id: str, p: Paper) -> str:
    return unique_citekey(base_citekey(p.authors, p.year, p.title), _taken_citekeys(db, project_id))


class CitekeyTaken(Exception):
    def __init__(self, key: str, title: str):
        super().__init__(f'The citekey "{key}" is already used by "{title}". Choose another one.')


_CONFERENCE = re.compile(
    r"conference|proceedings|workshop|symposium|neurips|nips|icml|iclr|cvpr|iccv|eccv|acl|"
    r"emnlp|naacl|aaai|ijcai|kdd|aistats|uai|colt|interspeech|icassp|miccai|sigir|www",
    re.I,
)
_BIB_SPECIAL = re.compile(r"([&%$#_])")


def bib_escape(text: str) -> str:
    """Make text safe inside a BibTeX {...} value: braces and LaTeX special characters."""
    text = " ".join(str(text or "").split())
    text = text.replace("\\", "\\textbackslash ")
    text = text.replace("{", "\\{").replace("}", "\\}")
    text = _BIB_SPECIAL.sub(r"\\\1", text)
    return text.replace("~", "\\textasciitilde ").replace("^", "\\textasciicircum ")


def _bib_url(text: str) -> str:
    """URLs and DOIs: no escaping (the url package reads them as they are), but no braces or
    spaces, so the value cannot break out of its {...}."""
    return re.sub(r"[{}\s\\]", "", str(text or ""))


def bibtex_entry(p: Paper, key: str) -> str:
    venue = (p.venue or "").strip()
    if venue and venue.lower() != "arxiv":
        kind = "inproceedings" if _CONFERENCE.search(venue) else "article"
    else:
        kind = "misc"
    fields: list[tuple[str, str]] = [("title", "{" + bib_escape(p.title) + "}")]
    if p.authors:
        fields.append(("author", " and ".join(bib_escape(a) for a in p.authors)))
    if p.year:
        fields.append(("year", str(p.year)))
    if kind == "inproceedings":
        fields.append(("booktitle", bib_escape(venue)))
    elif kind == "article":
        fields.append(("journal", bib_escape(venue)))
    if p.arxiv_id:
        fields += [("eprint", _bib_url(p.arxiv_id)), ("archiveprefix", "arXiv")]
    if p.doi:
        fields.append(("doi", _bib_url(p.doi)))
    if p.url:
        fields.append(("url", _bib_url(p.url)))
    if p.tags:
        fields.append(("keywords", bib_escape(", ".join(p.tags))))
    body = ",\n".join(f"  {name} = {{{value}}}" for name, value in fields)
    return f"@{kind}{{{key},\n{body}\n}}\n"


def _normalized_ids(data: dict[str, Any]) -> dict[str, Any]:
    data["arxiv_id"] = mf.normalize_arxiv_id(data.get("arxiv_id"))[:50]
    data["doi"] = mf.normalize_doi(data.get("doi"))[:200]
    data["title"] = " ".join((data.get("title") or "").split())[:1000]
    return data


def create_paper(
    db: Session,
    project: Project,
    actor: Actor,
    body: PaperIn,
    meta: mf.PaperMeta | None = None,
    *,
    from_suggestion: Suggestion | None = None,
) -> Paper:
    data = _normalized_ids(_merge(body.model_dump(exclude={"identifier"}), meta))
    if not data["title"]:
        raise HTTPException(422, "title: Please give a title (we could not fetch one)")
    dup = DedupeIndex(db, project.id, suggestions="none").match(
        data["arxiv_id"], data["doi"], data["title"]
    )
    if dup:
        existing = db.get(Paper, dup[1])
        raise DuplicateError("paper", dup[1], existing.title if existing else data["title"])
    p = Paper(project_id=project.id, **data, **actor.creator_fields())
    p.citekey = new_citekey(db, project.id, p)
    db.add(p)
    db.flush()
    payload: dict[str, Any] = {
        "title": p.title,
        "arxiv_id": p.arxiv_id,
        "doi": p.doi,
        "status": p.status,
        "tags": p.tags,
        "citekey": p.citekey,
    }
    if from_suggestion is not None:
        payload["suggestion_id"] = from_suggestion.id
    if p.why or p.notes:
        payload.update(_sync_wikilinks(db, project, actor, p))
    record_event(
        db, project.id, actor, "paper.added", "paper", p.id, f'Added paper "{p.title}"', payload
    )
    _index_paper(db, p)
    return p


def update_paper(db: Session, project: Project, actor: Actor, p: Paper, patch: PaperPatch) -> Paper:
    changes = patch.model_dump(exclude_unset=True)
    if "arxiv_id" in changes:
        changes["arxiv_id"] = mf.normalize_arxiv_id(changes["arxiv_id"])[:50]
    if "doi" in changes:
        changes["doi"] = mf.normalize_doi(changes["doi"])[:200]
    if "title" in changes and changes["title"] is not None:
        changes["title"] = " ".join(changes["title"].split())
    changed = {k: v for k, v in changes.items() if v is not None and getattr(p, k) != v}
    if "year" in changes and changes["year"] is None and p.year is not None:
        changed["year"] = None  # year may be cleared
    if not changed:
        return p
    if {"arxiv_id", "doi", "title"} & changed.keys():
        index = DedupeIndex(db, project.id, suggestions="none")
        hit = index.match(
            changed.get("arxiv_id", p.arxiv_id),
            changed.get("doi", p.doi),
            changed.get("title", p.title),
        )
        if hit and hit[1] != p.id:
            other = db.get(Paper, hit[1])
            raise DuplicateError("paper", hit[1], other.title if other else "")
    if "citekey" in changed:
        key = changed["citekey"].strip()
        clash = db.scalar(
            select(Paper).where(
                Paper.project_id == project.id,
                func.lower(Paper.citekey) == key.lower(),
                Paper.id != p.id,
            )
        )
        if clash is not None:
            raise CitekeyTaken(key, clash.title)
        changed["citekey"] = key
    old_status = p.status
    for k, v in changed.items():
        setattr(p, k, v)
    if not p.citekey:  # older papers get their key on the next edit
        p.citekey = new_citekey(db, project.id, p)
    fields = sorted(changed)
    payload: dict[str, Any] = {"fields": fields}
    if "status" in changed:
        payload["status"] = {"from": old_status, "to": p.status}
    if "tags" in changed:
        payload["tags"] = p.tags
    if {"why", "notes"} & changed.keys():
        payload.update(_sync_wikilinks(db, project, actor, p))
    if fields == ["status"]:
        summary = f'Marked paper "{p.title}" as {STATUS_WORDS.get(p.status, p.status)}'
    elif fields == ["notes"]:
        summary = f'Edited notes on paper "{p.title}"'
    elif fields == ["why"]:
        summary = f'Wrote why paper "{p.title}" matters'
    elif fields == ["tags"]:
        summary = f'Changed tags of paper "{p.title}"'
    elif fields == ["citekey"]:
        summary = f'Changed the citekey of paper "{p.title}" to {p.citekey}'
    else:
        summary = f'Edited paper "{p.title}"'
    record_event(db, project.id, actor, "paper.updated", "paper", p.id, summary, payload)
    _index_paper(db, p)
    return p


def _sync_wikilinks(db: Session, project: Project, actor: Actor, p: Paper) -> dict[str, Any]:
    """Turn [[...]] in why/notes into `mentions` links (module C helper). Returns event payload
    data about the links ({} when nothing changed)."""
    from cairn import wikilinks

    res = wikilinks.sync_mentions(db, project.id, actor, ("paper", p.id), p.why, p.notes)
    payload = res.as_payload() if hasattr(res, "as_payload") else {}
    return payload if (getattr(res, "added", None) or getattr(res, "removed", None)) else {}


def create_suggestion(
    db: Session,
    project: Project,
    actor: Actor,
    body: SuggestionIn,
    meta: mf.PaperMeta | None = None,
) -> Suggestion:
    data = _normalized_ids(_merge(body.model_dump(exclude={"identifier"}), meta))
    if not data["title"]:
        raise HTTPException(422, "title: Please give a title (we could not fetch one)")
    dup = DedupeIndex(db, project.id, suggestions="pending").match(
        data["arxiv_id"], data["doi"], data["title"]
    )
    if dup:
        row = db.get(Paper if dup[0] == "paper" else Suggestion, dup[1])
        raise DuplicateError(dup[0], dup[1], row.title if row else data["title"])
    s = Suggestion(
        project_id=project.id,
        **data,
        source="agent" if actor.agent is not None else "user",
        status="pending",
        **actor.creator_fields(),
    )
    db.add(s)
    db.flush()
    record_event(
        db,
        project.id,
        actor,
        "paper.suggested",
        "suggestion",
        s.id,
        f'Suggested paper "{s.title}"',
        {"title": s.title, "source": s.source, "reason": s.reason[:500], "score": s.score},
    )
    search.index_entity(db, project.id, "suggestion", s.id, s.title, suggestion_body(s))
    return s


def accept_suggestion(
    db: Session, project: Project, actor: Actor, s: Suggestion, body: AcceptIn
) -> tuple[Paper, bool]:
    if s.status != "pending":
        raise HTTPException(409, f"This suggestion was already {s.status}")
    created = True
    paper_in = PaperIn(
        title=s.title,
        authors=s.authors or [],
        year=s.year,
        venue=s.venue or "",
        url=s.url or "",
        arxiv_id=s.arxiv_id or "",
        doi=s.doi or "",
        abstract=s.abstract or "",
        tags=body.tags,
        status=body.status,
        why=body.why or "",
    )
    try:
        p = create_paper(db, project, actor, paper_in, from_suggestion=s)
    except DuplicateError as e:
        p, created = db.get(Paper, e.row_id), False
    s.status = "accepted"
    s.paper_id = p.id
    s.decided_by_user_id = actor.user_id
    s.decided_at = utcnow()
    s.decision_note = body.note
    record_event(
        db,
        project.id,
        actor,
        "suggestion.accepted",
        "suggestion",
        s.id,
        f'Accepted suggested paper "{s.title}"',
        {"paper_id": p.id, "created": created, "source": s.source},
    )
    search.remove_entity(db, "suggestion", s.id)  # the paper is indexed instead
    return p, created


def reject_suggestion(
    db: Session, project: Project, actor: Actor, s: Suggestion, reason: str
) -> Suggestion:
    if s.status != "pending":
        raise HTTPException(409, f"This suggestion was already {s.status}")
    s.status = "rejected"
    s.decided_by_user_id = actor.user_id
    s.decided_at = utcnow()
    s.decision_note = reason.strip()
    record_event(
        db,
        project.id,
        actor,
        "suggestion.rejected",
        "suggestion",
        s.id,
        f'Rejected suggested paper "{s.title}"',
        {"reason": s.decision_note[:500], "source": s.source},
    )
    search.remove_entity(db, "suggestion", s.id)
    return s


def _lookup(db: Session, project: Project, text: str) -> LookupOut:
    """Fetch metadata (the caller makes sure no write lock is held) and check for duplicates."""
    res = mf.fetch_metadata(text)
    meta = res.meta
    out = LookupOut(
        ok=res.ok,
        kind=res.identifier.kind,
        source=res.source,
        error=res.error,
        meta=meta.as_dict(),
    )
    hit = DedupeIndex(db, project.id, suggestions="pending").match(
        meta.arxiv_id, meta.doi, meta.title if res.ok else ""
    )
    if hit:
        if hit[0] == "paper":
            out.existing_paper_id = hit[1]
        else:
            out.existing_suggestion_id = hit[1]
    return out


# --------------------------------------------------------------------------- agent lookups (Lane 2)

LOOKUP_KINDS = ("paper.looked_up", "paper.confirmed")
NOT_FOUND_TEXT = "Not found: a person must confirm"


def agent_lookup(
    title: str = "", arxiv_id: str = "", doi: str = "", url: str = ""
) -> dict[str, Any]:
    """Look a paper up (DOI first, then arXiv id, URL, title) and say whether it exists with this
    title. Network: call it with no write lock held. Never raises.
    Returns {found, source, matched_title, error}."""
    query = (
        mf.normalize_doi(doi)
        or mf.normalize_arxiv_id(arxiv_id)
        or (url or "").strip()
        or (title or "").strip()
    )
    if not query:
        return {"found": False, "source": "", "matched_title": "", "error": "Nothing to look up."}
    try:
        res = mf.fetch_metadata(query)
    except Exception as e:  # noqa: BLE001 - a lookup never blocks adding the paper
        return {"found": False, "source": "", "matched_title": "", "error": str(e)[:300]}
    got = res.meta.title if res.ok else ""
    found = bool(res.ok and got and (not title.strip() or mf.titles_match(title, got)))
    error = res.error or ("" if found else "The paper found under this id has another title.")
    return {
        "found": found,
        "source": res.source if res.ok else "",
        "matched_title": got,
        "error": "" if found else error[:300],
    }


def record_lookup(
    db: Session,
    project: Project,
    actor: Actor,
    entity_type: str,
    row: Any,
    verdict: dict[str, Any],
) -> None:
    """Keep the lookup of an agent's paper or suggestion in the log (flushes, no commit)."""
    found = bool(verdict.get("found"))
    record_event(
        db,
        project.id,
        actor,
        "paper.looked_up",
        entity_type,
        row.id,
        (
            f'Found paper "{row.title}"'
            if found
            else f'Paper "{row.title}": {NOT_FOUND_TEXT.lower()}'
        ),
        {
            "found": found,
            "source": verdict.get("source", ""),
            "matched_title": (verdict.get("matched_title") or "")[:500],
            "error": (verdict.get("error") or "")[:300],
        },
    )


def paper_lookup_states(
    db: Session, project_id: str, ids: list[str], entity_type: str = "paper"
) -> dict[str, str]:
    """id -> "found" | "not_found" | "confirmed" for papers (or suggestions) an agent added.
    Papers a person added have no state (they are left out)."""
    from cairn.models.core import Event

    if not ids:
        return {}
    out: dict[str, str] = {}
    for eid, kind, payload in db.execute(
        select(Event.entity_id, Event.kind, Event.payload)
        .where(
            Event.project_id == project_id,
            Event.entity_type == entity_type,
            Event.entity_id.in_(ids),
            Event.kind.in_(LOOKUP_KINDS),
        )
        .order_by(Event.seq)
    ):
        if kind == "paper.confirmed":
            out[eid] = "confirmed"
        elif out.get(eid) != "confirmed":
            out[eid] = "found" if (payload or {}).get("found") else "not_found"
    return out


def confirm_paper(db: Session, project: Project, actor: Actor, p: Paper) -> None:
    """A person says the paper exists (after "Not found: a person must confirm")."""
    if actor.agent is not None or actor.user_id is None:
        raise HTTPException(403, "Only a person can confirm a paper an agent added.")
    record_event(
        db,
        project.id,
        actor,
        "paper.confirmed",
        "paper",
        p.id,
        f'Confirmed paper "{p.title}"',
        {"title": p.title},
    )


# --------------------------------------------------------------------------- papers


@router.get("/papers", response_model=Page[PaperOut])
def list_papers(
    tag: str | None = Query(
        None, description="One tag, or several separated by commas (all must match)"
    ),
    status: str | None = Query(None, description="One status, or several separated by commas"),
    sort: str = Query("new", pattern="^(new|updated|title|year)$"),
    page: PageParams = Depends(page_params),
    ctx: ProjectContext = Depends(project_dep("viewer", "literature")),
) -> Page[PaperOut]:
    db = ctx.db
    stmt = select(Paper).where(Paper.project_id == ctx.project.id)
    if page.q:
        like = f"%{page.q.strip()}%"
        stmt = stmt.where(
            or_(
                Paper.title.ilike(like),
                Paper.abstract.ilike(like),
                Paper.venue.ilike(like),
                Paper.why.ilike(like),
                Paper.notes.ilike(like),
                Paper.arxiv_id.ilike(like),
                Paper.doi.ilike(like),
                cast(Paper.authors, String).ilike(like),
            )
        )
    for t in [t for t in (tag or "").split(",") if t.strip()]:
        stmt = stmt.where(_like_json_item(Paper.tags, t.strip().lower()))
    statuses = [s for s in (status or "").split(",") if s]
    if statuses:
        bad = [s for s in statuses if s not in PAPER_STATUSES]
        if bad:
            raise HTTPException(422, f"Unknown status: {', '.join(bad)}")
        stmt = stmt.where(Paper.status.in_(statuses))
    order = {
        "new": [Paper.created_at.desc()],
        "updated": [Paper.updated_at.desc()],
        "title": [func.lower(Paper.title)],
        "year": [
            case((Paper.year.is_(None), 1), else_=0),
            Paper.year.desc(),
            Paper.created_at.desc(),
        ],
    }[sort]
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(*order, Paper.id).limit(page.limit).offset(page.offset))
    return Page(items=[paper_out(p) for p in rows], total=total)


@router.get("/papers/facets", response_model=FacetsOut)
def paper_facets(ctx: ProjectContext = Depends(project_dep("viewer", "literature"))) -> FacetsOut:
    db = ctx.db
    statuses = {s: 0 for s in PAPER_STATUSES}
    tags: dict[str, int] = {}
    total = 0
    for status, tag_list in db.execute(
        select(Paper.status, Paper.tags).where(Paper.project_id == ctx.project.id)
    ):
        total += 1
        statuses[status] = statuses.get(status, 0) + 1
        for t in tag_list or []:
            tags[t] = tags.get(t, 0) + 1
    pending = (
        db.scalar(
            select(func.count())
            .select_from(Suggestion)
            .where(Suggestion.project_id == ctx.project.id, Suggestion.status == "pending")
        )
        or 0
    )
    return FacetsOut(
        total=total,
        statuses=statuses,
        tags=[
            TagCount(tag=t, count=n) for t, n in sorted(tags.items(), key=lambda x: (-x[1], x[0]))
        ],
        pending_suggestions=pending,
    )


@router.get("/papers/export.bib", response_class=Response)
def export_bibtex(
    tag: str | None = Query(None, description="One tag, or several separated by commas"),
    status: str | None = Query(None, description="One status, or several separated by commas"),
    ctx: ProjectContext = Depends(project_dep("viewer", "literature")),
) -> Response:
    """The library as a BibTeX file (papers sorted by citekey). Papers without a citekey get one
    in the file (saved the next time someone edits the paper)."""
    db = ctx.db
    stmt = select(Paper).where(Paper.project_id == ctx.project.id)
    for t in [t for t in (tag or "").split(",") if t.strip()]:
        stmt = stmt.where(_like_json_item(Paper.tags, t.strip().lower()))
    statuses = [s for s in (status or "").split(",") if s]
    if statuses:
        bad = [s for s in statuses if s not in PAPER_STATUSES]
        if bad:
            raise HTTPException(422, f"Unknown status: {', '.join(bad)}")
        stmt = stmt.where(Paper.status.in_(statuses))
    papers = list(db.scalars(stmt.order_by(Paper.created_at, Paper.id)))
    taken = _taken_citekeys(db, ctx.project.id)
    keyed: list[tuple[str, Paper]] = []
    for p in papers:
        key = p.citekey
        if not key:
            key = unique_citekey(base_citekey(p.authors, p.year, p.title), taken)
            taken.add(key)
        keyed.append((key, p))
    keyed.sort(key=lambda kp: kp[0].lower())
    n = len(keyed)
    head = f"% {ctx.project.name}: {n} {'paper' if n == 1 else 'papers'}, exported from Cairn\n\n"
    text = head + "\n".join(bibtex_entry(p, key) for key, p in keyed)
    return Response(
        text,
        media_type="application/x-bibtex; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{ctx.project.slug}.bib"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/papers/lookup", response_model=LookupOut)
def lookup_paper(
    q: str = Query(..., min_length=1, max_length=2000),
    ctx: ProjectContext = Depends(project_dep("editor", "literature")),
) -> LookupOut:
    """Look up details for a URL / arXiv id / DOI / OpenReview URL / title. Editors only
    (it calls outside services). Never fails because of a source: see `ok` and `error`."""
    project_id = ctx.project.id
    ctx.db.rollback()  # no open transaction while we wait for the network
    project = ctx.db.get(Project, project_id)
    return _lookup(ctx.db, project, q)


@router.get("/papers/lookup-states", response_model=dict[str, str])
def lookup_states(
    ids: str = Query(..., max_length=8000),
    kind: str = Query("paper", pattern="^(paper|suggestion)$"),
    ctx: ProjectContext = Depends(project_dep("viewer", "literature")),
) -> dict[str, str]:
    """found / not_found / confirmed for papers (or suggestions) an agent added."""
    wanted = [x.strip() for x in ids.split(",") if x.strip()][:200]
    return paper_lookup_states(ctx.db, ctx.project.id, wanted, kind)


@router.post("/papers/{paper_id}/confirm", response_model=PaperOut)
def post_confirm_paper(
    paper_id: str, ctx: ProjectContext = Depends(project_dep("editor", "literature"))
) -> PaperOut:
    """A person confirms a paper an agent added that the lookup did not find."""
    p = get_or_404(ctx.db, Paper, ctx.project.id, paper_id, "Paper")
    confirm_paper(ctx.db, ctx.project, ctx.actor, p)
    ctx.db.commit()
    return paper_out(p)


@router.post("/papers", response_model=PaperOut, status_code=201)
def add_paper(
    body: PaperIn, ctx: ProjectContext = Depends(project_dep("editor", "literature"))
) -> Any:
    db, actor = ctx.db, ctx.actor
    project = ctx.project
    meta = None
    verdict: dict[str, Any] | None = None
    if (body.identifier and not body.title.strip()) or actor.agent is not None:
        slug = project.slug
        with released_write_lock(db):
            if body.identifier and not body.title.strip():
                res = mf.fetch_metadata(body.identifier)
                meta = res.meta
            if actor.agent is not None:  # Lane 2: an agent's paper is looked up
                verdict = (
                    {"found": True, "source": res.source, "matched_title": res.meta.title}
                    if meta is not None and res.ok
                    else agent_lookup(body.title, body.arxiv_id, body.doi, body.url or "")
                )
        project = require_project_role(db, slug, actor, "editor", section="literature")
        if meta is not None and not res.ok and not meta.title:
            raise HTTPException(422, f"{res.error} Please give the title by hand.")
    try:
        p = create_paper(db, project, actor, body, meta)
    except DuplicateError as e:
        return _duplicate_response(e)
    if verdict is not None:
        record_lookup(db, project, actor, "paper", p, verdict)
    db.commit()
    return paper_out(p)


@router.get("/papers/{paper_id}", response_model=PaperDetailOut)
def get_paper(
    paper_id: str, ctx: ProjectContext = Depends(project_dep("viewer", "literature"))
) -> PaperDetailOut:
    db = ctx.db
    p = get_or_404(db, Paper, ctx.project.id, paper_id, "Paper")
    out = PaperDetailOut.model_validate(p)
    links = links_of(db, Ref("paper", p.id))
    pairs = [("incoming", lk, (lk.src_type, lk.src_id)) for lk in links["incoming"]] + [
        ("outgoing", lk, (lk.dst_type, lk.dst_id)) for lk in links["outgoing"]
    ]
    infos = entities.resolve_many(db, ctx.project, [ref for _d, _l, ref in pairs])
    out.backlinks = [
        Backlink(
            rel=lk.rel,
            direction=direction,
            link_id=lk.id,
            entity=EntityInfoOut(**infos[ref].as_dict()),
        )
        for direction, lk, ref in pairs
        if ref in infos
    ]
    s = db.scalar(
        select(Suggestion)
        .where(Suggestion.project_id == ctx.project.id, Suggestion.paper_id == p.id)
        .order_by(Suggestion.decided_at.desc())
        .limit(1)
    )
    if s is not None:
        out.from_suggestion = SuggestionBrief(
            id=s.id, source=s.source, reason=s.reason, score=s.score
        )
    return out


@router.patch("/papers/{paper_id}", response_model=PaperOut)
def patch_paper(
    paper_id: str,
    body: PaperPatch,
    ctx: ProjectContext = Depends(project_dep("editor", "literature")),
) -> Any:
    p = get_or_404(ctx.db, Paper, ctx.project.id, paper_id, "Paper")
    try:
        update_paper(ctx.db, ctx.project, ctx.actor, p, body)
    except DuplicateError as e:
        return _duplicate_response(e)
    except CitekeyTaken as e:
        raise HTTPException(409, str(e)) from None
    ctx.db.commit()
    return paper_out(p)


@router.delete("/papers/{paper_id}", status_code=204)
def delete_paper(
    paper_id: str, ctx: ProjectContext = Depends(project_dep("editor", "literature"))
) -> None:
    db = ctx.db
    p = get_or_404(db, Paper, ctx.project.id, paper_id, "Paper")
    record_event(
        db,
        ctx.project.id,
        ctx.actor,
        "paper.deleted",
        "paper",
        p.id,
        f'Removed paper "{p.title}"',
        {"title": p.title, "arxiv_id": p.arxiv_id, "doi": p.doi, "url": p.url},
    )
    for s in db.scalars(select(Suggestion).where(Suggestion.paper_id == p.id)):
        s.paper_id = None
    remove_links_of(db, Ref("paper", p.id))
    search.remove_entity(db, "paper", p.id)
    db.delete(p)
    db.commit()


# --------------------------------------------------------------------------- suggestions


def _suggestion_or_404(db: Session, project: Project, sid: str) -> Suggestion:
    return get_or_404(db, Suggestion, project.id, sid, "Suggestion")


@router.get("/suggestions", response_model=Page[SuggestionOut])
def list_suggestions(
    status: str = Query("pending", pattern="^(pending|accepted|rejected|all)$"),
    source: str | None = Query(None, pattern="^(radar|user|agent)$"),
    radar_query_id: str | None = None,
    sort: str = Query("score", pattern="^(score|new)$"),
    page: PageParams = Depends(page_params),
    ctx: ProjectContext = Depends(project_dep("viewer", "literature")),
) -> Page[SuggestionOut]:
    db = ctx.db
    stmt = select(Suggestion).where(Suggestion.project_id == ctx.project.id)
    if status != "all":
        stmt = stmt.where(Suggestion.status == status)
    if source:
        stmt = stmt.where(Suggestion.source == source)
    if radar_query_id:
        stmt = stmt.where(Suggestion.radar_query_id == radar_query_id)
    if page.q:
        like = f"%{page.q.strip()}%"
        stmt = stmt.where(
            or_(
                Suggestion.title.ilike(like),
                Suggestion.abstract.ilike(like),
                Suggestion.reason.ilike(like),
                cast(Suggestion.authors, String).ilike(like),
            )
        )
    if status in ("accepted", "rejected"):
        order = [Suggestion.decided_at.desc(), Suggestion.created_at.desc()]
    elif sort == "score":
        order = [
            case((Suggestion.score.is_(None), 1), else_=0),
            Suggestion.score.desc(),
            Suggestion.created_at.desc(),
        ]
    else:
        order = [Suggestion.created_at.desc()]
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(
        db.scalars(stmt.order_by(*order, Suggestion.id).limit(page.limit).offset(page.offset))
    )
    return Page(items=suggestions_out(db, rows), total=total)


@router.post("/suggestions", response_model=SuggestionOut, status_code=201)
def suggest_paper(
    body: SuggestionIn, ctx: ProjectContext = Depends(project_dep("editor", "literature"))
) -> Any:
    db, actor, project = ctx.db, ctx.actor, ctx.project
    meta = None
    verdict: dict[str, Any] | None = None
    if (body.identifier and not body.title.strip()) or actor.agent is not None:
        slug = project.slug
        with released_write_lock(db):
            if body.identifier and not body.title.strip():
                res = mf.fetch_metadata(body.identifier)
                meta = res.meta
            if actor.agent is not None:  # Lane 2: an agent's suggestion is looked up
                verdict = (
                    {"found": True, "source": res.source, "matched_title": res.meta.title}
                    if meta is not None and res.ok
                    else agent_lookup(body.title, body.arxiv_id, body.doi, body.url or "")
                )
        project = require_project_role(db, slug, actor, "editor", section="literature")
        if meta is not None and not res.ok and not meta.title:
            raise HTTPException(422, f"{res.error} Please give the title by hand.")
    try:
        s = create_suggestion(db, project, actor, body, meta)
    except DuplicateError as e:
        return _duplicate_response(e)
    if verdict is not None:
        record_lookup(db, project, actor, "suggestion", s, verdict)
    db.commit()
    return suggestions_out(db, [s])[0]


@router.get("/suggestions/{suggestion_id}", response_model=SuggestionOut)
def get_suggestion(
    suggestion_id: str, ctx: ProjectContext = Depends(project_dep("viewer", "literature"))
) -> SuggestionOut:
    s = _suggestion_or_404(ctx.db, ctx.project, suggestion_id)
    return suggestions_out(ctx.db, [s])[0]


@router.post("/suggestions/{suggestion_id}/accept", response_model=AcceptOut)
def accept(
    suggestion_id: str,
    body: AcceptIn | None = None,
    ctx: ProjectContext = Depends(project_dep("editor", "literature")),
) -> AcceptOut:
    db = ctx.db
    s = _suggestion_or_404(db, ctx.project, suggestion_id)
    p, created = accept_suggestion(db, ctx.project, ctx.actor, s, body or AcceptIn())
    db.commit()
    return AcceptOut(suggestion=suggestions_out(db, [s])[0], paper=paper_out(p), created=created)


@router.post("/suggestions/{suggestion_id}/reject", response_model=SuggestionOut)
def reject(
    suggestion_id: str,
    body: RejectIn | None = None,
    ctx: ProjectContext = Depends(project_dep("editor", "literature")),
) -> SuggestionOut:
    db = ctx.db
    s = _suggestion_or_404(db, ctx.project, suggestion_id)
    reject_suggestion(db, ctx.project, ctx.actor, s, (body or RejectIn()).reason)
    db.commit()
    return suggestions_out(db, [s])[0]


@router.post("/suggestions/{suggestion_id}/reopen", response_model=SuggestionOut)
def reopen(
    suggestion_id: str, ctx: ProjectContext = Depends(project_dep("editor", "literature"))
) -> SuggestionOut:
    db = ctx.db
    s = _suggestion_or_404(db, ctx.project, suggestion_id)
    if s.status != "rejected":
        raise HTTPException(409, "Only rejected suggestions can be put back in the queue")
    s.status = "pending"
    s.decided_by_user_id = None
    s.decided_at = None
    s.decision_note = ""
    record_event(
        db,
        ctx.project.id,
        ctx.actor,
        "suggestion.reopened",
        "suggestion",
        s.id,
        f'Put suggested paper "{s.title}" back in the queue',
    )
    search.index_entity(db, ctx.project.id, "suggestion", s.id, s.title, suggestion_body(s))
    db.commit()
    return suggestions_out(db, [s])[0]
