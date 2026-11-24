"""MCP tools of the pro round, lane 3 (Home, Inbox, Doing now, record health).

Tools: whats_missing, doing_now, waiting_for_you. The same data as the web Home
("Doing now", "Waiting for you", the "Missing: …" line under item titles), so an agent sees
what a person sees (principle 4). All three only read.

Agent state on tasks is set with update_task(state=...) (mcp_server), which calls
cairn.api.home.set_task_agent_state.
"""

from __future__ import annotations

from typing import Any

from cairn.mcp_tools import Actor, Session, ToolFailed, absolute_url, iso, project_for, tool

SECTION = "home"


def _who(actor: dict[str, Any] | None) -> str:
    actor = actor or {}
    user = (actor.get("user") or {}).get("name")
    agent = (actor.get("agent") or {}).get("name")
    if agent and user:
        return f"{agent} (for {user})"
    return agent or user or "someone"


@tool(write=False, title="What is missing")
def whats_missing(
    db: Session, actor: Actor, project: str, ref: str = "", limit: int = 20
) -> dict[str, Any]:
    """What is missing in the record (built-in rules, no settings): a result without a linked
    run or on data with an open issue, a run without commit / environment / exit code, a
    dataset without license or location, a decision without alternatives, meeting action items
    that are not tasks yet. Each gap says how to fix it. Fill gaps of your own work; ask your
    person before you change other people's items.

    Args:
        project: the project slug.
        ref: one item ("dataset:<slug>", "result:<id>", "run:<id>", "decision:<n>",
            "meeting:<id>"); empty = the whole project (newest items first).
        limit: how many items for the whole project (1-100).
    """
    from fastapi import HTTPException

    from cairn.api.home import get_missing

    p = project_for(db, actor, project, "viewer", section=SECTION)
    try:
        out = get_missing(p.slug, ref or None, max(1, min(int(limit), 100)), actor, db)
    except HTTPException as e:
        raise ToolFailed(str(e.detail)) from None

    def item(h: Any) -> dict[str, Any]:
        return {
            "ref": h.ref,
            "title": h.title,
            "url": absolute_url(h.url),
            "missing": [
                {
                    "key": g.key,
                    "what": g.label,
                    "how_to_fix": g.hint,
                    "fix_url": absolute_url(g.fix),
                }
                for g in h.gaps
            ],
        }

    if ref:
        return {**item(out), "ok": not out.gaps}
    return {
        "items_with_gaps": out.total,
        "counts": out.counts,
        "items": [item(h) for h in out.items],
        "ok": out.total == 0,
    }


@tool(write=False, title="Doing now")
def doing_now(db: Session, actor: Actor, project: str) -> dict[str, Any]:
    """What people and agents work on right now: open steps, running runs, agents active in
    the last 30 minutes, and tasks in Doing (with the agent state of tasks an agent works on:
    working, waiting for a person, done, failed, or quiet: no update for 2 days). Use it
    before you start, so two agents do not do the same work.

    Args:
        project: the project slug.
    """
    from cairn.api.home import doing_now as build

    p = project_for(db, actor, project, "viewer", section=SECTION)
    out = build(db, p, actor)
    return {
        "items": [
            {
                "kind": r.kind,
                "who": _who(r.who),
                "what": r.what,
                "since": iso(r.since),
                "state": r.state,
                **({"state_label": r.state_label} if r.state_label else {}),
                "url": absolute_url(r.url),
            }
            for r in out.items
        ],
        "total": out.total,
    }


@tool(write=False, title="Waiting for your person")
def waiting_for_you(db: Session, actor: Actor, project: str) -> dict[str, Any]:
    """Proposals that wait for your person to accept or decline: proposed decisions, suggested
    edits on their text, suggested papers, draft results of their agents, drafted rebuttal
    answers and GitHub issue drafts. Agents cannot accept; tell your person what waits and why.

    Args:
        project: the project slug.
    """
    from cairn.permissions import project_role, visibility_for
    from cairn.waiting import waiting_for

    p = project_for(db, actor, project, "viewer", section=SECTION)
    vis = visibility_for(db, p, actor)
    items = waiting_for(
        db, p, actor, project_role(db, p, actor), visible=None if vis.full else vis.allows
    )
    return {
        "items": [
            {
                "kind": i.kind_label,
                "ref": i.ref,
                "title": i.title,
                "line": i.line,
                "by": _who(i.by),
                "at": iso(i.at),
                "url": absolute_url(i.url),
            }
            for i in items[:30]
        ],
        "total": len(items),
        "hint": "Only a person can accept these. Point your person to Home › For you.",
    }


def register(mcp: Any) -> None:
    """No resources or prompts."""
