"""Connections: the small typed graph around one item (design 2026-11-24, "Connections").

One question per mode, chosen by the item type (a person never sets filters):

- up ("How did we get here?"): what the item rests on. Default for results, decisions, docs,
  submissions and runs. Walk: cairn.links.walk(direction="up").
- down ("What depends on this?"): what rests on it (a generalised impact()). Default for
  datasets, pointers, issues, steps and repos.
- for_against ("For and against"): results and other evidence around an idea or question
  (or a result), grouped by stance. Default for ideas and questions. Depth 1; a deeper walk
  adds what each piece of evidence rests on.
- nearby: everything linked to it, both ways. Default for the other types. `mentions` from many
  items are collapsed into one "Mentioned in N" node.

Answer (the API contract, see api/connections.py):
  {focus, mode, default_mode, modes, nodes, edges, truncated, health}

Nodes carry a family (6 colours), a ring (checked / draft / dead / suspect / none: status is
never shown by colour alone), a side for the fixed "compass" layout and the hop distance.
Sides: center (the focus); up = left, what the focus rests on (in for_against: supports);
down = right, what rests on the focus (in for_against: opposes); top = part_of targets and
issues that affect the focus; bottom = loose links (relates, mentions; in for_against: informs).

5 or more siblings with the same type and rel (reached through the same node, on the same side)
become one cluster node ("12 runs"). In "What depends on this", the runs and steps between the
focus and the results (distance 2 and more) are grouped per column and type from 3 on ("9 runs"),
so the results, decisions and docs it reaches stay single boxes (the dbt / W&B lineage pattern).
"For and against" never groups its evidence (each piece keeps its own stance menu).
At most MAX_NODES nodes are returned; `truncated` counts the items left out (the walk keeps the
newest links when it reaches its cap).

A node's ring is the same in every answer: it comes from the item (cairn.suspect and the trust
chip), never from the view. Only "What does this break?" (down from an open issue) names that
issue as the reason on everything it reaches.

Edges carry a style (lineage / evidence / problem / loose), the stance of evidence links
(explicit on the link, else computed from the result's outcome for "tests" links), a text label,
and the agent that made the link with `confirmed` = a person made it or touched it since.

`health` is one line per mode, at most 3 parts: up = what is weak in what the item rests on
("rests on 1 unchecked run, 1 dataset with an open issue"); down = what it reaches ("breaks 7
results (3 checked), 1 decision, 3 docs" from an open issue, "used by ..." otherwise);
for_against = the evidence tally of an idea or question ("2 support (1 checked), 1 contradicts");
nearby = None.

Suspect items come from cairn.suspect.suspect_refs (Lane B) when that module exists, else from
the open issues (links.open_issue_impact) and results that need a new check.
"""

from __future__ import annotations

import logging
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, defer, lazyload

from cairn import entities
from cairn.enums import RELS
from cairn.for_against import OUTCOME_STANCE  # one stance rule: graph, badges, Home
from cairn.links import (
    LINEAGE_RELS,
    MAX_TRACE_DEPTH,
    TESTED_TYPES,
    Ref,
    Walk,
    _links_at,
    confirmed_ids,
    is_rest_link,
    is_tests_link,
    open_issue_impact,
    walk,
)
from cairn.models.core import Agent, Link, Project, User

log = logging.getLogger(__name__)

# --------------------------------------------------------------------------- constants

MODES = ("up", "down", "for_against", "nearby")
MODE_WORDS = {
    "up": "How we got here",
    "down": "What depends on this",
    "for_against": "For and against",
    "nearby": "Nearby",
}
FAMILIES: dict[str, str] = {
    "dataset": "data",
    "pointer": "data",
    "location": "data",
    "step": "work",
    "run": "work",
    "repo": "work",
    "finding": "claim",
    "idea": "think",
    "thread": "think",
    "decision": "think",
    "issue": "problem",
    "review_point": "problem",
    "paper": "source",
    "doc": "source",
    "meeting": "source",
    "chapter": "source",
    "submission": "source",
}
UP_DEFAULT = ("finding", "decision", "doc", "submission", "run")
DOWN_DEFAULT = ("dataset", "pointer", "issue", "step", "repo")
# types that can rest on something (the up mode and the trace health line make sense)
# (not meetings: a meeting mentions things, it does not rest on them)
UP_TYPES = (
    "finding",
    "run",
    "step",
    "dataset",
    "pointer",
    "decision",
    "doc",
    "submission",
    "chapter",
)
DOWN_TYPES = (
    "finding",
    "run",
    "step",
    "dataset",
    "pointer",
    "issue",
    "repo",
    "paper",
    "decision",
    "doc",
    "github_issue",
)
FOR_AGAINST_TYPES = ("idea", "thread", "finding")

MAX_NODES = 40
CLUSTER_MIN = 5
# "What depends on this": runs and steps from distance 2 on are grouped per column from this many
COLUMN_MIN = 3
COLUMN_TYPES = ("run", "step")
# Nearby / For and against: at most this many neighbours are loaded (the newest links first);
# the rest are counted in `truncated` (and in the cluster they would belong to)
HOP_ONE_MAX = 300
# a health line names at most this many things ("..., and 2 more")
HEALTH_PARTS = 3
MENTIONS_MIN = 3  # incoming mentions are collapsed from this many on ("Mentioned in 7")
CLUSTER_MEMBERS_MAX = 200
DEFAULT_DEPTH = {"up": 4, "down": 4, "for_against": 1, "nearby": 1}
MAX_DEPTH = {"up": 8, "down": 8, "for_against": 3, "nearby": 3}

STANCE_LABEL = {"supports": "+ supports", "opposes": "- contradicts", "informs": "~ informs"}
# the one word for a suspect item, the same as the trust chip ("Needs a new check")
RECHECK = "needs a new check"
REL_LABEL = {
    "derived_from": "made from",
    "produced_by": "produced by",
    "evidence": "evidence",
    "affects": "affects",
    "fixes": "fixes",
    "relates": "related",
    "mentions": "mentions",
    "part_of": "part of",
    "tracks": "tracks",
    "reruns": "reruns",  # a run that redoes or reproduces another run
}
STYLE = {
    "derived_from": "lineage",
    "produced_by": "lineage",
    "evidence": "evidence",
    "affects": "problem",
    "fixes": "problem",
}

# statuses that end an item's life (crossed-out title and faded)
DEAD_STATUSES: dict[str, tuple[str, ...]] = {
    "finding": ("retracted",),
    "run": ("failed", "discarded"),
    "step": ("failed", "abandoned"),
    "dataset": ("deprecated",),
    "decision": ("superseded", "rejected"),
    "idea": ("rejected",),
    "submission": ("withdrawn", "rejected"),
    "paper": ("not_relevant",),
    "issue": ("wontfix", "closed"),
}
CHECKED_STATUSES: dict[str, tuple[str, ...]] = {
    "decision": ("accepted",),
    "idea": ("validated",),
}
DRAFT_STATUSES: dict[str, tuple[str, ...]] = {
    "decision": ("proposed",),
}

PLURALS = {
    "finding": "results",
    "thread": "questions",
    "github_issue": "GitHub issues",
    "review_point": "review points",
    "repo": "repos",
    "pointer": "data paths",
}


def plural(entity_type: str, n: int) -> str:
    word = entities.type_word(entity_type)
    if n == 1:
        return f"1 {word}"
    return f"{n} {PLURALS.get(entity_type, word + 's')}"


def family(entity_type: str) -> str:
    return FAMILIES.get(entity_type, "other")


def modes_for(entity_type: str) -> list[str]:
    out = []
    if entity_type in UP_TYPES:
        out.append("up")
    if entity_type in DOWN_TYPES:
        out.append("down")
    if entity_type in FOR_AGAINST_TYPES:
        out.append("for_against")
    out.append("nearby")
    return out


def default_mode(entity_type: str) -> str:
    if entity_type in UP_DEFAULT:
        return "up"
    if entity_type in DOWN_DEFAULT:
        return "down"
    if entity_type in TESTED_TYPES:
        return "for_against"
    return "nearby"


# --------------------------------------------------------------------------- stance


def outcome_stance(outcome: str | None) -> str:
    return OUTCOME_STANCE.get(outcome or "positive", "informs")


def effective_stance(
    link: Link, outcomes: dict[str, str], cited: str | None = None
) -> tuple[str | None, bool]:
    """(stance, explicit) of a link. Only evidence links have one. An explicit stance (set by a
    person or agent) wins. Else a "tests" link (a result and an idea or question) takes the
    result's outcome: positive -> supports, negative -> opposes, inconclusive -> informs.
    Other evidence ("rests on": a result and its run) has no stance, except in the For and
    against of a result (`cited` = its id): a later result that rests on it takes the later
    result's outcome (a replication that worked supports it), the same rule as the list badge
    (cairn.for_against). `outcomes`: finding id -> outcome (see outcomes_of)."""
    if link.rel != "evidence":
        return None, False
    if link.stance:
        return link.stance, True
    if (
        cited is not None
        and link.src_type == "finding"
        and link.dst_type == "finding"
        and link.dst_id == cited
        and link.src_id != cited
        and link.src_id in outcomes
    ):
        return outcome_stance(outcomes[link.src_id]), False
    if is_tests_link(link.src_type, link.rel, link.dst_type):
        fid = (
            link.src_id
            if link.src_type == "finding"
            else link.dst_id
            if link.dst_type == "finding"
            else None
        )
        if fid is not None and fid in outcomes:
            return outcome_stance(outcomes[fid]), False
    return None, False


def outcomes_of(db: Session, finding_ids: Iterable[str]) -> dict[str, str]:
    from cairn.models.log import Finding

    ids = list(set(finding_ids))
    if not ids:
        return {}
    return {
        i: o or "positive"
        for i, o in db.execute(select(Finding.id, Finding.outcome).where(Finding.id.in_(ids)))
    }


# --------------------------------------------------------------------------- suspect


SuspectHits = dict[Ref, tuple[str, bool]]  # ref -> (one-line reason, the item is the cause)


def suspect_map(
    db: Session, project: Project, refs: list[Ref], cache: dict[str, Any] | None = None
) -> SuspectHits:
    """{ref: (reason, root)} of the refs that are suspect (need a re-check). `root` is True when
    the problem starts at the item itself (the dataset an open issue affects), False when it is
    inherited from something the item rests on. Lane B's cairn.suspect.suspect_map is used when
    it exists (open issues, retracted results, superseded decisions, deprecated or changed
    data); otherwise only open issues (links.open_issue_impact). `cache` (a dict) keeps the
    project map for the rest of one answer."""
    if not refs:
        return {}
    full = _project_suspects(db, project, cache)
    if full is None:
        return issue_suspects(db, project, refs)
    out: SuspectHits = {}
    for r in refs:
        hit = full.get(f"{r.type}:{r.id}")
        if hit is not None:
            out[r] = hit
    return out


# The project-wide suspect map of full readers, kept between answers while nothing it reads has
# changed: {project id: (state token, map)}. A few small aggregate queries make the token.
_SUSPECT_CACHE: dict[str, tuple[tuple[Any, ...], dict[str, tuple[str, bool]] | None]] = {}
_SUSPECT_CACHE_MAX = 64


def _suspect_state(db: Session, project_id: str) -> tuple[Any, ...]:
    """Changes whenever a row the suspect rules read is added, changed or removed (counts and
    the newest updated_at of links, issues, results, decisions, data and runs; the event log)."""
    from sqlalchemy import func

    from cairn.models.core import Event
    from cairn.models.data import Dataset, Issue, Pointer
    from cairn.models.log import Finding, Run
    from cairn.models.tasks import Decision

    token: list[Any] = [
        db.scalar(select(func.max(Event.seq)).where(Event.project_id == project_id))
    ]
    for model in (Link, Issue, Finding, Decision, Dataset, Pointer, Run):
        token.extend(
            db.execute(
                select(func.count(), func.max(model.updated_at)).where(
                    model.project_id == project_id
                )
            ).one()
        )
    return tuple(token)


def _project_suspects(
    db: Session, project: Project, cache: dict[str, Any] | None
) -> dict[str, tuple[str, bool]] | None:
    """{"type:id": (reason, root)} from cairn.suspect for the whole project (None when that
    module is missing or fails)."""
    if cache is not None and "suspects" in cache:
        return cache["suspects"]
    try:
        from cairn import suspect as lane_b
    except ImportError:
        return None
    out: dict[str, tuple[str, bool]] | None
    vis = (db.info.get("cairn_visibility") or {}).get(project.id)
    visible = vis.allows if vis is not None and not vis.full else None
    state = _suspect_state(db, project.id) if visible is None else None
    kept = _SUSPECT_CACHE.get(project.id) if state is not None else None
    if kept is not None and kept[0] == state:
        if cache is not None:
            cache["suspects"] = kept[1]
        return kept[1]
    try:
        if hasattr(lane_b, "suspect_map"):
            raw = lane_b.suspect_map(db, project, visible)
            out = {
                str(k): (str(getattr(v, "reason", v)), int(getattr(v, "depth", 1) or 0) == 0)
                for k, v in raw.items()
            }
        else:
            raw = lane_b.suspect_refs(db, project, visible)
            out = {str(k): (str(v), False) for k, v in raw.items()}
    except Exception:  # noqa: BLE001 - fall back to open issues, never break the panel
        log.exception("cairn.suspect failed; using open issues only")
        out = None
    if state is not None and out is not None:
        if len(_SUSPECT_CACHE) >= _SUSPECT_CACHE_MAX:
            _SUSPECT_CACHE.pop(next(iter(_SUSPECT_CACHE)))
        _SUSPECT_CACHE[project.id] = (state, out)
    if cache is not None:
        cache["suspects"] = out
    return out


def issue_suspects(db: Session, project: Project, refs: list[Ref]) -> SuspectHits:
    """Fallback: items under an open issue (on themselves or on what they rest on)."""
    from cairn.models.data import Issue

    hits = open_issue_impact(db, project.id, refs)
    if not hits:
        return {}
    ids = {h[0] for v in hits.values() for h in v}
    issues = {
        i.id: i for i in db.scalars(select(Issue).where(Issue.id.in_(ids)).options(lazyload("*")))
    }
    out: SuspectHits = {}
    for ref, items in hits.items():
        issue_id, depth, via = items[0]
        issue = issues.get(issue_id)
        if issue is None:
            continue
        reason = f"open issue #{issue.number} {issue.title}"
        root = depth == 0 or via == ref
        if not root:
            reason += f" (on a {entities.type_word(via.type)} it rests on)"
        if len(items) > 1:
            reason += f" and {len(items) - 1} more"
        out[ref] = (reason, root)
    return out


# --------------------------------------------------------------------------- nodes


@dataclass
class NodeInfo:
    ref: Ref
    title: str
    url: str
    status: str | None
    ring: str
    suspect_reason: str | None
    owner: str | None
    updated_at: datetime | None
    agent_made: bool
    key: str  # a human key for text (number, slug, run name), else the id
    base_ring: str = "none"  # the ring without "suspect" (checked / draft / dead / none)
    suspect_root: bool = False  # the problem starts here (not inherited from what it rests on)
    base_reason: str | None = None  # the reason of base_ring "suspect" (a stale check)


def _human_key(entity_type: str, row: Any) -> str:
    num = getattr(row, "number", None)
    if isinstance(num, int) and entity_type in ("issue", "task", "decision", "idea", "thread"):
        return str(num)
    slug = getattr(row, "slug", None)
    if isinstance(slug, str) and slug:
        return slug
    if entity_type == "run" and getattr(row, "name", None) and " " not in row.name:
        return row.name
    return row.id


# Big text and JSON columns a node never shows: left out of the row (they load on first use).
_HEAVY = {
    "runs": (
        "intent",
        "config",
        "model_summary",
        "compare_to",
        "tracker_url",
        "code",
        "environment",
        "compute",
        "patch",
        "output_tail",
    ),
    "steps": ("why", "how", "command", "env", "outcome"),
}


def _heavy_columns(model: Any) -> list[Any]:
    names = _HEAVY.get(getattr(model, "__tablename__", ""), ())
    return [defer(getattr(model, n)) for n in names if hasattr(model, n)]


def load_nodes(
    db: Session, project: Project, refs: Iterable[Ref], cache: dict[str, Any] | None = None
) -> dict[Ref, NodeInfo]:
    """Title, URL, status, ring, owner ... of each ref (a few queries per type). Missing refs
    (deleted items, other projects, items a guest may not see) are left out."""
    from cairn import trust

    want: dict[str, set[str]] = defaultdict(set)
    for r in refs:
        if r.type in entities.REGISTRY:
            want[r.type].add(r.id)
    rows: dict[Ref, Any] = {}
    for t, ids in want.items():
        kind = entities.REGISTRY[t]
        if kind.lookup is not None or kind.model is Project:
            for key in ids:
                row = entities.get_entity(db, project.id, t, key)
                if row is not None:
                    rows[Ref(t, key)] = row
            continue
        model = kind.model
        stmt = (
            select(model)
            .where(model.project_id == project.id, model.id.in_(ids))
            .options(lazyload("*"), *_heavy_columns(model))
        )
        for row in db.scalars(stmt):
            rows[Ref(t, row.id)] = row
    vis = (db.info.get("cairn_visibility") or {}).get(project.id)
    if vis is not None and not vis.full:
        rows = {r: v for r, v in rows.items() if vis.allows(r.type, r.id)}

    # trust chips of results and runs
    tstate: dict[Ref, Any] = {}
    findings = [row for r, row in rows.items() if r.type == "finding"]
    runs = [row for r, row in rows.items() if r.type == "run"]
    try:
        if findings:
            for k, v in trust.finding_trust_states(db, project, findings).items():
                tstate[Ref("finding", k)] = v
        if runs:
            for k, v in trust.run_trust_states(db, project, runs).items():
                tstate[Ref("run", k)] = v
    except Exception:  # noqa: BLE001 - rings are a hint; never break the panel
        log.exception("trust states failed")
    suspects = suspect_map(db, project, list(rows), cache)

    # people: owners, creators, agents
    user_ids: set[str] = set()
    agent_ids: set[str] = set()
    for row in rows.values():
        for attr in ("owner_user_id", "assignee_user_id", "created_by_user_id"):
            v = getattr(row, attr, None)
            if isinstance(v, str):
                user_ids.add(v)
        a = getattr(row, "created_by_agent_id", None)
        if isinstance(a, str):
            agent_ids.add(a)
    names = (
        dict(db.execute(select(User.id, User.name).where(User.id.in_(user_ids))).all())
        if user_ids
        else {}
    )
    agent_names = (
        dict(db.execute(select(Agent.id, Agent.name).where(Agent.id.in_(agent_ids))).all())
        if agent_ids
        else {}
    )

    out: dict[Ref, NodeInfo] = {}
    for ref, row in rows.items():
        info = entities.info_for(db, project.slug, ref.type, row)
        status = info.status
        ts = tstate.get(ref)
        hit = suspects.get(ref)
        ring, reason = _ring(ref.type, status, ts, hit[0] if hit else None)
        base_ring, base_reason = (
            _ring(ref.type, status, ts, None) if ring == "suspect" else (ring, None)
        )
        owner_id = (
            getattr(row, "owner_user_id", None)
            or getattr(row, "assignee_user_id", None)
            or getattr(row, "created_by_user_id", None)
        )
        owner = names.get(owner_id) if isinstance(owner_id, str) else None
        agent_id = getattr(row, "created_by_agent_id", None)
        if (
            isinstance(agent_id, str)
            and agent_id in agent_names
            and not getattr(row, "owner_user_id", None)
            and not getattr(row, "assignee_user_id", None)
        ):
            owner = f"{agent_names[agent_id]} (for {owner or 'someone'})"
        out[ref] = NodeInfo(
            ref=ref,
            title=info.title,
            url=info.url,
            status=status,
            ring=ring,
            suspect_reason=reason,
            owner=owner,
            updated_at=getattr(row, "updated_at", None) or getattr(row, "created_at", None),
            agent_made=isinstance(agent_id, str),
            key=_human_key(ref.type, row),
            base_ring=base_ring,
            suspect_root=bool(hit and hit[1]),
            base_reason=base_reason,
        )
    return out


def _ring(
    entity_type: str, status: str | None, trust_state: Any, suspect: str | None
) -> tuple[str, str | None]:
    """dead > suspect > checked > draft > none, and the suspect reason."""
    if status and status in DEAD_STATUSES.get(entity_type, ()):
        return "dead", None
    state = getattr(trust_state, "state", None)
    if state == "retracted":
        return "dead", None
    if suspect:
        return "suspect", suspect
    if state == "needs_check":
        return "suspect", _stale_reason(entity_type, getattr(trust_state, "reason", None))
    if state == "checked":
        return "checked", None
    if state in ("agent", "unchecked"):
        return "draft", None
    if status and status in CHECKED_STATUSES.get(entity_type, ()):
        return "checked", None
    if status and status in DRAFT_STATUSES.get(entity_type, ()):
        return "draft", None
    if entity_type == "finding" and status == "draft":
        return "draft", None
    return "none", None


def _stale_reason(entity_type: str, reason: str | None) -> str:
    """The cause of a stale check, in plain words ("Edited after check")."""
    text = (reason or "").strip()
    if entity_type == "run" and "evidence changed" in text:
        text = "the result it backs changed after the check"
    if not text:
        text = "changed after the check"
    return text[0].upper() + text[1:]


# --------------------------------------------------------------------------- gather


@dataclass
class Gathered:
    """Items and links around the focus, before titles and clusters."""

    focus: Ref
    distance: dict[Ref, int] = field(default_factory=dict)
    side: dict[Ref, str] = field(default_factory=dict)
    anchor: dict[Ref, tuple[Ref, str]] = field(default_factory=dict)  # (via node, rel)
    links: dict[str, Link] = field(default_factory=dict)
    # items found but not loaded (a walk or the first hop reached its cap): ref -> (via, rel, side)
    skipped: dict[Ref, tuple[Ref, str, str]] = field(default_factory=dict)

    def add_link(self, link: Link) -> None:
        self.links.setdefault(link.id, link)

    def skip(self, ref: Ref, via: Ref, rel: str, side: str) -> None:
        if ref not in self.distance:
            self.skipped.setdefault(ref, (via, rel, side))


def _from_walk(g: Gathered, w: Walk, side: str) -> None:
    for ref, d in w.depth.items():
        if ref == g.focus or ref in g.distance:
            continue
        g.distance[ref] = d
        g.side[ref] = side
        via, link = w.parent[ref]
        g.anchor[ref] = (via, link.rel)
    for link in w.links:
        g.add_link(link)
    for ref, (via, rel) in w.skipped.items():
        g.skip(ref, via, rel, side)


def _other(link: Link, ref: Ref) -> tuple[Ref, bool]:
    """(the other end, ref is the source)."""
    if (link.src_type, link.src_id) == (ref.type, ref.id):
        return Ref(link.dst_type, link.dst_id), True
    return Ref(link.src_type, link.src_id), False


def _nearby_side(link: Link, focus_is_src: bool) -> str:
    rel = link.rel
    if rel == "part_of":
        return "top" if focus_is_src else "bottom"
    if rel == "affects":
        return "down" if focus_is_src else "top"
    if rel == "fixes":
        return "top" if focus_is_src else "bottom"
    if is_tests_link(link.src_type, rel, link.dst_type):
        return "down"
    if is_rest_link(link.src_type, rel, link.dst_type):
        return "up" if focus_is_src else "down"
    return "bottom"


def _hop_one(db: Session, project_id: str, focus: Ref) -> list[Link]:
    """Every link of the focus, the newest first."""
    found = _links_at(db, project_id, [focus], "src", tuple(RELS)) + _links_at(
        db, project_id, [focus], "dst", tuple(RELS)
    )
    found.sort(key=lambda lk: (lk.created_at is not None, lk.created_at, lk.id), reverse=True)
    return found


def gather(
    db: Session,
    project: Project,
    focus: Ref,
    mode: str,
    depth: int,
    outcomes: dict[str, str],
    hop_one: list[Link] | None = None,
) -> Gathered:
    g = Gathered(focus)
    g.distance[focus] = 0
    g.side[focus] = "center"
    if mode in ("up", "down"):
        _from_walk(g, walk(db, focus, mode, depth, project.id), mode)
        return g
    # nearby and for_against: hop 1 by hand, then (for_against) what the evidence rests on
    first: list[Ref] = []
    for link in hop_one if hop_one is not None else _hop_one(db, project.id, focus):
        other, focus_is_src = _other(link, focus)
        if other == focus:
            continue
        if mode == "for_against":
            side = _for_against_side(link, focus, focus_is_src, outcomes)
            if side is None:
                continue
        else:
            side = _nearby_side(link, focus_is_src)
        if other not in g.distance and len(first) >= HOP_ONE_MAX:
            rel = link.rel if link.rel != "mentions" or focus_is_src else "mentioned_in"
            g.skip(other, focus, rel, side)
            continue
        g.add_link(link)
        if other not in g.distance:
            g.distance[other] = 1
            g.side[other] = side
            g.anchor[other] = (
                focus,
                link.rel if link.rel != "mentions" or focus_is_src else "mentioned_in",
            )
            first.append(other)
    if depth > 1 and first:
        if mode == "for_against":
            for ref in first:
                w = walk(db, ref, "up", depth - 1, project.id, max_nodes=200)
                _merge_deeper(g, w, ref)
        else:
            _nearby_deeper(db, project, g, first, depth)
    return g


def _for_against_side(
    link: Link, focus: Ref, focus_is_src: bool, outcomes: dict[str, str]
) -> str | None:
    """Where a hop-1 link of "For and against" goes, or None when it does not belong there."""
    if link.rel == "evidence":
        cited = focus.id if focus.type == "finding" else None
        stance, _explicit = effective_stance(link, outcomes, cited)
        if focus.type == "finding":
            if is_tests_link(link.src_type, link.rel, link.dst_type):
                return "top"  # the idea or question this result tests
            if focus_is_src:
                stance = stance or "supports"  # what the result rests on supports it
            elif stance is None:
                return None  # a later result that uses this one: not for or against
        return {"supports": "up", "opposes": "down"}.get(stance or "", "bottom")
    if link.rel == "relates":
        return "bottom"
    return None


def _merge_deeper(g: Gathered, w: Walk, root: Ref) -> None:
    base = g.distance[root]
    for ref, d in w.depth.items():
        if ref in g.distance:
            continue
        g.distance[ref] = base + d
        g.side[ref] = g.side[root]
        via, link = w.parent[ref]
        g.anchor[ref] = (via, link.rel)
    for link in w.links:
        g.add_link(link)
    for ref, (via, rel) in w.skipped.items():
        g.skip(ref, via, rel, g.side[root])


def _nearby_deeper(
    db: Session, project: Project, g: Gathered, frontier: list[Ref], depth: int
) -> None:
    level = 1
    while frontier and level < depth and len(g.distance) < 400:
        level += 1
        nxt: list[Ref] = []
        found = _links_at(db, project.id, frontier, "src", tuple(RELS)) + _links_at(
            db, project.id, frontier, "dst", tuple(RELS)
        )
        index = set(frontier)
        for link in found:
            a, b = Ref(link.src_type, link.src_id), Ref(link.dst_type, link.dst_id)
            here, other = (a, b) if a in index else (b, a)
            if link.rel == "mentions" and other not in g.distance:
                continue  # mentions of mentions: noise
            g.add_link(link)
            if other in g.distance:
                continue
            g.distance[other] = level
            g.side[other] = g.side.get(here, "bottom")
            g.anchor[other] = (here, link.rel)
            nxt.append(other)
        frontier = nxt


# --------------------------------------------------------------------------- build


def _node_out(
    ref: Ref, info: NodeInfo, distance: int, side: str, cluster: dict[str, Any] | None = None
) -> dict[str, Any]:
    return {
        "ref": f"{ref.type}:{ref.id}",
        "type": ref.type,
        "key": ref.id,
        "title": info.title,
        "family": family(ref.type),
        "status": info.status,
        "ring": info.ring,
        "suspect_reason": info.suspect_reason,
        "url": info.url,
        "distance": distance,
        "side": side,
        "cluster": cluster,
        "owner": info.owner,
        "updated_at": info.updated_at.isoformat() if info.updated_at else None,
    }


def _edge_label(link: Link, stance: str | None) -> str:
    if link.rel == "evidence":
        if stance:
            return STANCE_LABEL[stance]
        return "rests on"
    if link.rel in ("relates", "mentions") and is_rest_link(link.src_type, link.rel, link.dst_type):
        return "rests on" if link.rel == "relates" else "mentions"
    if link.rel == "relates" and link.note == "supersedes":
        return "supersedes"
    return REL_LABEL.get(link.rel, link.rel.replace("_", " "))


def edge_out(
    link: Link,
    outcomes: dict[str, str],
    confirmed: set[str],
    agents: dict[str, tuple[str, str | None]],
    cited: str | None = None,
) -> dict[str, Any]:
    stance, explicit = effective_stance(link, outcomes, cited)
    agent = None
    if link.created_by_agent_id and link.created_by_agent_id in agents:
        name, person = agents[link.created_by_agent_id]
        agent = {"name": name, "for_person": person}
    return {
        "id": link.id,
        "src": f"{link.src_type}:{link.src_id}",
        "dst": f"{link.dst_type}:{link.dst_id}",
        "rel": link.rel,
        "style": STYLE.get(link.rel, "loose"),
        "stance": stance,
        "stance_explicit": explicit,
        "label": _edge_label(link, stance),
        "agent": agent,
        "confirmed": link.id in confirmed,
    }


def link_agents(db: Session, links: Iterable[Link]) -> dict[str, tuple[str, str | None]]:
    """agent id -> (agent name, the person it acts for) for the links' creators. One query."""
    ids = {lk.created_by_agent_id for lk in links if lk.created_by_agent_id}
    if not ids:
        return {}
    out: dict[str, tuple[str, str | None]] = {}
    for aid, name, person in db.execute(
        select(Agent.id, Agent.name, User.name)
        .join(User, User.id == Agent.owner_user_id, isouter=True)
        .where(Agent.id.in_(ids))
    ):
        out[aid] = (name, person)
    return out


def _best_metric(members: list[Any]) -> str | None:
    """ "rmse 0.812 (tabpfn-v2)": the best value of the metric most runs share (goal from its
    name, as Home does). None when the runs have no shared number."""
    from cairn.experiments import fmt_num, numeric_metrics
    from cairn.status import goal_for

    per = {m.id: numeric_metrics(m) for m in members}
    counts = Counter(k for v in per.values() for k in v)
    if not counts:
        return None
    top = max(counts.values())
    if top < 2:
        return None
    metric = sorted(k for k, c in counts.items() if c == top)[0]
    goal = goal_for(metric, None)
    scored = [(v[metric], m) for m in members if metric in (v := per[m.id])]
    if goal == "max":
        val, best = max(scored, key=lambda x: x[0])
    elif goal == "zero":
        val, best = min(scored, key=lambda x: abs(x[0]))
    else:
        val, best = min(scored, key=lambda x: x[0])
    return f"{metric} {fmt_num(val)} ({best.name})"


def _group_key(g: Gathered, mode: str, ref: Ref, via: Ref, rel: str, side: str, d: int) -> Any:
    """The cluster group of one item, or None when it always stays a box of its own."""
    if mode == "for_against" and d <= 1:
        return None  # each piece of evidence keeps its own stance (and stance menu)
    if mode == "down" and ref.type in COLUMN_TYPES and d >= 2:
        return ("col", d, ref.type, side)
    if rel == "mentioned_in":
        return (via, rel, "*", side)
    return (via, rel, ref.type, side)


def _cluster(
    db: Session,
    project: Project,
    g: Gathered,
    infos: dict[Ref, NodeInfo],
    mode: str = "nearby",
) -> tuple[dict[Ref, Ref], dict[Ref, dict[str, Any]], int]:
    """Groups of siblings -> one node each: CLUSTER_MIN+ items of the same type reached from the
    same item by the same rel (on the same side), and in "What depends on this" the runs and
    steps of one column (COLUMN_MIN+). Items the walk found but did not load count too ("2600
    runs" with the first 200 listed). Returns ({member: cluster ref}, {cluster ref: node dict},
    how many not-loaded items the clusters stand for)."""
    groups: dict[Any, list[Ref]] = defaultdict(list)
    for ref in infos:
        if ref == g.focus or ref not in g.anchor:
            continue
        via, rel = g.anchor[ref]
        key = _group_key(g, mode, ref, via, rel, g.side[ref], g.distance[ref])
        if key is not None:
            groups[key].append(ref)
    extra: Counter[Any] = Counter()
    for ref, (via, rel, side) in g.skipped.items():
        key = _group_key(g, mode, ref, via, rel, side, g.distance.get(via, 0) + 1)
        if key is not None and key in groups:
            extra[key] += 1
    member_of: dict[Ref, Ref] = {}
    nodes: dict[Ref, dict[str, Any]] = {}
    run_rows: dict[str, Any] = {}
    absorbed = 0
    n = 0
    for key, refs in sorted(groups.items(), key=lambda kv: str(kv[0])):
        side = key[3]
        column = key[0] == "col"
        rel = Counter(g.anchor[r][1] for r in refs).most_common(1)[0][0] if column else key[1]
        least = COLUMN_MIN if column else MENTIONS_MIN if rel == "mentioned_in" else CLUSTER_MIN
        total = len(refs) + extra[key]
        if total < least:
            continue
        absorbed += extra[key]
        n += 1
        types = Counter(r.type for r in refs)
        ctype = types.most_common(1)[0][0]
        cref = Ref("cluster", f"{n}")
        for r in refs:
            member_of[r] = cref
        members = sorted(refs, key=lambda r: (g.distance[r], infos[r].title))
        by_status = Counter(infos[r].status or "none" for r in members)
        best = None
        if ctype == "run" and len(types) == 1:
            from cairn.models.log import Run

            missing = [r.id for r in members if r.id not in run_rows]
            if missing:
                # plain columns, not Run rows: only the name and the numbers are needed
                for rid, name, metrics in db.execute(
                    select(Run.id, Run.name, Run.metrics).where(
                        Run.project_id == project.id, Run.id.in_(missing)
                    )
                ):
                    run_rows[rid] = SimpleNamespace(id=rid, name=name, metrics=metrics)
            try:
                best = _best_metric([run_rows[r.id] for r in members if r.id in run_rows])
            except Exception:  # noqa: BLE001 - a summary; never break the panel
                best = None
        rings = {infos[r].ring for r in members}
        ring = (
            "suspect"
            if "suspect" in rings
            else "checked"
            if rings == {"checked"}
            else "dead"
            if rings == {"dead"}
            else "none"
        )
        title = f"Mentioned in {total}" if rel == "mentioned_in" else plural(ctype, total)
        newest = max((infos[r].updated_at for r in members if infos[r].updated_at), default=None)
        nodes[cref] = {
            "ref": f"cluster:{n}",
            "type": ctype if len(types) == 1 else "cluster",
            "key": "",
            "title": title,
            "family": family(ctype) if len(types) == 1 else "other",
            "status": None,
            "ring": ring,
            "suspect_reason": next(
                (infos[r].suspect_reason for r in members if infos[r].suspect_reason), None
            ),
            "url": "",
            "distance": min(g.distance[r] for r in members),
            "side": side,
            "cluster": {
                "count": total,
                "rel": "mentions" if rel == "mentioned_in" else rel,
                "by_status": dict(by_status),
                "best": best,
                "members": [
                    _node_out(r, infos[r], g.distance[r], side)
                    for r in members[:CLUSTER_MEMBERS_MAX]
                ],
            },
            "owner": None,
            "updated_at": newest.isoformat() if newest else None,
        }
    return member_of, nodes, absorbed


SIDE_ORDER = {"center": 0, "up": 1, "down": 1, "top": 2, "bottom": 3}


def connections(
    db: Session,
    project: Project,
    focus_type: str,
    focus_row: Any,
    mode: str | None = None,
    depth: int | None = None,
) -> dict[str, Any]:
    """The Connections answer for one item (see the module docstring and the API contract)."""
    focus = Ref(focus_type, focus_row.id)
    modes = modes_for(focus_type)
    dmode = default_mode(focus_type)
    mode = mode if mode in modes else dmode
    if depth is None:
        depth = DEFAULT_DEPTH[mode]
        if focus_type == "issue" and mode == "down":
            # "What does this break?": the affects hop counts as one level, so go two further to
            # reach the results and decisions that rest on the affected data
            depth += 2
    depth = max(1, min(int(depth), MAX_DEPTH[mode]))

    # findings around the focus decide the stance of "tests" links: load outcomes on demand
    outcomes: dict[str, str] = {}
    first: list[Link] | None = None
    if mode in ("for_against", "nearby"):
        first = _hop_one(db, project.id, focus)
        outcomes = outcomes_of(
            db,
            [lk.src_id for lk in first[: HOP_ONE_MAX * 2] if lk.src_type == "finding"]
            + [lk.dst_id for lk in first[: HOP_ONE_MAX * 2] if lk.dst_type == "finding"]
            + ([focus.id] if focus.type == "finding" else []),
        )
    g = gather(db, project, focus, mode, depth, outcomes, first)
    cache: dict[str, Any] = {}  # the project's suspect map, computed once per answer
    infos = load_nodes(db, project, list(g.distance), cache)
    if focus not in infos:
        infos[focus] = load_nodes(db, project, [focus], cache).get(focus) or NodeInfo(
            focus,
            entities.entity_title(focus_type, focus_row),
            "",
            None,
            "none",
            None,
            None,
            None,
            False,
            focus_row.id,
        )
    outcomes.update(
        outcomes_of(
            db,
            [lk.src_id for lk in g.links.values() if lk.src_type == "finding"]
            + [lk.dst_id for lk in g.links.values() if lk.dst_type == "finding"],
        )
    )
    hidden = [r for r in g.distance if r not in infos]  # deleted or not visible
    # the ring is the item's own (the same in every view). "What does this break?" from an open
    # issue: everything it reaches needs a new check because of this issue
    if mode == "down" and focus_type == "issue":
        reason = _issue_focus_reason(db, project, focus_row)
        if reason is not None:
            for r, info in infos.items():
                if r != focus and info.ring != "dead" and r.type not in ("meeting", "issue"):
                    infos[r] = replace(info, ring="suspect", suspect_reason=reason)
    member_of, cluster_nodes, absorbed = _cluster(db, project, g, infos, mode)

    # plain nodes, then the cap (the nearest stay; a parent is always nearer than its child)
    plain = [r for r in infos if r not in member_of]
    plain.sort(
        key=lambda r: (
            g.distance[r],
            SIDE_ORDER.get(g.side[r], 9),
            -(infos[r].updated_at.timestamp() if infos[r].updated_at else 0),
        )
    )
    visible: list[tuple[str, Ref]] = [("node", r) for r in plain] + [
        ("cluster", c) for c in cluster_nodes
    ]
    visible.sort(
        key=lambda x: (
            0 if x[1] == focus else 1,
            g.distance[x[1]] if x[0] == "node" else cluster_nodes[x[1]]["distance"],
        )
    )
    shown = visible[:MAX_NODES]
    dropped = visible[MAX_NODES:]
    truncated = sum(
        cluster_nodes[r]["cluster"]["count"] if kind == "cluster" else 1 for kind, r in dropped
    )
    # items the walk found but did not load, unless a cluster counts them already
    truncated += len(g.skipped) - absorbed
    shown_refs = {r for _k, r in shown}

    nodes: list[dict[str, Any]] = []
    for kind, r in shown:
        if kind == "cluster":
            nodes.append(cluster_nodes[r])
        else:
            nodes.append(_node_out(r, infos[r], g.distance[r], g.side[r]))

    # edges: members point to their cluster; edges inside a cluster and to hidden items go
    links = [
        lk
        for lk in g.links.values()
        if Ref(lk.src_type, lk.src_id) not in hidden and Ref(lk.dst_type, lk.dst_id) not in hidden
    ]
    confirmed = confirmed_ids(db, links)
    agents = link_agents(db, links)
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    counts: Counter[tuple[str, str, str]] = Counter()
    for lk in links:
        a = member_of.get(Ref(lk.src_type, lk.src_id), Ref(lk.src_type, lk.src_id))
        b = member_of.get(Ref(lk.dst_type, lk.dst_id), Ref(lk.dst_type, lk.dst_id))
        if a == b or a not in shown_refs or b not in shown_refs:
            continue
        e = edge_out(
            lk,
            outcomes,
            confirmed,
            agents,
            focus.id if mode == "for_against" and focus.type == "finding" else None,
        )
        e["src"], e["dst"] = f"{a.type}:{a.id}", f"{b.type}:{b.id}"
        key = (e["src"], e["dst"], lk.rel)
        counts[key] += 1
        if key not in merged:
            merged[key] = e
            continue
        m = merged[key]
        if m["stance"] != e["stance"]:
            m["stance"] = None
        m["stance_explicit"] = m["stance_explicit"] or e["stance_explicit"]
        m["confirmed"] = m["confirmed"] and e["confirmed"]
        if m["agent"] != e["agent"]:
            m["agent"] = m["agent"] or e["agent"]
    edges = []
    for key, e in merged.items():
        if counts[key] > 1:
            # one edge for several links (into a cluster): the cluster box says how many
            e["id"] = f"{key[0]}>{key[2]}>{key[1]}"
            base = STANCE_LABEL.get(e["stance"] or "", None) if key[2] == "evidence" else None
            e["label"] = base or e["label"]
        edges.append(e)

    health: str | None = None
    if mode == "up":
        health = trace_health(db, project, focus, g, infos, cache)
    elif mode == "down":
        health = down_health(focus, focus_row, g, infos)
    elif mode == "for_against" and focus_type in TESTED_TYPES:
        health = tested_health(db, project, focus, cache)
    return {
        "focus": _node_out(focus, infos[focus], 0, "center"),
        "mode": mode,
        "default_mode": dmode,
        "modes": modes,
        "nodes": nodes,
        "edges": edges,
        "truncated": truncated,
        "health": health,
    }


# --------------------------------------------------------------------------- health


def tested_health(
    db: Session, project: Project, focus: Ref, cache: dict[str, Any] | None = None
) -> str | None:
    """The For and against line of an idea or question: the same words as the badge on list
    rows (cairn.for_against), plus how many of those results are suspect."""
    from cairn import for_against

    vis = (db.info.get("cairn_visibility") or {}).get(project.id)
    visible = vis.allows if vis is not None and not vis.full else None
    fa = for_against.summaries(db, project, [(focus.type, focus.id)], visible).get(
        f"{focus.type}:{focus.id}"
    )
    if fa is None or not fa.line:
        return None
    refs = [Ref(*r.split(":", 1)) for r in fa.refs]
    n = len(suspect_map(db, project, refs, cache))
    if not n:
        return fa.line
    return fa.line + f" · {n} {'needs' if n == 1 else 'need'} a new check"


def _issue_focus_reason(db: Session, project: Project, issue: Any) -> str | None:
    """'Open data issue #1 on "Satellite snow maps"' for an open issue (None when it is closed)."""
    from cairn.suspect import OPEN_ISSUE_STATUSES, issue_reason

    if getattr(issue, "status", None) not in OPEN_ISSUE_STATUSES:
        return None
    first = _links_at(db, project.id, [Ref("issue", issue.id)], "src", ("affects",))
    if not first:
        return f"Open issue #{issue.number}"
    target = first[-1]  # the first thing it was reported on
    row = entities.get_entity(db, project.id, target.dst_type, target.dst_id)
    title = entities.entity_title(target.dst_type, row) if row is not None else None
    return issue_reason(issue.number, target.dst_type, title)


# what "What does this break?" counts first: the claims and the writing that rest on the data
DOWN_COUNTED = ("finding", "decision", "doc", "submission", "chapter")
DOWN_WORK = ("run", "step", "dataset", "pointer", "repo")


def _person(owner: str | None) -> str | None:
    """ "Lena" from "Lena Meier" or "claude-code (for Lena Meier)"."""
    if not owner:
        return None
    m = re.search(r"\(for ([^)]+)\)", owner)
    name = m.group(1) if m else owner
    return None if name == "someone" else name.split()[0]


def _join_parts(parts: list[str]) -> str:
    if len(parts) > HEALTH_PARTS:
        return ", ".join(parts[:HEALTH_PARTS]) + f" and {len(parts) - HEALTH_PARTS} more"
    return ", ".join(parts)


def down_health(focus: Ref, focus_row: Any, g: Gathered, infos: dict[Ref, NodeInfo]) -> str | None:
    """ "breaks 7 results (3 checked), 1 decision, 3 docs · owners: Lena, Marco" (down from an
    open issue), "used by ..." otherwise. Counts every item the walk reached (cluster members
    too). Runs and steps are named only when nothing else depends on the focus."""
    count: Counter[str] = Counter()
    checked = 0
    owners: list[str] = []
    for r, info in infos.items():
        if r == focus or r not in g.distance or info.ring == "dead":
            continue
        count[r.type] += 1
        if r.type == "finding" and (
            info.base_ring == "checked" or info.status in ("checked", "published")
        ):
            checked += 1  # checked before the problem: the check is what is at stake
        if r.type in DOWN_COUNTED:
            who = _person(info.owner)
            if who and who not in owners:
                owners.append(who)
    kinds = [t for t in DOWN_COUNTED if count[t]] or [t for t in DOWN_WORK if count[t]]
    if not kinds:
        return None
    parts = []
    for t in kinds:
        text = plural(t, count[t])
        if t == "finding" and checked:
            text += f" ({checked} checked)"
        parts.append(text)
    is_open_issue = focus.type == "issue" and getattr(focus_row, "status", None) in (
        "open",
        "confirmed",
    )
    verb = "breaks" if is_open_issue else "affected" if focus.type == "issue" else "used by"
    line = f"{verb} {_join_parts(parts)}"
    if len(g.skipped):
        line += f" (and {len(g.skipped)} more not loaded)"
    if owners and kinds[0] in DOWN_COUNTED:
        line += " · owners: " + ", ".join(owners[:3]) + (" and more" if len(owners) > 3 else "")
    return line


def suspect_causes(links: Iterable[Link], infos: dict[Ref, NodeInfo]) -> set[Ref]:
    """The suspect items of a trace where the problem starts: marked as the cause by the suspect
    rules, or with nothing suspect below them (what they rest on) inside the trace. Items that
    only inherit a problem are left out, so a line names the cause once."""
    rests: dict[Ref, list[Ref]] = defaultdict(list)
    for lk in links:
        if lk.rel != "affects":
            rests[Ref(lk.src_type, lk.src_id)].append(Ref(lk.dst_type, lk.dst_id))

    def suspect_below(start: Ref) -> bool:
        seen, todo = {start}, list(rests.get(start, []))
        while todo:
            r = todo.pop()
            if r in seen:
                continue
            seen.add(r)
            info = infos.get(r)
            if info is not None and info.ring == "suspect":
                return True
            todo.extend(rests.get(r, []))
        return False

    return {
        r
        for r, info in infos.items()
        if info.ring == "suspect" and (info.suspect_root or not suspect_below(r))
    }


def trace_health(
    db: Session,
    project: Project,
    focus: Ref,
    g: Gathered | None = None,
    infos: dict[Ref, NodeInfo] | None = None,
    cache: dict[str, Any] | None = None,
) -> str | None:
    """One line about what the item rests on: "rests on 1 unchecked run, 1 dataset with an
    open issue". None when nothing upstream is weak (or the item rests on nothing and that is
    normal for its type)."""
    if g is None:
        g = Gathered(focus)
        g.distance[focus] = 0
        _from_walk(g, walk(db, focus, "up", DEFAULT_DEPTH["up"], project.id), "up")
        infos = None
    ups = [r for r in g.distance if r != focus]
    if not ups:
        if focus.type == "finding":
            return "rests on nothing yet: no evidence linked"
        return None
    if infos is None or any(r not in infos for r in ups):
        infos = {**(infos or {}), **load_nodes(db, project, ups, cache)}
    bad: Counter[str] = Counter()
    order: list[str] = []

    def add(text: str) -> None:
        if text not in bad:
            order.append(text)
        bad[text] += 1

    causes = suspect_causes(g.links.values(), infos)
    # a cause inside the trace is named once; an item that only looks like a cause because the
    # trace stops above it adds nothing when the real cause is named already
    further = {
        (infos[r].suspect_reason or "").lower()
        for r in causes
        if r in infos and r != focus and infos[r].suspect_root
    }

    for r in sorted(ups, key=lambda r: (g.distance[r], r.type)):
        info = infos.get(r)
        if info is None:
            continue
        word = entities.type_word(r.type)
        ring, reason = info.ring, (info.suspect_reason or "").lower()
        if ring == "suspect" and r not in causes:
            # inherited: say what is weak about the item itself (a check that no longer holds)
            ring, reason = info.base_ring, (info.base_reason or "").lower()
        if ring == "dead":
            add(f"{info.status or 'retracted'} {word}")
        elif ring == "suspect":
            # an open issue, not a stale check whose reason is "data issue"
            is_issue = _OPEN_ISSUE.search(reason) is not None
            if is_issue and not info.suspect_root:
                # the issue is on something further up than this trace goes: name the cause,
                # not this item (which has no issue of its own)
                if reason not in further:
                    further.add(reason)
                    add("open issue further up")
            elif is_issue:
                add(f"{word} with an open issue")
            else:
                add(f"{word} that {RECHECK}")
        elif ring == "draft" and r.type in ("run", "finding"):
            add(f"unchecked {word}")
    # evidence an agent linked and no person confirmed (lineage links that agents log with
    # their steps are routine facts and are not counted)
    agent_links = [lk for lk in g.links.values() if lk.created_by_agent_id and lk.rel == "evidence"]
    if agent_links:
        unconfirmed = len(agent_links) - len(confirmed_ids(db, agent_links))
        for _ in range(unconfirmed):
            add("evidence link made by an agent, not confirmed")
    if not bad:
        return None
    parts = []
    for text in order:
        n = bad[text]
        if n == 1:
            parts.append(f"1 {text}")
        else:
            # "2 unchecked runs", "2 datasets with an open issue"
            words = text.split(" ")
            for i, w in enumerate(words):
                if w in _TYPE_WORDS:
                    words[i] = PLURALS.get(_TYPE_WORDS[w], w + "s")
                    break
            words = [("need" if w == "needs" else w) for w in words]
            if words[:3] == ["open", "issue", "further"]:
                words[1] = "issues"
            parts.append(f"{n} {' '.join(words)}")
    return "rests on " + _join_parts(parts)


_TYPE_WORDS = {entities.type_word(t): t for t in entities.REGISTRY} | {"link": "link"}
PLURALS.setdefault("link", "links")


# --------------------------------------------------------------------------- trace text


_OPEN_ISSUE = re.compile(r"open (?:data )?issue #(\d+)(.*)$", re.IGNORECASE)


def _annotation(info: NodeInfo, cause: bool) -> str:
    """ "[done, agent, not checked]" / "[OPEN issue:7 Target leak]" / "[needs a new check: data
    issue]" / "" for one item of a trace line. The suspect reason of an inherited problem is
    given only where the problem starts (`cause`); items that inherit it show their own state
    (a check that no longer holds is their own state: "needs a new check: <why>")."""
    t = info.ref.type
    ring, reason = (
        (info.ring, info.suspect_reason)
        if info.ring != "suspect" or cause
        else (info.base_ring, info.base_reason)
    )
    bits: list[str] = []
    if t in ("run", "finding", "decision"):
        # a status that says the same as the ring is written once ("checked", not twice); a
        # "checked" status whose check no longer holds is said by the ring words
        if info.status and not (info.status == "checked" and ring in ("checked", "suspect")):
            bits.append(info.status)
        if info.agent_made and ring in ("draft", "none"):
            bits.append("agent")
        if ring == "draft":
            bits.append("not checked")
        elif ring == "checked":
            bits.append("checked")
    elif ring == "dead" and info.status:
        bits.append(info.status)
    if ring == "suspect":
        m = _OPEN_ISSUE.search(reason or "")
        if m:
            bits.append(f"OPEN issue:{m.group(1)}{m.group(2)}")
        else:
            bits.append(_recheck_words(reason))
    return f" [{', '.join(bits)}]" if bits else ""


def _recheck_words(reason: str | None) -> str:
    """ "needs a new check: data issue" (the words of the trust chip and the panel)."""
    text = (reason or "").strip()
    return f"{RECHECK}: {text[0].lower()}{text[1:]}" if text else RECHECK


MAX_TRACE_LINES = 40


SEE_ABOVE = object()  # path marker: the rest of the chain from here is on an earlier line


@dataclass(frozen=True)
class Fold:
    """CLUSTER_MIN+ items of one type that one item rests on (or that rest on it), written as
    one item of a trace line: "48 runs (48 done; 3 with open issue #4)", like the panel."""

    type: str
    members: tuple[Ref, ...]


def _fold(kids: list[Ref]) -> list[Any]:
    """Siblings of one type from CLUSTER_MIN on become one Fold (at the place of the first)."""
    by_type: dict[str, list[Ref]] = defaultdict(list)
    for r in kids:
        by_type[r.type].append(r)
    out: list[Any] = []
    folded: set[str] = set()
    for r in kids:
        group = by_type[r.type]
        if len(group) < CLUSTER_MIN:
            out.append(r)
        elif r.type not in folded:
            folded.add(r.type)
            out.append(Fold(r.type, tuple(group)))
    return out


def _paths(
    w: Walk, infos: dict[Ref, NodeInfo], limit: int
) -> tuple[list[list[Any]], dict[tuple[Fold, Ref], int]]:
    """Paths from the start over the walk's links, depth first (an item can rest on several
    things, and several items on one). CLUSTER_MIN+ siblings of one type are one Fold; what the
    members rest on follows the Fold, with how many members lead there when not all do. The
    chain behind an item is written once: when an item comes again, the path stops there with
    SEE_ABOVE. At most `limit` paths. Returns (paths, {(fold, item): members that lead to it})."""
    nxt: dict[Ref, list[Ref]] = defaultdict(list)
    for lk in w.links:
        a, b = Ref(lk.src_type, lk.src_id), Ref(lk.dst_type, lk.dst_id)
        here, there = (a, b) if w.direction == "up" or lk.rel == "affects" else (b, a)
        if there in infos and there != w.start and there not in nxt[here]:
            nxt[here].append(there)

    def order(r: Ref) -> tuple[int, str]:
        return (w.depth.get(r, 99), infos[r].title)

    for k in nxt:
        nxt[k].sort(key=order)
    share: dict[tuple[Fold, Ref], int] = {}

    def children(node: Any, on_path: set[Ref]) -> list[Any]:
        if isinstance(node, Fold):
            count: Counter[Ref] = Counter()
            for m in node.members:
                for r in nxt.get(m, []):
                    if r not in on_path:
                        count[r] += 1
            kids = sorted(count, key=order)
            for r in kids:
                if count[r] < len(node.members):
                    share[(node, r)] = count[r]
        else:
            kids = [r for r in nxt.get(node, []) if r not in on_path]
        return _fold(kids)

    out: list[list[Any]] = []
    expanded: set[Any] = set()
    stack: list[list[Any]] = [[w.start]]
    while stack and len(out) < limit:
        path = stack.pop()
        tail = path[-1]
        on_path = {r for n in path for r in (n.members if isinstance(n, Fold) else (n,))}
        more = children(tail, on_path)
        if more and tail in expanded:
            out.append([*path, SEE_ABOVE])
            continue
        if not more or len(path) > MAX_TRACE_DEPTH:
            if len(path) > 1:
                out.append(path)
            continue
        expanded.add(tail)
        if isinstance(tail, Fold):
            expanded.update(tail.members)
        for r in reversed(more):
            stack.append([*path, r])
    return out, share


def _fold_summary(db: Session, project: Project, fold: Fold, infos: dict[Ref, NodeInfo]) -> str:
    """ "48 runs (46 done, 2 failed; 3 with open issue #4; 45 need a new check: data issue;
    best rmse 0.81 (lr-07))": the statuses, the problems (as the panel says them) and, for
    runs, the best value of their shared metric."""
    members = [infos[r] for r in fold.members if r in infos]
    parts: list[str] = []
    statuses = Counter(i.status for i in members if i.status)
    if statuses:
        parts.append(", ".join(f"{n} {s}" for s, n in statuses.most_common()))
    problems: Counter[str] = Counter()
    for i in members:
        if i.ring == "suspect":
            m = _OPEN_ISSUE.search(i.suspect_reason or "")
            if m:
                problems[f"with open issue #{m.group(1)}"] += 1
            else:
                problems[_recheck_words(i.suspect_reason)] += 1
        elif i.ring == "draft" and fold.type in ("run", "finding"):
            problems["not checked"] += 1
        elif i.ring == "checked" and "checked" not in statuses:
            problems["checked"] += 1
    for text, n in problems.most_common():
        if n > 1 and text.startswith(RECHECK):
            text = "need" + text[len("needs") :]
        parts.append(f"{n} {text}")
    if fold.type == "run":
        from cairn.models.log import Run

        try:
            rows = [
                SimpleNamespace(id=rid, name=name, metrics=metrics)
                for rid, name, metrics in db.execute(
                    select(Run.id, Run.name, Run.metrics).where(
                        Run.project_id == project.id, Run.id.in_([r.id for r in fold.members])
                    )
                )
            ]
            best = _best_metric(rows)
        except Exception:  # noqa: BLE001 - a summary; never break the trace
            best = None
        if best:
            parts.append(f"best {best}")
    head = plural(fold.type, len(fold.members))
    return f"{head} ({'; '.join(parts)})" if parts else head


def trace_report(
    db: Session,
    project: Project,
    entity_type: str,
    row: Any,
    direction: str = "up",
    depth: int = 4,
    max_nodes: int | None = None,
) -> dict[str, Any]:
    """The trace as text for agents and the CLI: one line per path from the item to the end of
    the chain, each item as type:key with its status, e.g.
    `finding:<id> <- run:tabpfn-v2 [done, agent, not checked] <- dataset:energy [OPEN issue:7 ...]`.
    CLUSTER_MIN+ sibling items of one type are one item of the line, as in the panel:
    `finding:<id> <- 48 runs (48 done; 3 with open issue #4) <- dataset:features`.
    Also {items} (one per item: ref, title, url, depth, via, path) and the health line."""
    start = Ref(entity_type, row.id)
    depth = max(1, min(int(depth), MAX_TRACE_DEPTH))
    w = (
        walk(db, start, direction, depth, project.id, max_nodes=max_nodes)
        if max_nodes
        else walk(db, start, direction, depth, project.id)
    )
    cache: dict[str, Any] = {}
    infos = load_nodes(db, project, list(w.depth), cache)
    if start not in infos:
        infos[start] = NodeInfo(
            start,
            entities.entity_title(entity_type, row),
            "",
            None,
            "none",
            None,
            None,
            None,
            False,
            _human_key(entity_type, row),
        )
    arrow = " <- " if direction == "up" else " -> "
    causes = suspect_causes(w.links, infos)
    paths, share = _paths(w, infos, MAX_TRACE_LINES + 1)
    fold_text: dict[Fold, str] = {}

    def label(node: Any, prev: Any) -> str:
        if isinstance(node, Fold):
            if node not in fold_text:
                fold_text[node] = _fold_summary(db, project, node, infos)
            return fold_text[node]
        info = infos[node]
        text = f"{node.type}:{info.key}{_annotation(info, node in causes)}"
        if isinstance(prev, Fold) and (prev, node) in share:
            n, many = share[(prev, node)], plural(prev.type, len(prev.members))
            text += (
                f" ({n} of the {many} rest on it)"
                if direction == "up"
                else f" (rests on {n} of the {many})"
            )
        return text

    def line(path: list[Any]) -> str:
        nodes = [n for n in path if n is not SEE_ABOVE]
        return arrow.join(label(n, nodes[i - 1] if i else None) for i, n in enumerate(nodes)) + (
            " (see above)" if path[-1] is SEE_ABOVE else ""
        )

    lines = [line(path) for path in paths]
    if len(lines) > MAX_TRACE_LINES:
        lines = lines[:MAX_TRACE_LINES] + ["... and more paths (trace with a smaller depth)"]
    if not lines:
        lines.append(
            label(start, None)
            + (" rests on nothing linked yet" if direction == "up" else ": nothing depends on it")
        )
    items = []
    for r, d in sorted(
        w.depth.items(), key=lambda kv: (kv[1], infos.get(kv[0]) and infos[kv[0]].title or "")
    ):
        if r == start or r not in infos:
            continue
        info = infos[r]
        items.append(
            {
                "ref": f"{r.type}:{info.key}",
                "type": r.type,
                "id": r.id,
                "title": info.title,
                "url": info.url,
                "status": info.status,
                "ring": info.ring,
                "suspect_reason": info.suspect_reason,
                "depth": d,
                "via": w.parent[r][1].rel,
                "path": [{"type": p.type, "id": p.id} for p in w.path(r)],
            }
        )
    health = None
    if direction == "up" and entity_type in UP_TYPES:
        g = Gathered(start)
        g.distance[start] = 0
        _from_walk(g, w, "up")
        health = trace_health(db, project, start, g, infos, cache)
    return {
        "source": {
            "ref": f"{entity_type}:{infos[start].key}",
            "type": entity_type,
            "id": row.id,
            "title": infos[start].title,
            "url": infos[start].url,
        },
        "direction": direction,
        "depth": depth,
        "lines": lines,
        "items": items,
        "total": len(items),
        "truncated": w.truncated,
        "health": health,
    }


def health_line(db: Session, project: Project, entity_type: str, row: Any) -> str | None:
    """The one-line health of an item for get_entity and pages (None when nothing to say): the
    evidence tally of an idea or question, else what is weak in what the item rests on."""
    if entity_type in TESTED_TYPES:
        return connections(db, project, entity_type, row, "for_against", 1)["health"]
    if entity_type in UP_TYPES:
        return trace_health(db, project, Ref(entity_type, row.id))
    return None


__all__ = [
    "LINEAGE_RELS",
    "MODES",
    "connections",
    "default_mode",
    "effective_stance",
    "health_line",
    "modes_for",
    "suspect_map",
    "trace_health",
    "trace_report",
]
