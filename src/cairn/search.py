"""Full-text search index.

SQLite: FTS5 virtual table `search_index(project_id, entity_type, entity_id, title, body)`.
Other databases (Postgres): a plain table with the same columns, searched with ILIKE.
Call `index_entity` after every create/update and `remove_entity` after delete.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Engine, text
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
) -> tuple[list[SearchHit], int]:
    """Search one project (str) or several (list). Returns (hits, total)."""
    if isinstance(project_ids, str):
        project_ids = [project_ids]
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
