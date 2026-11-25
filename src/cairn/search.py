"""Full-text search index.

SQLite: FTS5 virtual table `search_index(project_id, entity_type, entity_id, title, body)`.
Other databases (Postgres): a plain table with the same columns, searched with ILIKE.
Call `index_entity` after every create/update and `remove_entity` after delete.

0.2.0 (plan section 5, item 7): search filters. One parser (`parse_query`) for the web box,
GET /search, the MCP tool `search` and `cairn search`. Filters and free words combine (all must
match):

    type:run,result        only these types (the words people see: result, question, data, ...)
    by:ana  by:me          made by this person (also through their agents)
    agent:claude-code      made by this agent (name or kind); agent:any = by any agent
                           (by: and agent: also find people who left and their agents)
    is:open is:mine is:negative is:checked is:needs-check is:unchecked is:lost
    since:2026-11-01 until:2026-11-20 on:2026-11-20   (since/until also take 7d, 12h, 4w)

A bad filter raises `SearchQueryError` (a ValueError; the API answers 400, MCP a tool error).
Words with a colon that are not filters ("run:abc", "http://...") stay search words.
A filter without a value ("agent:") is ignored next to other words; alone it is an error.
"""

from __future__ import annotations

import difflib
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, and_, or_, select, text
from sqlalchemy.orm import Session

_FTS_DDL = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5("
    "project_id UNINDEXED, entity_type UNINDEXED, entity_id UNINDEXED, title, body, "
    "tokenize='porter unicode61')"
)
_PLAIN_DDL = (
    "CREATE TABLE IF NOT EXISTS search_index ("
    "project_id VARCHAR(64) NOT NULL, entity_type VARCHAR(32) NOT NULL, "
    "entity_id VARCHAR(64) NOT NULL, title TEXT, body TEXT, "
    "PRIMARY KEY (entity_type, entity_id))"
)


def _is_sqlite(db_or_engine: Session | Engine) -> bool:
    bind = db_or_engine.get_bind() if isinstance(db_or_engine, Session) else db_or_engine
    return bind.dialect.name == "sqlite"


def ensure_search_index(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.exec_driver_sql(_FTS_DDL if engine.dialect.name == "sqlite" else _PLAIN_DDL)


@dataclass
class SearchHit:
    project_id: str
    entity_type: str
    entity_id: str
    title: str
    snippet: str
    score: float


def index_entity(
    db: Session, project_id: str, entity_type: str, entity_id: str, title: str, body: str = ""
) -> None:
    """Add or replace one entity in the search index (does not commit)."""
    remove_entity(db, entity_type, entity_id)
    db.execute(
        text(
            "INSERT INTO search_index (project_id, entity_type, entity_id, title, body) "
            "VALUES (:p, :t, :i, :title, :body)"
        ),
        {
            "p": project_id,
            "t": entity_type,
            "i": entity_id,
            "title": title or "",
            "body": body or "",
        },
    )


def remove_entity(db: Session, entity_type: str, entity_id: str) -> None:
    db.execute(
        text("DELETE FROM search_index WHERE entity_type = :t AND entity_id = :i"),
        {"t": entity_type, "i": entity_id},
    )


def remove_project(db: Session, project_id: str) -> None:
    db.execute(text("DELETE FROM search_index WHERE project_id = :p"), {"p": project_id})


_TOKEN = re.compile(r"[\w\-.]+", re.UNICODE)


def _fts_query(q: str) -> str:
    """Turn free user text into a safe FTS5 query: every word must match (prefix match)."""
    tokens = [t.replace('"', "") for t in _TOKEN.findall(q)]
    return " ".join(f'"{t}"*' for t in tokens if t)


def _plain_snippet(body: str, q: str, width: int = 160) -> str:
    """A short piece of `body` around the first query word, as plain text (PLAN B4: no
    `[[dataset:x]]` or Markdown marks in search results)."""
    from cairn.wikilinks import to_plain_text

    body = to_plain_text(body)
    if not body:
        return ""
    words = _TOKEN.findall(q.lower())
    low = body.lower()
    pos = min((low.find(w) for w in words if low.find(w) >= 0), default=0)
    start = max(0, pos - width // 3)
    snip = body[start : start + width]
    return ("…" if start > 0 else "") + snip + ("…" if start + width < len(body) else "")


def _clean_fts_snippet(snip: str) -> str:
    """FTS5 snippets are cut from the raw Markdown: make them plain text too."""
    from cairn.wikilinks import to_plain_text

    if not snip:
        return ""
    lead = "…" if snip.startswith("…") else ""
    tail = "…" if snip.endswith("…") and len(snip) > 1 else ""
    core = snip[len(lead) : len(snip) - len(tail)] if tail else snip[len(lead) :]
    text = to_plain_text(core)
    return (lead + text + tail) if text else ""


# Types of removed parts (boards and their sticky notes, story chapters). Their rows can still be
# in the index; a search without explicit types leaves them out (their files stay in All files).
# ("post" stays: it is also a reply in a discussion.)
HIDDEN_TYPES = ("board", "note", "chapter")


def search(
    db: Session,
    project_ids: str | list[str],
    q: str,
    *,
    entity_types: list[str] | None = None,
    limit: int = 20,
    offset: int = 0,
    user_id: str | None = None,
) -> tuple[list[SearchHit], int]:
    """Search one project (str) or several (list). Returns (hits, total).

    `q` may hold filters (see the module docstring); `user_id` is the person who searches (for
    by:me and is:mine). Raises SearchQueryError for a filter that cannot be read."""
    if isinstance(project_ids, str):
        project_ids = [project_ids]
    sq = parse_query(q)
    if sq.empty and not sq.has_filters and not sq.text.strip():
        key = sq.empty[0]
        raise SearchQueryError(
            f'"{key}:" needs a value, for example {key}:{_EMPTY_EXAMPLE.get(key, "...")}.'
        )
    if not sq.has_filters:
        return _search_text(
            db, project_ids, sq.text, entity_types=entity_types, limit=limit, offset=offset
        )
    return _search_filtered(db, project_ids, sq, entity_types, limit, offset, user_id)


def _search_text(
    db: Session,
    project_ids: list[str],
    q: str,
    *,
    entity_types: list[str] | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[SearchHit], int]:
    """Words only (the search before 0.2.0)."""
    q = (q or "").strip()
    if not q or not project_ids:
        return [], 0
    params: dict[str, Any] = {f"p{i}": pid for i, pid in enumerate(project_ids)}
    pid_sql = "project_id IN (" + ", ".join(f":p{i}" for i in range(len(project_ids))) + ")"
    type_sql = ""
    if not entity_types:
        params.update({f"h{i}": t for i, t in enumerate(HIDDEN_TYPES)})
        type_sql = (
            " AND entity_type NOT IN ("
            + ", ".join(f":h{i}" for i in range(len(HIDDEN_TYPES)))
            + ")"
        )
    else:
        params.update({f"t{i}": t for i, t in enumerate(entity_types)})
        type_sql = (
            " AND entity_type IN (" + ", ".join(f":t{i}" for i in range(len(entity_types))) + ")"
        )
    params.update({"limit": limit, "offset": offset})

    if _is_sqlite(db):
        match = _fts_query(q)
        if not match:
            return [], 0
        params["m"] = match
        where = f"search_index MATCH :m AND {pid_sql}{type_sql}"
        total = (
            db.execute(text(f"SELECT count(*) FROM search_index WHERE {where}"), params).scalar()
            or 0
        )
        rows = db.execute(
            text(
                "SELECT project_id, entity_type, entity_id, title, "
                "snippet(search_index, 4, '', '', '…', 16) AS snip, bm25(search_index, 0, 0, 0, 5.0, 1.0) AS score "
                # comments and replies rank after items with the same words (their text is
                # their title, so bm25 alone puts them first); bm25 is negative: closer to 0 is worse
                f"FROM search_index WHERE {where} ORDER BY CASE WHEN entity_type IN ('comment', 'post') "
                "THEN score * 0.5 ELSE score END LIMIT :limit OFFSET :offset"
            ),
            params,
        ).all()
        hits = [
            SearchHit(
                r[0], r[1], r[2], r[3] or "", _clean_fts_snippet(r[4] or ""), -float(r[5] or 0)
            )
            for r in rows
        ]
        return hits, int(total)

    words = _TOKEN.findall(q)
    conds = []
    for i, w in enumerate(words):
        params[f"w{i}"] = f"%{w}%"
        conds.append(f"(title ILIKE :w{i} OR body ILIKE :w{i})")
    if not conds:
        return [], 0
    where = f"{pid_sql}{type_sql} AND " + " AND ".join(conds)
    total = (
        db.execute(text(f"SELECT count(*) FROM search_index WHERE {where}"), params).scalar() or 0
    )
    rows = db.execute(
        text(
            f"SELECT project_id, entity_type, entity_id, title, body FROM search_index WHERE {where} "
            "ORDER BY title LIMIT :limit OFFSET :offset"
        ),
        params,
    ).all()
    hits = [
        SearchHit(r[0], r[1], r[2], r[3] or "", _plain_snippet(r[4] or "", q), 1.0) for r in rows
    ]
    return hits, int(total)


# =========================================================================== filters (0.2.0)

SEARCH_EXAMPLE = "type:run by:me is:open since:2026-11-01 snow mask"
# one short line for the web box, `cairn search --help` and the MCP tool
SEARCH_HINT = (
    "Filters: type:run by:me agent:claude-code is:open|mine|negative|checked|needs-check|lost "
    "since:2026-11-01 on:2026-11-20"
)
QUALIFIERS = ("type", "by", "agent", "is", "since", "until", "on")
# other words people may try for a filter
QUALIFIER_ALIASES = {
    "types": "type",
    "kind": "type",
    "author": "by",
    "from": "by",
    "after": "since",
    "before": "until",
    "date": "on",
}
IS_VALUES = ("open", "mine", "negative", "checked", "needs-check", "unchecked", "lost")
_IS_ALIASES = {
    "needs_check": "needs-check",
    "needscheck": "needs-check",
    "not-checked": "unchecked",
    "not_checked": "unchecked",
}
# The words people see for a type (typeLabel in the web app) and plurals -> entity type.
TYPE_ALIASES = {
    "result": "finding",
    "question": "thread",
    "discussion": "thread",
    "data": "dataset",
    "data-file": "pointer",
    "datafile": "pointer",
    "data-issue": "issue",
    "reply": "post",
    "github-issue": "github_issue",
    "review-point": "review_point",
    "note": "step",  # `cairn note` makes a step ("note" the sticky note is a removed part)
}
# Status values that count as open (is:open), per type. Comments: not resolved.
OPEN_STATUSES: dict[str, tuple[str, ...]] = {
    "task": ("backlog", "todo", "doing", "review"),
    "issue": ("open", "confirmed"),
    "thread": ("open",),
    "idea": ("raw", "discussing", "planned", "testing"),
    "decision": ("proposed",),
    "step": ("planned", "running"),
    "run": ("planned", "running"),
    "review_point": ("todo", "drafted"),
    "suggestion": ("pending",),
    "submission": ("drafting", "submitted", "under_review", "rebuttal"),
}
# what to show after "agent:" and friends when the value is missing
_EMPTY_EXAMPLE = {
    "type": "run",
    "by": "me",
    "agent": "claude-code",
    "is": "open",
    "since": "7d",
    "until": "2026-11-20",
    "on": "2026-11-20",
}
TRUST_IS = {"checked": "checked", "needs-check": "needs_check", "unchecked": "unchecked"}
FILTERED_MAX = 20_000  # a safety cap on the rows one filtered search reads per type
ID_CHUNK = 900  # ids per IN (...) when the words matched many items of one type

_QTOKEN = re.compile(r"""(-?)([A-Za-z][\w-]*):("[^"]*"|'[^']*'|\S*)|("[^"]*"|'[^']*'|\S+)""")
_REL = re.compile(r"^(\d+)\s*([hdw])$", re.I)


class SearchQueryError(ValueError):
    """A filter that cannot be read. The message ends with an example."""

    def __init__(self, message: str):
        super().__init__(f"{message} Example: {SEARCH_EXAMPLE}")


@dataclass
class SearchQuery:
    text: str = ""  # the free words
    types: list[str] = field(default_factory=list)
    by: list[str] = field(default_factory=list)
    agents: list[str] = field(default_factory=list)
    is_: list[str] = field(default_factory=list)
    since: datetime | None = None
    until: datetime | None = None  # exclusive
    empty: list[str] = field(default_factory=list)  # filters without a value ("agent:")

    @property
    def has_filters(self) -> bool:
        return bool(self.types or self.by or self.agents or self.is_ or self.since or self.until)

    @property
    def needs_rows(self) -> bool:
        """Filters beyond the type (they read the item rows, not only the index)."""
        return bool(self.by or self.agents or self.is_ or self.since or self.until)


def _unq(v: str) -> str:
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def _day(value: str, key: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise SearchQueryError(
            f"{key}:{value} is not a date. Use YYYY-MM-DD, for example {key}:2026-11-20."
        ) from None


def _start(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


def _since(value: str, key: str) -> datetime:
    m = _REL.match(value)
    if m:
        n, unit = int(m.group(1)), m.group(2).lower()
        delta = {"h": timedelta(hours=n), "d": timedelta(days=n), "w": timedelta(weeks=n)}[unit]
        return datetime.now(UTC) - delta
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise SearchQueryError(
            f"{key}:{value} is not a date. Use YYYY-MM-DD (or 7d, 12h, 4w), "
            f"for example {key}:2026-11-01."
        )
    return _start(_day(value, key))


def type_of_word(word: str) -> str | None:
    """The entity type of a word people use ("result", "results", "question", "run")."""
    from cairn import entities

    w = word.strip().lower().replace(" ", "-")
    for cand in (w, w[:-1] if w.endswith("s") else w, w.replace("-", "_")):
        if cand in TYPE_ALIASES:
            return TYPE_ALIASES[cand]
        if cand in entities.REGISTRY:
            return cand
    return None


def parse_query(q: str | None) -> SearchQuery:
    """Split the search text into filters and free words. Raises SearchQueryError."""
    raw = (q or "").strip()
    if len(raw) > 1000:
        raise SearchQueryError("The search is too long (at most 1000 characters).")
    out = SearchQuery()
    words: list[str] = []
    for m in _QTOKEN.finditer(raw):
        if m.group(4) is not None:
            words.append(m.group(4))
            continue
        neg, key_raw, value = m.group(1), m.group(2), _unq(m.group(3))
        key = key_raw.lower()
        key = QUALIFIER_ALIASES.get(key, key)
        if key not in QUALIFIERS:
            if key == "status":
                raise SearchQueryError(
                    f'"{m.group(0)}": use is:open (or is:lost for runs) to filter by status.'
                )
            close = difflib.get_close_matches(key, QUALIFIERS, n=1, cutoff=0.75)
            if close and type_of_word(key) is None and not value.startswith("//"):
                raise SearchQueryError(f'Unknown filter "{key_raw}:". Did you mean {close[0]}:?')
            words.append(m.group(0))  # "run:abc", "http://…", "12:30" stay words
            continue
        if neg:
            raise SearchQueryError(f'"{m.group(0)}": a filter cannot be negated with "-".')
        if not value:
            # "type:" while it is being typed: no filter yet (and not a word). search() says
            # so when nothing else is left to search.
            if key not in out.empty:
                out.empty.append(key)
            continue
        values = [v.strip() for v in value.split(",") if v.strip()]
        if key == "type":
            for v in values:
                t = type_of_word(v)
                if t is None:
                    raise SearchQueryError(
                        f"type:{v} is unknown. Use a type such as run, result, task, idea, "
                        "question, decision, meeting, doc, data, issue, step or comment."
                    )
                if t not in out.types:
                    out.types.append(t)
        elif key == "by":
            out.by += [v.lower() for v in values]
        elif key == "agent":
            out.agents += [v.lower() for v in values]
        elif key == "is":
            for v in values:
                w = _IS_ALIASES.get(v.lower(), v.lower())
                if w not in IS_VALUES:
                    raise SearchQueryError(f"is:{v} is unknown. Use is:{', is:'.join(IS_VALUES)}.")
                if w not in out.is_:
                    out.is_.append(w)
        elif key == "since":
            out.since = _since(value, key)
        elif key == "until":
            d = _since(value, key)
            out.until = d + timedelta(days=1) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else d
        elif key == "on":
            d = _day(value, key)
            out.since, out.until = _start(d), _start(d) + timedelta(days=1)
    if out.since and out.until and out.since >= out.until:
        raise SearchQueryError("The dates leave no time: since: must be before until:.")
    if len(out.is_) > 1:
        for a, b in (
            ("checked", "needs-check"),
            ("checked", "unchecked"),
            ("unchecked", "needs-check"),
        ):
            if a in out.is_ and b in out.is_:
                raise SearchQueryError(f"is:{a} and is:{b} cannot both be true.")
    out.text = " ".join(_unq(w) if w[:1] in "\"'" else w for w in words)
    return out


# --------------------------------------------------------------------------- filtered search


def _model(entity_type: str) -> Any | None:
    from cairn import entities

    kind = entities.REGISTRY.get(entity_type)
    model = kind.model if kind else None
    if model is None or not hasattr(model, "project_id") or not hasattr(model, "created_at"):
        return None
    return model


def _fits(entity_type: str, sq: SearchQuery) -> str | None:
    """None when the type can match all filters, else the first filter it cannot match."""
    model = _model(entity_type)
    if sq.needs_rows and model is None:
        return "this filter"
    for w in sq.is_:
        if w == "open" and entity_type not in OPEN_STATUSES and entity_type != "comment":
            return "is:open"
        if w == "negative" and entity_type != "finding":
            return "is:negative"
        if w in TRUST_IS and entity_type not in ("finding", "run"):
            return f"is:{w}"
        if w == "lost" and entity_type != "run":
            return "is:lost"
        if w == "mine" and not hasattr(model, "created_by_user_id"):
            return "is:mine"
    if (sq.by or sq.agents) and not hasattr(model, "created_by_user_id"):
        return "by:" if sq.by else "agent:"
    return None


_ONLY_FOR = {
    "is:negative": "results",
    "is:checked": "results and runs",
    "is:needs-check": "results and runs",
    "is:unchecked": "results and runs",
    "is:lost": "runs",
    "is:open": "items with a status (tasks, issues, questions, ideas, decisions, steps, runs…)",
}


def _past_actors(db: Session, project_ids: list[str]) -> tuple[set[str], set[str]]:
    """(user ids, agent ids) that acted in the projects (the log), members or not: people who
    left (a handover) and their agents keep their work, so by: and agent: still find it."""
    from cairn.models.core import Agent, Event

    users: set[str] = set()
    agents: set[str] = set()
    for uid, aid in db.execute(
        select(Event.actor_user_id, Event.actor_agent_id)
        .where(Event.project_id.in_(project_ids))
        .distinct()
    ):
        if uid:
            users.add(uid)
        if aid:
            agents.add(aid)
    if agents:  # the owner of an agent that acted (also when the log has only the agent)
        users |= set(db.scalars(select(Agent.owner_user_id).where(Agent.id.in_(list(agents)))))
    return users, agents


def _people(db: Session, project_ids: list[str], values: list[str], me: str | None) -> set[str]:
    """User ids for by: values. Members first; a name that is no member's is also looked up
    among the people who acted in the projects (someone who left still has their work here)."""
    from cairn.models.core import Membership, User

    def aliases_of(rows: Any) -> dict[str, set[str]]:
        aliases: dict[str, set[str]] = defaultdict(set)
        for uid, name, email, handle in rows:
            name = " ".join((name or "").split()).lower()
            email = (email or "").lower()
            for a in (name, name.replace(" ", ""), name.replace(" ", "-"), name.split(" ")[0],
                      email, email.split("@")[0], (handle or "").lower()):  # fmt: skip
                if a:
                    aliases[a].add(uid)
        return aliases

    aliases = aliases_of(
        db.execute(
            select(User.id, User.name, User.email, Membership.handle)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.project_id.in_(project_ids))
        ).all()
    )
    former: dict[str, set[str]] | None = None
    out: set[str] = set()
    for v in values:
        v = v.lstrip("@")
        if v == "me":
            if not me:
                raise SearchQueryError("by:me needs you to be logged in.")
            out.add(me)
            continue
        if aliases.get(v):
            out |= aliases[v]
            continue
        if former is None:
            users, _ = _past_actors(db, project_ids)
            members = {u for ids in aliases.values() for u in ids}
            gone = list(users - members)
            former = (
                aliases_of(
                    (uid, name, email, None)
                    for uid, name, email in db.execute(
                        select(User.id, User.name, User.email).where(User.id.in_(gone))
                    )
                )
                if gone
                else {}
            )
        if former.get(v):
            out |= former[v]
        else:
            raise SearchQueryError(f'No one here matches by:{v}. Use a name, an e-mail or "me".')
    return out


def _agents(db: Session, project_ids: list[str], values: list[str]) -> set[str] | None:
    """Agent ids for agent: values (None = any agent): the agents of members of the projects,
    and the agents that acted in them (also of people who left)."""
    from cairn.models.core import Agent, Membership

    if "any" in values:
        return None

    def matching(cands: list[Any], v: str) -> set[str]:
        return {
            aid
            for aid, name, kind in cands
            if v
            in ((name or "").lower(), (name or "").lower().replace(" ", "-"), (kind or "").lower())
        }

    rows = list(
        db.execute(
            select(Agent.id, Agent.name, Agent.kind).where(
                Agent.owner_user_id.in_(
                    select(Membership.user_id).where(Membership.project_id.in_(project_ids))
                )
            )
        ).all()
    )
    # agents that acted here but whose person is no member (any more): their work stays
    known = {aid for aid, _n, _k in rows}
    _users, acted = _past_actors(db, project_ids)
    gone = list(acted - known)
    if gone:
        rows += db.execute(select(Agent.id, Agent.name, Agent.kind).where(Agent.id.in_(gone))).all()
    out: set[str] = set()
    for v in values:
        hit = matching(rows, v)
        if not hit:
            raise SearchQueryError(
                f"No agent here matches agent:{v}. Use the agent's name or kind, or agent:any."
            )
        out |= hit
    return out


@dataclass
class _Row:
    entity_type: str
    entity_id: str
    project_id: str
    at: datetime | None
    score: float = 1.0
    rowid: int | None = None


def _type_rows(
    db: Session,
    entity_type: str,
    project_ids: list[str],
    sq: SearchQuery,
    people: set[str] | None,
    agents: set[str] | None,
    me: str | None,
    only_ids: set[str] | None,
) -> list[_Row]:
    """The rows of one type that pass every filter (SQL first, then trust and lost in Python)."""
    model = _model(entity_type)
    if model is None:
        return []
    when = getattr(model, "date", None) if entity_type == "meeting" else None
    cols = [model.id, model.project_id, model.created_at]
    conds: list[Any] = [model.project_id.in_(project_ids)]
    if only_ids is not None and not only_ids:
        return []
    if people is not None:
        conds.append(model.created_by_user_id.in_(list(people)))
    if sq.agents:
        conds.append(
            model.created_by_agent_id.is_not(None)
            if agents is None
            else model.created_by_agent_id.in_(list(agents))
        )
    if sq.since is not None:
        conds.append(
            or_(when >= sq.since.date(), and_(when.is_(None), model.created_at >= sq.since))
            if when is not None
            else model.created_at >= sq.since
        )
    if sq.until is not None:
        conds.append(
            or_(when < sq.until.date(), and_(when.is_(None), model.created_at < sq.until))
            if when is not None and sq.until.time() == datetime.min.time()
            else model.created_at < sq.until
        )
    for w in sq.is_:
        if w == "open":
            if entity_type == "comment":
                conds.append(model.resolved.is_(False))
            else:
                conds.append(model.status.in_(OPEN_STATUSES[entity_type]))
        elif w == "negative":
            conds.append(model.outcome == "negative")
        elif w == "lost":
            conds.append(model.status == "running")
        elif w == "mine":
            if not me:
                raise SearchQueryError("is:mine needs you to be logged in.")
            mine: list[Any] = [model.created_by_user_id == me]
            if hasattr(model, "assignee_user_id"):
                mine.append(model.assignee_user_id == me)
            if hasattr(model, "assignee_agent_id"):
                from cairn.models.core import Agent

                mine.append(
                    model.assignee_agent_id.in_(select(Agent.id).where(Agent.owner_user_id == me))
                )
            conds.append(or_(*mine))
    trust_words = [TRUST_IS[w] for w in sq.is_ if w in TRUST_IS]
    python_side = bool(trust_words) or "lost" in sq.is_
    # The ids that matched the words go into the SQL in chunks (SQLite allows only so many
    # parameters), so the row cap never drops a match that comes late in the table.
    if only_ids is None:
        id_chunks: list[list[str] | None] = [None]
    else:
        ids = sorted(only_ids)
        id_chunks = [ids[i : i + ID_CHUNK] for i in range(0, len(ids), ID_CHUNK)]

    def query(stmt: Any, chunk: list[str] | None) -> Any:
        # a chunk holds at most ID_CHUNK ids: the cap is only for the rows without words
        if chunk is None:
            return stmt.where(*conds).limit(FILTERED_MAX)
        return stmt.where(*conds, model.id.in_(chunk))

    if python_side:
        rows = [r for chunk in id_chunks for r in db.scalars(query(select(model), chunk))]
        if "lost" in sq.is_:
            from cairn.experiments import is_lost

            now = datetime.now(UTC)
            rows = [r for r in rows if is_lost(r, now)]
        if trust_words and rows:
            rows = _by_trust(db, entity_type, rows, trust_words[0])
        return [
            _Row(entity_type, r.id, r.project_id, _when(getattr(r, "date", None), r.created_at))
            for r in rows
        ]
    if when is not None:
        cols.append(when)
    out = []
    for chunk in id_chunks:
        for r in db.execute(query(select(*cols), chunk)):
            out.append(
                _Row(entity_type, r[0], r[1], _when(r[3] if when is not None else None, r[2]))
            )
    return out


def _when(day: Any, created: datetime | None) -> datetime | None:
    if isinstance(day, date) and not isinstance(day, datetime):
        return _start(day)
    if created is not None and created.tzinfo is None:
        return created.replace(tzinfo=UTC)
    return created


def _by_trust(db: Session, entity_type: str, rows: list[Any], state: str) -> list[Any]:
    """Keep the rows whose trust chip is in this state ("unchecked" = not checked yet, by a
    person or an agent)."""
    from cairn import trust
    from cairn.models.core import Project

    want = {"unchecked": {"unchecked", "agent"}}.get(state, {state})
    by_project: dict[str, list[Any]] = defaultdict(list)
    for r in rows:
        by_project[r.project_id].append(r)
    keep: list[Any] = []
    for pid, prow in by_project.items():
        project = db.get(Project, pid)
        if project is None:
            continue
        states = (
            trust.finding_trust_states(db, project, prow)
            if entity_type == "finding"
            else trust.run_trust_states(db, project, prow)
        )
        keep += [r for r in prow if states[r.id].state in want]
    return keep


def _indexed_types(db: Session, project_ids: list[str]) -> list[str]:
    params = {f"p{i}": pid for i, pid in enumerate(project_ids)}
    pid_sql = ", ".join(f":p{i}" for i in range(len(project_ids)))
    return [
        r[0]
        for r in db.execute(
            text(f"SELECT DISTINCT entity_type FROM search_index WHERE project_id IN ({pid_sql})"),
            params,
        )
    ]


def _text_rows(db: Session, project_ids: list[str], words: str, types: list[str]) -> list[_Row]:
    """Every index row that matches the words (no paging), with its score."""
    params: dict[str, Any] = {f"p{i}": pid for i, pid in enumerate(project_ids)}
    params.update({f"t{i}": t for i, t in enumerate(types)})
    where = (
        "project_id IN (" + ", ".join(f":p{i}" for i in range(len(project_ids))) + ") AND "
        "entity_type IN (" + ", ".join(f":t{i}" for i in range(len(types))) + ")"
    )
    if _is_sqlite(db):
        match = _fts_query(words)
        if not match:
            return []
        params["m"] = match
        rows = db.execute(
            text(
                "SELECT rowid, project_id, entity_type, entity_id, "
                "bm25(search_index, 0, 0, 0, 5.0, 1.0) AS score "
                f"FROM search_index WHERE search_index MATCH :m AND {where}"
            ),
            params,
        ).all()
        out = []
        for rowid, pid, t, i, score in rows:
            sc = -float(score or 0)
            if t in ("comment", "post"):
                sc *= 0.5  # comments and replies after items with the same words
            out.append(_Row(t, i, pid, None, sc, rowid))
        return out
    conds = []
    for i, w in enumerate(_TOKEN.findall(words)):
        params[f"w{i}"] = f"%{w}%"
        conds.append(f"(title ILIKE :w{i} OR body ILIKE :w{i})")
    if not conds:
        return []
    rows = db.execute(
        text(
            f"SELECT project_id, entity_type, entity_id FROM search_index WHERE {where} AND "
            + " AND ".join(conds)
        ),
        params,
    ).all()
    return [_Row(t, i, pid, None) for pid, t, i in rows]


def _search_filtered(
    db: Session,
    project_ids: list[str],
    sq: SearchQuery,
    entity_types: list[str] | None,
    limit: int,
    offset: int,
    me: str | None,
) -> tuple[list[SearchHit], int]:
    if not project_ids:
        return [], 0
    # the types: chips (entity_types) and type: both apply
    if sq.types and entity_types:
        types = [t for t in sq.types if t in entity_types]
    else:
        types = list(sq.types or entity_types or [])
    explicit = bool(sq.types or entity_types)
    if explicit and not types:
        return [], 0  # the chips and type: leave no type
    if not explicit:
        types = [t for t in _indexed_types(db, project_ids) if t not in HIDDEN_TYPES]
    fitting = [t for t in types if _fits(t, sq) is None]
    if not fitting:
        if explicit:
            why = _fits(types[0], sq) or "this filter"
            where = _ONLY_FOR.get(why)
            from cairn.entities import type_word

            raise SearchQueryError(
                f"{why} does not fit {type_word(types[0])}s"
                + (f": it is only for {where}." if where else ".")
            )
        from cairn import entities

        if not any(_fits(t, sq) is None for t in entities.REGISTRY):
            together = " and ".join(f"is:{w}" for w in sq.is_)
            raise SearchQueryError(f"No kind of item can be {together} together.")
        return [], 0
    people = _people(db, project_ids, sq.by, me) if sq.by else None
    agents = _agents(db, project_ids, sq.agents) if sq.agents else None

    words = sq.text.strip()
    matched: dict[tuple[str, str], _Row] | None = None
    if words:
        matched = {
            (r.entity_type, r.entity_id): r for r in _text_rows(db, project_ids, words, fitting)
        }
        if not matched:
            return [], 0
    rows: list[_Row] = []
    for t in fitting:
        if matched is not None:
            ids = {i for (tt, i) in matched if tt == t}
            if not ids:
                continue
            if not sq.needs_rows:
                rows += [r for (tt, _i), r in matched.items() if tt == t]
                continue
        else:
            ids = None
        for r in _type_rows(db, t, project_ids, sq, people, agents, me, ids):
            if matched is not None:
                m = matched[(t, r.entity_id)]
                r.score, r.rowid = m.score, m.rowid
            rows.append(r)
    if words:
        rows.sort(key=lambda r: (-r.score, r.entity_type, r.entity_id))
    else:
        floor = datetime.min.replace(tzinfo=UTC)
        rows.sort(key=lambda r: (r.at or floor, r.entity_id), reverse=True)
    total = len(rows)
    page = rows[offset : offset + limit]
    return _page_hits(db, page, words), total


def _page_hits(db: Session, page: list[_Row], words: str) -> list[SearchHit]:
    """Titles and snippets of one page of rows (from the index)."""
    if not page:
        return []
    by_type: dict[str, list[str]] = defaultdict(list)
    for r in page:
        by_type[r.entity_type].append(r.entity_id)
    info: dict[tuple[str, str], tuple[str, str]] = {}
    for t, ids in by_type.items():
        params: dict[str, Any] = {"t": t, **{f"i{n}": i for n, i in enumerate(ids)}}
        in_sql = ", ".join(f":i{n}" for n in range(len(ids)))
        for et, eid, title, body in db.execute(
            text(
                "SELECT entity_type, entity_id, title, body FROM search_index "
                f"WHERE entity_type = :t AND entity_id IN ({in_sql})"
            ),
            params,
        ):
            info[(et, eid)] = (title or "", body or "")
    snippets: dict[int, str] = {}
    rowids = [r.rowid for r in page if r.rowid is not None]
    if words and rowids and _is_sqlite(db):
        match = _fts_query(words)
        params = {"m": match, **{f"r{n}": rid for n, rid in enumerate(rowids)}}
        in_sql = ", ".join(f":r{n}" for n in range(len(rowids)))
        for rowid, snip in db.execute(
            text(
                "SELECT rowid, snippet(search_index, 4, '', '', '…', 16) FROM search_index "
                f"WHERE search_index MATCH :m AND rowid IN ({in_sql})"
            ),
            params,
        ):
            snippets[rowid] = _clean_fts_snippet(snip or "")
    hits = []
    for r in page:
        title, body = info.get((r.entity_type, r.entity_id), ("", ""))
        snip = snippets.get(r.rowid) if r.rowid is not None else None
        if snip is None:
            snip = _plain_snippet(body, words)
        hits.append(SearchHit(r.project_id, r.entity_type, r.entity_id, title, snip, r.score))
    return hits
