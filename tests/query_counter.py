"""Test helper: count the SQL statements that run on the app's engine (PLAN A8 query budgets).

    with count_queries() as q:
        client.get("/api/projects/p/steps")
    assert q.count < 40, q.report()

The TestClient runs one request at a time, so a plain list on the engine event is enough.
Idea taken from the a11y-perf audit script `serve_counted.py`.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from sqlalchemy import event

from cairn.db import get_engine


@dataclass
class QueryLog:
    statements: list[str] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.statements)

    def report(self, top: int = 15) -> str:
        """The most frequent statements (first 120 chars), for a failing assertion."""
        common = Counter(s[:120] for s in self.statements).most_common(top)
        lines = [f"{self.count} queries; most frequent:"]
        lines += [f"  {n:4d} x {s}" for s, n in common]
        return "\n".join(lines)


@contextmanager
def count_queries() -> Iterator[QueryLog]:
    log = QueryLog()
    engine = get_engine()

    def _count(conn, cursor, statement, params, context, executemany):  # noqa: ANN001
        log.statements.append(" ".join(statement.split()))

    event.listen(engine, "before_cursor_execute", _count)
    try:
        yield log
    finally:
        event.remove(engine, "before_cursor_execute", _count)
