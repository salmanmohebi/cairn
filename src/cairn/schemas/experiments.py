"""Lane 1 (pro: experiments): schemas for compare, seeds, baselines and deltas, rerun, data
versions pinned at use, "same run exists" warnings and the live "running now" list.

The run and step responses in schemas/log.py use these types.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel

from cairn.schemas.core import ActorOut


class DataUseOut(BaseModel):
    """One dataset or data file a run or step used, with the version it had at that time."""

    type: str  # dataset | pointer
    id: str
    title: str = ""  # (filled by experiments.data_use_out; the raw pin has none)
    url: str = ""
    version: str | None = None  # what it was when used ("v3", a checksum, a date)
    now: str | None = None  # what it is now (when known)
    changed: bool = False  # the data changed since it was used
    note: str = ""  # what changed, in words ("version v2 -> v3", "files changed")
    at: datetime | None = None  # when it was pinned (first use)


class MetricDelta(BaseModel):
    """value - baseline value, and whether that is better for the metric's goal."""

    delta: float
    better: bool | None = None  # None: no change, or the goal is not known


class MetricStat(BaseModel):
    mean: float
    std: float | None = None  # sample standard deviation (None for one value)
    n: int


class SeedSummary(BaseModel):
    """Runs that differ only by seed (same group, config and code): one row."""

    count: int
    seeds: list[Any]
    run_ids: list[str]
    metrics: dict[str, MetricStat] = {}


class SameRunOut(BaseModel):
    """An earlier run with the same code (commit), command or config, and the same data."""

    id: str
    name: str
    url: str
    status: str
    created_at: datetime
    started_at: datetime | None = None
    by: ActorOut
    metric: str | None = None
    value: float | None = None
    message: str  # 'A run with the same code and data exists: run:... (val 0.81, 3 days ago).'


class RerunItem(BaseModel):
    key: str  # commit | clean | patch | environment | seed | command | data
    label: str
    ok: bool | None  # None = not known
    detail: str = ""
    fix: str = ""


class RerunOut(BaseModel):
    """How to run a run again: the shell lines, and what the trail still misses."""

    run_id: str
    script: str
    command: str = ""
    cwd: str = ""
    repo: str = ""
    commit: str = ""
    branch: str = ""
    dirty: bool | None = None
    has_patch: bool = False
    patch_bytes: int = 0
    patch_url: str = ""
    setup: str = ""
    checklist: list[RerunItem] = []
    data: list[DataUseOut] = []
    output_tail: str = ""
    end_reason: str = ""


class NowItem(BaseModel):
    """A run or step that is running now: who runs it and for how long."""

    type: str  # run | step
    id: str
    title: str
    url: str
    status: str
    group: str = ""
    started_at: datetime | None = None
    running_for_s: float | None = None
    last_seen: datetime | None = None
    lost: bool = False  # no sign of life for LOST_AFTER_HOURS: "Lost?"
    by: ActorOut
    run_id: str | None = None  # a step's run


class NowOut(BaseModel):
    runs: list[NowItem]
    steps: list[NowItem]
    lost_after_hours: int


class DataChangedRun(BaseModel):
    """A run (or step) built on data that changed since it was used."""

    type: str
    id: str
    title: str
    url: str
    status: str
    changes: list[DataUseOut]


class DataChangedOut(BaseModel):
    items: list[DataChangedRun]
    total: int


class BaselineIn(BaseModel):
    """Set (or clear) the baseline of the run's group. It is kept in status.md
    (`models.groups.<group>.baseline`), the same key Home reads."""

    clear: bool = False
