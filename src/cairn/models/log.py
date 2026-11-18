"""Module B (log): steps, runs, findings. Step inputs/outputs are links (derived_from / produced_by)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from cairn.db import Base, UTCDateTime
from cairn.models.core import ProjectScopedMixin


class Run(ProjectScopedMixin, Base):
    __tablename__ = "runs"

    name: Mapped[str] = mapped_column(String(300))
    group: Mapped[str] = mapped_column(String(200), default="", index=True)
    intent: Mapped[str] = mapped_column(Text, default="")  # why the run exists (md)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    model_summary: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="planned")
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    compare_to: Mapped[list[str]] = mapped_column(JSON, default=list)
    tracker_url: Mapped[str] = mapped_column(Text, default="")


class Step(ProjectScopedMixin, Base):
    __tablename__ = "steps"

    stage: Mapped[str] = mapped_column(String(16), default="other", index=True)
    title: Mapped[str] = mapped_column(String(500))  # what
    why: Mapped[str] = mapped_column(Text, default="")
    how: Mapped[str] = mapped_column(Text, default="")
    command: Mapped[str] = mapped_column(Text, default="")
    cwd: Mapped[str] = mapped_column(Text, default="")
    git_repo: Mapped[str] = mapped_column(Text, default="")
    git_commit: Mapped[str] = mapped_column(String(64), default="")
    env: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="done")
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    exit_code: Mapped[int | None] = mapped_column(Integer)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(16), default="web")


class Finding(ProjectScopedMixin, Base):
    __tablename__ = "findings"

    title: Mapped[str] = mapped_column(String(500))  # the claim
    body: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="draft")
    stage: Mapped[str | None] = mapped_column(String(16))
