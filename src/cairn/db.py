"""Database engine, sessions, base model and small shared query helpers.

SQLite notes: we use WAL, foreign keys and a busy timeout. Write requests (POST/PUT/PATCH/DELETE)
open their transaction with BEGIN IMMEDIATE, so two writers never read stale data and then fail.
"""

from __future__ import annotations

import asyncio
import os
import weakref
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import anyio.from_thread
from fastapi import Depends, Query, Request
from sqlalchemy import DateTime, Engine, Select, create_engine, event, func, or_, select, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.types import TypeDecorator

from cairn.ids import new_id

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_IMMEDIATE = "cairn_immediate"


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator):
    """Store UTC datetimes; always return timezone-aware UTC values (also on SQLite)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        value = value.astimezone(UTC)
        if dialect.name == "sqlite":
            return value.replace(tzinfo=None)
        return value

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class Base(DeclarativeBase):
    pass


class IdTimestampMixin:
    """id (sortable string), created_at, updated_at."""

    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


# --------------------------------------------------------------------------- engine / sessions

SessionLocal = sessionmaker(autoflush=True, expire_on_commit=False)
_engine: Engine | None = None


def make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        path = url.split("///", 1)[-1] if "///" in url else ""
        if path and path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        # The pool is larger than the AnyIO worker pool (40 threads), so a request never waits
        # for a connection while the request that holds the write lock waits for a thread.
        engine = create_engine(
            url,
            connect_args={"check_same_thread": False, "timeout": 30},
            pool_size=SQLITE_POOL_SIZE,
            max_overflow=SQLITE_MAX_OVERFLOW,
        )

        @event.listens_for(engine, "connect")
        def _on_connect(dbapi_conn: Any, _record: Any) -> None:
            # Let SQLAlchemy (not pysqlite) control transactions, so we can BEGIN IMMEDIATE.
            dbapi_conn.isolation_level = None
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA busy_timeout=30000")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.close()

        @event.listens_for(engine, "begin")
        def _on_begin(conn: Any) -> None:
            if conn.get_execution_options().get(_IMMEDIATE):
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            else:
                conn.exec_driver_sql("BEGIN")

        return engine
    return create_engine(url, pool_pre_ping=True)


def init_engine(url: str) -> Engine:
    """Create the global engine and bind SessionLocal to it. Called by create_app()."""
    global _engine
    if _engine is not None:
        _engine.dispose()
    _engine = make_engine(url)
    SessionLocal.configure(bind=_engine)
    # v2: project folders are written on commit (module S); the hooks must be idempotent.
    from cairn.vault.engine import install_hooks

    install_hooks(SessionLocal)
    return _engine


def get_engine() -> Engine:
    if _engine is None:
        raise RuntimeError("Database engine is not initialised; call init_engine() first")
    return _engine


def begin_write(db: Session) -> None:
    """Start the session's transaction as a write transaction (BEGIN IMMEDIATE on SQLite).

    Call before the first query in code that writes outside a web request (CLI, MCP, jobs).
    """
    if not db.in_transaction():
        db.connection(execution_options={_IMMEDIATE: True})


# --------------------------------------------------------------------------- write gate
#
# SQLite has one writer at a time, and a write request takes the write lock (BEGIN IMMEDIATE)
# before its endpoint runs. Waiting for that lock inside a worker thread is dangerous: when many
# write requests arrive at once, all worker threads end up waiting for the lock (busy_timeout,
# 30 s), and the request that holds the lock cannot get a thread to finish. Everything stalls
# for 30 s and then fails. So write requests first wait here, on an asyncio lock, which costs no
# thread; only the one request that holds the gate uses a thread and the SQLite lock.

SQLITE_POOL_SIZE = 20
SQLITE_MAX_OVERFLOW = 60
_write_gates: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
    weakref.WeakKeyDictionary()
)


def _write_gate_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _write_gates.get(loop)
    if lock is None:
        lock = _write_gates[loop] = asyncio.Lock()
    return lock


@asynccontextmanager
async def write_gate() -> AsyncIterator[None]:
    """Hold the process-wide write gate (await it from async code before a thread writes)."""
    async with _write_gate_lock():
        yield


class WriteGateHold:
    """The write gate as held by one write request.

    Slow work inside a write request (network calls to arXiv, OpenAlex, Crossref ...) must not
    block every other writer. `released_write_lock(db)` uses this object to give the gate back
    while it waits, and to take it again afterwards.
    """

    def __init__(self, lock: asyncio.Lock) -> None:
        self._lock = lock
        self.held = False

    async def acquire(self) -> None:
        await self._lock.acquire()
        self.held = True

    def release(self) -> None:
        """Release the gate. Call on the event loop thread."""
        if self.held:
            self.held = False
            self._lock.release()


_GATE_KEY = "cairn_write_gate"


async def request_write_gate(request: Request) -> AsyncIterator[WriteGateHold | None]:
    """FastAPI dependency of get_db: write requests (POST/PUT/PATCH/DELETE) pass one at a time.

    Endpoints that read a slow request body themselves must read it in a dependency declared
    before the one that needs get_db, so a slow client never holds the gate (see api/imports.py).
    """
    if request.method in SAFE_METHODS:
        yield None
        return
    hold = WriteGateHold(_write_gate_lock())
    await hold.acquire()
    try:
        yield hold
    finally:
        hold.release()


def get_db(
    request: Request, gate: WriteGateHold | None = Depends(request_write_gate)
) -> Iterator[Session]:
    """FastAPI dependency: one session per request. Endpoints call db.commit() themselves."""
    db = SessionLocal()
    try:
        if gate is not None:
            db.info[_GATE_KEY] = gate
        if request.method not in SAFE_METHODS:
            begin_write(db)
        yield db
    finally:
        db.close()


@contextmanager
def released_write_lock(db: Session) -> Iterator[None]:
    """Let other writers go while this write request does slow work (network calls).

    Ends the current transaction (and its SQLite write lock), gives back the request's write
    gate, and afterwards takes both again. Rows loaded before are expired and reload on next
    access, so check permissions again after the block. Call it from the endpoint's worker thread
    (a sync endpoint, or code run with run_in_threadpool).
    """
    hold: WriteGateHold | None = db.info.get(_GATE_KEY)
    db.rollback()
    released = False
    if hold is not None and hold.held:
        try:
            anyio.from_thread.run_sync(hold.release)
            released = True
        except RuntimeError:  # not in an AnyIO worker thread: keep the gate
            released = False
    try:
        yield
    finally:
        if released:
            anyio.from_thread.run(hold.acquire)  # type: ignore[union-attr]
        begin_write(db)


@contextmanager
def session_scope(write: bool = False) -> Iterator[Session]:
    """Session for code outside a request (MCP tools, jobs, scripts). Commits on success."""
    db = SessionLocal()
    try:
        if write:
            begin_write(db)
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def create_all(engine: Engine | None = None) -> None:
    """Create all tables for all modules plus the search index."""
    import cairn.models  # noqa: F401  (registers every model)
    from cairn.search import ensure_search_index

    engine = engine or get_engine()
    Base.metadata.create_all(engine)
    ensure_search_index(engine)


# --------------------------------------------------------------------------- query helpers


@dataclass
class PageParams:
    q: str | None = None
    limit: int = 50
    offset: int = 0


def page_params(
    q: str | None = Query(None, description="Free text filter"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> PageParams:
    """FastAPI dependency for ?q=&limit=&offset=."""
    return PageParams(q=q or None, limit=limit, offset=offset)


def paginate(db: Session, stmt: Select, page: PageParams) -> dict[str, Any]:
    """Run a select with limit/offset. Returns {"items": [rows], "total": n}.

    `stmt` must select one ORM entity, e.g. select(Dataset).where(...).order_by(...).
    """
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    items = list(db.scalars(stmt.limit(page.limit).offset(page.offset)).unique())
    return {"items": items, "total": total}


def apply_text_filter(stmt: Select, q: str | None, *columns: Any) -> Select:
    """Add a case-insensitive "contains" filter on any of the given columns."""
    if not q:
        return stmt
    like = f"%{q.strip()}%"
    return stmt.where(or_(*[col.ilike(like) for col in columns]))


def lock_project(db: Session, project_id: str) -> None:
    """Serialize writes that read-then-insert per-project sequences (event seq, numbers).

    SQLite already has one writer at a time (BEGIN IMMEDIATE). On Postgres this takes a
    transaction-level advisory lock for the project, released at commit or rollback.
    """
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"cairn:{project_id}"})


def next_number(db: Session, model: Any, project_id: str) -> int:
    """Next per-project sequence number (issues, tasks, decisions). Model needs a `number` column."""
    lock_project(db, project_id)
    current = db.scalar(select(func.max(model.number)).where(model.project_id == project_id))
    return (current or 0) + 1


def get_in_project(db: Session, model: Any, project_id: str, key: str) -> Any | None:
    """Find a row of `model` in a project by id, or by `number` when key is digits and the
    model has a number column, or by `slug` when the model has one."""
    stmt = select(model).where(model.project_id == project_id)
    if key.isdigit() and hasattr(model, "number"):
        return db.scalar(stmt.where(model.number == int(key)))
    row = db.scalar(stmt.where(model.id == key))
    if row is None and hasattr(model, "slug"):
        row = db.scalar(stmt.where(model.slug == key))
    return row


def get_or_404(db: Session, model: Any, project_id: str, key: str, what: str | None = None) -> Any:
    """Like get_in_project, but raises HTTP 404 "<What> not found" when missing."""
    from fastapi import HTTPException

    row = get_in_project(db, model, project_id, key)
    if row is None:
        raise HTTPException(404, f"{what or model.__name__} not found")
    return row


# Set by the app middleware for each REST write: a create route that answers with the row of an
# earlier call (same client_key) marks it here, and the answer gets `"duplicate": true`.
DUPLICATE_FLAG: ContextVar[dict[str, bool] | None] = ContextVar("cairn_duplicate", default=None)


def existing_by_client_key(
    db: Session, model: Any, project: Any, actor: Any, key: str | None
) -> Any | None:
    """The row this actor already made with this `client_key` (a retry), or None.

    Keys are per project and per agent (an agent token), or per person (no agent). The DB has
    a unique index for agents; the REST create routes return the old row instead of failing."""
    if not key or actor is None:
        return None
    stmt = select(model).where(model.project_id == project.id, model.client_key == key)
    if actor.agent_id is not None:
        stmt = stmt.where(model.created_by_agent_id == actor.agent_id)
    else:
        stmt = stmt.where(
            model.created_by_agent_id.is_(None), model.created_by_user_id == actor.user_id
        )
    row = db.scalar(stmt.limit(1))
    flag = DUPLICATE_FLAG.get()
    if row is not None and flag is not None:
        flag["duplicate"] = True
    return row
