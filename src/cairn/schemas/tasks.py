"""Module D (tasks): pydantic schemas for tasks and decisions."""

from __future__ import annotations

import datetime as dt
from datetime import date

from pydantic import BaseModel, Field, field_validator

from cairn.enums import DecisionStatus, Priority, Stage, TaskStatus
from cairn.schemas.core import ActorOut, AgentRef, ClientKey, EntityOut, UserRef

# --------------------------------------------------------------------------- tasks


def _clean_labels(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None
    out: list[str] = []
    for raw in value:
        label = " ".join(str(raw).split()).strip().lower()[:40]
        if label and label not in out:
            out.append(label)
    return out[:20]


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    body: str = ""
    status: TaskStatus = "todo"
    priority: Priority = "normal"
    stage: Stage | None = None
    due_date: date | None = None
    labels: list[str] = []
    # assignee: a user id (a member), an agent id (owned by a member), or both
    assignee_user_id: str | None = None
    assignee_agent_id: str | None = None
    source_meeting_id: str | None = None
    position: float | None = None  # default: end of the status column
    client_key: ClientKey = None

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("Title cannot be empty")
        return v

    @field_validator("labels")
    @classmethod
    def _labels(cls, v: list[str]) -> list[str]:
        return _clean_labels(v) or []


class TaskPatch(BaseModel):
    """Only the fields you send are changed. Send null to clear assignee, stage or due date."""

    title: str | None = Field(None, min_length=1, max_length=500)
    body: str | None = None
    status: TaskStatus | None = None
    priority: Priority | None = None
    stage: Stage | None = None
    due_date: date | None = None
    labels: list[str] | None = None
    assignee_user_id: str | None = None
    assignee_agent_id: str | None = None
    source_meeting_id: str | None = None
    position: float | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = " ".join(v.split())
        if not v:
            raise ValueError("Title cannot be empty")
        return v

    @field_validator("labels")
    @classmethod
    def _labels(cls, v: list[str] | None) -> list[str] | None:
        return _clean_labels(v)


class TaskMoveIn(BaseModel):
    """Move a task on the board. Give `position`, or the neighbours (`after_id` / `before_id`),
    or nothing (= end of the column)."""

    status: TaskStatus
    position: float | None = None
    after_id: str | None = None  # the task that will be just above this one
    before_id: str | None = None  # the task that will be just below this one


class TaskClaimIn(BaseModel):
    """Assign the task to yourself. With `agent_id`, assign it to one of your agents.
    From an agent token, the task goes to that agent (acting for its user).
    `start` also moves a backlog/todo task to doing."""

    agent_id: str | None = None
    start: bool = False


class MeetingRef(BaseModel):
    id: str
    title: str
    date: dt.date | None = None


class TaskOut(EntityOut):
    number: int
    title: str
    body: str
    status: str
    priority: str
    stage: str | None
    due_date: date | None
    position: float
    labels: list[str]
    assignee: ActorOut | None
    assignee_user_id: str | None
    assignee_agent_id: str | None
    source_meeting_id: str | None
    source_meeting: MeetingRef | None = None
    comment_count: int = 0
    client_key: str | None = None


class AssigneeAgent(AgentRef):
    owner: UserRef


class AssigneesOut(BaseModel):
    """Who a task can be assigned to: project members and the agents they own."""

    users: list[UserRef]
    agents: list[AssigneeAgent]


class TaskStatsOut(BaseModel):
    by_status: dict[str, int]
    open: int
    overdue: int
    mine: int


# --------------------------------------------------------------------------- decisions


class DecisionIn(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    context: str = ""
    decision: str = ""
    alternatives: str = ""
    status: DecisionStatus = "proposed"
    decided_on: date | None = None
    source_meeting_id: str | None = None
    # id or number of an older decision that this one replaces (it becomes "superseded")
    supersedes: str | None = None
    # related items to link at create time, as "type:key" (e.g. "issue:12", "run:<id>")
    links: list[str] = Field(default_factory=list, max_length=50)
    client_key: ClientKey = None

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("Title cannot be empty")
        return v


class DecisionPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=500)
    context: str | None = None
    decision: str | None = None
    alternatives: str | None = None
    status: DecisionStatus | None = None
    decided_on: date | None = None
    source_meeting_id: str | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = " ".join(v.split())
        if not v:
            raise ValueError("Title cannot be empty")
        return v


class SupersedeIn(BaseModel):
    """`by`: id or number of the newer decision that replaces this one."""

    by: str = Field(min_length=1)


class DecisionRef(BaseModel):
    id: str
    number: int
    title: str
    status: str
    decided_on: date | None = None


class DecisionOut(EntityOut):
    number: int
    title: str
    context: str
    decision: str
    alternatives: str
    status: str
    decided_on: date | None
    source_meeting_id: str | None
    source_meeting: MeetingRef | None = None
    superseded_by_id: str | None
    superseded_by: DecisionRef | None = None
    supersedes: list[DecisionRef] = []
    comment_count: int = 0
    client_key: str | None = None


class DecisionDetailOut(DecisionOut):
    # the whole supersede chain, oldest first (includes this decision)
    chain: list[DecisionRef] = []
