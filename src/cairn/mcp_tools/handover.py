"""MCP tool of release 0.2.0 (lane B): `handover`, read only.

The open work of one member (tasks, data issues, ideas, running steps, datasets, unchecked
results, agent tokens): what someone must take over before that person leaves. The handover
itself is a person's action (web: Settings › Members and sharing › Remove or Leave; CLI:
`cairn handover <person> --to <person>`), never an agent's. Rules: cairn/handover.py.
"""

from __future__ import annotations

from typing import Any

from cairn.mcp_tools import Actor, Session, ToolFailed, absolute_url, project_for, tool


@tool(write=False, title="Open work of a member")
def handover(db: Session, actor: Actor, project: str, person: str = "me") -> dict[str, Any]:
    """List the open work of one member that someone must take over before they leave: open
    tasks, data issues and ideas they own, their running steps, the datasets they added, their
    results that nobody checked yet, and their agent tokens for this project. Read only: a
    person hands the work over in the web app (Members and sharing) or with
    `cairn handover <person> --to <person>`; agents cannot.

    Args:
        project: the project slug.
        person: the member's handle, email or user id; "me" for your own person.
    """
    from cairn import handover as ho
    from cairn.permissions import project_role

    p = project_for(db, actor, project, "viewer", section="project")
    if project_role(db, p, actor) in (None, "guest"):
        raise ToolFailed("Only project members can see this.")
    key = actor.user_id if person.strip().lower() in ("", "me") else person
    m = ho.find_member(db, p, key or "")
    if m is None:
        raise ToolFailed(f"{person} is not a member of this project.")
    # token names only for the person themselves (an agent of that person) and owners
    names = actor.user_id == m.user_id or project_role(db, p, actor) == "owner"
    work = ho.open_work(db, p, m.user_id, with_tokens=names)
    return {
        "person": {"id": m.user_id, "name": m.user.name, "handle": m.handle},
        "total": work.total,
        "summary": work.summary(),
        "counts": work.counts,
        "text": ho.as_text(work),
        "items": [
            {**i.as_dict(), "url": absolute_url(i.url) if i.url else ""}
            for k in ho.KINDS
            for i in work.items.get(k, [])[:50]
        ],
        "how_to_hand_over": (
            "A person hands this over: Settings › Members and sharing › Remove (or Leave), or "
            f"`cairn handover {m.handle or m.user_id} --to <person>`."
        ),
    }
