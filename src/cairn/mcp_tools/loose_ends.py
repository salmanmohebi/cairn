"""MCP tools of the graph design, Phase 2 (lane B): loose ends for agents.

Tool: gaps(project). The same list as Home "Loose ends" (cairn.loose_ends), as short text with
refs, so an agent can offer to close one ("plan a run for idea:6"). It only reads; Ignore is a
team choice made in the web app (POST /loose-ends/ignore).

BRIEFING adds one line ("loose_ends") when there are some. This module is registered in
mcp_tools.MODULES (its name does not start with pro_).
"""

from __future__ import annotations

from typing import Any

from cairn.mcp_tools import Actor, Session, absolute_url, project_for, tool

SECTION = "home"


@tool(write=False, title="Loose ends")
def gaps(db: Session, actor: Actor, project: str, limit: int = 20) -> dict[str, Any]:
    """Loose ends in the project record that you could take (fixed rules, no settings): agent
    results nobody checked (7 days), results without evidence, results that rest on one run
    with no other seed, accepted decisions without evidence, ideas with no run or result after
    14 days, open questions after 14 days, finished runs linked to nothing (7 days), datasets no
    run used (14 days). Rows a person chose to ignore are left out. Each row has a ref and the
    next step. Ask your person before you act on other people's items.

    Args:
        project: the project slug.
        limit: how many rows in the text (1-100).
    """
    from cairn.loose_ends import as_text, loose_ends
    from cairn.record_health import visible_filter

    p = project_for(db, actor, project, "viewer", section=SECTION)
    out = loose_ends(db, p, visible_filter(db, p, actor))
    n = max(1, min(int(limit), 100))
    return {
        "text": as_text(out, n),
        "count": out.total,
        "ignored": out.ignored,
        "items": [
            {
                "ref": i.key,
                "id_ref": i.ref,
                "rule": i.rule,
                "title": i.title,
                "why": i.why,
                "next": i.action.label,
                "url": absolute_url(i.url),
                "age_days": i.age_days,
            }
            for i in out.items[:n]
        ],
    }


def BRIEFING(db: Session, actor: Actor, project: Any) -> dict[str, Any]:  # noqa: N802
    """One line for briefing: "3 loose ends you could take (...). Call gaps(project) ..."."""
    from cairn.loose_ends import briefing_line

    line = briefing_line(db, project, actor)
    return {"loose_ends": line} if line else {}
