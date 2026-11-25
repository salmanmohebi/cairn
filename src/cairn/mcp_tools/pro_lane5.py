"""MCP tools of the pro round, lane 5: agent sessions (D6) and the AI-use statement.

Tools: wrap_up_session (log), check_my_session, list_sessions, get_session, draft_ai_statement.
A person marks a session reviewed in the web app (Agents page); agents cannot.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from cairn import agent_sessions as sessions
from cairn.db import utcnow
from cairn.events import record_event
from cairn.mcp_tools import Actor, Session, ToolFailed, absolute_url, iso, project_for, tool

LOG_TOOLS = {"wrap_up_session"}
GUIDE = (
    "- Sessions: everything you write between `briefing` and `wrap_up_session(note)` is one "
    "session that people review on the Agents page (`list_sessions`, `get_session`). Send the "
    "header `X-Cairn-Session: <id>` to name a session yourself, or call "
    "`briefing(project, session=<CAIRN_SESSION>)`.\n"
    "- `check_my_session`: what your session leaves open (running steps, stale runs, no "
    "wrap-up, results without evidence ...), each with the call that fixes it. "
    "`wrap_up_session(note, done, open, check, next, for_agent)`: the next agent of your "
    "person sees next/open/check in its briefing (`handoff`).\n"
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


def _refuse_ambiguous(db: Session, p: Any, actor: Actor) -> None:
    """No session key named, and two windows of this agent are bound and in use at once: ask
    for the key instead of using the other window's session."""
    hint = sessions.current_hint()
    if hint is not None and hint.key and not hint.key.startswith("cli-"):
        return
    if sessions.binding_ambiguous(p.id, actor.agent_id, actor.user_id, db):
        raise ToolFailed(
            "Two windows of this agent are open at the same time. "
            "Pass session=<your CAIRN_SESSION> so the right session is used."
        )


def _find_session(db: Session, p: Any, actor: Actor, session: str | None) -> Any:
    """The actor's session by id or key (None: the current one). Only the actor's own."""
    key = (session or "").strip()
    sess = None
    if key:
        sess = sessions.get_session(db, p.id, key)
        if sess is None:
            sess = sessions.current_session(db, p.id, actor, key)
        if sess is None:
            raise ToolFailed(
                f"No session {key!r} of yours in this project. Use list_sessions."
                + sessions.why_no_session(db, p.id, actor, key)
            )
    else:
        _refuse_ambiguous(db, p, actor)
        sess = sessions.current_session(db, p.id, actor)
    if sess is not None and (
        sess.user_id != actor.user_id or (sess.agent_id or None) != (actor.agent_id or None)
    ):
        raise ToolFailed("That session is not yours.")
    return sess


def _current_for_wrap_up(db: Session, p: Any, actor: Actor) -> Any:
    """No session named: the agent's current session, the same one `check_my_session` and
    `cairn agent check` report. `cairn wrap-up` in a shell without CAIRN_SESSION (Codex, a
    person by hand) sends only a `cli-` process key, which names no window; without this the
    note went to a new, empty session. None: let the write find its session as before."""
    if actor.agent_id is None:
        return None
    hint = sessions.current_hint()
    if hint is not None and hint.key and not hint.key.startswith("cli-"):
        return None  # the client named its session (header): the write goes there
    _refuse_ambiguous(db, p, actor)
    sess = sessions.current_session(db, p.id, actor)
    if sess is None:
        return None
    bound = sessions.bound_key(p.id, actor.agent_id, actor.user_id, db=db)
    if bound and sess.client_key == bound:
        return sess
    last = sessions._aware(sess.last_at)  # noqa: SLF001 - same package
    if last is not None and utcnow() - last < sessions.SESSION_GAP:
        return sess
    return None


def wrap_up(
    db: Session,
    actor: Actor,
    p: Any,
    note: str,
    *,
    done: Any = None,
    open: Any = None,  # noqa: A002 - field name of the contract
    check: Any = None,
    next: Any = None,  # noqa: A002
    for_agent: str | None = None,
    auto: bool = False,
    session: str | None = None,
) -> dict[str, Any]:
    """The wrap-up behind `wrap_up_session` and `POST .../agent-sessions/current/wrap-up`.

    `auto=True` (the SessionEnd hook): write the automatic note from facts, only when the
    session has no note yet ("skipped" otherwise)."""
    if actor.user_id is None:
        raise ToolFailed("Sign in first.")
    if auto:
        sess = _find_session(db, p, actor, session)
        if sess is None:
            return {"session": None, "skipped": True, "why": "no session to wrap up"}
        if (sess.note or "").strip():
            return {
                "session": sess.id,
                "skipped": True,
                "why": "the session has a wrap-up note already",
                "url": _session_url(p.slug, sess.id),
            }
        ev = sessions.write_auto_wrap_up(db, p, sess, reason="session ended")
        return {
            "session": sess.id,
            "auto": True,
            "note": (ev.payload or {}).get("note") if ev is not None else None,
            "url": _session_url(p.slug, sess.id),
        }
    text = (note or "").strip()
    if not text:
        raise ToolFailed("Please give a short note: what you did, what is open, what to check.")
    target = _find_session(db, p, actor, session) if (session or "").strip() else None
    if target is None:
        target = _current_for_wrap_up(db, p, actor)
    payload = sessions.wrap_up_payload(
        text, done=done, open=open, check=check, next=next, for_agent=for_agent
    )
    with sessions.use_session(target.id if target is not None else None):
        ev = record_event(
            db,
            p.id,
            actor,
            "session.wrapped_up",
            "project",
            p.id,
            "Wrapped up a work session",
            payload,
        )
    sid = (ev.payload or {}).get("session")
    sess = sessions.get_session(db, p.id, sid) if sid else None
    out: dict[str, Any] = {"session": sid, "url": _session_url(p.slug, sid) if sid else None}
    if sess is not None:
        c = sessions.counts(sessions.session_events(db, p.id, sess))
        out["did"] = sessions.counts_text(c)
        still = [x for x in sessions.session_loose_ends(db, p, sess) if x["kind"] != "no_wrap_up"]
        out["still_open"] = still
    saved = {
        k: payload[k] for k in ("done", "open", "check", "next", "for_agent") if payload.get(k)
    }
    if saved:
        out["handoff"] = saved
    out["next"] = "A person reviews the session on the Agents page. Tell your person the link." + (
        " Close the items in still_open, or say why they stay open."
        if out.get("still_open")
        else ""
    )
    return out


@tool(write=True, title="Wrap up your work session")
def wrap_up_session(
    db: Session,
    actor: Actor,
    project: str,
    note: str,
    done: list[str] | None = None,
    open: list[str] | None = None,  # noqa: A002 - the name agents see
    check: list[str] | None = None,
    next: list[str] | None = None,  # noqa: A002
    for_agent: str | None = None,
    session: str | None = None,
) -> dict[str, Any]:
    """End your work session with a short wrap-up note: what you did, what is open, what a
    person should check. People see it on the session card (Agents page) when they review your
    work. Call it once at the end; call it again to replace the note. The answer lists what
    the session still leaves open (`still_open`, the same list as check_my_session). The next
    agent of your person (or `for_agent`) sees `next`, `open` and `check` in its briefing.

    Args:
        note: 2-6 sentences in Markdown: done, open, what to check (with refs like run:<id>).
        done: optional list: what you finished (short items, refs welcome).
        open: optional list: what is still open.
        check: optional list: what a person should check, as refs ("result:<id>", "run:<id>").
        next: optional list: what the next session should do first.
        for_agent: optional agent name: the handoff is for this agent (default: your person's
            next agent session).
        session: optional session id or key (CAIRN_SESSION) to wrap up; default your current one.
    """
    p = project_for(db, actor, project, "commenter", section="project")
    if actor.agent_id is None:
        raise ToolFailed("Only an agent has work sessions. People write a step or a comment.")
    out = wrap_up(
        db,
        actor,
        p,
        note,
        done=done,
        open=open,
        check=check,
        next=next,
        for_agent=for_agent,
        session=session,
    )
    return out


@tool(write=False, title="Check what your session left open")
def check_my_session(
    db: Session, actor: Actor, project: str, session: str | None = None
) -> dict[str, Any]:
    """What your work session leaves open: steps still running, runs you registered that are
    still "running" with no update for 15 min, a missing wrap-up note (these three block the
    end of a session), results without evidence or with a number that does not match their
    runs, proposed decisions without links, claimed tasks with no update, and issues that do
    not say what they affect. Each item has a ref, why and the call that fixes it. Call it
    before wrap_up_session.

    Args:
        session: optional session id or key (CAIRN_SESSION); default your current session.
    """
    p = project_for(db, actor, project, "viewer", section="project")
    sess = _find_session(db, p, actor, session)
    if sess is None:
        return {
            "session": None,
            "items": [],
            "blocking": 0,
            "note": "No session yet: your first write starts one.",
        }
    items = sessions.session_loose_ends(db, p, sess)
    return {
        "session": sess.id,
        "url": _session_url(p.slug, sess.id),
        "items": items,
        "blocking": sum(1 for x in items if x["blocking"]),
        "next": "Close the blocking items, then wrap_up_session(note, next=[...])."
        if items
        else "Nothing is left open.",
    }


def _no_guests(db: Session, p: Any, actor: Actor) -> None:
    """Guests never see agent work sessions (only what was shared with them)."""
    from cairn.permissions import project_role

    if project_role(db, p, actor) == "guest":
        raise ToolFailed("Guests cannot read agent work sessions of this project.")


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
    _no_guests(db, p, actor)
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
    _no_guests(db, p, actor)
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
