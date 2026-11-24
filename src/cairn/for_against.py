"""For and against (graph design, Phase 2): what supports or contradicts an idea, a question or
a result, in one line: "3 support (2 checked) · 1 contradicts".

Stance lives on evidence links (`Link.stance`: supports | opposes | informs, or null). When it
is null, the effective stance comes from the result's outcome:

    positive -> supports, negative -> opposes, inconclusive -> informs

Which links count (only results count; a retracted result never counts):
- idea or question X: every `evidence` link between X and a result, in either direction
  (`finding -evidence-> idea` from log_finding means "tests"; "Add evidence" on the idea page
  makes `idea -evidence-> finding`). The stance is the link's, else the result's outcome.
- result R: other results that have R as evidence (`other -evidence-> R`), with the link's
  stance, else the other result's outcome (a replication that worked supports R).

"checked" = a person other than the author checked the result (trust._is_checked). Nothing here
writes. `Link.stance` is read with getattr, so this works before and after the column exists.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable

from pydantic import BaseModel
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from cairn.models.core import Link, Project
from cairn.models.log import Finding

STANCES = ("supports", "opposes", "informs")
OUTCOME_STANCE = {"positive": "supports", "negative": "opposes", "inconclusive": "informs"}
# the types that have a "For and against" line
TARGET_TYPES = ("idea", "thread", "finding")
TYPE_ALIASES = {"result": "finding", "question": "thread"}

Visible = Callable[[str, str], bool]


class ForAgainst(BaseModel):
    """The counts behind the one-line badge of an idea, a question or a result."""

    supports: int = 0
    supports_checked: int = 0
    opposes: int = 0
    opposes_checked: int = 0
    informs: int = 0
    informs_checked: int = 0
    line: str = ""  # "3 support (2 checked) · 1 contradicts"; "" when nothing is linked
    refs: dict[str, str] = {}  # "finding:<id>" -> effective stance


def effective_stance(link: Link, outcome: str | None) -> str:
    """The link's own stance when a person (or agent) set one, else the result's outcome."""
    explicit = getattr(link, "stance", None)
    if explicit in STANCES:
        return explicit
    return OUTCOME_STANCE.get(outcome or "positive", "informs")


def _part(n: int, checked: int, one: str, many: str) -> str:
    if not n:
        return ""
    text = f"{n} {one if n == 1 else many}"
    return f"{text} ({checked} checked)" if checked else text


def badge_line(fa: ForAgainst) -> str:
    """'3 support (2 checked) · 1 contradicts · 1 informs' (empty parts left out)."""
    parts = [
        _part(fa.supports, fa.supports_checked, "supports", "support"),
        _part(fa.opposes, fa.opposes_checked, "contradicts", "contradict"),
        _part(fa.informs, fa.informs_checked, "informs", "inform"),
    ]
    return " · ".join(p for p in parts if p)


def _checked(f: Finding) -> bool:
    return f.checked_at is not None and f.status not in ("draft", "retracted")


def summaries(
    db: Session,
    project: Project,
    refs: Iterable[tuple[str, str]],
    visible: Visible | None = None,
) -> dict[str, ForAgainst]:
    """{"type:id": ForAgainst} for ideas, questions and results (other types are skipped; items
    with nothing linked get an empty summary). Two queries in all."""
    wanted: dict[str, set[str]] = defaultdict(set)
    for t, i in refs:
        t = TYPE_ALIASES.get(t, t)
        if t in TARGET_TYPES and i:
            wanted[t].add(i)
    out: dict[str, ForAgainst] = {
        f"{t}:{i}": ForAgainst() for t, ids in wanted.items() for i in ids
    }
    if not out:
        return out
    conds = []
    for t, ids in wanted.items():
        if t == "finding":
            # other results that rest on this one
            conds.append(
                and_(Link.dst_type == "finding", Link.dst_id.in_(ids), Link.src_type == "finding")
            )
        else:
            conds.append(and_(Link.dst_type == t, Link.dst_id.in_(ids), Link.src_type == "finding"))
            conds.append(and_(Link.src_type == t, Link.src_id.in_(ids), Link.dst_type == "finding"))
    links = list(
        db.scalars(
            select(Link).where(Link.project_id == project.id, Link.rel == "evidence", or_(*conds))
        )
    )
    # (target ref, other finding id, link)
    pairs: list[tuple[str, str, Link]] = []
    for link in links:
        dst = f"{link.dst_type}:{link.dst_id}"
        src = f"{link.src_type}:{link.src_id}"
        if dst in out and link.src_type == "finding":
            pairs.append((dst, link.src_id, link))
        elif src in out and link.src_type != "finding" and link.dst_type == "finding":
            pairs.append((src, link.dst_id, link))
    if not pairs:
        return out
    ids = {fid for _t, fid, _l in pairs}
    findings = {
        f.id: f
        for f in db.scalars(
            select(Finding).where(Finding.project_id == project.id, Finding.id.in_(ids))
        )
    }
    seen: set[tuple[str, str]] = set()
    for target, fid, link in pairs:
        f = findings.get(fid)
        if f is None or f.status == "retracted" or (target, fid) in seen:
            continue
        if target == f"finding:{fid}":
            continue
        if visible is not None and not visible("finding", fid):
            continue
        seen.add((target, fid))
        stance = effective_stance(link, f.outcome)
        fa = out[target]
        checked = _checked(f)
        if stance == "supports":
            fa.supports += 1
            fa.supports_checked += checked
        elif stance == "opposes":
            fa.opposes += 1
            fa.opposes_checked += checked
        else:
            fa.informs += 1
            fa.informs_checked += checked
        fa.refs[f"finding:{fid}"] = stance
    for fa in out.values():
        fa.line = badge_line(fa)
    return out
