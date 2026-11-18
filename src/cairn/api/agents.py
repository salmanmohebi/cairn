"""Module F (agents & MCP): agents, API tokens and per-project agent activity. Prefix: /api.

Routes:
  GET    /api/agents                     my agents (with token count and last activity)
  POST   /api/agents                     {name, kind, description, create_token} -> agent (+ token once)
  GET    /api/agents/connect-info        MCP URL and the list of MCP tools (for the connect page)
  GET    /api/agents/{id}                one of my agents, with the projects it worked in
  PATCH  /api/agents/{id}                {name?, kind?, description?}
  DELETE /api/agents/{id}                revoke its tokens; delete it if it has no history,
                                         else archive it (hidden from lists, kept for the record)
  GET    /api/agents?include_archived=   also list archived agents
  GET    /api/tokens?include_revoked=    my API tokens (prefix, scopes, last used; never the token)
  POST   /api/tokens                     {name, agent_id?, scopes} -> the full token, shown once
  POST   /api/tokens/{id}/revoke         revoke a token (it stops working at once)
  GET    /api/projects/{slug}/agents     agents that work in this project (+ my own agents)

Rules:
- Agents and tokens belong to one user. Other users' agents and tokens give 404.
- Managing agents and tokens needs a browser session or a personal token with the write scope.
  An agent token can never create, change or revoke agents or tokens (no self-escalation).
- Agents and tokens are personal settings, not project content, so they record no project events.
  An agent with history is never deleted (events point to it and are hash-chained); deleting it
  revokes its tokens instead.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cairn.auth import Actor, create_api_token, current_actor, require_user
from cairn.config import public_base_url
from cairn.db import get_db, utcnow
from cairn.models.core import Agent, ApiToken, Event, Membership, Project, User
from cairn.permissions import can_see, require_project_role
from cairn.schemas.agents import (
    AgentCreatedOut,
    AgentDeleteOut,
    AgentDetailOut,
    AgentIn,
    AgentOut,
    AgentPatch,
    AgentProjectOut,
    ConnectInfoOut,
    McpToolInfo,
    ProjectAgentOut,
    ProjectEventOut,
    TokenCreatedOut,
    TokenIn,
    TokenOut,
)
from cairn.schemas.core import AgentRef, EventOut, UserRef

router = APIRouter(tags=["agents"])


# --------------------------------------------------------------------------- helpers


def require_manager(actor: Actor = Depends(require_user)) -> Actor:
    """Dependency: a person (session or personal token) who may manage agents and tokens."""
    if actor.agent is not None:
        raise HTTPException(403, "Agents cannot manage agents or tokens. Use the web app.")
    if "write" not in actor.scopes:
        raise HTTPException(403, "This token is read-only")
    return actor


def _my_agent_or_404(db: Session, actor: Actor, agent_id: str) -> Agent:
    agent = db.get(Agent, agent_id)
    if agent is None or agent.owner_user_id != actor.user_id:
        raise HTTPException(404, "Agent not found")
    return agent


def _token_out(tok: ApiToken) -> TokenOut:
    return TokenOut(
        id=tok.id,
        name=tok.name,
        prefix=tok.prefix,
        scopes=list(tok.scopes or []),
        agent=AgentRef(id=tok.agent.id, name=tok.agent.name, kind=tok.agent.kind)
        if tok.agent
        else None,
        created_at=tok.created_at,
        last_used_at=tok.last_used_at,
        revoked_at=tok.revoked_at,
        active=tok.revoked_at is None,
    )


def _agents_out(db: Session, agents: list[Agent]) -> list[AgentOut]:
    """AgentOut rows with token and event stats (one query per stat, not per agent)."""
    if not agents:
        return []
    ids = [a.id for a in agents]
    tok_rows = db.execute(
        select(ApiToken.agent_id, func.count(), func.max(ApiToken.last_used_at))
        .where(ApiToken.agent_id.in_(ids), ApiToken.revoked_at.is_(None))
        .group_by(ApiToken.agent_id)
    ).all()
    tokens = {r[0]: (r[1], r[2]) for r in tok_rows}
    ev_rows = db.execute(
        select(Event.actor_agent_id, func.count(), func.max(Event.ts))
        .where(Event.actor_agent_id.in_(ids))
        .group_by(Event.actor_agent_id)
    ).all()
    events = {r[0]: (r[1], r[2]) for r in ev_rows}
    out = []
    for a in agents:
        n_tok, last_used = tokens.get(a.id, (0, None))
        n_ev, last_ev = events.get(a.id, (0, None))
        out.append(
            AgentOut(
                id=a.id,
                name=a.name,
                kind=a.kind,
                description=a.description or "",
                created_at=a.created_at,
                updated_at=a.updated_at,
                owner=UserRef(id=a.owner.id, name=a.owner.name),
                token_count=n_tok,
                last_used_at=_utc(last_used),
                event_count=n_ev,
                last_active_at=_utc(last_ev),
                archived_at=a.archived_at,
            )
        )
    return out


def _utc(value: datetime | str | None) -> datetime | None:
    """Aggregates (max) skip the column type, so SQLite gives naive datetimes back."""
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _check_unique_name(db: Session, actor: Actor, name: str, except_id: str | None = None) -> None:
    stmt = select(Agent.id).where(
        Agent.owner_user_id == actor.user_id,
        func.lower(Agent.name) == name.lower(),
        Agent.archived_at.is_(None),
    )
    if except_id:
        stmt = stmt.where(Agent.id != except_id)
    if db.scalar(stmt) is not None:
        raise HTTPException(409, f'You already have an agent called "{name}"')


# --------------------------------------------------------------------------- connect info


def _first_paragraph(text: str) -> str:
    text = (text or "").strip()
    return " ".join(text.split("\n\n", 1)[0].split())


@router.get("/agents/connect-info", response_model=ConnectInfoOut)
def connect_info(request: Request) -> ConnectInfoOut:
    """What the "Connect your agent" page needs: the MCP URL and the tool list. Public."""
    base = public_base_url()
    tools: list[McpToolInfo] = []
    mcp = getattr(request.app.state, "mcp", None)
    if mcp is not None:
        for t in mcp._tool_manager.list_tools():  # noqa: SLF001 (FastMCP has no public sync list)
            hints = t.annotations
            tools.append(
                McpToolInfo(
                    name=t.name,
                    title=t.title or "",
                    description=_first_paragraph(t.description),
                    read_only=bool(hints and hints.readOnlyHint),
                )
            )
    return ConnectInfoOut(
        base_url=base,
        mcp_url=f"{base}/mcp",
        server_name=mcp.name if mcp is not None else "cairn",
        tools=tools,
    )


# --------------------------------------------------------------------------- agents


@router.get("/agents", response_model=list[AgentOut])
def list_agents(
    include_archived: bool = False,
    actor: Actor = Depends(require_user),
    db: Session = Depends(get_db),
):
    stmt = select(Agent).where(Agent.owner_user_id == actor.user_id)
    if not include_archived:
        stmt = stmt.where(Agent.archived_at.is_(None))
    agents = list(db.scalars(stmt.order_by(Agent.created_at)))
    return _agents_out(db, agents)


@router.post("/agents", response_model=AgentCreatedOut, status_code=201)
def create_agent(
    body: AgentIn, actor: Actor = Depends(require_manager), db: Session = Depends(get_db)
) -> AgentCreatedOut:
    _check_unique_name(db, actor, body.name)
    agent = Agent(
        owner_user_id=actor.user_id, name=body.name, kind=body.kind, description=body.description
    )
    db.add(agent)
    db.flush()
    token_out: TokenCreatedOut | None = None
    if body.create_token:
        tok, raw = create_api_token(db, actor.user, f"{agent.name} token", ["read", "write"], agent)
        db.flush()
        token_out = TokenCreatedOut(**_token_out(tok).model_dump(), token=raw)
    db.commit()
    db.refresh(agent)
    return AgentCreatedOut(agent=_agents_out(db, [agent])[0], token=token_out)


@router.get("/agents/{agent_id}", response_model=AgentDetailOut)
def get_agent(
    agent_id: str, actor: Actor = Depends(require_user), db: Session = Depends(get_db)
) -> AgentDetailOut:
    agent = _my_agent_or_404(db, actor, agent_id)
    base = _agents_out(db, [agent])[0]
    rows = db.execute(
        select(Event.project_id, func.count(), func.max(Event.ts))
        .where(Event.actor_agent_id == agent.id)
        .group_by(Event.project_id)
    ).all()
    projects_by_id = {
        p.id: p for p in db.scalars(select(Project).where(Project.id.in_([r[0] for r in rows])))
    }
    visible = {pid: p for pid, p in projects_by_id.items() if can_see(db, p, actor)}
    projects = sorted(
        (
            AgentProjectOut(
                slug=visible[r[0]].slug,
                name=visible[r[0]].name,
                event_count=r[1],
                last_active_at=_utc(r[2]),
            )
            for r in rows
            if r[0] in visible
        ),
        key=lambda p: p.last_active_at.timestamp() if p.last_active_at else 0.0,
        reverse=True,
    )
    recent: list[ProjectEventOut] = []
    if visible:
        for ev in db.scalars(
            select(Event)
            .where(Event.actor_agent_id == agent.id, Event.project_id.in_(list(visible)))
            .order_by(Event.ts.desc())
            .limit(20)
        ):
            recent.append(
                ProjectEventOut(
                    **EventOut.model_validate(ev).model_dump(),
                    project_slug=visible[ev.project_id].slug,
                )
            )
    return AgentDetailOut(**base.model_dump(), projects=projects, recent_events=recent)


@router.patch("/agents/{agent_id}", response_model=AgentOut)
def update_agent(
    agent_id: str,
    body: AgentPatch,
    actor: Actor = Depends(require_manager),
    db: Session = Depends(get_db),
) -> AgentOut:
    agent = _my_agent_or_404(db, actor, agent_id)
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if "name" in changes:
        _check_unique_name(db, actor, changes["name"], except_id=agent.id)
    for key, value in changes.items():
        setattr(agent, key, value)
    db.commit()
    db.refresh(agent)
    return _agents_out(db, [agent])[0]


@router.delete("/agents/{agent_id}", response_model=AgentDeleteOut)
def delete_agent(
    agent_id: str, actor: Actor = Depends(require_manager), db: Session = Depends(get_db)
) -> AgentDeleteOut:
    agent = _my_agent_or_404(db, actor, agent_id)
    now = utcnow()
    tokens = list(db.scalars(select(ApiToken).where(ApiToken.agent_id == agent.id)))
    revoked = 0
    for tok in tokens:
        if tok.revoked_at is None:
            tok.revoked_at = now
            revoked += 1
    has_history = db.scalar(select(Event.id).where(Event.actor_agent_id == agent.id).limit(1))
    if has_history:
        if agent.archived_at is None:
            agent.archived_at = now
        db.commit()
        return AgentDeleteOut(
            deleted=False,
            revoked_tokens=revoked,
            detail=(
                f'"{agent.name}" has work in the project logs, so it is kept for the record. '
                "All its tokens are revoked: it cannot act any more."
            ),
        )
    for tok in tokens:
        db.delete(tok)
    db.flush()
    db.delete(agent)
    db.commit()
    return AgentDeleteOut(deleted=True, revoked_tokens=revoked, detail="Agent deleted.")


# --------------------------------------------------------------------------- tokens


@router.get("/tokens", response_model=list[TokenOut])
def list_tokens(
    include_revoked: bool = False,
    actor: Actor = Depends(require_user),
    db: Session = Depends(get_db),
) -> list[TokenOut]:
    stmt = select(ApiToken).where(ApiToken.user_id == actor.user_id)
    if not include_revoked:
        stmt = stmt.where(ApiToken.revoked_at.is_(None))
    return [_token_out(t) for t in db.scalars(stmt.order_by(ApiToken.created_at.desc()))]


@router.post("/tokens", response_model=TokenCreatedOut, status_code=201)
def create_token(
    body: TokenIn, actor: Actor = Depends(require_manager), db: Session = Depends(get_db)
) -> TokenCreatedOut:
    agent = _my_agent_or_404(db, actor, body.agent_id) if body.agent_id else None
    if agent is not None and agent.archived_at is not None:
        raise HTTPException(409, f'"{agent.name}" is archived and cannot get new tokens')
    tok, raw = create_api_token(db, actor.user, body.name, list(body.scopes), agent)
    db.commit()
    return TokenCreatedOut(**_token_out(tok).model_dump(), token=raw)


@router.post("/tokens/{token_id}/revoke", response_model=TokenOut)
def revoke_token(
    token_id: str, actor: Actor = Depends(require_manager), db: Session = Depends(get_db)
) -> TokenOut:
    tok = db.get(ApiToken, token_id)
    if tok is None or tok.user_id != actor.user_id:
        raise HTTPException(404, "Token not found")
    if tok.revoked_at is None:
        tok.revoked_at = utcnow()
        db.commit()
    return _token_out(tok)


# --------------------------------------------------------------------------- project agents


@router.get("/projects/{slug}/agents", response_model=list[ProjectAgentOut])
def project_agents(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> list[ProjectAgentOut]:
    """Agents that worked in this project (anyone who can see the project sees these), plus the
    current user's own agents that have not worked here yet (only shown to members)."""
    project = require_project_role(db, slug, actor, "viewer", section="project")
    rows = db.execute(
        select(Event.actor_agent_id, func.count(), func.max(Event.ts))
        .where(Event.project_id == project.id, Event.actor_agent_id.is_not(None))
        .group_by(Event.actor_agent_id)
    ).all()
    stats = {r[0]: (r[1], _utc(r[2])) for r in rows}
    agents = {a.id: a for a in db.scalars(select(Agent).where(Agent.id.in_(list(stats))))}
    is_member = actor.user_id is not None and (
        db.scalar(
            select(Membership.id).where(
                Membership.project_id == project.id, Membership.user_id == actor.user_id
            )
        )
        is not None
    )
    if is_member:
        for a in db.scalars(select(Agent).where(Agent.owner_user_id == actor.user_id)):
            agents.setdefault(a.id, a)
    owners = {
        u.id: u
        for u in db.scalars(
            select(User).where(User.id.in_({a.owner_user_id for a in agents.values()}))
        )
    }
    out: list[ProjectAgentOut] = []
    for a in agents.values():
        n, last = stats.get(a.id, (0, None))
        last_summary = ""
        if n:
            last_summary = (
                db.scalar(
                    select(Event.summary)
                    .where(Event.project_id == project.id, Event.actor_agent_id == a.id)
                    .order_by(Event.seq.desc())
                    .limit(1)
                )
                or ""
            )
        owner = owners.get(a.owner_user_id)
        out.append(
            ProjectAgentOut(
                agent=AgentRef(id=a.id, name=a.name, kind=a.kind),
                owner=UserRef(id=a.owner_user_id, name=owner.name if owner else "unknown"),
                is_mine=a.owner_user_id == actor.user_id,
                event_count=n,
                last_active_at=last,
                last_summary=last_summary,
            )
        )
    out.sort(
        key=lambda r: (
            r.last_active_at is None,
            -(r.last_active_at.timestamp() if r.last_active_at else 0),
            r.agent.name,
        )
    )
    return out
