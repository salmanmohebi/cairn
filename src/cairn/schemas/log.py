"""Module B (log): pydantic schemas for steps, runs, findings (shown as Results), timeline, activity.

Entity refs in request bodies can be given as {"type": "dataset", "id": "era5"} or as the string
"dataset:era5". The id may be an id, a per-project number, a slug or a doc title.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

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
    ClientKey,
    EntityInfoOut,
    EntityOut,
    EventOut,
    HttpUrlStr,
    IssueHit,
    Page,
    UserRef,
)
from cairn.schemas.experiments import (
    DataUseOut,
    MetricDelta,
    SameRunOut,
    SeedSummary,
)
from cairn.schemas.trust import Outcome, TrustOut

OUTCOME_HELP = "What came out of the step: the result, numbers, what changed (Markdown)"
DONE_ON_HELP = "The day the work was done, when it is not the day it is logged (YYYY-MM-DD)"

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
    outcome: str = Field("", max_length=50_000, description=OUTCOME_HELP)
    done_on: date | None = Field(None, description=DONE_ON_HELP)
    client_key: ClientKey = None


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
    done_on: date | None = Field(None, description=DONE_ON_HELP)
    client_key: ClientKey = None


class StepFinishIn(BaseModel):
    # None = "done", or "failed" when exit_code is not 0
    status: StepStatus | None = None
    exit_code: int | None = None
    ended_at: datetime | None = None
    how: str | None = None
    outputs: list[RefIn] = Field(default_factory=list, description="added as produced_by links")
    outcome: str | None = Field(None, max_length=50_000, description=OUTCOME_HELP)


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
    # null clears the outcome (it becomes "")
    outcome: str | None = Field(None, max_length=50_000, description=OUTCOME_HELP)
    done_on: date | None = Field(None, description=DONE_ON_HELP)

    @field_validator("outcome")
    @classmethod
    def _outcome(cls, v: str | None) -> str:
        return v or ""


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
    outcome: str = ""
    done_on: date | None = None
    client_key: str | None = None
    duration_s: float | None = None
    run: EntityInfoOut | None = None
    inputs: list[EntityInfoOut] = []
    outputs: list[EntityInfoOut] = []
    # unresolved issues that may affect it (directly or through its inputs/evidence)
    open_issues: list[IssueHit] = []
    # issues that affected it and were fixed after it was made: it may need a re-run
    fixed_issues: list[IssueHit] = []
    # lane 1 (pro M4): the data it used, with the version at that time; true when it changed
    data_used: list[DataUseOut] = []
    data_changed: bool = False
    # lane 1 (pro D3): on start / create only: earlier runs with the same code, command and data
    same_runs: list[SameRunOut] = []


# --------------------------------------------------------------------------- runs


class RunCode(BaseModel):
    """The code a run used (final round, PLAN C4). Extra keys are kept."""

    model_config = ConfigDict(extra="allow")

    repo: str | None = Field(None, max_length=2000, description="Git remote URL or repo name")
    commit: str | None = Field(None, max_length=64, description="Full git commit hash")
    branch: str | None = Field(None, max_length=300)
    dirty: bool | None = Field(None, description="True when the work tree had uncommitted changes")
    diff_sha256: str | None = Field(None, max_length=64, description="sha256 of `git diff HEAD`")


class RunLockfile(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str | None = Field(None, max_length=300, examples=["uv.lock"])
    sha256: str | None = Field(None, max_length=64)


class RunEnvironment(BaseModel):
    """Where and with what software a run ran (final round, PLAN C4). Extra keys are kept."""

    model_config = ConfigDict(extra="allow")

    python: str | None = Field(None, max_length=100, examples=["3.12.7"])
    lockfile: RunLockfile | None = None
    container_image: str | None = Field(None, max_length=1000)
    uenv: str | None = Field(None, max_length=300)
    cuda: str | None = Field(None, max_length=100)
    gpu: str | None = Field(None, max_length=300, examples=["NVIDIA GH200 120GB"])
    host: str | None = Field(None, max_length=300)
    slurm_job_id: str | None = Field(None, max_length=100)


class RunCompute(BaseModel):
    """How much compute a run used (final round, PLAN C4). Extra keys are kept."""

    model_config = ConfigDict(extra="allow")

    gpu_hours: float | None = Field(None, ge=0)
    nodes: int | None = Field(None, ge=0)
    wall_s: float | None = Field(None, ge=0, description="Wall-clock time in seconds")


# seed: one int, or a list of ints (one per repeat)
RunSeed = int | list[int]
# Night build (lane B): where the record came from ("sync" = sent later from the CLI outbox),
# and how a run reruns another one
RunSource = Literal["web", "cli", "mcp", "import", "sync"]
RerunKind = Literal["redo", "reproduce"]
RERUN_KINDS: tuple[str, ...] = ("redo", "reproduce")
RUN_SOURCES: tuple[str, ...] = ("web", "cli", "mcp", "import", "sync")


class _RunTrail(BaseModel):
    """code / environment / compute are stored as plain JSON without the empty keys."""

    @field_serializer("code", "environment", "compute", check_fields=False)
    def _trail(self, v: BaseModel | None) -> dict[str, Any] | None:
        return None if v is None else v.model_dump(exclude_none=True)


class RunIn(_RunTrail):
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
    code: RunCode | None = None
    environment: RunEnvironment | None = None
    seed: RunSeed | None = None
    compute: RunCompute | None = None
    # lane 1 (pro M3): what `cairn run` saw: the uncommitted diff, the end of the output and
    # why the run ended early. The server removes secrets and keeps at most PATCH_MAX_BYTES.
    patch: str = Field("", max_length=1_100_000)
    output_tail: str = Field("", max_length=50_000)
    end_reason: str = Field("", max_length=300)
    client_key: ClientKey = None
    # Night build (lane B, items 1/3/9): the CLI outbox sends a run later with its real times
    # (`source: "sync"`, past `ended_at` and `heartbeat_at`); a run can redo or reproduce
    # another one (`rerun_of`: "run:<id>" or the id, `rerun_kind`: redo | reproduce).
    source: RunSource | None = None
    heartbeat_at: datetime | None = None
    rerun_of: str | None = Field(None, max_length=300)
    rerun_kind: RerunKind | None = None


class RunPatch(_RunTrail):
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
    # sent as null: the value is cleared
    code: RunCode | None = None
    environment: RunEnvironment | None = None
    seed: RunSeed | None = None
    compute: RunCompute | None = None
    # lane 1 (pro M3): null = no change, "" clears
    patch: str | None = Field(None, max_length=1_100_000)
    output_tail: str | None = Field(None, max_length=50_000)
    end_reason: str | None = Field(None, max_length=300)
    # true: a sign of life of a running run (no event, no file change; see heartbeat_at)
    heartbeat: bool | None = None
    # Night build (lane B): a past sign of life (the outbox sends it later), the source, and
    # the run this one reruns ("" clears rerun_of)
    heartbeat_at: datetime | None = None
    source: RunSource | None = None
    rerun_of: str | None = Field(None, max_length=300)
    rerun_kind: RerunKind | None = None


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
    code: dict[str, Any] | None = None
    environment: dict[str, Any] | None = None
    seed: int | list[int] | None = None
    compute: dict[str, Any] | None = None
    client_key: str | None = None
    # the run's duration: end - start, or for a requeued Slurm job (compute.attempts > 1) the
    # compute time of its last attempt (compute.wall_s)
    duration_s: float | None = None
    # end - first start (with queue waits and earlier attempts of a requeued job)
    elapsed_s: float | None = None
    # unresolved issues that may affect it (directly or through its inputs/evidence)
    open_issues: list[IssueHit] = []
    # issues that affected it and were fixed after it was made: it may need a re-run
    fixed_issues: list[IssueHit] = []
    # lane 1 (pro): trust and rerun
    end_reason: str = ""  # why it ended early ("killed (time limit or preempted)")
    patch_bytes: int = 0  # size of the saved uncommitted diff (GET /runs/{id}/patch)
    heartbeat_at: datetime | None = None
    lost: bool = False  # running, but no sign of life for 48 hours: "Lost?"
    data_used: list[DataUseOut] = []  # the data it used, with the version at that time
    data_changed: bool = False  # some of that data changed since: "Data changed since this run"
    # runs that differ only by seed (same group, config, code) share a seed_group
    seed_group: str | None = None
    seeds: SeedSummary | None = None
    # the group's baseline (status.md, or a run named "...baseline...") and the deltas to it
    baseline_id: str | None = None
    is_baseline: bool = False
    deltas: dict[str, MetricDelta] = {}
    # Lane 2 trust: the one chip (through the checked results that use it as evidence)
    trust: TrustOut | None = None
    # Night build (lane B): where the record came from, and the run this one reruns
    source: str = ""
    rerun_of_id: str | None = None
    rerun_kind: str | None = None


class RunFileOut(BaseModel):
    """A file a run made or keeps (a figure, a small table, a log), with its hash."""

    id: str
    name: str  # the file name (a relative path for `cairn run --save`: the caption)
    filename: str
    content_type: str
    size: int
    sha256: str
    caption: str = ""
    url: str  # the download URL
    preview: bool = False  # an image the page may show inline
    produced_by_run_id: str | None = None


class ReproductionOut(BaseModel):
    """The verdict of a rerun against the run it reproduces or redoes."""

    original_id: str
    new_run_id: str
    new_run: EntityInfoOut | None = None
    kind: str  # redo | reproduce
    verdict: str  # reproduced | differs | could_not_run | not_comparable
    text: str  # "reproduced" / "differs: rmse 0.81 vs 0.86" / "could not run"
    details: list[dict[str, Any]] = []  # [{metric, original, new, tolerance, ok}]
    by: ActorOut | None = None
    at: datetime | None = None


class RerunLinkOut(BaseModel):
    """A run that reruns this run (redo or reproduce), with its verdict when there is one."""

    run: EntityInfoOut
    kind: str
    status: str
    verdict: ReproductionOut | None = None


class RunDetailOut(RunOut):
    inputs: list[EntityInfoOut] = []  # direct derived_from targets
    upstream: list[EntityInfoOut] = []  # everything the run was made from, transitively
    steps: list[StepOut] = []  # steps with run_id = this run
    results: list[EntityInfoOut] = []  # findings with this run as evidence
    issues: list[IssueHit] = []
    compare_runs: list[EntityInfoOut] = []
    output_tail: str = ""  # the last lines of the output (members only)
    # on create only: earlier runs with the same code and data (pro D3)
    same_runs: list[SameRunOut] = []
    # Night build (lane B, items 8/9): the run's files, the run it reruns, the runs that rerun
    # it, and the newest reproduction verdict on it
    files: list[RunFileOut] = []
    rerun_of: EntityInfoOut | None = None
    reruns: list[RerunLinkOut] = []
    reproductions: list[ReproductionOut] = []
    # POST /runs with a client_key this actor used before: the earlier run, duplicate = true
    duplicate: bool = False


class RunListOut(Page[RunOut]):
    """GET /runs: a page of runs; with `columns=varying` also the config keys whose values
    differ between the runs that match (the varying settings of a sweep)."""

    varying_config: list[str] = []


class RerunPlanRun(BaseModel):
    id: str
    name: str
    group: str = ""
    status: str
    url: str = ""
    command_line: str  # one `cairn run --redo-of <id> ...` line, or a "# ..." note
    runnable: bool = True  # false: the command was not recorded


class RerunPlanOut(BaseModel):
    """GET /runs/rerun-plan: the runs to run again after a fix, one command line each."""

    runs: list[RerunPlanRun]
    total: int
    runnable: int
    skipped: list[dict[str, str]] = []  # [{id, name, why}] e.g. "started after the fix"
    commands_txt: str
    sbatch_snippet: str
    affected_by: str | None = None
    fixed_at: datetime | None = None


class NewerRunOut(BaseModel):
    """A result's evidence run that has a newer redo: "newer run available"."""

    run: EntityInfoOut  # the evidence run
    newer: EntityInfoOut  # the redo (done)
    text: str  # "newer run available: run:R2 (0.81 -> 0.79)"
    metric: str | None = None
    before: float | None = None
    after: float | None = None


class EvidenceRerunsOut(BaseModel):
    """GET /runs/reruns-of-evidence?finding=<id>: newer runs and reproduction verdicts for a
    result's evidence (the ResultPage "Use the new runs" action)."""

    newer: list[NewerRunOut] = []
    reproductions: list[ReproductionOut] = []
    evidence_after_swap: list[str] = []  # the evidence refs with each run replaced by its redo


class GroupCount(BaseModel):
    group: str
    count: int


class CompareRow(BaseModel):
    key: str
    values: list[Any]  # one per column (a seed group's mean for metrics)
    differs: bool
    best: int | None = None  # index of the best value (metrics only)
    lower_is_better: bool | None = None
    # lane 1 (pro M1/P8)
    section: str = ""  # metrics | config | status | code | environment | data | seed
    goal: str | None = None  # metrics: min | max | zero
    spread: list[float | None] | None = None  # metrics: std over the seeds of a column
    deltas: list[float | None] | None = None  # metrics: value - the baseline column's value
    better: list[bool | None] | None = None  # metrics: the delta is better for the goal


class CompareColumn(BaseModel):
    label: str
    run_ids: list[str]  # one run, or the runs of one seed group
    url: str
    group: str = ""
    status: str = ""
    seeds: int = 1


class CompareOut(BaseModel):
    runs: list[RunOut]
    config: list[CompareRow]
    metrics: list[CompareRow]
    # lane 1 (pro M1): columns (seed groups fold into one), the reference column and the other
    # rows (status, code, environment, data, seed)
    columns: list[CompareColumn] = []
    baseline: int | None = None  # index of the reference column
    baseline_source: str = ""  # group (status.md / name) | picked (?baseline=) | first
    details: list[CompareRow] = []


# --------------------------------------------------------------------------- findings (Results)


class FindingIn(BaseModel):
    title: str = Field(min_length=1, max_length=500, description="The claim")
    body: str = ""
    status: FindingStatus = "draft"
    stage: Stage | None = None
    # Lane 2 trust (M5): did it work? A negative result is a result too.
    outcome: Outcome = "positive"
    evidence: list[RefIn] = Field(default_factory=list)
    client_key: ClientKey = None


class FindingPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=500)
    body: str | None = None
    status: FindingStatus | None = None
    stage: Stage | None = None
    # when given, the evidence links are replaced by these
    evidence: list[RefIn] | None = None
    # final round (PLAN C3): the note of the person who checks the result; needed with
    # status "checked" (the API sets checked_by and checked_at). Null clears it ("").
    check_note: str | None = Field(None, max_length=5000)
    # Lane 2 trust: outcome (M5); the tick boxes of a check (D2, keys of trust.CHECK_ITEMS);
    # the one-line reason that a change to a published or retracted result needs (M2 "Amend").
    outcome: Outcome | None = None
    check_items: list[str] | None = Field(None, max_length=10)
    amend_reason: str | None = Field(None, max_length=300)

    @field_validator("check_note")
    @classmethod
    def _check_note(cls, v: str | None) -> str:
        return v or ""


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
    # final round (PLAN C3): who checked it (a person other than the author), when, and how
    checked_by_user_id: str | None = None
    checked_by: UserRef | None = None
    checked_at: datetime | None = None
    check_note: str = ""
    # true when an issue about its evidence was opened or fixed after checked_at
    needs_recheck: bool = False
    # Lane 2 trust: outcome, the version the check pinned, its tick boxes, and the one chip
    outcome: str = "positive"
    check_items: list[str] = []
    checked_sha: str | None = None
    checked_evidence_sha: str | None = None
    checked_commit: str | None = None
    trust: TrustOut | None = None
    client_key: str | None = None
    evidence: list[EvidenceOut] = []
    # evidence this reader may not see (a guest without the runs part): {type: count}
    hidden_evidence: dict[str, int] = {}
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
