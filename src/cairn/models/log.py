"""Module B (log): steps, runs, findings. Step inputs/outputs are links (derived_from / produced_by)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Date, ForeignKey, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from cairn.db import Base, UTCDateTime
from cairn.models.core import ClientKeyMixin, ProjectScopedMixin, User, client_key_index


class Run(ClientKeyMixin, ProjectScopedMixin, Base):
    __tablename__ = "runs"
    __table_args__ = (client_key_index("runs"),)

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
    # Final round (L0, PLAN C4): the reproducible trail. All null = not known.
    # code: {repo, commit, branch, dirty, diff_sha256}
    code: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # environment: {python, lockfile: {name, sha256}, container_image, uenv, cuda, gpu, host,
    #               slurm_job_id}
    environment: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # seed: an int, or a list of ints (one per repeat)
    seed: Mapped[Any | None] = mapped_column(JSON)
    # compute: {gpu_hours, nodes, wall_s}
    compute: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class Step(ClientKeyMixin, ProjectScopedMixin, Base):
    __tablename__ = "steps"
    __table_args__ = (client_key_index("steps"),)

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
    # Final round (L0, PLAN C4): what came out of the step (Markdown), and the day the work was
    # done when it differs from the day it was logged (lists sort by done_on when set).
    outcome: Mapped[str] = mapped_column(Text, default="", server_default=text("''"))
    done_on: Mapped[date | None] = mapped_column(Date)


class Finding(ClientKeyMixin, ProjectScopedMixin, Base):
    __tablename__ = "findings"
    __table_args__ = (client_key_index("findings"),)

    title: Mapped[str] = mapped_column(String(500))  # the claim
    body: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="draft")
    stage: Mapped[str | None] = mapped_column(String(16))
    # Final round (L0, PLAN C3 / D5): who checked the result (a person other than the author),
    # when, and the short check note. All null = not checked.
    checked_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    check_note: Mapped[str] = mapped_column(Text, default="", server_default=text("''"))

    checked_by_user: Mapped[User | None] = relationship(
        User, foreign_keys=[checked_by_user_id], lazy="selectin", viewonly=True
    )

    @property
    def checked_by(self) -> dict[str, str] | None:
        """{id, name} of the person who checked the result, or None."""
        u = self.checked_by_user
        return {"id": u.id, "name": u.name} if u is not None else None
