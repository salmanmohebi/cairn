"""Module J (discussions & feed): pydantic schemas.

Base classes: cairn.schemas.core.EntityOut (id, project_id, created_at, updated_at, created_by),
cairn.schemas.core.Page[T] ({items, total}), cairn.schemas.core.ORMModel.
Enum-like values: cairn.enums (Literal types).
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from cairn.enums import DecisionStatus, EntityType, ThreadCategory, ThreadStatus
from cairn.schemas.core import (
    ActorOut,
    ClientKey,
    EntityInfoOut,
    EntityOut,
    IssueHit,
    ReactionCount,
)


def _not_blank(v: str) -> str:
    if not v.strip():
        raise ValueError("This cannot be empty")
    return v


# --------------------------------------------------------------------------- threads & posts


class ThreadIn(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    body: str = Field(min_length=1, max_length=50_000, description="The first post (Markdown)")
    category: ThreadCategory = "general"
    pinned: bool = False
    # optional: the thread is about this entity ("Discussions about this")
    target_type: EntityType | None = None
    target_id: str | None = None
    client_key: ClientKey = None

    _title = field_validator("title")(_not_blank)
    _body = field_validator("body")(_not_blank)

    @model_validator(mode="after")
    def _both_or_none(self) -> ThreadIn:
        if (self.target_type is None) != (self.target_id is None):
            raise ValueError("Give both target_type and target_id, or neither")
        return self


class ThreadPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=500)
    category: ThreadCategory | None = None
    status: ThreadStatus | None = None
    pinned: bool | None = None


class PostIn(BaseModel):
    body: str = Field(min_length=1, max_length=50_000)
    parent_post_id: str | None = None

    _body = field_validator("body")(_not_blank)


class PostPatch(BaseModel):
    body: str = Field(min_length=1, max_length=50_000)

    _body = field_validator("body")(_not_blank)


class ResolveIn(BaseModel):
    resolution: str = Field("", max_length=20_000, description="Short summary (Markdown)")
    status: Literal["resolved", "closed"] = "resolved"


class ToDecisionIn(BaseModel):
    """Turn a thread into a decision. Empty fields are filled from the thread."""

    title: str | None = Field(None, max_length=500)
    decision: str | None = None  # default: the resolution, or the answer post
    context: str | None = None  # default: the first post, with a link to the thread
    alternatives: str = ""
    status: DecisionStatus = "accepted"
    decided_on: dt.date | None = None


class PostOut(EntityOut):
    thread_id: str
    parent_post_id: str | None
    body: str
    edited_at: dt.datetime | None
    is_answer: bool
    is_first: bool = False


class ThreadOut(EntityOut):
    number: int
    title: str
    category: str
    status: str
    pinned: bool
    resolution: str
    resolved_decision_id: str | None
    resolved_decision: EntityInfoOut | None = None
    target_type: str | None
    target_id: str | None
    target: EntityInfoOut | None = None
    last_activity_at: dt.datetime
    url: str = ""
    excerpt: str = ""  # start of the first post (plain text)
    reply_count: int = 0  # posts after the first one
    participants: list[ActorOut] = []
    last_post_by: ActorOut | None = None
    answer_post_id: str | None = None
    client_key: str | None = None


class ThreadDetailOut(ThreadOut):
    posts: list[PostOut] = []


class ThreadListOut(BaseModel):
    items: list[ThreadOut]
    total: int
    # counts per category and per status for the tabs (with the other filters applied)
    categories: dict[str, int] = {}
    statuses: dict[str, int] = {}


class ToDecisionOut(BaseModel):
    thread: ThreadOut
    decision: EntityInfoOut


# --------------------------------------------------------------------------- feed

FeedType = Literal["idea", "finding", "thread", "decision", "issue", "step", "suggestion", "board"]
FEED_TYPES: tuple[str, ...] = (
    "idea",
    "finding",
    "thread",
    "decision",
    "issue",
    "step",
    "suggestion",
    "board",
)


class FeedFigure(BaseModel):
    id: str
    filename: str
    content_type: str
    caption: str
    url: str


class FeedStepRef(BaseModel):
    id: str
    title: str
    url: str
    status: str | None = None


class FeedStepGroup(BaseModel):
    """Routine steps of one actor on one day, shown as one card ("claude-code logged 5 steps")."""

    count: int
    day: str  # YYYY-MM-DD (UTC)
    first_ts: dt.datetime
    last_ts: dt.datetime
    steps: list[FeedStepRef] = []  # the newest few
    url: str  # the Steps page, filtered


class FeedItem(BaseModel):
    key: str  # "<type>:<id>"
    type: str
    id: str
    ts: dt.datetime  # sort time (creation; for threads: last activity)
    created_at: dt.datetime
    actor: ActorOut  # who created it (person, or agent for person)
    title: str
    snippet: str = ""
    url: str
    status: str | None = None
    number: int | None = None
    stage: str | None = None
    category: str | None = None  # thread category, issue kind, idea effort…
    badges: list[str] = []  # small extra labels, e.g. "pinned", "high"
    score: float | None = None  # idea votes, suggestion score
    comment_count: int = 0  # comments, or replies for a thread
    reactions: list[ReactionCount] = []
    figures: list[FeedFigure] = []
    figure_count: int = 0
    last_post: dict | None = None  # threads: {actor, snippet, ts}
    open_issues: list[IssueHit] = []  # results and steps: unresolved issues that may affect them
    # results and steps made before an issue that affects them was fixed: they may need a re-run
    fixed_issues: list[IssueHit] = []
    group: FeedStepGroup | None = None  # set when the item is a group of routine steps


class FeedOut(BaseModel):
    items: list[FeedItem]
    next_cursor: str | None = None
