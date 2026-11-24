"""MCP tools of the pro round, lane 5: agent sessions (D6) and the AI-use statement.

Tools: wrap_up_session (log), list_sessions, get_session, draft_ai_statement.
A person marks a session reviewed in the web app (Agents page); agents cannot.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from cairn import agent_sessions as sessions
from cairn.events import record_event
from cairn.mcp_tools import Actor, Session, ToolFailed, absolute_url, iso, project_for, tool

LOG_TOOLS = {"wrap_up_session"}
GUIDE = (
    "- Sessions: everything you write between `briefing` and `wrap_up_session(note)` is one "
    "session that people review on the Agents page (`list_sessions`, `get_session`). Send the "
    "header `X-Cairn-Session: <id>` to name a session yourself.\n"
    "- `draft_ai_statement(submission?)`: a draft AI-use statement and CRediT contributions "
    "(Markdown + CITATION.cff) from the sessions and the log, for a person to edit."
)


def _session_url(slug: str, sid: str) -> str:
    return absolute_url(f"/p/{slug}/agents?session={sid}")


def _out(slug: str, s: dict[str, Any]) -> dict[str, Any]:
    out = {
        "id": s["id"],
        "who": s["who"],
        "started_at": iso(s["started_at"]),
        "ended_at": iso(s["last_at"]),
        "active": s["active"],
        "did": s.get("counts_text"),
        "last": s["last_summary"] or None,
        "wrap_up_note": s["note"] or None,
        "reviewed": bool(s["reviewed_at"]),
        "reviewed_by": s["reviewed_by"]["name"] if s["reviewed_by"] else None,
        "url": _session_url(slug, s["id"]),
    }
    return {k: v for k, v in out.items() if v is not None}


@tool(write=True, title="Wrap up your work session")
def wrap_up_session(db: Session, actor: Actor, project: str, note: str) -> dict[str, Any]:
    """End your work session with a short wrap-up note: what you did, what is open, what a
    person should check. People see it on the session card (Agents page) when they review your
    work. Call it once at the end; call it again to replace the note.

    Args:
        note: 2-6 sentences in Markdown: done, open, what to check (with refs like run:<id>).
    """
    p = project_for(db, actor, project, "commenter", section="project")
    text = (note or "").strip()
    if not text:
        raise ToolFailed("Please give a short note: what you did, what is open, what to check.")
    if actor.agent_id is None:
        raise ToolFailed("Only an agent has work sessions. People write a step or a comment.")
    ev = record_event(
        db,
        p.id,
        actor,
        "session.wrapped_up",
        "project",
        p.id,
        f"{actor.display} wrapped up a work session",
        {"note": text[:4000]},
    )
    sid = (ev.payload or {}).get("session")
    sess = sessions.get_session(db, p.id, sid) if sid else None
    out: dict[str, Any] = {"session": sid, "url": _session_url(p.slug, sid) if sid else None}
    if sess is not None:
        c = sessions.counts(sessions.session_events(db, p.id, sess))
        out["did"] = sessions.counts_text(c)
    out["next"] = "A person reviews the session on the Agents page. Tell your person the link."
    return out


@tool(write=False, title="List agent work sessions")
def list_sessions(
    db: Session,
    actor: Actor,
    project: str,
    active: bool = False,
    mine: bool = False,
    unreviewed: bool = False,
    limit: int = 10,
) -> dict[str, Any]:
    """Agent work sessions of the project, newest first: who (agent for person), when, what
    they did ("3 steps, 1 run, 1 result"), the wrap-up note and whether a person reviewed it.

    Args:
        active: only sessions with work in the last 30 minutes (what agents are doing now).
        mine: only your own sessions.
        unreviewed: only sessions no person has reviewed yet.
    """
    p = project_for(db, actor, project, "viewer", section="project")
    items, total = sessions.list_sessions(
        db,
        p.id,
        active=active or None,
        agent_id=actor.agent_id if mine else None,
        unreviewed=unreviewed or None,
        limit=max(1, min(int(limit or 10), 50)),
    )
    return {"total": total, "items": [_out(p.slug, s) for s in items]}


@tool(write=False, title="Get one agent work session")
def get_session(db: Session, actor: Actor, project: str, session: str) -> dict[str, Any]:
    """One agent work session: the items it made or changed (with refs), the wrap-up note,
    the review, and the files it changed.

    Args:
        session: the session id (from list_sessions or an item's "part of session").
    """
    p = project_for(db, actor, project, "viewer", section="project")
    sess = sessions.get_session(db, p.id, (session or "").strip())
    if sess is None:
        raise ToolFailed(f"No session {session!r} in this project. Use list_sessions.")
    events = sessions.session_events(db, p.id, sess)
    agents = sessions.agents_by_id(db, {sess.agent_id})
    people = sessions.people_names(db, {sess.user_id, sess.reviewed_by_user_id})
    s = sessions.summary_dict(sess, agents, people, sessions.counts(events))
    items = sessions.session_items(db, p, events)
    out = _out(p.slug, s)
    out["items"] = [
        {
            "ref": f"{i['type']}:{i['id']}",
            "title": i["title"],
            "did": ", ".join(i["did"]),
            "url": absolute_url(i["url"]),
        }
        for i in items[:50]
    ]
    try:
        diff = sessions.session_diff(p.slug, events, sess)
    except Exception:  # noqa: BLE001 - git trouble must not break the answer
        diff = {"available": False, "files": []}
    if diff.get("files"):
        out["files_changed"] = diff["files"][:30]
    return out


@tool(write=False, title="Draft an AI-use statement")
def draft_ai_statement(
    db: Session, actor: Actor, project: str, submission: str = ""
) -> dict[str, Any]:
    """Draft an AI-use statement and a contributions list (CRediT roles per person) for a paper,
    from the agent sessions and the project log, as Markdown and as a CITATION.cff. It is a draft:
    give it to your person to check and edit; never submit it yourself.

    Args:
        submission: optional submission (slug or id); its title is used.
    """
    p = project_for(db, actor, project, "viewer", section="project")
    title = None
    if (submission or "").strip():
        from cairn.api import submissions as sub_service

        try:
            sub = sub_service.get_submission_or_404(db, p, submission.strip())
        except HTTPException:
            raise ToolFailed(f"No submission {submission!r}. Use list_submissions.") from None
        title = sub.title
    out = sessions.ai_use_statement(db, p, title=title)
    out["note"] = "A draft from the log. Your person must check and edit it before use."
    return out


def register(mcp: Any) -> None:  # tools need nothing here
    pass
