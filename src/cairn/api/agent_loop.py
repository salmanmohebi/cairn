"""REST twins of the agent loop (functional plan items 5 and 6), for hooks and the CLI.

Routes (prefix /api; included by cairn.api.agents, so app.py needs no change):
  GET  /api/projects/{slug}/briefing?detail=short|concise|full|primer&format=json|text&session=&tools=
       the MCP `briefing` (same function, same auth and scopes). `detail=short` with
       `format=text` is at most 15 lines (what the SessionStart hook puts in the agent's context).
       `detail=primer` (0.2.0): only the newcomer primer, at most 20 lines (cairn.primer); it
       also takes the web login, for the "New here?" card on Home.
  POST /api/projects/{slug}/agent-sessions/current/wrap-up
       {note, done?, open?, check?, next?, for_agent?, auto?, session?}: `wrap_up_session`.
       `auto: true` writes the automatic note from facts, only when the session has none.
  GET  /api/projects/{slug}/agent-sessions/current/check?session=
       `check_my_session` for the caller: {session, items: [{kind, ref, why, fix, blocking}]}.
  GET  /api/projects/{slug}/agent-sessions/{sid}/check
       the same list for one session (people too: the "Left open" list on the session card).

The briefing, wrap-up and current/check routes need a Bearer token (an agent token, or a
personal token for the CLI): they run through `mcp_server.run_as_tool`, so a paused agent, a
"log" token, an expired token, the rate limit and a token limited to some projects behave
exactly like the MCP tools. The session key comes from `session=` or the header
`X-Cairn-Session` (what `cairn hook` sends as `claude-<session id>`). The header
`X-Cairn-Window` (the agent window's id, also sent by `cairn agent headers` to MCP) makes
`briefing(session=)` bind only that window's MCP calls, so two windows are two sessions.
"""

from __future__ import annotations

from typing import Any, Literal

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from cairn import agent_sessions as sessions
from cairn.auth import Actor, bearer_from_header, current_actor
from cairn.db import SessionLocal, get_db, write_gate
from cairn.permissions import project_role, require_project_role

router = APIRouter(tags=["agents"])

SHORT_MAX_LINES = 15


class WrapUpIn(BaseModel):
    note: str = Field("", max_length=4000)
    done: list[str] | None = None
    open: list[str] | None = None
    check: list[str] | None = None
    next: list[str] | None = None
    for_agent: str | None = Field(None, max_length=100)
    auto: bool = False
    session: str | None = Field(None, max_length=100)


class LooseEnd(BaseModel):
    kind: str
    ref: str
    why: str
    fix: str
    blocking: bool


class CheckOut(BaseModel):
    session: str | None = None
    url: str | None = None
    items: list[LooseEnd] = []
    blocking: int = 0
    next: str | None = None
    note: str | None = None


# --------------------------------------------------------------------------- helpers


def _status_for(message: str) -> int:
    m = message.lower()
    if "token" in m and any(w in m for w in ("missing", "invalid", "revoked", "expired")):
        return 401
    if "too many" in m or "rate limit" in m or "try again in" in m:
        return 429
    if any(w in m for w in ("paused", "can only log", "full access", "not yours", "only an agent")):
        return 403
    if any(w in m for w in ("no project", "unknown project", "not found", "no session")):
        return 404
    return 400


def _session_key(request: Request, given: str | None) -> str | None:
    key = (given or "").strip() or request.headers.get(sessions.HEADER) or ""
    key = key.strip()
    if not key or key.startswith("cli-"):  # a CLI process key names no window
        return None
    return sessions.clean_key(key)


async def _run(
    request: Request, tool_name: str, fn: Any, write: bool, tools: str | None = None, **params: Any
) -> dict[str, Any]:
    from cairn import mcp_server

    raw = bearer_from_header(request.headers.get("authorization"))
    if not raw:
        raise HTTPException(401, "Send the header 'Authorization: Bearer cairn_...'.")
    active = mcp_server.parse_toolsets(tools)
    unknown = mcp_server.unknown_toolsets(tools)
    window = request.headers.get(sessions.WINDOW_HEADER)

    def call() -> dict[str, Any]:
        token = mcp_server._ACTIVE_TOOLSETS.set(active)  # noqa: SLF001 - same module family
        unknown_token = mcp_server._UNKNOWN_TOOLSETS.set(unknown)  # noqa: SLF001
        try:
            with sessions.use_window(window):  # `cairn hook` sends its window id
                return mcp_server.run_as_tool(tool_name, raw, fn, write, **params)
        finally:
            mcp_server._UNKNOWN_TOOLSETS.reset(unknown_token)  # noqa: SLF001
            mcp_server._ACTIVE_TOOLSETS.reset(token)  # noqa: SLF001

    try:
        if write:
            async with write_gate():
                return await anyio.to_thread.run_sync(call)
        return await anyio.to_thread.run_sync(call)
    except mcp_server.CairnToolError as e:
        raise HTTPException(_status_for(str(e)), str(e)) from None


def _short(text: Any, n: int = 90) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


def _item(x: dict[str, Any]) -> str:
    extra = [str(x[k]) for k in ("status", "outcome", "severity") if x.get(k)]
    if x.get("stale"):
        extra.append("stale")
    tail = f" ({', '.join(extra)})" if extra else ""
    return f"{x.get('ref', '')} {_short(x.get('title') or x.get('summary') or x.get('what'))}{tail}"


def _join(items: list[Any], n: int = 3) -> str:
    shown = [str(i) for i in items[:n]]
    more = len(items) - len(shown)
    return "; ".join(shown) + (f"; and {more} more" if more > 0 else "")


def _short_primer(primer_lines: list[Any], room: int) -> list[str]:
    """The primer for the short (hook) briefing: a head line, then one line per part
    ("Key decisions: a; b"), in at most `room` lines (at least one: all parts on the head)."""
    parts: list[str] = []
    items: list[str] = []

    def close() -> None:
        if parts and items:
            parts[-1] += " " + "; ".join(items)
        items.clear()

    for raw in primer_lines:
        line = str(raw).strip()
        if not line:
            continue
        if line.startswith("- "):
            items.append(line[2:].strip())
            continue
        close()
        parts.append(line)
    close()
    parts = [_short(x, 400) for x in parts]
    if room - 1 >= len(parts):
        return ["New here? The project in short:", *(f"  {x}" for x in parts)]
    if room >= 2:  # the last line takes the parts that do not fit
        keep = parts[: room - 2]
        return [
            "New here? The project in short:",
            *(f"  {x}" for x in keep),
            "  " + _short(" | ".join(parts[len(keep) :]), 600),
        ]
    return ["New here? " + _short(" | ".join(parts), 1200)]


def briefing_text(out: dict[str, Any], *, short: bool) -> str:
    """The briefing as plain lines. `short`: at most 15 lines (open steps, your tasks, To
    approve, data issues, the handoff, failed runs, the tools line, how to end)."""
    p = out.get("project") or {}
    lines: list[str] = [
        f"Cairn briefing for {p.get('name', '')} ({p.get('slug', '')}), you are {out.get('you', '')}; "
        f"access: {out.get('access', '')}."
    ]
    if out.get("safety"):
        lines.append("Safety: " + _short(str(out["safety"]), 300))
    if out.get("warning"):
        lines.append("Warning: " + _short(str(out["warning"]), 300))
    if out.get("session_key"):
        lines.append(f"Your Cairn session: {out['session_key']}.")
    steps = out.get("your_running_steps") or []
    if steps:
        lines.append("Your open steps: " + _join([_item(s) for s in steps]))
    tasks = out.get("your_tasks") or []
    if tasks:
        lines.append("Your tasks: " + _join([_item(t) for t in tasks]))
    n_wait = out.get("waiting_for_your_person")
    if n_wait:
        lines.append(f"To approve (for your person, in Home): {n_wait}.")
    trust = out.get("trust") or {}
    stale = trust.get("needs_new_check") or []
    if stale:
        lines.append(
            "Needs a new check: "
            + _join([_item(x) if isinstance(x, dict) else str(x) for x in stale], 2)
        )
    issues = out.get("open_issues") or []
    if issues:
        lines.append(
            f"Open data issues ({out.get('open_issues_total', len(issues))}): "
            + _join(
                [
                    _item(i)
                    + (f" workaround: {_short(i['workaround'], 80)}" if i.get("workaround") else "")
                    for i in issues
                ],
                2,
            )
        )
    hand = out.get("handoff") or {}
    if hand:
        head = (
            f"Handoff from {hand.get('from', 'the last session')} ({str(hand.get('at', ''))[:16]}):"
        )
        parts = [f"{k}: {_join(hand[k])}" for k in ("next", "open", "check") if hand.get(k)]
        lines.append(head + " " + " | ".join(parts))
        if hand.get("warning"):
            lines.append("Warning: " + _short(str(hand["warning"]), 300))
        if hand.get("check_changed"):
            lines.append(
                "Changed since: "
                + _join([f"{c['ref']} ({c['trust']})" for c in hand["check_changed"]])
            )
    runs = out.get("runs_failed_or_lost") or []
    if runs:
        lines.append("Runs failed or lost: " + _join([_item(r) for r in runs], 2))
    waiting = out.get("waiting_for_you") or []
    if waiting:
        lines.append(
            "What people did with your proposals: " + _join([_item(w) for w in waiting], 3)
        )
    # 0.2.0: the newcomer primer (first session in the project, or briefing(primer=true))
    primer_lines = (out.get("primer") or {}).get("lines") or []
    rules = (out.get("rules_for_agents") or "").strip()
    show_rules = bool(rules) and not rules.startswith("(none yet")
    if primer_lines:
        if short:  # one line per part (decisions, datasets, ...), so the 15-line cap holds
            room = SHORT_MAX_LINES - len(lines) - 1 - show_rules - bool(out.get("tools"))
            lines += _short_primer(primer_lines, room)
        else:
            lines.append("New here? The project in short:")
            lines += [str(x) for x in primer_lines]
    if show_rules:
        lines.append("Rules for agents: " + _short(rules, 300 if short else 2000))
    if not short:
        for key, label in (
            ("doing_now", "Doing now"),
            ("since_your_last_session", "Since your last session"),
            ("recent_decisions", "Recent decisions"),
            ("unread_mentions", "Unread mentions"),
            ("data_changed", "Data changed"),
        ):
            items = out.get(key) or []
            if items:
                lines.append(f"{label}: " + _join([_item(x) for x in items], 5))
        if out.get("start_here"):
            lines.append("Start here: " + _short(out["start_here"], 1500))
    if out.get("tools"):
        lines.append(str(out["tools"]))
    lines.append(
        "Log as you go (log_step, or start_step/finish_step; `cairn run` for jobs). At the end: "
        "check_my_session, then wrap_up_session(note, next=[...]) (CLI: cairn wrap-up -m ...)."
    )
    if short and len(lines) > SHORT_MAX_LINES:
        lines = lines[: SHORT_MAX_LINES - 2] + lines[-2:]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- routes


@router.get("/projects/{slug}/briefing", response_model=None)
async def rest_briefing(
    slug: str,
    request: Request,
    detail: Literal["short", "concise", "full", "primer"] = "concise",
    format: Literal["json", "text"] = "json",  # noqa: A002 - the query name of the contract
    session: str | None = Query(None, max_length=100),
    tools: str | None = Query(None, max_length=200),
) -> Any:
    """The MCP `briefing` over REST (for hooks and the CLI). `detail=short`: the concise
    briefing; with `format=text` at most 15 lines. `detail=primer`: only the newcomer primer
    (cairn.primer, at most 20 lines; read only, no session); it also works with the web login,
    for the "New here?" card on Home."""
    from cairn import mcp_server

    if detail == "primer":
        out = await _primer(request, slug)
        if format == "text":
            return PlainTextResponse(out["text"] + "\n")
        return out

    key = _session_key(request, session)

    def fn(db: Session, actor: Actor, project: str) -> dict[str, Any]:
        return mcp_server.briefing(
            db, actor, project, detail="full" if detail == "full" else "concise", session=key
        )

    out = await _run(request, "briefing", fn, False, tools=tools, project=slug)
    if format == "text":
        return PlainTextResponse(briefing_text(out, short=detail == "short"))
    return out


async def _primer(request: Request, slug: str) -> dict[str, Any]:
    """The primer for the caller: a Bearer token goes through the tool checks (like the MCP
    `briefing`); else the web login (session cookie). Anonymous visitors get 401."""
    from cairn import primer

    def build(db: Session, actor: Actor, project: str) -> dict[str, Any]:
        from cairn import mcp_server

        p = mcp_server._project(db, actor, project)  # noqa: SLF001 - same checks as briefing
        return primer.build_primer(db, p, actor)

    if bearer_from_header(request.headers.get("authorization")):
        return await _run(request, "briefing", build, False, project=slug)

    def by_cookie() -> dict[str, Any]:
        db = SessionLocal()
        try:
            actor = current_actor(request, db)
            if actor.is_anonymous:
                raise HTTPException(401, "Please log in")
            p = require_project_role(db, slug, actor, "viewer")
            return primer.build_primer(db, p, actor)
        finally:
            db.close()

    return await anyio.to_thread.run_sync(by_cookie)


@router.post("/projects/{slug}/agent-sessions/current/wrap-up")
async def rest_wrap_up(slug: str, body: WrapUpIn, request: Request) -> dict[str, Any]:
    """`wrap_up_session` over REST. `auto: true` (the SessionEnd hook) writes the automatic
    note only when the session has no note yet."""
    from cairn.mcp_tools import ToolFailed, pro_lane5
    from cairn.mcp_tools import project_for as _project_for

    key = _session_key(request, body.session)

    def fn(db: Session, actor: Actor, project: str, **kw: Any) -> dict[str, Any]:
        p = _project_for(db, actor, project, "commenter", section="project")
        if actor.agent_id is None:
            raise ToolFailed(
                "Only an agent has work sessions. Use an agent token (cairn agent setup)."
            )
        return pro_lane5.wrap_up(db, actor, p, **kw)

    if not body.auto and not body.note.strip():
        raise HTTPException(422, "note: please say what you did, what is open, what to check.")
    return await _run(
        request,
        "wrap_up_session",
        fn,
        True,
        project=slug,
        note=body.note,
        done=body.done,
        open=body.open,
        check=body.check,
        next=body.next,
        for_agent=body.for_agent,
        auto=body.auto,
        session=key,
    )


@router.get("/projects/{slug}/agent-sessions/current/check", response_model=CheckOut)
async def rest_check_current(
    slug: str, request: Request, session: str | None = Query(None, max_length=100)
) -> dict[str, Any]:
    """`check_my_session` over REST: what the caller's session leaves open."""
    from cairn.mcp_tools import pro_lane5

    key = _session_key(request, session)

    def fn(db: Session, actor: Actor, project: str, session: str | None) -> dict[str, Any]:
        return pro_lane5.check_my_session(db, actor, project, session=session)

    return await _run(request, "check_my_session", fn, False, project=slug, session=key)


@router.get("/projects/{slug}/agent-sessions/{sid}/check", response_model=CheckOut)
def rest_check_session(
    slug: str, sid: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> CheckOut:
    """What one session leaves open (the "Left open" list on its card). Viewers may read it."""
    project = require_project_role(db, slug, actor, "viewer", section="project")
    if project_role(db, project, actor) == "guest":
        raise HTTPException(404, "Not found.")
    sess = sessions.get_session(db, project.id, sid)
    if sess is None:
        raise HTTPException(404, "Session not found.")
    items = sessions.session_loose_ends(db, project, sess)
    return CheckOut(
        session=sess.id,
        items=[LooseEnd(**x) for x in items],
        blocking=sum(1 for x in items if x["blocking"]),
    )
