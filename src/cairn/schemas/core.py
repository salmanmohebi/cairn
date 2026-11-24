"""Core schemas and base classes every module uses.

- `ORMModel`: base for response models read from ORM rows (from_attributes=True).
- `EntityOut`: base for every entity response: id, project_id, created_at, updated_at, created_by.
- `Page[T]`: list response `{items: [...], total: n}`.
- `ActorOut`: `{user: {id, name} | None, agent: {id, name, kind} | None}`.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator

from cairn.enums import EntityType, ReactionKind, Rel, Role, Visibility


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class UserRef(BaseModel):
    id: str
    name: str


class AgentRef(BaseModel):
    id: str
    name: str
    kind: str


class ActorOut(BaseModel):
    user: UserRef | None = None
    agent: AgentRef | None = None


class EntityOut(ORMModel):
    """Base for every project-scoped entity response. Subclass and add your fields."""

    id: str
    project_id: str
    created_at: datetime
    updated_at: datetime
    created_by: ActorOut


class Page[T](BaseModel):
    items: list[T]
    total: int


# --------------------------------------------------------------------------- users / auth


class UserOut(ORMModel):
    id: str
    email: str
    name: str
    is_admin: bool
    created_at: datetime
    disabled_at: datetime | None = None  # final round: set = the account is disabled


class MeOut(BaseModel):
    user: UserOut | None
    agent: AgentRef | None = None
    scopes: list[str]


_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_email(value: str) -> str:
    value = (value or "").strip().lower()
    if not _EMAIL.match(value) or len(value) > 320:
        raise ValueError("Please give a valid email address")
    return value


class RegisterIn(BaseModel):
    email: str
    name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=8, max_length=200)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return normalize_email(v)


class LoginIn(BaseModel):
    email: str
    password: str


class MePatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    password: str | None = Field(None, min_length=8, max_length=200)
    current_password: str | None = None
    # with a new password: also revoke all API tokens (other browser sessions always end)
    revoke_tokens: bool = False


# --------------------------------------------------------------------------- projects


SLUG_PATTERN = r"^[a-z0-9][a-z0-9-]{0,62}[a-z0-9]$"


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str | None = Field(None, pattern=SLUG_PATTERN)
    description: str = ""
    visibility: Visibility = "private"
    start_here: str = ""


class ProjectPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    slug: str | None = Field(None, pattern=SLUG_PATTERN)
    description: str | None = None
    visibility: Visibility | None = None
    start_here: str | None = None


class AgentRulesIn(BaseModel):
    """Final round (PLAN C2): set the project's "Rules for agents" (Markdown). Not part of
    ProjectPatch on purpose: the endpoint that takes it must allow owners only, and never an
    agent token (an agent must not change its own rules)."""

    agent_rules: str = Field("", max_length=20_000)


class ProjectOut(ORMModel):
    id: str
    slug: str
    name: str
    description: str
    visibility: str
    start_here: str
    created_at: datetime
    updated_at: datetime
    my_role: str | None = None  # owner | editor | viewer | None (not a member)
    can_write: bool = False
    member_count: int = 0
    archived_at: datetime | None = None  # archived projects are read-only
    # final round (PLAN C1, C2): "Rules for agents" (Markdown) and the hidden first-steps checklist
    agent_rules: str = ""
    checklist_dismissed_at: datetime | None = None


class MemberIn(BaseModel):
    email: str
    role: Role = "viewer"


class MemberPatch(BaseModel):
    role: Role


class MemberOut(BaseModel):
    user: UserRef
    email: str  # empty for callers who are not members of the project
    role: str
    created_at: datetime


# --------------------------------------------------------------------------- events, links, entities


class EventOut(ORMModel):
    id: str
    project_id: str
    seq: int
    ts: datetime
    actor: ActorOut
    kind: str
    entity_type: str
    entity_id: str
    stage: str | None
    summary: str
    payload: dict[str, Any]
    hash: str
    prev_hash: str


class EntityInfoOut(BaseModel):
    type: str
    id: str
    title: str
    url: str
    status: str | None = None
    number: int | None = None
    stage: str | None = None


class EntityLookupOut(EntityInfoOut):
    """GET /entities/{type}/{key}. With ?soft=true a ref that does not resolve gives 200 and
    found=false (title = the key, url = ""), so pages with broken wikilinks log no 404s."""

    found: bool = True


class IssueHit(BaseModel):
    """An issue that affects an entity directly or through something it was made from (its
    inputs, upstream data, or the evidence of a result)."""

    issue: EntityInfoOut  # status tells if it is still open
    via: EntityInfoOut  # the entity the issue affects (this entity or an upstream one)
    depth: int  # 0 = affects this entity itself
    # for a fixed issue (in `fixed_issues`): when it was marked fixed. The entity was made
    # before that, with the buggy data or code, so it may need a re-run.
    fixed_at: datetime | None = None


class LinkIn(BaseModel):
    src_type: EntityType
    src_id: str
    rel: Rel
    dst_type: EntityType
    dst_id: str
    note: str = ""


class LinkOut(BaseModel):
    id: str
    rel: str
    note: str
    src: EntityInfoOut
    dst: EntityInfoOut
    created_at: datetime
    created_by: ActorOut
    # an explicit stance on an evidence link (supports | opposes | informs); null = from outcome
    stance: str | None = None


class LinksOfOut(BaseModel):
    outgoing: list[LinkOut]
    incoming: list[LinkOut]


class ImpactItemOut(BaseModel):
    type: str
    id: str
    title: str
    depth: int
    via: str
    url: str
    path: list[dict[str, str]]


class SearchHitOut(BaseModel):
    type: str
    id: str
    title: str
    snippet: str
    url: str
    project_slug: str | None = None
    score: float = 0.0


class GraphNode(BaseModel):
    id: str  # "<type>:<id>"
    type: str
    entity_id: str
    title: str
    url: str
    status: str | None = None
    stage: str | None = None


class GraphEdge(BaseModel):
    id: str
    source: str  # "<type>:<id>"
    target: str
    rel: str


class GraphOut(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]


# --------------------------------------------------------------------------- social


class TargetIn(BaseModel):
    target_type: EntityType
    target_id: str


class ReactionIn(TargetIn):
    kind: ReactionKind


class ReactionCount(BaseModel):
    kind: str
    count: int
    mine: bool  # the current actor (user + agent) reacted with this kind
    actors: list[ActorOut] = []


class ReactionsOut(BaseModel):
    target_type: str
    target_id: str
    counts: list[ReactionCount]


class FollowIn(BaseModel):
    target_type: EntityType | None = None  # None = follow the whole project
    target_id: str | None = None

    @model_validator(mode="after")
    def _both_or_none(self) -> FollowIn:
        if (self.target_id is None) != (self.target_type is None):
            raise ValueError("Give both target_type and target_id, or neither")
        return self


class FollowOut(BaseModel):
    following: bool
    followers: int


class AttachmentOut(EntityOut):
    target_type: str
    target_id: str
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    caption: str
    url: str = ""  # download URL (API path)


class NotificationOut(BaseModel):
    id: str
    project_id: str
    project_slug: str
    reason: str
    read_at: datetime | None
    created_at: datetime
    event: EventOut
    url: str  # frontend URL of the entity the event is about
    title: str  # title of that entity (or the event summary)


class MarkReadIn(BaseModel):
    ids: list[str] | None = None  # None = all


def check_http_url(v: str) -> str:
    """Validator: empty, or a link that starts with http:// or https://."""
    v = v.strip()
    if v and not v.lower().startswith(("http://", "https://")):
        raise ValueError("The link must start with http:// or https://")
    return v


_SCRIPT_SCHEMES = ("javascript:", "data:", "vbscript:")


def check_safe_source(v: str) -> str:
    """Validator for free-text sources (a link or a short note): refuse script URLs."""
    v = v.strip()
    if re.sub(r"\s+", "", v).lower().startswith(_SCRIPT_SCHEMES):
        raise ValueError("This kind of link is not allowed. Use an http(s) link or plain text.")
    return v


HttpUrlStr = Annotated[str, AfterValidator(check_http_url)]


def _clean_client_key(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


# Final round (L0): an optional key a client (usually an agent) sends with a create call, so a
# retried call returns the row made the first time instead of making a second one. Unique per
# (project, agent). Empty = none.
ClientKey = Annotated[
    str | None,
    Field(
        max_length=100,
        description="Optional key of this create call; a retry with the same key makes no "
        "second item",
        examples=["claude-2026-11-19-regrid-1"],
    ),
    AfterValidator(_clean_client_key),
]
SafeSource = Annotated[str, AfterValidator(check_safe_source)]
