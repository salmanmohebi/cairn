"""Module E (literature): papers, suggestions, radar queries."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from cairn.db import Base, UTCDateTime
from cairn.models.core import ProjectScopedMixin


class Paper(ProjectScopedMixin, Base):
    __tablename__ = "papers"
    # citekey is unique per project when set (SQL NULLs never collide)
    __table_args__ = (Index("uq_papers_citekey", "project_id", "citekey", unique=True),)

    title: Mapped[str] = mapped_column(Text)
    authors: Mapped[list[str]] = mapped_column(JSON, default=list)
    year: Mapped[int | None] = mapped_column(Integer)
    venue: Mapped[str] = mapped_column(String(300), default="")
    url: Mapped[str] = mapped_column(Text, default="")
    arxiv_id: Mapped[str] = mapped_column(String(50), default="", index=True)
    doi: Mapped[str] = mapped_column(String(200), default="", index=True)
    abstract: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default="to_read")
    why: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    # Final round (L0, PLAN C5): BibTeX key, e.g. "smith2024deep" (author + year + first word).
    # Editable; null until generated.
    citekey: Mapped[str | None] = mapped_column(String(200))


class RadarQuery(ProjectScopedMixin, Base):
    __tablename__ = "radar_queries"

    query: Mapped[str] = mapped_column(Text)
    sources: Mapped[list[str]] = mapped_column(JSON, default=lambda: ["arxiv", "openalex"])
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    interval_days: Mapped[int] = mapped_column(Integer, default=7)
    # result of the last run: {"fetched", "added", "duplicates", "errors": [...]}
    last_result: Mapped[dict] = mapped_column(JSON, default=dict)


class Suggestion(ProjectScopedMixin, Base):
    __tablename__ = "suggestions"

    title: Mapped[str] = mapped_column(Text)
    authors: Mapped[list[str]] = mapped_column(JSON, default=list)
    year: Mapped[int | None] = mapped_column(Integer)
    venue: Mapped[str] = mapped_column(String(300), default="")
    url: Mapped[str] = mapped_column(Text, default="")
    arxiv_id: Mapped[str] = mapped_column(String(50), default="", index=True)
    doi: Mapped[str] = mapped_column(String(200), default="", index=True)
    abstract: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(16), default="user")
    radar_query_id: Mapped[str | None] = mapped_column(
        ForeignKey("radar_queries.id", ondelete="SET NULL")
    )
    reason: Mapped[str] = mapped_column(Text, default="")
    score: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    decided_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # why it was rejected (or a note on acceptance)
    decision_note: Mapped[str] = mapped_column(Text, default="")
    paper_id: Mapped[str | None] = mapped_column(ForeignKey("papers.id", ondelete="SET NULL"))
