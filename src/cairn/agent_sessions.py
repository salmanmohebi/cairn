"""Agent sessions (research plan D6): what one agent did in one sitting.

A session groups the events one agent (or one `cairn` CLI call) made in a row. It is how a
person reviews agent work: "claude-code (for Sara), Tue 14:02-15:30: 3 steps, 1 run, 1 result,
2 file edits", the wrap-up note, the item list, a combined diff, and "Mark reviewed".

The events are the truth, the table is an index:
- `record_event` (cairn/events.py) asks `attach()` for the session of the actor and writes its
  id into the event payload (`"session": "<id>"`, and `"session_via"` on the first event). The
  payload goes into the hash chain and into the project folder (`.cairn/events/*.jsonl`), so a
  rebuild from the folder brings every session back (`reindex`).
- The wrap-up note and the review are events too (`session.wrapped_up`, `session.reviewed`,
  `session.review_undone`, entity "project"), so they are in the folder as well.

Which session an event joins (`attach`):
- Only agents (any agent token, MCP or REST) and the CLI (header `X-Cairn-Session: cli-<id>`,
  one per process) get sessions. People in the web app do not. A CLI process joins the newest
  session of the same agent and person that is still going (MCP or CLI, 30 minutes), so an
  agent that runs `cairn run` six times has one session to review.
- `wrap_up_session` ends a session: the next write starts a new one (a second wrap-up note
  replaces the note of the wrapped session).
- A client may send its own key in the header `X-Cairn-Session` (MCP and REST): all events with
  that key are one session (for 24 h).
- Without a key, the agent's newest session in the project goes on while it is active
  (`SESSION_GAP`, 30 minutes between events). `briefing` starts a new one: the next write after
  a briefing opens a new session.
"""

from __future__ import annotations

import re
import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ForeignKey, Integer, String, Text, or_, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from cairn.db import Base, IdTimestampMixin, UTCDateTime, utcnow
from cairn.ids import new_id

SESSION_GAP = timedelta(minutes=30)
KEYED_SESSION_MAX = timedelta(hours=24)
ACTIVE_WINDOW = timedelta(minutes=30)
HEADER = "x-cairn-session"
SOURCES = ("mcp", "cli", "api")
EVENT_KINDS = ("session.wrapped_up", "session.reviewed", "session.review_undone")
_KEY_OK = re.compile(r"[^A-Za-z0-9._:-]")


class AgentSession(IdTimestampMixin, Base):
    """One sitting of an agent (or one CLI call) in a project. An index of the events whose
    payload has `session = id`; `reindex` builds it again from the events."""

    __tablename__ = "agent_sessions"

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    agent_id: Mapped[str | None] = mapped_column(
        ForeignKey("agents.id", ondelete="SET NULL"), index=True
    )
    # the person the agent acts for (or who ran the CLI)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(8), default="mcp")  # mcp | cli | api
    client_key: Mapped[str | None] = mapped_column(String(100))  # X-Cairn-Session, if sent
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    n_events: Mapped[int] = mapped_column(Integer, default=0)
    last_summary: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")  # the wrap-up note
    note_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    reviewed_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


# --------------------------------------------------------------------------- the request hint


@dataclass(frozen=True)
class Hint:
    """Where the current write comes from: MCP, the CLI or plain REST, and the client's key."""

    source: str
    key: str | None = None


_HINT: ContextVar[Hint | None] = ContextVar("cairn_session_hint", default=None)
# (project_id, agent_id, user_id) -> time of the last briefing: the next write starts a session
_FRESH: dict[tuple[str, str | None, str | None], datetime] = {}
_FRESH_LOCK = threading.Lock()


def clean_key(value: str | None) -> str | None:
    """The client's session key, safe to store (max 100 characters), or None."""
    if not value:
        return None
    text = _KEY_OK.sub("", value.strip())[:100]
    return text or None


def hint_from_header(value: str | None, default: str = "api") -> Hint:
    key = clean_key(value)
    source = "cli" if key and key.startswith("cli-") else default
    return Hint(source, key)


@contextmanager
def use_hint(hint: Hint | None) -> Iterator[None]:
    """Run a block with this hint (the MCP wrapper and the REST middleware use it)."""
    token = _HINT.set(hint)
    try:
        yield
    finally:
        _HINT.reset(token)


@contextmanager
def default_hint(source: str) -> Iterator[None]:
    """Like use_hint, but keeps a hint that is already set (it has the client's key)."""
    if _HINT.get() is not None:
        yield
        return
    with use_hint(Hint(source)):
        yield


def current_hint() -> Hint | None:
    return _HINT.get()


def mark_fresh(project_id: str, actor: Any) -> None:
    """`briefing` was called: the actor's next write in this project opens a new session."""
    with _FRESH_LOCK:
        _FRESH[(project_id, actor.agent_id, actor.user_id)] = utcnow()


# --------------------------------------------------------------------------- attach (events.py)

_table_ok: dict[int, bool] = {}


def _has_table(db: Session) -> bool:
    bind = db.get_bind()
    key = id(bind)
    if key not in _table_ok:
        from sqlalchemy import inspect

        try:
            _table_ok[key] = inspect(bind).has_table(AgentSession.__tablename__)
        except Exception:  # noqa: BLE001
            _table_ok[key] = False
    return _table_ok[key]


def _aware(ts: datetime | None) -> datetime | None:
    from datetime import UTC

    if ts is None:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def _wrapped(row: AgentSession) -> bool:
    """Wrapped up and nothing after it: the next write starts a new session."""
    return row.note_at is not None and _aware(row.note_at) >= _aware(row.last_at)


def attach(
    db: Session, project_id: str, actor: Any, kind: str | None = None
) -> tuple[AgentSession, bool] | None:
    """The session the next event of `actor` belongs to, and whether it is new (None: the
    actor gets no session, e.g. a person in the web app). `kind` is the event kind: a second
    wrap-up note still goes to the wrapped session."""
    if actor is None or getattr(actor, "user_id", None) is None:
        return None
    hint = _HINT.get()
    agent_id = actor.agent_id
    if agent_id is None and (hint is None or hint.source != "cli"):
        return None
    if not _has_table(db):
        return None
    source = hint.source if hint else "api"
    now = utcnow()
    q = select(AgentSession).where(
        AgentSession.project_id == project_id, AgentSession.user_id == actor.user_id
    )
    q = (
        q.where(AgentSession.agent_id == agent_id)
        if agent_id
        else q.where(AgentSession.agent_id.is_(None))
    )
    with _FRESH_LOCK:
        fresh = _FRESH.get((project_id, agent_id, actor.user_id))
    rewrap = kind == "session.wrapped_up"
    auto_cli = bool(hint and hint.key and hint.key.startswith("cli-"))
    if hint and hint.key:
        row = db.scalar(
            q.where(AgentSession.client_key == hint.key).order_by(AgentSession.last_at.desc())
        )
        if (
            row is not None
            and now - _aware(row.started_at) < KEYED_SESSION_MAX
            and not (auto_cli and _wrapped(row) and not rewrap)
        ):
            return row, False
    if auto_cli:
        # one `cairn` process has its own key, but an agent (or a person) runs many: join the
        # newest session of the same agent and person that is still going (MCP or CLI), so 6
        # `cairn run` calls are one session to review, not 6
        row = db.scalar(
            q.where(
                or_(
                    AgentSession.client_key.is_(None),
                    AgentSession.client_key.like("cli-%"),
                )
            ).order_by(AgentSession.last_at.desc())
        )
        if (
            row is not None
            and now - _aware(row.last_at) < SESSION_GAP
            and (rewrap or not _wrapped(row))
            and not (fresh and fresh > _aware(row.last_at))
        ):
            return row, False
    elif not (hint and hint.key):
        row = db.scalar(
            q.where(AgentSession.client_key.is_(None), AgentSession.source == source).order_by(
                AgentSession.last_at.desc()
            )
        )
        if (
            row is not None
            and now - _aware(row.last_at) < SESSION_GAP
            and source != "cli"  # the CLI without a key: one session per call is unknown
            and (rewrap or not _wrapped(row))  # a wrap-up ends the session
            and not (fresh and fresh > _aware(row.last_at))
        ):
            return row, False
    row = AgentSession(
        id=new_id(),
        project_id=project_id,
        agent_id=agent_id,
        user_id=actor.user_id,
        source=source,
        client_key=hint.key if hint else None,
        started_at=now,
        last_at=now,
        n_events=0,
    )
    db.add(row)
    db.flush()
    return row, True


def touch(sess: AgentSession, ev: Any) -> None:
    """Update the index after an event of the session was written."""
    apply_event(sess, ev)


def apply_event(sess: AgentSession, ev: Any) -> None:
    ts = _aware(ev.ts) or utcnow()
    if sess.n_events == 0 or ts < _aware(sess.started_at):
        sess.started_at = ts
    if sess.n_events == 0 or ts >= _aware(sess.last_at):
        sess.last_at = ts
        if ev.kind not in EVENT_KINDS:
            sess.last_summary = (ev.summary or "")[:300]
    sess.n_events = (sess.n_events or 0) + 1
    payload = ev.payload or {}
    if ev.kind == "session.wrapped_up":
        sess.note = str(payload.get("note") or "")
        sess.note_at = ts
    elif ev.kind == "session.reviewed":
        sess.reviewed_at = ts
        sess.reviewed_by_user_id = ev.actor_user_id
    elif ev.kind == "session.review_undone":
        sess.reviewed_at = None
        sess.reviewed_by_user_id = None


def session_of(ev: Any) -> str | None:
    payload = ev.payload or {}
    sid = payload.get("session")
    if isinstance(sid, str) and sid:
        return sid
    # review events name the session they are about under "about"
    return None


def about_of(ev: Any) -> str | None:
    """The session a session.* event is about (reviews are made outside the session)."""
    about = (ev.payload or {}).get("about")
    return about if isinstance(about, str) and about else None


# --------------------------------------------------------------------------- rebuild from events


def reindex(db: Session, project_id: str) -> int:
    """Build the session index of a project again from its events (after a rebuild from the
    project folder). Returns the number of sessions."""
    from cairn.models import Event

    if not _has_table(db):
        return 0
    for row in db.scalars(select(AgentSession).where(AgentSession.project_id == project_id)):
        db.delete(row)
    db.flush()
    rows: dict[str, AgentSession] = {}
    reviews: list[Any] = []
    for ev in db.scalars(
        select(Event).where(Event.project_id == project_id).order_by(Event.ts, Event.seq)
    ):
        if ev.kind in ("session.reviewed", "session.review_undone"):
            reviews.append(ev)
        sid = session_of(ev)
        if not sid:
            continue
        sess = rows.get(sid)
        if sess is None:
            payload = ev.payload or {}
            via = payload.get("session_via")
            sess = AgentSession(
                id=sid,
                project_id=project_id,
                agent_id=ev.actor_agent_id,
                user_id=ev.actor_user_id,
                source=via if via in SOURCES else ("mcp" if ev.actor_agent_id else "cli"),
                client_key=clean_key(payload.get("session_key")),
                started_at=ev.ts,
                last_at=ev.ts,
                n_events=0,
            )
            rows[sid] = sess
        apply_event(sess, ev)
    for ev in reviews:
        sess = rows.get(about_of(ev) or "")
        if sess is not None:
            if ev.kind == "session.reviewed":
                sess.reviewed_at = ev.ts
                sess.reviewed_by_user_id = ev.actor_user_id
            else:
                sess.reviewed_at = None
                sess.reviewed_by_user_id = None
    for sess in rows.values():
        db.add(sess)
    db.flush()
    return len(rows)


def ensure_index(db: Session, project_id: str) -> None:
    """Rebuild the index when it is empty but the events name sessions (a fresh rebuild)."""
    from sqlalchemy import String as Str
    from sqlalchemy import cast, exists

    from cairn.models import Event

    if not _has_table(db):
        return
    if db.scalar(select(AgentSession.id).where(AgentSession.project_id == project_id).limit(1)):
        return
    has = db.scalar(
        select(
            exists().where(
                Event.project_id == project_id,
                cast(Event.payload, Str).like('%"session"%'),
            )
        )
    )
    if has:
        reindex(db, project_id)


# --------------------------------------------------------------------------- reading


def session_events(db: Session, project_id: str, sess: AgentSession) -> list[Any]:
    """The events of a session, oldest first (by time window, then the payload)."""
    from cairn.models import Event

    lo = _aware(sess.started_at) - timedelta(seconds=1)
    hi = _aware(sess.last_at) + timedelta(seconds=1)
    rows = db.scalars(
        select(Event)
        .where(Event.project_id == project_id, Event.ts >= lo, Event.ts <= hi)
        .order_by(Event.seq)
    )
    return [ev for ev in rows if session_of(ev) == sess.id]


FILE_KINDS = ("file.created", "file.edited", "file.restored", "doc.edited", "doc.created")


def is_file_edit(ev: Any) -> bool:
    return ev.kind in FILE_KINDS or ev.kind.endswith(".edited_in_file") or ev.kind == "doc.appended"


# entity type -> count key (the order is the order of the words on the card)
COUNT_KEYS: tuple[tuple[str, str, str, str], ...] = (
    # (key, entity type, one, many)
    ("steps", "step", "step", "steps"),
    ("runs", "run", "run", "runs"),
    ("results", "finding", "result", "results"),
    ("file_edits", "", "file edit", "file edits"),
    ("issues", "issue", "data issue", "data issues"),
    ("decisions", "decision", "decision", "decisions"),
    ("datasets", "dataset", "dataset", "datasets"),
    ("data_files", "pointer", "data file", "data files"),
    ("locations", "location", "data location", "data locations"),
    ("tasks", "task", "task", "tasks"),
    ("ideas", "idea", "idea", "ideas"),
    ("questions", "thread", "question", "questions"),
    ("papers", "paper", "paper", "papers"),
    ("meetings", "meeting", "meeting", "meetings"),
    ("comments", "comment", "comment", "comments"),
    ("attachments", "attachment", "attachment", "attachments"),
    ("replies", "post", "reply", "replies"),
    ("paper_suggestions", "suggestion", "paper suggestion", "paper suggestions"),
    ("links", "link", "link", "links"),
)
_KEY_OF_TYPE = {t: k for k, t, _o, _m in COUNT_KEYS if t}
MAX_COUNT_WORDS = 5


def counts(events: list[Any]) -> dict[str, int]:
    """How many steps, runs, results, file edits, data issues, ... a session touched
    (distinct items; file edits count every edit)."""
    seen: dict[str, set[str]] = {}
    files = 0
    for ev in events:
        if ev.kind in EVENT_KINDS or ev.entity_type == "project":
            continue
        if is_file_edit(ev):
            files += 1
            continue
        seen.setdefault(ev.entity_type, set()).add(ev.entity_id)
    out = {k: 0 for k, *_ in COUNT_KEYS}
    out["file_edits"] = files
    other = 0
    for etype, ids in seen.items():
        key = _KEY_OF_TYPE.get(etype)
        if key:
            out[key] += len(ids)
        elif etype not in ("file", "doc"):
            other += len(ids)
    out["other"] = other
    return out


def counts_text(c: dict[str, int]) -> str:
    """'3 steps, 1 run, 1 result, 2 file edits' (the numbers above 0; at most five kinds, then
    "and N more")."""
    parts = [
        f"{c[k]} {one if c[k] == 1 else many}" for k, _t, one, many in COUNT_KEYS if c.get(k, 0)
    ]
    more = sum(c[k] for k, *_ in COUNT_KEYS if c.get(k, 0)) - sum(
        int(x.split(" ", 1)[0]) for x in parts[:MAX_COUNT_WORDS]
    )
    more += c.get("other", 0)
    parts = parts[:MAX_COUNT_WORDS]
    if more:
        parts.append(f"{more} other {'item' if more == 1 else 'items'}")
    return ", ".join(parts) or "nothing recorded"


def is_active(sess: AgentSession, now: datetime | None = None) -> bool:
    now = now or utcnow()
    if sess.note_at is not None and _aware(sess.note_at) >= _aware(sess.last_at):
        return False  # wrapped up and nothing after it
    return now - _aware(sess.last_at) < ACTIVE_WINDOW


def people_names(db: Session, ids: set[str | None]) -> dict[str, str]:
    from cairn.models import User

    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(ids)))}


def agents_by_id(db: Session, ids: set[str | None]) -> dict[str, Any]:
    from cairn.models import Agent

    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {a.id: a for a in db.scalars(select(Agent).where(Agent.id.in_(ids)))}


def who(sess: AgentSession, agents: dict[str, Any], people: dict[str, str]) -> str:
    """'claude-code (for Sara)' or 'cairn CLI (Sara)'."""
    person = people.get(sess.user_id or "", "someone")
    if sess.agent_id:
        agent = agents.get(sess.agent_id)
        return f"{agent.name if agent else 'an agent'} (for {person})"
    return f"cairn CLI ({person})"


def summary_dict(
    sess: AgentSession,
    agents: dict[str, Any],
    people: dict[str, str],
    c: dict[str, int] | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    agent = agents.get(sess.agent_id or "")
    out: dict[str, Any] = {
        "id": sess.id,
        "who": who(sess, agents, people),
        "agent": {"id": agent.id, "name": agent.name, "kind": agent.kind} if agent else None,
        "for": {"id": sess.user_id, "name": people.get(sess.user_id or "", "someone")}
        if sess.user_id
        else None,
        "source": sess.source,
        "started_at": _aware(sess.started_at),
        "last_at": _aware(sess.last_at),
        "active": is_active(sess, now),
        "n_events": sess.n_events,
        "last_summary": sess.last_summary or "",
        "note": sess.note or "",
        "reviewed_at": _aware(sess.reviewed_at),
        "reviewed_by": {
            "id": sess.reviewed_by_user_id,
            "name": people.get(sess.reviewed_by_user_id or "", "someone"),
        }
        if sess.reviewed_by_user_id
        else None,
    }
    if c is not None:
        out["counts"] = c
        out["counts_text"] = counts_text(c)
    return out


def list_sessions(
    db: Session,
    project_id: str,
    *,
    active: bool | None = None,
    agent_id: str | None = None,
    unreviewed: bool | None = None,
    limit: int = 20,
    offset: int = 0,
    with_counts: bool = True,
) -> tuple[list[dict[str, Any]], int]:
    """Sessions of a project, newest first: (items, total)."""
    from sqlalchemy import func

    if not _has_table(db):
        return [], 0
    ensure_index(db, project_id)
    q = select(AgentSession).where(AgentSession.project_id == project_id)
    if agent_id:
        q = q.where(AgentSession.agent_id == agent_id)
    if unreviewed:
        q = q.where(AgentSession.reviewed_at.is_(None))
    now = utcnow()
    if active:
        q = q.where(AgentSession.last_at >= now - ACTIVE_WINDOW)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = list(
        db.scalars(q.order_by(AgentSession.last_at.desc()).offset(max(0, offset)).limit(limit))
    )
    ended = _superseded(db, project_id, rows)
    if active:
        rows = [r for r in rows if r.id not in ended and is_active(r, now)]
        total = len(rows)
    agents = agents_by_id(db, {r.agent_id for r in rows})
    people = people_names(db, {r.user_id for r in rows} | {r.reviewed_by_user_id for r in rows})
    items = []
    for r in rows:
        c = counts(session_events(db, project_id, r)) if with_counts else None
        d = summary_dict(r, agents, people, c, now=now)
        if r.id in ended:
            d["active"] = False
        items.append(d)
    return items, total


def _superseded(db: Session, project_id: str, rows: list[AgentSession]) -> set[str]:
    """Sessions that a newer session of the same agent and person (and client key) ended."""
    recent = [r for r in rows if utcnow() - _aware(r.last_at) < ACTIVE_WINDOW]
    if not recent:
        return set()
    newest: dict[tuple[Any, Any, Any], datetime] = {}
    for r in db.scalars(
        select(AgentSession).where(
            AgentSession.project_id == project_id,
            AgentSession.started_at >= utcnow() - ACTIVE_WINDOW - timedelta(hours=24),
        )
    ):
        k = (r.agent_id, r.user_id, r.client_key)
        if k not in newest or _aware(r.started_at) > newest[k]:
            newest[k] = _aware(r.started_at)
    return {
        r.id
        for r in recent
        if newest.get((r.agent_id, r.user_id, r.client_key), _aware(r.started_at))
        > _aware(r.started_at)
    }


def active_sessions(db: Session, project_id: str) -> list[dict[str, Any]]:
    """Agent sessions with work in the last 30 minutes, newest first (Home "Doing now")."""
    items, _ = list_sessions(db, project_id, active=True, limit=10)
    return items


def get_session(db: Session, project_id: str, sid: str) -> AgentSession | None:
    if not _has_table(db):
        return None
    ensure_index(db, project_id)
    row = db.get(AgentSession, sid)
    return row if row is not None and row.project_id == project_id else None


def session_items(db: Session, project: Any, events: list[Any]) -> list[dict[str, Any]]:
    """The items a session touched, in the order it first touched them, with what it did."""
    from cairn import entities

    order: list[tuple[str, str]] = []
    did: dict[tuple[str, str], list[str]] = {}
    last: dict[tuple[str, str], Any] = {}
    for ev in events:
        if ev.kind in EVENT_KINDS or ev.entity_type == "project":
            continue
        key = (ev.entity_type, ev.entity_id)
        if key not in did:
            order.append(key)
            did[key] = []
        verb = ev.kind.split(".", 1)[-1].replace("_", " ")
        if verb not in did[key]:
            did[key].append(verb)
        last[key] = ev
    infos = entities.resolve_many(db, project, order)
    out = []
    for key in order:
        info = infos.get(key)
        ev = last[key]
        if info is None and key[0] != "file":
            continue  # deleted, or not visible to this reader
        out.append(
            {
                "type": key[0],
                "id": key[1],
                "title": info.title if info else key[1],
                "url": info.url if info else f"/p/{project.slug}/files?path={key[1]}",
                "status": info.status if info else None,
                "did": did[key],
                "summary": ev.summary,
                "at": _aware(ev.ts),
                "file_edit": any(
                    is_file_edit(e) for e in events if (e.entity_type, e.entity_id) == key
                ),
            }
        )
    return out


def session_for(db: Session, project_id: str, entity_type: str, entity_id: str) -> str | None:
    """The session that made an item (the first event of the item that names a session)."""
    from cairn.models import Event

    for ev in db.scalars(
        select(Event)
        .where(
            Event.project_id == project_id,
            Event.entity_type == entity_type,
            Event.entity_id == entity_id,
        )
        .order_by(Event.seq)
        .limit(20)
    ):
        sid = session_of(ev)
        if sid:
            return sid
    return None


# --------------------------------------------------------------------------- combined diff

_EVENTS_TRAILER = re.compile(r"^Cairn-Events:\s*(\d+)(?:\.\.(\d+))?\s*$", re.M)
MAX_DIFF_BYTES = 200_000


def session_diff(slug: str, events: list[Any], sess: AgentSession) -> dict[str, Any]:
    """The file changes of a session as one patch: the git commits of the project folder that
    hold its events (`Cairn-Events: a..b` in the message), without `.cairn/`."""
    from cairn.vault import engine, gitops

    out: dict[str, Any] = {"available": False, "files": [], "patch": "", "truncated": False}
    if not events or not gitops.enabled():
        return out
    pdir = engine.project_dir(slug)
    if not gitops.is_repo(pdir):
        return out
    try:
        gitops.flush(pdir)
    except Exception:  # noqa: BLE001 - a slow commit must not break the page
        pass
    seqs = {ev.seq for ev in events}
    lo = _aware(sess.started_at) - timedelta(minutes=2)
    hi = _aware(sess.last_at) + timedelta(minutes=5)
    with gitops.lock(pdir):
        proc = gitops.run(
            pdir,
            "log",
            f"--since={lo.isoformat()}",
            f"--until={hi.isoformat()}",
            "--reverse",
            "--format=%H%x1f%B%x1e",
            check=False,
        )
    shas: list[str] = []
    for chunk in proc.stdout.split("\x1e"):
        if "\x1f" not in chunk:
            continue
        sha, body = chunk.strip().split("\x1f", 1)
        for m in _EVENTS_TRAILER.finditer(body):
            a = int(m.group(1))
            b = int(m.group(2) or a)
            if any(a <= s <= b for s in seqs):
                shas.append(sha.strip())
                break
    out["available"] = True
    if not shas:
        return out
    files: dict[str, list[int]] = {}
    patches: list[str] = []
    size = 0
    for sha in shas:
        with gitops.lock(pdir):
            stat = gitops.run(
                pdir,
                "show",
                "--format=",
                "--numstat",
                sha,
                "--",
                ".",
                ":(exclude).cairn",
                check=False,
            )
            patch = gitops.run(
                pdir,
                "show",
                "--format=",
                "--patch",
                "--no-color",
                "--no-ext-diff",
                sha,
                "--",
                ".",
                ":(exclude).cairn",
                check=False,
            )
        for line in stat.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) == 3:
                add = int(parts[0]) if parts[0].isdigit() else 0
                rem = int(parts[1]) if parts[1].isdigit() else 0
                acc = files.setdefault(parts[2], [0, 0])
                acc[0] += add
                acc[1] += rem
        text = patch.stdout
        if size + len(text) > MAX_DIFF_BYTES:
            out["truncated"] = True
            text = text[: max(0, MAX_DIFF_BYTES - size)]
        patches.append(text)
        size += len(text)
        if out["truncated"]:
            break
    out["files"] = [{"path": p, "added": a, "removed": r} for p, (a, r) in sorted(files.items())]
    out["patch"] = "".join(patches)
    out["commits"] = shas
    return out


# --------------------------------------------------------------------------- AI-use statement

# CRediT roles (https://credit.niso.org/) suggested from what a person did in the log.
CREDIT_FROM_STAGE = {
    "data": "Data curation",
    "design": "Methodology",
    "code": "Software",
    "train": "Investigation",
    "eval": "Formal analysis",
    "write": "Writing – original draft",
    "review": "Writing – review & editing",
    "submit": "Writing – review & editing",
    "release": "Software",
}
CREDIT_FROM_KIND = {
    "idea.created": "Conceptualization",
    "decision.created": "Methodology",
    "dataset.created": "Data curation",
    "finding.checked": "Validation",
    "finding.created": "Formal analysis",
    "run.registered": "Investigation",
    "comment.added": "Writing – review & editing",
    "task.assigned": "Project administration",
    "meeting.created": "Project administration",
    "doc.edited": "Writing – original draft",
    "doc.created": "Writing – original draft",
}


def _split_name(name: str) -> tuple[str, str]:
    parts = name.strip().split()
    if len(parts) <= 1:
        return "", name.strip()
    return " ".join(parts[:-1]), parts[-1]


def _yaml_str(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def ai_use_statement(
    db: Session, project: Any, *, title: str | None = None, until: datetime | None = None
) -> dict[str, Any]:
    """Draft text for a paper: which agents did what, for whom and in which stages; how many
    agent results a person checked; CRediT roles per person (from the log). Markdown and a
    CITATION.cff. The text is a draft for people to edit, never a final claim."""
    from cairn.models import Agent, Event, Finding, Membership, User

    ensure_index(db, project.id)
    q = select(Event).where(Event.project_id == project.id)
    if until is not None:
        q = q.where(Event.ts <= until)
    events = list(db.scalars(q.order_by(Event.seq)))
    by_agent: dict[str, dict[str, Any]] = {}
    roles: dict[str, Counter[str]] = {}
    seen: set[tuple[str, str]] = set()  # items already made (the first event of an item)
    for ev in events:
        key = (ev.entity_type, ev.entity_id)
        first = key not in seen and ev.entity_type != "project"
        seen.add(key)
        if ev.actor_agent_id:
            a = by_agent.setdefault(
                ev.actor_agent_id,
                {"stages": Counter(), "kinds": Counter(), "for": set(), "sessions": set()},
            )
            if ev.stage:
                a["stages"][ev.stage] += 1
            # count items the agent made (its first event on them), not every event: a CLI run
            # has 3 or more events (created, metrics, finished) but is one run
            if first:
                a["kinds"][ev.entity_type] += 1
            if ev.actor_user_id:
                a["for"].add(ev.actor_user_id)
            if sid := session_of(ev):
                a["sessions"].add(sid)
        elif ev.actor_user_id:
            role = CREDIT_FROM_KIND.get(ev.kind) or CREDIT_FROM_STAGE.get(ev.stage or "")
            if role:
                roles.setdefault(ev.actor_user_id, Counter())[role] += 1
    agents = {
        a.id: a for a in db.scalars(select(Agent).where(Agent.id.in_(list(by_agent) or [""])))
    }
    member_ids = [
        m.user_id
        for m in db.scalars(
            select(Membership).where(
                Membership.project_id == project.id, Membership.role != "guest"
            )
        )
    ]
    user_ids = set(member_ids) | set(roles)
    for a in by_agent.values():
        user_ids |= a["for"]
    people = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(user_ids or {""})))}
    fq = select(Finding).where(
        Finding.project_id == project.id, Finding.created_by_agent_id.is_not(None)
    )
    agent_results = list(db.scalars(fq))
    checked = [f for f in agent_results if getattr(f, "checked_by_user_id", None)]
    reviewed_sessions = 0
    all_sessions = 0
    if _has_table(db):
        for s in db.scalars(select(AgentSession).where(AgentSession.project_id == project.id)):
            if s.agent_id is None:
                continue
            all_sessions += 1
            reviewed_sessions += 1 if s.reviewed_at else 0

    name = title or project.name
    lines = [f"# AI use and contributions: {name}", ""]
    lines += [
        "_Draft made by Cairn from the project log. Check every line and edit it before you "
        "use it._",
        "",
        "## Use of AI tools",
        "",
    ]
    if not by_agent:
        lines.append("No AI agent recorded work in this project.")
    else:
        lines.append(
            "AI agents were used in this project. Every action of an agent was recorded in the "
            "project log with the person it acted for."
        )
        lines.append("")
        for aid, a in sorted(by_agent.items(), key=lambda kv: -sum(kv[1]["kinds"].values())):
            agent = agents.get(aid)
            label = agent.name if agent else "an agent"
            kind = f" ({agent.kind})" if agent and agent.kind and agent.kind != "custom" else ""
            for_whom = ", ".join(sorted(people.get(u, "someone") for u in a["for"])) or "someone"
            stages = ", ".join(s for s, _ in a["stages"].most_common()) or "not given"
            what = []
            for t, one, many in (
                ("step", "step", "steps"),
                ("run", "run", "runs"),
                ("finding", "result", "results"),
                ("issue", "data issue", "data issues"),
                ("decision", "proposed decision", "proposed decisions"),
                ("comment", "comment", "comments"),
            ):
                n = a["kinds"].get(t, 0)
                if n:
                    what.append(f"{n} {one if n == 1 else many}")
            n_sess = len(a["sessions"])
            lines.append(
                f"- **{label}**{kind}, for {for_whom}: {', '.join(what) or 'other work'}"
                f"{f' in {n_sess} session' + ('s' if n_sess != 1 else '') if n_sess else ''}"
                f". Stages: {stages}."
            )
        lines.append("")
        lines.append(
            f"People checked {len(checked)} of the {len(agent_results)} results that agents "
            f"drafted. People reviewed {reviewed_sessions} of {all_sessions} agent sessions."
        )
        lines.append(
            "All results reported in the paper were checked by a person, or are marked as not "
            "checked. (Edit this sentence if it is not true.)"
        )
    lines += ["", "## Contributions (CRediT)", ""]
    if not roles:
        lines.append("No contributions found in the log yet.")
    for uid, c in sorted(roles.items(), key=lambda kv: people.get(kv[0], "")):
        top = ", ".join(r for r, _ in c.most_common(4))
        lines.append(f"- **{people.get(uid, 'Former member')}**: {top}")
    lines += [
        "",
        "Roles are suggested from what each person did in the log. People decide the final roles.",
    ]
    markdown = "\n".join(lines) + "\n"

    authors = [people[u] for u in member_ids if u in people]
    cff = [
        "cff-version: 1.2.0",
        'message: "If you use this work, please cite it as below."',
        f"title: {_yaml_str(name)}",
        "authors:",
    ]
    for full in authors or ["Unknown"]:
        given, family = _split_name(full)
        cff.append(f"  - family-names: {_yaml_str(family)}")
        if given:
            cff.append(f"    given-names: {_yaml_str(given)}")
    cff.append(
        "# AI use (Cairn draft): "
        + (
            "; ".join(
                f"{agents[a].name if a in agents else 'agent'} for "
                + ", ".join(sorted(people.get(u, "someone") for u in v["for"]))
                for a, v in by_agent.items()
            )
            or "none recorded"
        )
    )
    return {
        "markdown": markdown,
        "cff": "\n".join(cff) + "\n",
        "agents": len(by_agent),
        "agent_results": len(agent_results),
        "agent_results_checked": len(checked),
        "sessions": all_sessions,
        "sessions_reviewed": reviewed_sessions,
    }
