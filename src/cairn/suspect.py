"""Suspect items (graph design, Phase 2): what may be wrong because something it rests on is.

`suspect_refs(db, project)` returns {"type:id": reason}: one plain line per item, for example
'Open data issue #1 on "Satellite snow maps"'. The UI shows it after the one word for this state,
"Needs a new check" (the same words as the trust chip). The spread starts at five kinds of
causes and walks DOWNSTREAM along the "rests on" links:

| cause                                     | the cause itself      | reason                                   |
|-------------------------------------------|-----------------------|------------------------------------------|
| an open issue (open, confirmed)           | the affected item too | Open data issue #N on "<title>"          |
| a retracted result                        | not marked (dead)     | Retracted result: "<title>"              |
| a superseded decision                     | not marked (dead)     | Superseded decision #N: "<title>"        |
| a deprecated dataset                      | not marked (dead)     | Deprecated dataset: "<title>"            |
| data that changed since a run or step used it | the run / step too | Data changed: "<title>" since run "<name>" used it (v1 -> v2) |

Downstream means: X is suspect when X rests on a suspect item (links.is_rest_link): X
`derived_from` / `produced_by` it, X has it as `evidence`, or X is a decision, doc, submission
or chapter that `relates` to or `mentions` it (a decision made on a result). Evidence links that
touch an idea or a question are "tests", not "rests on" (finding -evidence-> idea), so they never
spread. Meetings are records of what was said: they never become suspect. (The same rule as
links.open_issue_impact: an issue on a data file also counts for the dataset or run that owns
the file.)

When an item has several causes, the first kind in the table wins (an open issue first), then
the nearest cause. Items that are themselves dead (retracted results, superseded or rejected
decisions, discarded runs, deprecated datasets) are left out: their own status says more.

Nothing here writes. The map is computed per call with a few small queries (all lineage and
evidence links of the project in one query, then a walk in memory); projects have at most a few
thousand links. Keys use the ids that Link rows use ("dataset:<id>", "finding:<id>").
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn.models.core import Link, Project

SPREAD_LINEAGE = ("derived_from", "produced_by")
# an evidence link from or to these types means "tests", never "rests on"
TEST_TYPES = ("idea", "thread")
OPEN_ISSUE_STATUSES = ("open", "confirmed")

# how far down a cause spreads (real chains are 3-6 links long; this only stops cycles early)
MAX_DEPTH = 12

# cause kinds, in priority order (the first one wins on an item with several causes)
KINDS = ("issue", "retracted", "superseded", "deprecated", "changed")

# statuses that make an item "dead": never marked suspect (its own status says more)
DEAD = {
    "finding": ("retracted",),
    "decision": ("superseded", "rejected"),
    "run": ("discarded",),
    "dataset": ("deprecated",),
}

Visible = Callable[[str, str], bool]


@dataclass(frozen=True)
class Suspect:
    """Why one item is suspect."""

    reason: str  # one plain line
    kind: str  # issue | retracted | superseded | deprecated | changed
    cause: str  # "type:id" of the item the problem starts at (the issue for open issues)
    depth: int  # 0 = the item itself is the cause's target (an affected dataset, a changed run)


def _ref(t: str, i: str) -> str:
    return f"{t}:{i}"


def _short(text: str, n: int = 60) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _word(t: str) -> str:
    from cairn.entities import type_word

    return type_word(t)


# records of what was said: they mention items but never "rest on" them for this rule
NEVER_SUSPECT = ("meeting",)


def _downstream(db: Session, project_id: str) -> dict[str, list[str]]:
    """{"type:id": ["type:id" of the items that rest on it]} (one query). The edge rule is
    links.is_rest_link, the same rule as the Connections trace (so a decision that `relates`
    to a result under an open issue is suspect too)."""
    from cairn.links import is_rest_link

    rows = db.execute(
        select(Link.src_type, Link.src_id, Link.rel, Link.dst_type, Link.dst_id).where(
            Link.project_id == project_id,
            Link.rel.in_((*SPREAD_LINEAGE, "evidence", "relates", "mentions")),
        )
    )
    down: dict[str, list[str]] = defaultdict(list)
    for st, si, rel, dt, di in rows:
        if rel == "evidence" and (st in TEST_TYPES or dt in TEST_TYPES):
            continue
        if st in NEVER_SUSPECT or not is_rest_link(st, rel, dt):
            continue
        down[_ref(dt, di)].append(_ref(st, si))
    return down


def _dead(db: Session, project_id: str) -> set[str]:
    """Refs of dead items (see DEAD)."""
    from cairn.entities import REGISTRY

    out: set[str] = set()
    for etype, statuses in DEAD.items():
        model = REGISTRY[etype].model
        for (rid,) in db.execute(
            select(model.id).where(model.project_id == project_id, model.status.in_(statuses))
        ):
            out.add(_ref(etype, rid))
    return out


def _titles(
    db: Session, project: Project, refs: Iterable[str]
) -> dict[str, tuple[str, int | None]]:
    """{"type:id": (title, number)} with one query per type (no visibility filter: the caller
    decides what a reader may see)."""
    from cairn.entities import REGISTRY, entity_title

    by_type: dict[str, set[str]] = defaultdict(set)
    for r in refs:
        t, _, i = r.partition(":")
        if t in REGISTRY and REGISTRY[t].lookup is None:
            by_type[t].add(i)
    out: dict[str, tuple[str, int | None]] = {}
    for t, ids in by_type.items():
        model = REGISTRY[t].model
        for row in db.scalars(
            select(model).where(model.project_id == project.id, model.id.in_(ids))
        ):
            out[_ref(t, row.id)] = (entity_title(t, row), getattr(row, "number", None))
    return out


def _causes(db: Session, project: Project) -> list[tuple[str, str, list[str], str]]:
    """[(kind, cause ref, start refs (depth 0), reason)] in priority order. Start refs are the
    items marked at depth 0; their downstream items get the same reason."""
    from cairn.models.data import Dataset, Issue, Pointer
    from cairn.models.log import Finding
    from cairn.models.tasks import Decision

    pid = project.id
    out: list[tuple[str, str, list[str], str]] = []

    # 1. open issues: the affected items (and the owner of an affected data file)
    hits = list(
        db.execute(
            select(Issue.id, Issue.number, Link.dst_type, Link.dst_id)
            .join(Link, (Link.src_type == "issue") & (Link.src_id == Issue.id))
            .where(
                Issue.project_id == pid,
                Issue.status.in_(OPEN_ISSUE_STATUSES),
                Link.rel == "affects",
            )
            .order_by(Issue.number)
        )
    )
    pointer_ids = [di for _i, _n, dt, di in hits if dt == "pointer"]
    owners: dict[str, str] = {}
    if pointer_ids:
        for p_id, otype, oid in db.execute(
            select(Pointer.id, Pointer.owner_type, Pointer.owner_id).where(
                Pointer.id.in_(pointer_ids)
            )
        ):
            owners[p_id] = _ref(otype, oid)
    names = _titles(db, project, [_ref(dt, di) for _i, _n, dt, di in hits] + list(owners.values()))
    for issue_id, number, dt, di in hits:
        target = _ref(dt, di)
        starts = [target] + ([owners[di]] if dt == "pointer" and di in owners else [])
        named = owners.get(di, target) if dt == "pointer" else target
        title = names.get(named, (None, None))[0] or names.get(target, (None, None))[0]
        out.append(("issue", _ref("issue", issue_id), starts, issue_reason(number, dt, title)))

    # 2. retracted results
    for fid, title in db.execute(
        select(Finding.id, Finding.title).where(
            Finding.project_id == pid, Finding.status == "retracted"
        )
    ):
        ref = _ref("finding", fid)
        out.append(("retracted", ref, [], f'Retracted result: "{_short(title)}"'))

    # 3. superseded decisions
    for did, number, title in db.execute(
        select(Decision.id, Decision.number, Decision.title).where(
            Decision.project_id == pid, Decision.status == "superseded"
        )
    ):
        ref = _ref("decision", did)
        out.append(("superseded", ref, [], f'Superseded decision #{number}: "{_short(title)}"'))

    # 4. deprecated datasets
    for dsid, name in db.execute(
        select(Dataset.id, Dataset.name).where(
            Dataset.project_id == pid, Dataset.status == "deprecated"
        )
    ):
        ref = _ref("dataset", dsid)
        out.append(("deprecated", ref, [], f'Deprecated dataset: "{_short(name)}"'))

    # 5. data that changed since a run or step used it (Lane 1 pins: version, files, checksum)
    for owner_ref, data_ref, line in _changed_owners(db, project):
        out.append(("changed", data_ref, [owner_ref], line))
    return out


DATA_WORDS = ("dataset", "pointer", "location")


def issue_reason(number: int | None, target_type: str, title: str | None) -> str:
    """'Open data issue #3 on "Raw gauges"' (data), 'Open issue #3 on run "x"' (anything else)."""
    if target_type in DATA_WORDS:
        return (
            f'Open data issue #{number} on "{_short(title)}"'
            if title
            else f"Open data issue #{number}"
        )
    if title:
        return f'Open issue #{number} on {_word(target_type)} "{_short(title)}"'
    return f"Open issue #{number}"


def _changed_owners(db: Session, project: Project) -> list[tuple[str, str, str]]:
    """[(run or step ref, data ref, reason)] for runs and steps whose input data changed since
    they used it (the DVC "changed deps" idea)."""
    from types import SimpleNamespace

    from cairn.experiments import data_use_out, maybe_changed
    from cairn.models.log import Run, Step

    # plain columns, not rows: loading rows would also load each creator (selectin)
    owners: list[tuple[str, Any]] = []
    for etype, model, dead in (("run", Run, "discarded"), ("step", Step, "abandoned")):
        name_col = model.name if hasattr(model, "name") else model.title
        owners.extend(
            (etype, SimpleNamespace(id=oid, name=name, data_used=used))
            for oid, name, used in db.execute(
                select(model.id, name_col, model.data_used).where(
                    model.project_id == project.id,
                    model.status != dead,
                    model.data_used.isnot(None),
                )
            )
            if used
        )
    if not owners:
        return []
    kinds = {o.id: t for t, o in owners}
    try:
        changed = maybe_changed(db, project.id, [o for _t, o in owners])  # cheap first pass
        if not changed:
            return []
        uses = data_use_out(db, project, changed)
    except Exception:  # noqa: BLE001 - advisory; never break a page for it
        return []
    out: list[tuple[str, str, str]] = []
    for o in changed:
        for u in uses.get(o.id, []):
            if not u.changed:
                continue
            note = f" ({u.note})" if u.note else ""
            line = (
                f'Data changed: "{_short(u.title)}" since {kinds[o.id]} "{_short(o.name, 40)}" '
                f"used it{note}"
            )
            out.append((_ref(kinds[o.id], o.id), _ref(u.type, u.id), line))
            break  # one line per run or step
    return out


def suspect_map(
    db: Session, project: Project, visible: Visible | None = None
) -> dict[str, Suspect]:
    """{"type:id": Suspect} for every suspect item of the project (see the module docstring).

    `visible(type, id)`: for a limited reader (a guest, a share link). Items it hides are left
    out, and a reason whose cause it hides becomes a neutral line ("rests on an item with a
    problem"), so no hidden title leaks."""
    causes = _causes(db, project)
    if not causes:
        return {}
    down = _downstream(db, project.id)
    dead = _dead(db, project.id)
    best: dict[str, Suspect] = {}
    rank = {k: i for i, k in enumerate(KINDS)}
    for kind, cause, starts, reason in causes:
        # walk down from the cause (or from its depth-0 items)
        queue: deque[tuple[str, int]] = deque()
        seen: set[str] = set()
        if starts:
            for s in starts:
                queue.append((s, 0))
                seen.add(s)
        else:
            seen.add(cause)
            for nxt in down.get(cause, []):
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append((nxt, 1))
        while queue:
            node, depth = queue.popleft()
            hit = Suspect(reason=reason, kind=kind, cause=cause, depth=depth)
            old = best.get(node)
            if old is None or (rank[kind], depth) < (rank[old.kind], old.depth):
                best[node] = hit
            if depth >= MAX_DEPTH:
                continue
            for nxt in down.get(node, []):
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append((nxt, depth + 1))
    out = {
        r: s
        for r, s in best.items()
        if r not in dead and not r.startswith("issue:") and r.partition(":")[0] not in NEVER_SUSPECT
    }
    if visible is not None:
        shown: dict[str, Suspect] = {}
        for r, s in out.items():
            t, _, i = r.partition(":")
            if not visible(t, i):
                continue
            ct, _, ci = s.cause.partition(":")
            if not visible(ct, ci):
                s = Suspect("Rests on an item with a problem", s.kind, s.cause, s.depth)
            shown[r] = s
        out = shown
    return out


def suspect_refs(db: Session, project: Project, visible: Visible | None = None) -> dict[str, str]:
    """{"type:id": reason} (see suspect_map)."""
    return {r: s.reason for r, s in suspect_map(db, project, visible).items()}


def suspect_reason(
    db: Session, project: Project, ref: str, visible: Visible | None = None
) -> str | None:
    """The reason one item ("type:id") is suspect, or None."""
    hit = suspect_map(db, project, visible).get(ref)
    return hit.reason if hit else None
