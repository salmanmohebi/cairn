"""Module E (literature): pydantic schemas.

Base classes: cairn.schemas.core.EntityOut (id, project_id, created_at, updated_at, created_by),
cairn.schemas.core.Page[T] ({items, total}), cairn.schemas.core.ORMModel.
Enum-like values: cairn.enums (Literal types).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from cairn.enums import PaperStatus
from cairn.schemas.core import EntityInfoOut, EntityOut, UserRef

RadarSource = Literal["arxiv", "openalex"]


def clean_tags(tags: list[str] | None) -> list[str]:
    """Trim, lower-case, drop empties and duplicates (keeps order)."""
    out: list[str] = []
    for t in tags or []:
        t = " ".join(str(t).strip().lower().lstrip("#").split())[:60]
        if t and t not in out:
            out.append(t)
    return out[:30]


def clean_authors(authors: list[str] | str | None) -> list[str]:
    if isinstance(authors, str):
        sep = ";" if ";" in authors else ","
        authors = authors.split(sep)
    return [" ".join(str(a).split())[:200] for a in (authors or []) if str(a).strip()][:200]


# BibTeX keys: letters, digits and _ : . - + / (no spaces, braces or commas)
CITEKEY_PATTERN = r"^[A-Za-z0-9_:.\-+/]+$"


class _PaperFields(BaseModel):
    """Bibliographic fields shared by papers and suggestions."""

    authors: list[str] = []
    year: int | None = Field(None, ge=1000, le=2200)
    venue: str = Field("", max_length=300)
    url: str = Field("", max_length=2000)
    arxiv_id: str = Field("", max_length=50)
    doi: str = Field("", max_length=200)
    abstract: str = Field("", max_length=50_000)

    @field_validator("authors", mode="before")
    @classmethod
    def _authors(cls, v: Any) -> list[str]:
        return clean_authors(v)

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip()
        if v and not v.lower().startswith(("http://", "https://")):
            raise ValueError("The link must start with http:// or https://")
        return v


class PaperIn(_PaperFields):
    """Create a paper. Give `title` (and other fields), or only `identifier` (URL / arXiv id /
    DOI / OpenReview URL) and the server fetches the details. Given fields win over fetched ones."""

    identifier: str | None = Field(None, max_length=2000)
    title: str = Field("", max_length=1000)
    tags: list[str] = []
    status: PaperStatus = "to_read"
    why: str = Field("", max_length=50_000)
    notes: str = Field("", max_length=200_000)

    @field_validator("tags", mode="before")
    @classmethod
    def _tags(cls, v: Any) -> list[str]:
        return clean_tags(v)


class PaperPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=1000)
    authors: list[str] | None = None
    year: int | None = Field(None, ge=1000, le=2200)
    venue: str | None = Field(None, max_length=300)
    url: str | None = Field(None, max_length=2000)
    arxiv_id: str | None = Field(None, max_length=50)
    doi: str | None = Field(None, max_length=200)
    abstract: str | None = Field(None, max_length=50_000)
    tags: list[str] | None = None
    status: PaperStatus | None = None
    why: str | None = Field(None, max_length=50_000)
    notes: str | None = Field(None, max_length=200_000)
    # final round (PLAN C5): the BibTeX key; unique per project. Null = no change.
    citekey: str | None = Field(None, min_length=1, max_length=200, pattern=CITEKEY_PATTERN)

    @field_validator("authors", mode="before")
    @classmethod
    def _authors(cls, v: Any) -> list[str] | None:
        return None if v is None else clean_authors(v)

    @field_validator("tags", mode="before")
    @classmethod
    def _tags(cls, v: Any) -> list[str] | None:
        return None if v is None else clean_tags(v)

    @field_validator("url")
    @classmethod
    def _url(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if v and not v.lower().startswith(("http://", "https://")):
            raise ValueError("The link must start with http:// or https://")
        return v


class PaperOut(EntityOut):
    title: str
    authors: list[str]
    year: int | None
    venue: str
    url: str
    arxiv_id: str
    doi: str
    abstract: str
    tags: list[str]
    status: str
    why: str
    notes: str
    citekey: str | None = None  # final round (PLAN C5): BibTeX key, e.g. "smith2024deep"


class Backlink(BaseModel):
    rel: str
    direction: Literal["incoming", "outgoing"]
    link_id: str
    entity: EntityInfoOut


class PaperDetailOut(PaperOut):
    backlinks: list[Backlink] = []
    from_suggestion: SuggestionBrief | None = None


class SuggestionBrief(BaseModel):
    id: str
    source: str
    reason: str
    score: float | None


class LookupOut(BaseModel):
    """Result of a metadata lookup. `ok` False means: show the manual form prefilled with `meta`."""

    ok: bool
    kind: str  # arxiv | doi | openreview | url | title | empty
    source: str
    error: str
    meta: dict[str, Any]
    existing_paper_id: str | None = None  # already in this project's library
    existing_suggestion_id: str | None = None  # already waiting in the queue


class TagCount(BaseModel):
    tag: str
    count: int


class FacetsOut(BaseModel):
    total: int
    statuses: dict[str, int]
    tags: list[TagCount]
    pending_suggestions: int


# --------------------------------------------------------------------------- suggestions


class SuggestionIn(_PaperFields):
    identifier: str | None = Field(None, max_length=2000)
    title: str = Field("", max_length=1000)
    reason: str = Field("", max_length=10_000)
    score: float | None = Field(None, ge=0, le=1)


class SuggestionOut(EntityOut):
    title: str
    authors: list[str]
    year: int | None
    venue: str
    url: str
    arxiv_id: str
    doi: str
    abstract: str
    source: str
    radar_query_id: str | None
    radar_query: str | None = None
    reason: str
    score: float | None
    status: str
    decided_by: UserRef | None = None
    decided_at: datetime | None
    decision_note: str
    paper_id: str | None


class AcceptIn(BaseModel):
    tags: list[str] = []
    status: PaperStatus = "to_read"
    why: str = Field("", max_length=50_000)
    note: str = Field("", max_length=10_000)

    @field_validator("tags", mode="before")
    @classmethod
    def _tags(cls, v: Any) -> list[str]:
        return clean_tags(v)


class RejectIn(BaseModel):
    reason: str = Field("", max_length=10_000)


class AcceptOut(BaseModel):
    suggestion: SuggestionOut
    paper: PaperOut
    created: bool  # False when the paper was already in the library


# --------------------------------------------------------------------------- radar


class RadarQueryIn(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    sources: list[RadarSource] = ["arxiv", "openalex"]
    active: bool = True
    interval_days: int = Field(7, ge=1, le=90)

    @field_validator("sources")
    @classmethod
    def _sources(cls, v: list[str]) -> list[str]:
        v = list(dict.fromkeys(v))
        if not v:
            raise ValueError("Pick at least one source")
        return v


class RadarQueryPatch(BaseModel):
    query: str | None = Field(None, min_length=2, max_length=500)
    sources: list[RadarSource] | None = None
    active: bool | None = None
    interval_days: int | None = Field(None, ge=1, le=90)

    @field_validator("sources")
    @classmethod
    def _sources(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        v = list(dict.fromkeys(v))
        if not v:
            raise ValueError("Pick at least one source")
        return v


class RadarQueryOut(EntityOut):
    query: str
    sources: list[str]
    active: bool
    interval_days: int
    last_run_at: datetime | None
    last_result: dict[str, Any]
    next_run_at: datetime | None = None
    pending_count: int = 0
    found_count: int = 0


class RadarRunOut(BaseModel):
    query: RadarQueryOut
    fetched: int
    added: int
    duplicates: int
    not_relevant: int = 0  # results with no query word in title or abstract
    errors: list[str]
    suggestion_ids: list[str]


PaperDetailOut.model_rebuild()
