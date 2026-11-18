"""Module B (log): pydantic schemas for steps, runs, findings (shown as Results), timeline, activity.

Entity refs in request bodies can be given as {"type": "dataset", "id": "era5"} or as the string
"dataset:era5". The id may be an id, a per-project number, a slug or a doc title.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, model_validator

from cairn.enums import (
    ENTITY_TYPES,
    EntityType,
    FindingStatus,
    RunStatus,
    Stage,
    StepSource,
    StepStatus,
)
from cairn.schemas.core import (
    ActorOut,
    EntityInfoOut,
    EntityOut,
    EventOut,
    HttpUrlStr,
    IssueHit,
)

# --------------------------------------------------------------------------- refs


class RefIn(BaseModel):
    """A reference to any entity in the same project."""

    type: EntityType
    id: str = Field(min_length=1, max_length=300)

    @model_validator(mode="before")
    @classmethod
    def _from_string(cls, value: Any) -> Any:
        if isinstance(value, str):
            kind, sep, key = value.partition(":")
            if not sep or kind not in ENTITY_TYPES or not key.strip():
                raise ValueError('Use "type:id", for example "dataset:era5"')
            return {"type": kind, "id": key.strip()}
        return value


# --------------------------------------------------------------------------- steps


class StepIn(BaseModel):
    stage: Stage = "other"
    title: str = Field(min_length=1, max_length=500, description="What was done")
    why: str = ""
    how: str = ""
    command: str = ""
    cwd: str = ""
    git_repo: str = ""
    git_commit: str = Field("", max_length=64)
    env: dict[str, Any] = Field(default_factory=dict)
    status: StepStatus = "done"
    started_at: datetime | None = None
    ended_at: datetime | None = None
    exit_code: int | None = None
    run_id: str | None = None
    # None = guess from the caller: browser -> web, agent token -> mcp, plain token -> cli
    source: StepSource | None = None
    inputs: list[RefIn] = Field(default_factory=list, description="derived_from links")
    outputs: list[RefIn] = Field(default_factory=list, description="produced_by links")


class StepStartIn(BaseModel):
    """Start a step now (status running). Finish it later with POST /steps/{id}/finish."""

    stage: Stage = "other"
    title: str = Field(min_length=1, max_length=500)
    why: str = ""
    how: str = ""
    command: str = ""
    cwd: str = ""
    git_repo: str = ""
    git_commit: str = Field("", max_length=64)
    env: dict[str, Any] = Field(default_factory=dict)
    started_at: datetime | None = None
    run_id: str | None = None
    source: StepSource | None = None
    inputs: list[RefIn] = Field(default_factory=list)
    outputs: list[RefIn] = Field(default_factory=list)


class StepFinishIn(BaseModel):
    # None = "done", or "failed" when exit_code is not 0
    status: StepStatus | None = None
    exit_code: int | None = None
    ended_at: datetime | None = None
    how: str | None = None
    outputs: list[RefIn] = Field(default_factory=list, description="added as produced_by links")


class StepPatch(BaseModel):
    stage: Stage | None = None
    title: str | None = Field(None, min_length=1, max_length=500)
    why: str | None = None
    how: str | None = None
    command: str | None = None
    cwd: str | None = None
    git_repo: str | None = None
    git_commit: str | None = Field(None, max_length=64)
    env: dict[str, Any] | None = None
    status: StepStatus | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    exit_code: int | None = None
    run_id: str | None = None
    # when given, the step's input/output links are replaced by these
    inputs: list[RefIn] | None = None
    outputs: list[RefIn] | None = None


class StepOut(EntityOut):
    stage: str
    title: str
    why: str
    how: str
    command: str
    cwd: str
    git_repo: str
    git_commit: str
    env: dict[str, Any]
    status: str
    started_at: datetime | None
    ended_at: datetime | None
    exit_code: int | None
    run_id: str | None
    source: str
    duration_s: float | None = None
    run: EntityInfoOut | None = None
    inputs: list[EntityInfoOut] = []
    outputs: list[EntityInfoOut] = []
    # unresolved issues that may affect it (directly or through its inputs/evidence)
    open_issues: list[IssueHit] = []
    # issues that affected it and were fixed after it was made: it may need a re-run
    fixed_issues: list[IssueHit] = []


# --------------------------------------------------------------------------- runs


class RunIn(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    group: str = Field("", max_length=200)
    intent: str = ""
    config: dict[str, Any] = Field(default_factory=dict)
    model_summary: str = ""
    status: RunStatus = "planned"
    started_at: datetime | None = None
    ended_at: datetime | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)
    compare_to: list[str] = Field(default_factory=list)
    tracker_url: HttpUrlStr = ""
    inputs: list[RefIn] = Field(default_factory=list, description="derived_from links")


class RunPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=300)
    group: str | None = Field(None, max_length=200)
    intent: str | None = None
    config: dict[str, Any] | None = None
    model_summary: str | None = None
    status: RunStatus | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    metrics: dict[str, Any] | None = None
    compare_to: list[str] | None = None
    tracker_url: HttpUrlStr | None = None
    inputs: list[RefIn] | None = None


class MetricsIn(BaseModel):
    """Merge these metrics into the run's metrics (new keys are added, same keys replaced)."""

    metrics: dict[str, Any]


class RunOut(EntityOut):
    name: str
    group: str
    intent: str
    config: dict[str, Any]
    model_summary: str
    status: str
    started_at: datetime | None
    ended_at: datetime | None
    metrics: dict[str, Any]
    compare_to: list[str]
    tracker_url: str
    duration_s: float | None = None
    # unresolved issues that may affect it (directly or through its inputs/evidence)
    open_issues: list[IssueHit] = []
    # issues that affected it and were fixed after it was made: it may need a re-run
    fixed_issues: list[IssueHit] = []


class RunDetailOut(RunOut):
    inputs: list[EntityInfoOut] = []  # direct derived_from targets
    upstream: list[EntityInfoOut] = []  # everything the run was made from, transitively
    steps: list[StepOut] = []  # steps with run_id = this run
    results: list[EntityInfoOut] = []  # findings with this run as evidence
    issues: list[IssueHit] = []
    compare_runs: list[EntityInfoOut] = []


class GroupCount(BaseModel):
    group: str
    count: int


class CompareRow(BaseModel):
    key: str
    values: list[Any]
    differs: bool
    best: int | None = None  # index of the best value (metrics only)
    lower_is_better: bool | None = None


class CompareOut(BaseModel):
    runs: list[RunOut]
    config: list[CompareRow]
    metrics: list[CompareRow]


# --------------------------------------------------------------------------- findings (Results)


class FindingIn(BaseModel):
    title: str = Field(min_length=1, max_length=500, description="The claim")
    body: str = ""
    status: FindingStatus = "draft"
    stage: Stage | None = None
    evidence: list[RefIn] = Field(default_factory=list)


class FindingPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=500)
    body: str | None = None
    status: FindingStatus | None = None
    stage: Stage | None = None
    # when given, the evidence links are replaced by these
    evidence: list[RefIn] | None = None


class FigureOut(BaseModel):
    id: str
    filename: str
    content_type: str
    caption: str
    url: str


class EvidenceOut(EntityInfoOut):
    link_id: str
    note: str = ""


class FindingOut(EntityOut):
    title: str
    body: str
    status: str
    stage: str | None
    evidence: list[EvidenceOut] = []
    figures: list[FigureOut] = []
    # unresolved issues that may affect it (directly or through its inputs/evidence)
    open_issues: list[IssueHit] = []
    # issues that affected it and were fixed after it was made: it may need a re-run
    fixed_issues: list[IssueHit] = []


# --------------------------------------------------------------------------- timeline / activity


class StepBrief(BaseModel):
    id: str
    title: str
    stage: str
    status: str
    why: str
    command: str
    source: str
    exit_code: int | None
    started_at: datetime | None
    ended_at: datetime | None
    duration_s: float | None = None


class TimelineItem(BaseModel):
    kind: str  # event kind, or "step" for a step card
    ts: datetime
    stage: str | None
    actor: ActorOut
    summary: str
    entity: EntityInfoOut | None = None
    event: EventOut | None = None
    step: StepBrief | None = None


class TimelineDay(BaseModel):
    date: str  # YYYY-MM-DD (UTC)
    items: list[TimelineItem]


class TimelineOut(BaseModel):
    days: list[TimelineDay]
    count: int
    next_before: datetime | None  # pass as ?before= to load older items; None = no more


class StageLane(BaseModel):
    stage: str
    steps: int
    events: int
    done: int
    running: int
    failed: int
    first: datetime | None
    last: datetime | None
    counts: list[int]  # one per bucket
    recent: list[StepBrief]


class LifecycleOut(BaseModel):
    bucket: str  # week | day | month
    buckets: list[str]  # start date of each bucket (YYYY-MM-DD)
    lanes: list[StageLane]


class ActiveActor(BaseModel):
    actor: ActorOut
    last_ts: datetime
    count: int
    last_summary: str


class ActivityItem(BaseModel):
    event: EventOut
    entity: EntityInfoOut | None = None


class ActivityOut(BaseModel):
    items: list[ActivityItem]
    active: list[ActiveActor]
    last_seq: int
