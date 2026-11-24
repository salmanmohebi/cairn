"""D3 (pro round, lane 4): "Has this been tried?" Similar past items for a title being typed.

`similar_items(db, project, title, kind=...)` returns up to `limit` items whose titles share
words with `title`: rejected ideas, results that did not work, decisions, data issues, and
items of the same kind (a likely duplicate). It is a plain word-overlap score on titles (no
model, no index to keep), so it is fast on team-sized projects and gives the same answer to
people (the web forms, `GET /api/projects/{slug}/similar`) and agents (MCP `similar_items`).
Nothing is shown when nothing is close: the strip hides itself.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from cairn.entities import entity_url
from cairn.models.core import Project
from cairn.models.data import Issue
from cairn.models.ideas import Idea
from cairn.models.log import Finding
from cairn.models.tasks import Decision, Task

KINDS = ("idea", "task", "issue", "result", "decision")

_WORD = re.compile(r"[a-z0-9][a-z0-9_.-]*", re.I)
_STOP = frozenset(
    """a an and are as at be by can could do does for from has have how if in into is it its
    of on or our should so than that the their then there these this to try use using via was
    we were what when which while who why will with without would new add make get set more
    less all any not no yes one two also just only very""".split()
)
# Results whose outcome says it did not work (lane 2 adds `outcome`; retracted counts too).
_NEGATIVE = ("negative", "inconclusive")


@dataclass
class SimilarHit:
    type: str
    id: str
    title: str
    url: str
    status: str
    why: str  # "Rejected idea", "Did not work", "Decision", "Data issue", "Same kind", ...
    score: float
    warn: bool  # a past "no" (rejected, did not work, open data issue): shown first

    def as_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "id": self.id,
            "title": self.title,
            "url": self.url,
            "status": self.status,
            "why": self.why,
            "score": round(self.score, 3),
            "warn": self.warn,
        }


def _stem(w: str) -> str:
    w = w.lower().strip("._-")
    for suf in ("ings", "ing", "ies", "es", "ed", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)] + ("y" if suf == "ies" else "")
    return w


def words(text: str) -> set[str]:
    """The significant words of a title, stemmed (stop words and 1-2 letter words left out,
    numbers kept: "1 km" and "2003" matter in research titles)."""
    out = set()
    for w in _WORD.findall(text or ""):
        low = w.lower()
        if low in _STOP:
            continue
        if len(low) < 3 and not low.isdigit():
            continue
        out.add(_stem(low))
        # "degree-day" also matches "degree day" (people type either form)
        if "-" in low or "_" in low:
            for part in re.split(r"[-_]+", low):
                if part and part not in _STOP and (len(part) >= 3 or part.isdigit()):
                    out.add(_stem(part))
    return out


def _score(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    common = len(a & b)
    if common == 0:
        return 0.0
    return common / math.sqrt(len(a) * len(b))


def _label(kind: str, etype: str, row: Any) -> tuple[str, bool] | None:
    """(why, warn) for a row, or None to leave it out."""
    status = getattr(row, "status", "") or ""
    if etype == "idea":
        if status == "rejected":
            return "Rejected idea", True
        if status == "parked":
            return "Parked idea", True
        return ("Similar idea", False) if kind == "idea" else ("Idea", False)
    if etype == "finding":
        outcome = getattr(row, "outcome", None)
        if outcome in _NEGATIVE:
            return ("Did not work" if outcome == "negative" else "Inconclusive result"), True
        if status == "retracted":
            return "Retracted result", True
        return ("Similar result", False) if kind == "result" else ("Result", False)
    if etype == "decision":
        if status == "rejected":
            return "Rejected decision", True
        if status == "superseded":
            return None  # the newer decision says it better
        return "Decision", status == "accepted"
    if etype == "issue":
        if status in ("open", "confirmed"):
            return "Open data issue", True
        return ("Similar issue", False) if kind == "issue" else ("Data issue (fixed)", False)
    if etype == "task":
        if kind != "task":
            return None  # tasks only matter as duplicates of a new task
        return ("Task (done)" if status == "done" else "Similar task"), False
    return None


# entity type -> (model, title column, extra label for the title)
_SOURCES: dict[str, tuple[Any, str]] = {
    "idea": (Idea, "title"),
    "finding": (Finding, "title"),
    "decision": (Decision, "title"),
    "issue": (Issue, "title"),
    "task": (Task, "title"),
}


def similar_items(
    db: Session,
    project: Project,
    title: str,
    *,
    kind: str = "idea",
    exclude: tuple[str, str] | None = None,
    limit: int = 3,
    allows: Any = None,
) -> list[SimilarHit]:
    """Up to `limit` past items with a title close to `title` (see the module docstring).

    `kind` is what is being created (idea, task, issue, result, decision): items of that kind
    count as possible duplicates. `allows(type, id)` filters what the reader may see."""
    kind = {"finding": "result"}.get(kind, kind)
    want = words(title)
    if not want or len((title or "").strip()) < 6:
        return []
    # one word in common is enough only for a very short title
    need = 1 if len(want) <= 2 else 2
    likes = [w for w in want if len(w) >= 3][:8]
    if not likes:
        return []
    hits: list[SimilarHit] = []
    for etype, (model, col) in _SOURCES.items():
        if etype == "task" and kind != "task":
            continue
        column = getattr(model, col)
        rows = db.scalars(
            select(model)
            .where(
                model.project_id == project.id,
                or_(*[column.ilike(f"%{w}%") for w in likes]),
            )
            .order_by(model.created_at.desc())
            .limit(200)
        )
        for row in rows:
            if exclude and (etype, row.id) == exclude:
                continue
            have = words(getattr(row, col) or "")
            common = len(want & have)
            if common < need:
                continue
            score = _score(want, have)
            if score < 0.34:
                continue
            label = _label(kind, etype, row)
            if label is None:
                continue
            if allows is not None and not allows(etype, row.id):
                continue
            why, warn = label
            hits.append(
                SimilarHit(
                    type=etype,
                    id=row.id,
                    title=_title(etype, row),
                    url=entity_url(db, project.slug, etype, row),
                    status=getattr(row, "status", "") or "",
                    why=why,
                    score=score,
                    warn=warn,
                )
            )
    hits.sort(key=lambda h: h.score + (0.1 if h.warn else 0.0), reverse=True)
    return hits[: max(1, min(limit, 10))]


def _title(etype: str, row: Any) -> str:
    n = getattr(row, "number", None)
    if etype == "decision" and n:
        return f"D{n} {row.title}"
    if etype in ("idea", "issue", "task") and n:
        return f"#{n} {row.title}"
    return row.title
