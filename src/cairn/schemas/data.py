"""Module A (data): pydantic schemas for locations, datasets, pointers, issues and annotations.

Base classes: cairn.schemas.core.EntityOut (id, project_id, created_at, updated_at, created_by),
cairn.schemas.core.Page[T] ({items, total}), cairn.schemas.core.ORMModel.
Enum-like values: cairn.enums (Literal types).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from cairn.enums import (
    DatasetRole,
    DatasetStatus,
    EntityType,
    IssueKind,
    IssueStatus,
    LocationKind,
    PointerKind,
    PointerStatus,
    Severity,
    Stage,
)
from cairn.schemas.core import ClientKey, EntityInfoOut, EntityOut, IssueHit, SafeSource, UserRef

# Annotations can be put on these entity types (SPEC section 6.A).
AnnotationTarget = Literal["dataset", "pointer", "run"]
# Pointers belong to a dataset or a run (SPEC section 3).
PointerOwner = Literal["dataset", "run"]


# --------------------------------------------------------------------------- locations


class LocationIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: LocationKind = "other"
    root: str = ""
    env_var: str = Field("", max_length=100)
    access_note: str = ""

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Name cannot be empty")
        return v


class LocationPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    kind: LocationKind | None = None
    root: str | None = None
    env_var: str | None = Field(None, max_length=100)
    access_note: str | None = None


class LocationOut(EntityOut):
    name: str
    kind: str
    root: str
    env_var: str
    access_note: str
    pointer_count: int = 0


# --------------------------------------------------------------------------- datasets


class CardVariable(BaseModel):
    """One variable (column, band, field) of a dataset."""

    model_config = ConfigDict(extra="allow")

    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    units: str = ""
    dtype: str = ""


class DatasetCard(BaseModel):
    """Croissant-like description of a dataset. Every field is optional; extra keys are kept."""

    model_config = ConfigDict(extra="allow")

    summary: str = ""
    variables: list[CardVariable] = []
    temporal_coverage: dict[str, Any] = {}  # {start, end, description}
    spatial_coverage: dict[str, Any] = {}  # {bbox: [w, s, e, n], crs, description}
    resolution: dict[str, Any] = {}  # {spatial, temporal}
    format: str = ""
    size: str = ""
    keywords: list[str] = []
    citation: str = ""
    creators: list[str] = []
    known_limitations: str = ""  # markdown


class DatasetIn(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    slug: str | None = Field(None, pattern=r"^[a-z0-9][a-z0-9._-]{0,198}$")
    description: str = ""
    role: DatasetRole = "input"
    source_url: SafeSource = ""
    license: str = Field("", max_length=200)
    version: str = Field("", max_length=100)
    status: DatasetStatus = "active"
    card: DatasetCard = Field(default_factory=DatasetCard)
    client_key: ClientKey = None


class DatasetPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=300)
    slug: str | None = Field(None, pattern=r"^[a-z0-9][a-z0-9._-]{0,198}$")
    description: str | None = None
    role: DatasetRole | None = None
    source_url: SafeSource | None = None
    license: str | None = Field(None, max_length=200)
    version: str | None = Field(None, max_length=100)
    status: DatasetStatus | None = None
    card: DatasetCard | None = None


class DatasetOut(EntityOut):
    name: str
    slug: str
    description: str
    role: str
    source_url: str
    license: str
    version: str
    status: str
    card: dict[str, Any]
    client_key: str | None = None
    pointer_count: int = 0
    open_issue_count: int = 0
    annotation_count: int = 0
    pointer_status: dict[str, int] = {}  # status -> count
    # unresolved issues that affect it, its pointers, or the data it was made from
    open_issues: list[IssueHit] = []


# --------------------------------------------------------------------------- pointers


class PointerIn(BaseModel):
    owner_type: PointerOwner
    owner_id: str = Field(min_length=1)
    location_id: str | None = None
    path: str = Field(min_length=1)
    kind: PointerKind = "file"
    size_bytes: int | None = Field(None, ge=0)
    checksum: str = Field("", max_length=200)
    meta: dict[str, Any] = {}
    status: PointerStatus = "unknown"
    note: str = ""
    client_key: ClientKey = None


class PointerPatch(BaseModel):
    location_id: str | None = None
    path: str | None = Field(None, min_length=1)
    kind: PointerKind | None = None
    size_bytes: int | None = Field(None, ge=0)
    checksum: str | None = Field(None, max_length=200)
    meta: dict[str, Any] | None = None
    status: PointerStatus | None = None
    last_checked_at: datetime | None = None
    note: str | None = None


class PointerBulkIn(BaseModel):
    """Paste one pointer per line: `path [kind]`. Blank lines and lines starting with # are skipped."""

    owner_type: PointerOwner
    owner_id: str = Field(min_length=1)
    location_id: str | None = None
    lines: str
    default_kind: PointerKind = "file"


class LocationRef(BaseModel):
    id: str
    name: str
    kind: str
    root: str
    env_var: str


class PointerOut(EntityOut):
    owner_type: str
    owner_id: str
    location_id: str | None
    location: LocationRef | None = None
    path: str
    full_path: str = ""  # location root + path (variables like ${VAR} are kept)
    kind: str
    size_bytes: int | None
    checksum: str
    meta: dict[str, Any]
    status: str
    last_checked_at: datetime | None
    note: str
    client_key: str | None = None


class BulkLineError(BaseModel):
    line: int
    text: str
    error: str


class PointerBulkOut(BaseModel):
    created: list[PointerOut]
    skipped: list[str]  # paths that already exist for this owner and location
    errors: list[BulkLineError]


class CheckResultIn(BaseModel):
    """One result from the pointer checker (`cairn check`)."""

    id: str
    status: PointerStatus
    size_bytes: int | None = Field(None, ge=0)
    checksum: str | None = Field(None, max_length=200)
    meta: dict[str, Any] | None = None
    checked_at: datetime | None = None
    note: str | None = None


class CheckReportIn(BaseModel):
    results: list[CheckResultIn] = Field(max_length=5000)


class CheckReportOut(BaseModel):
    updated: int
    changed: int  # how many changed status
    unknown_ids: list[str]
    # results older than the pointer's last check (e.g. an old offline report sent again late):
    # they are skipped so they never overwrite a newer check
    stale_ids: list[str] = []


# --------------------------------------------------------------------------- issues


class RefIn(BaseModel):
    type: EntityType
    id: str = Field(min_length=1)  # id, number or slug
    note: str = ""


class IssueIn(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    body: str = ""
    kind: IssueKind = "data_bug"
    severity: Severity = "medium"
    status: IssueStatus = "open"
    stage: Stage | None = "data"
    assignee_user_id: str | None = None
    workaround: str = ""
    affects: list[RefIn] = []
    client_key: ClientKey = None


class IssuePatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=500)
    body: str | None = None
    kind: IssueKind | None = None
    severity: Severity | None = None
    status: IssueStatus | None = None
    stage: Stage | None = None
    assignee_user_id: str | None = None
    workaround: str | None = None
    # Steps or runs that fix the issue (adds a "fixes" link from each; `note` says how). Send it
    # with status "fixed" so the issue page shows what fixed it.
    fixed_by: list[RefIn] | None = Field(None, max_length=50)
    # Fields sent as null clear the value (assignee_user_id, stage). Fields left out stay as they are.


class AffectsOut(BaseModel):
    link_id: str
    note: str
    target: EntityInfoOut


class IssueOut(EntityOut):
    number: int
    title: str
    body: str
    kind: str
    severity: str
    status: str
    stage: str | None
    assignee_user_id: str | None
    assignee: UserRef | None = None
    workaround: str
    affects: list[AffectsOut] = []
    fixed_by: list[EntityInfoOut] = []
    client_key: str | None = None
    # open issues: what it reaches beyond the items it affects directly, by type
    # ({"run": 6, "finding": 5, "dataset": 1}); the full list is GET /impact/issue/{number}
    downstream: dict[str, int] = {}


class SimilarIssueOut(BaseModel):
    """An open issue that may be the same problem as a new one (see GET /issues/similar)."""

    issue: IssueOut
    score: float  # 0..1: how close the titles are
    same_target: bool  # it affects the same dataset / pointer / run (or its pointers)
    likely_duplicate: bool  # close enough that a new issue is probably not needed
    reasons: list[str]  # simple words, e.g. "Affects the same dataset"


# --------------------------------------------------------------------------- annotations


def _check_selector(sel: dict[str, Any]) -> dict[str, Any]:
    """Validate the well-known selector keys. Other keys are kept as they are."""
    if "samples" in sel:
        s = sel["samples"]
        if not isinstance(s, list) or not all(isinstance(x, (str, int)) for x in s):
            raise ValueError("samples must be a list of ids (text or numbers)")
    if "region" in sel:
        region = sel["region"]
        if not isinstance(region, dict):
            raise ValueError('region must be an object like {"bbox": [w, s, e, n]}')
        if "bbox" in region:
            bbox = region["bbox"]
            if (
                not isinstance(bbox, list)
                or len(bbox) != 4
                or not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in bbox)
            ):
                raise ValueError("bbox must be four numbers: [west, south, east, north]")
            if bbox[0] > bbox[2] or bbox[1] > bbox[3]:
                raise ValueError("bbox must be [west, south, east, north] with west <= east")
    if "time" in sel:
        t = sel["time"]
        if (
            not isinstance(t, list)
            or len(t) != 2
            or not all(x is None or isinstance(x, str) for x in t)
        ):
            raise ValueError("time must be [from, to] (text dates, or null for open ends)")
        if t[0] and t[1] and t[0] > t[1]:
            raise ValueError("time range: from must be before to")
    if "column" in sel and not isinstance(sel["column"], str):
        raise ValueError("column must be text")
    if "columns" in sel and (
        not isinstance(sel["columns"], list) or not all(isinstance(c, str) for c in sel["columns"])
    ):
        raise ValueError("columns must be a list of names")
    return sel


class AnnotationIn(BaseModel):
    target_type: AnnotationTarget
    target_id: str = Field(min_length=1)
    selector: dict[str, Any] = {}
    label: str = Field("", max_length=200)
    body: str = ""

    @field_validator("selector")
    @classmethod
    def _sel(cls, v: dict[str, Any]) -> dict[str, Any]:
        return _check_selector(v)


class AnnotationPatch(BaseModel):
    selector: dict[str, Any] | None = None
    label: str | None = Field(None, max_length=200)
    body: str | None = None

    @field_validator("selector")
    @classmethod
    def _sel(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        return _check_selector(v) if v is not None else v


class AnnotationOut(EntityOut):
    target_type: str
    target_id: str
    target: EntityInfoOut | None = None
    selector: dict[str, Any]
    label: str
    body: str
