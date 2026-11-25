"""Connections: MCP tools to follow how things rest on each other (rules in cairn.connections).

Tools:
- trace(project, ref, direction="up"|"down", depth=4): one text line per path, with the status
  of each item. "up" = what the item rests on ("How did we get here? Can I trust it?"),
  "down" = what rests on it ("What must we re-check?"). `impact` is the same as
  trace(direction="down").
- set_stance(project, stance, link=... | src=..., dst=...): say whether a result supports,
  opposes or only informs an idea (or any evidence link). "auto" goes back to the stance from
  the result's outcome.
"""

from __future__ import annotations

from typing import Any, Literal

from sqlalchemy import select

from cairn import entities
from cairn.connections import edge_out, link_agents, outcomes_of, trace_report
from cairn.links import LinkError, Ref, confirmed_ids
from cairn.links import set_stance as set_link_stance
from cairn.mcp_server import _resolve
from cairn.mcp_tools import Actor, Session, ToolFailed, project_for, tool
from cairn.models.core import Link
from cairn.permissions import visibility_for

# set_stance: a log-only token may set the stance of links its own agent made (checked below)
LOG_TOOLS = frozenset({"set_stance"})
IDEMPOTENT_TOOLS = frozenset({"set_stance"})

GUIDE = """\
### Connections (how things rest on each other)

- `trace(project, ref, direction="up")`: what a result, decision, doc or run rests on, one line
  per path with the status of each item, e.g.
  `finding:<id> <- run:tabpfn-v2 [done, agent, not checked] <- dataset:energy [OPEN issue:7 ...]`.
  The answer also has `health` ("rests on 1 unchecked run, 1 dataset with an open issue").
  Use it before you build on a result or cite it.
- `trace(project, ref, direction="down")`: what depends on a dataset, step, run or issue (what
  must be re-checked). `impact(project, ref)` is the same.
- `get_entity` returns the same `health` line.
- A result linked as evidence to an idea or question *tests* it: by default it supports the idea
  when its outcome is positive, opposes it when negative, informs when inconclusive.
  `set_stance(project, stance, src="finding:<id>", dst="idea:4")` says it explicitly
  (supports | opposes | informs | auto). Links you make stay marked as agent-made until a person
  confirms them.
"""


def _log_only(actor: Actor) -> bool:
    scopes = set(getattr(actor.token, "scopes", None) or actor.scopes)
    return "log" in scopes and "write" not in scopes


@tool(write=False, title="Trace")
def trace(
    db: Session,
    actor: Actor,
    project: str,
    ref: str,
    direction: Literal["up", "down"] = "up",
    depth: int = 4,
) -> dict[str, Any]:
    """Follow the links of one item. direction="up": what it rests on (the runs, steps, data and
    papers behind a result or decision: "How did we get here? Can I trust it?").
    direction="down": what rests on it (for a dataset, step, run or issue: "What must we
    re-check?"). Returns `lines` (one text line per path, each item as type:key with its status:
    "done, agent, not checked", "OPEN issue:7 ...", "needs a new check: <why>"; 5 or more items of
    one type side by side are one item, e.g. "48 runs (3 with open issue #4)"), `items` (one per
    item) and `health` (one line about what is weak in what it rests on, or null).

    Args:
        project: the project slug.
        ref: the item, e.g. "result:<id>", "decision:3", "dataset:<slug>", "issue:7".
        direction: "up" (what it rests on) or "down" (what depends on it).
        depth: how many links to follow (1-20, default 4).
    """
    p = project_for(db, actor, project)
    t, row = _resolve(db, p, ref)
    visibility_for(db, p, actor)  # guests: only what they may see
    out = trace_report(db, p, t, row, direction, max(1, min(int(depth), 20)))
    from cairn.mcp_server import _abs

    out["source"]["url"] = _abs(out["source"]["url"])
    for item in out["items"]:
        item["url"] = _abs(item["url"])
    return out


def _find_link(db: Session, p: Any, link: str | None, src: str | None, dst: str | None) -> Link:
    if link:
        row = db.scalar(select(Link).where(Link.id == link, Link.project_id == p.id))
        if row is None:
            raise ToolFailed(f"No link {link!r} in project {p.slug}.")
        return row
    if not (src and dst):
        raise ToolFailed('Give the link id (link=...), or src and dst ("finding:<id>", "idea:4").')
    st, srow = _resolve(db, p, src)
    dt, drow = _resolve(db, p, dst)
    for a, b in (((st, srow.id), (dt, drow.id)), ((dt, drow.id), (st, srow.id))):
        row = db.scalar(
            select(Link).where(
                Link.project_id == p.id,
                Link.src_type == a[0],
                Link.src_id == a[1],
                Link.rel == "evidence",
                Link.dst_type == b[0],
                Link.dst_id == b[1],
            )
        )
        if row is not None:
            return row
    raise ToolFailed(
        f"There is no evidence link between {src} and {dst}. Add one first with "
        f'add_link(src="{src}", rel="evidence", dst="{dst}").'
    )


@tool(write=True, title="Set the stance of evidence")
def set_stance(
    db: Session,
    actor: Actor,
    project: str,
    stance: Literal["supports", "opposes", "informs", "auto"],
    link: str | None = None,
    src: str | None = None,
    dst: str | None = None,
) -> dict[str, Any]:
    """Say how a piece of evidence bears on what it is linked to: it supports, opposes
    (contradicts) or only informs it. Without a stance, a result that tests an idea supports it
    when its outcome is positive, opposes it when negative and informs when inconclusive;
    "auto" goes back to that.

    Args:
        project: the project slug.
        stance: supports | opposes | informs | auto.
        link: the id of the evidence link (from get_entity or trace), or:
        src, dst: the two ends, e.g. src="result:<id>", dst="idea:4" (either order).
    """
    p = project_for(db, actor, project, "editor")
    row = _find_link(db, p, link, src, dst)
    if _log_only(actor) and row.created_by_agent_id != actor.agent_id:
        raise ToolFailed(
            "This token can only log work: you can set the stance of links you made. Ask your "
            "person to change this one, or to give you a token with full access."
        )
    try:
        changed = set_link_stance(db, p.id, actor, row, None if stance == "auto" else stance)
    except LinkError as e:
        raise ToolFailed(str(e)) from e
    ends = [(row.src_type, row.src_id), (row.dst_type, row.dst_id)]
    outcomes = outcomes_of(db, [i for t, i in ends if t == "finding"])
    e = edge_out(row, outcomes, confirmed_ids(db, [row]), link_agents(db, [row]))
    infos = entities.resolve_many(db, p, ends)

    def title(t: str, i: str) -> str:
        info = infos.get((t, i))
        return info.title if info else f"{t}:{i}"

    return {
        "id": row.id,
        "src": str(Ref(row.src_type, row.src_id)),
        "src_title": title(row.src_type, row.src_id),
        "rel": row.rel,
        "dst": str(Ref(row.dst_type, row.dst_id)),
        "dst_title": title(row.dst_type, row.dst_id),
        "stance": e["stance"],
        "stance_explicit": e["stance_explicit"],
        "label": e["label"],
        "changed": changed,
    }
