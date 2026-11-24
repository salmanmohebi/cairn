"""Module F (agents & MCP): pydantic schemas for agents, API tokens and the connect page."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from cairn.enums import Scope
from cairn.schemas.core import AgentRef, EventOut, ORMModel, UserRef

AgentKind = Literal["claude-code", "codex", "cursor", "custom"]
AGENT_KINDS: tuple[str, ...] = ("claude-code", "codex", "cursor", "custom")


def _clean_name(value: str) -> str:
    value = " ".join((value or "").split())
    if not value:
        raise ValueError("Please give a name")
    return value


# --------------------------------------------------------------------------- agents


class AgentIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: AgentKind = "custom"
    description: str = Field("", max_length=5000)
    # Also create a token for the new agent (scopes log + read) and return it once.
    create_token: bool = True
    # Limits of that first token (like POST /api/tokens): only these projects (slugs or ids;
    # None = all the person's projects), and it stops working after this many days (default
    # 90, None = never). The Connect page of a project sends that project and 90 days.
    projects: list[str] | None = Field(None, max_length=200)
    # 90 days unless the client says otherwise (null: never), as docs/AGENTS.md says
    expires_in_days: int | None = Field(90, ge=1, le=3650)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _clean_name(v)


class AgentPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    kind: AgentKind | None = None
    description: str | None = Field(None, max_length=5000)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        return None if v is None else _clean_name(v)


class AgentProjectOut(BaseModel):
    slug: str
    name: str
    event_count: int
    last_active_at: datetime | None


class AgentOut(ORMModel):
    id: str
    name: str
    kind: str
    description: str
    created_at: datetime
    updated_at: datetime
    owner: UserRef
    token_count: int = 0  # active (not revoked) tokens
    last_used_at: datetime | None = None  # newest last_used_at of its tokens
    event_count: int = 0  # events this agent recorded (all projects)
    last_active_at: datetime | None = None
    archived_at: datetime | None = None
    paused_at: datetime | None = None  # final round: a paused agent's tokens are refused


class AgentDetailOut(AgentOut):
    projects: list[AgentProjectOut] = []
    recent_events: list[ProjectEventOut] = []


class ProjectEventOut(EventOut):
    project_slug: str


# --------------------------------------------------------------------------- tokens


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    agent_id: str | None = None  # None = a personal token (CLI, scripts)
    scopes: list[Scope] = Field(default_factory=lambda: ["read", "write"], min_length=1)
    # final round (L0): limit the token to these projects (slugs or ids; the API stores ids).
    # None = all the user's projects.
    projects: list[str] | None = Field(None, max_length=200)
    # final round (L0): the token stops working at this time. None = never.
    expires_at: datetime | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _clean_name(v)


class TokenOut(BaseModel):
    id: str
    name: str
    prefix: str
    scopes: list[str]
    agent: AgentRef | None
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None
    active: bool
    # final round (L0): the projects (slugs) it is limited to (None = all), and when it expires
    projects: list[str] | None = None
    expires_at: datetime | None = None


class TokenCreatedOut(TokenOut):
    token: str  # the full token; shown once only


class AgentCreatedOut(BaseModel):
    agent: AgentOut
    token: TokenCreatedOut | None = None


class AgentDeleteOut(BaseModel):
    deleted: bool  # False when the agent has history and was kept (its tokens are revoked)
    revoked_tokens: int
    detail: str


# --------------------------------------------------------------------------- project agents


class ProjectAgentOut(BaseModel):
    agent: AgentRef
    owner: UserRef
    is_mine: bool
    event_count: int
    last_active_at: datetime | None
    last_summary: str = ""


# --------------------------------------------------------------------------- connect page


class McpToolInfo(BaseModel):
    name: str
    title: str = ""
    description: str  # first paragraph of the docstring
    read_only: bool


class ConnectInfoOut(BaseModel):
    base_url: str
    mcp_url: str
    server_name: str
    tools: list[McpToolInfo]


AgentDetailOut.model_rebuild()
