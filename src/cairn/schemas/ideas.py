"""Module I (ideas & brainstorm): pydantic schemas.

Base classes: cairn.schemas.core.EntityOut (id, project_id, created_at, updated_at, created_by),
cairn.schemas.core.Page[T] ({items, total}), cairn.schemas.core.ORMModel.
Enum-like values: cairn.enums (Literal types).
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from cairn.enums import BoardStatus, Effort, IdeaSource, IdeaStatus, Priority, Risk, Stage
from cairn.schemas.core import ClientKey, EntityInfoOut, EntityOut, UserRef

NoteColor = Literal["yellow", "blue", "green", "pink", "purple", "orange", "gray"]
NOTE_COLORS: tuple[str, ...] = ("yellow", "blue", "green", "pink", "purple", "orange", "gray")


def _one_line(v: str) -> str:
    v = " ".join(v.split())
    if not v:
        raise ValueError("Title cannot be empty")
    return v


def clean_tags(value: list[str] | None) -> list[str] | None:
    """Lower-case, trimmed, unique tags (max 20, 40 chars each)."""
    if value is None:
        return None
    out: list[str] = []
    for raw in value:
        tag = " ".join(str(raw).split()).strip().lower().lstrip("#")[:40]
        if tag and tag not in out:
            out.append(tag)
    return out[:20]


# --------------------------------------------------------------------------- ideas


class IdeaIn(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    body: str = ""
    motivation: str = ""
    hypothesis: str = ""
    expected_outcome: str = ""
    effort: Effort | None = None
    risk: Risk | None = None
    status: IdeaStatus = "raw"
    owner_user_id: str | None = None
    tags: list[str] = []
    parent: str | None = None  # number or id of the parent idea (makes this a sub-idea)
    source: IdeaSource | None = None  # default: "agent" for agents, "web" for people
    source_meeting_id: str | None = None
    client_key: ClientKey = None

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        return _one_line(v)

    @field_validator("tags")
    @classmethod
    def _tags(cls, v: list[str]) -> list[str]:
        return clean_tags(v) or []


class IdeaPatch(BaseModel):
    """Only the fields you send change. Send null to clear effort, risk, owner or parent."""

    title: str | None = Field(None, min_length=1, max_length=500)
    body: str | None = None
    motivation: str | None = None
    hypothesis: str | None = None
    expected_outcome: str | None = None
    effort: Effort | None = None
    risk: Risk | None = None
    status: IdeaStatus | None = None
    owner_user_id: str | None = None
    tags: list[str] | None = None
    parent: str | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, v: str | None) -> str | None:
        return None if v is None else _one_line(v)

    @field_validator("tags")
    @classmethod
    def _tags(cls, v: list[str] | None) -> list[str] | None:
        return clean_tags(v)


class IdeaVoteIn(BaseModel):
    value: Literal[-1, 0, 1]  # 0 removes my vote


class IdeaRef(BaseModel):
    id: str
    number: int
    title: str
    status: str
    score: int


class IdeaOut(EntityOut):
    number: int
    title: str
    body: str
    motivation: str
    hypothesis: str
    expected_outcome: str
    effort: str | None
    risk: str | None
    status: str
    owner_user_id: str | None
    owner: UserRef | None = None
    tags: list[str]
    score: int
    up: int = 0
    down: int = 0
    my_vote: int = 0
    parent_idea_id: str | None
    parent: IdeaRef | None = None
    source: str
    source_meeting_id: str | None
    sub_idea_count: int = 0
    comment_count: int = 0
    evidence_count: int = 0
    client_key: str | None = None


class EvidenceItem(BaseModel):
    link_id: str
    rel: str
    direction: Literal["out", "in"]
    note: str
    entity: EntityInfoOut
    # evidence links: supports | opposes | informs (explicit, else from the result's outcome)
    stance: str | None = None
    stance_explicit: bool = False
    # an agent made the link and no person confirmed it yet
    unconfirmed: bool = False


class SourceNote(BaseModel):
    board_id: str
    board_title: str
    note_id: str
    text: str
    votes: int


class IdeaDetailOut(IdeaOut):
    sub_ideas: list[IdeaRef] = []
    evidence: list[EvidenceItem] = []
    source_notes: list[SourceNote] = []


class IdeaTestIn(BaseModel):
    """'Test this idea': create a linked task or a planned run."""

    kind: Literal["task", "run"]
    title: str | None = Field(None, max_length=500)  # default: "Test idea #N: <title>"
    body: str | None = None  # task body or run intent (default: built from the hypothesis)
    priority: Priority = "normal"  # task only
    stage: Stage | None = None  # task only
    assignee_user_id: str | None = None  # task only
    group: str = ""  # run only
    move_to_testing: bool = True  # set the idea status to "testing" when it is earlier


class IdeaTestOut(BaseModel):
    idea: IdeaOut
    created: EntityInfoOut


class EvidenceIn(BaseModel):
    ref: str = Field(
        min_length=3, description='"type:key", e.g. "run:01H..", "finding:..", "paper:.."'
    )
    rel: Literal["evidence", "relates"] = "evidence"
    note: str = ""


class TagCount(BaseModel):
    tag: str
    count: int


class IdeaStatsOut(BaseModel):
    by_status: dict[str, int]
    total: int
    tags: list[TagCount]


# --------------------------------------------------------------------------- boards


class BoardIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    prompt: str = ""
    status: BoardStatus = "open"
    votes_per_person: int = Field(3, ge=1, le=50)
    closes_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        return _one_line(v)


class BoardPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=300)
    prompt: str | None = None
    status: BoardStatus | None = None
    votes_per_person: int | None = Field(None, ge=1, le=50)
    closes_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, v: str | None) -> str | None:
        return None if v is None else _one_line(v)


class BoardOut(EntityOut):
    title: str
    prompt: str
    status: str
    votes_per_person: int
    closes_at: datetime | None
    note_count: int = 0
    cluster_count: int = 0
    vote_count: int = 0
    promoted_count: int = 0
    last_activity_at: datetime | None = None


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    color: NoteColor = "yellow"
    cluster: str = Field("", max_length=200)
    x: float | None = None  # default: next free place on the canvas
    y: float | None = None

    @field_validator("text")
    @classmethod
    def _text(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("The note is empty")
        return v

    @field_validator("cluster")
    @classmethod
    def _cluster(cls, v: str) -> str:
        return " ".join(v.split())


class NotePatch(BaseModel):
    text: str | None = Field(None, min_length=1, max_length=2000)
    color: NoteColor | None = None
    cluster: str | None = Field(None, max_length=200)
    x: float | None = None
    y: float | None = None

    @field_validator("text")
    @classmethod
    def _text(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("The note is empty")
        return v

    @field_validator("cluster")
    @classmethod
    def _cluster(cls, v: str | None) -> str | None:
        return None if v is None else " ".join(v.split())


class NoteOut(EntityOut):
    board_id: str
    text: str
    color: str
    x: float
    y: float
    cluster: str
    votes: int = 0  # total dots on this note
    voters: int = 0
    my_votes: int = 0
    promoted_idea_id: str | None
    promoted_idea: IdeaRef | None = None


class NoteVoteIn(BaseModel):
    delta: Literal[-1, 1] = 1


class ClusterOut(BaseModel):
    name: str  # "" = notes without a cluster
    note_count: int
    votes: int
    promoted_idea: IdeaRef | None = None


class BoardDetailOut(BoardOut):
    notes: list[NoteOut]
    clusters: list[ClusterOut]
    my_votes_used: int = 0
    my_votes_left: int = 0
    cursor: int = 0  # pass to GET /changes?after= to poll for updates


class BoardChangesOut(BaseModel):
    cursor: int
    changed: bool
    board: BoardOut | None = None  # set when the board itself changed
    notes: list[NoteOut] = []  # notes added or changed since `after`
    deleted: list[str] = []  # ids of notes deleted since `after`
    full: bool = False  # true when the client should reload the whole board


class PromoteIn(BaseModel):
    note_id: str | None = None
    cluster: str | None = None  # promote a whole cluster (all its notes)
    title: str | None = Field(None, max_length=500)
    body: str | None = None


class PromoteOut(BaseModel):
    idea: IdeaOut
    note_ids: list[str]


class ArrangeOut(BaseModel):
    moved: int
    cursor: int
