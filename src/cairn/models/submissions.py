"""Module O1 (submissions): paper submissions and the review points of each one.

Vault file: submissions/<slug>.md (review points inside it; must round-trip). Repos, tasks and runs
are linked with `relates` links (review point -> task/run, submission -> repo).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import Date, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from cairn.db import Base
from cairn.models.core import ProjectScopedMixin


class Submission(ProjectScopedMixin, Base):
    __tablename__ = "submissions"
    __table_args__ = (UniqueConstraint("project_id", "slug"),)

    slug: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(500))
    venue: Mapped[str] = mapped_column(String(200), default="")
    track: Mapped[str] = mapped_column(String(200), default="")
    deadline: Mapped[date | None] = mapped_column(Date)
    # drafting/submitted/under_review/rebuttal/accepted/rejected/withdrawn/camera_ready/published
    status: Mapped[str] = mapped_column(String(20), default="drafting", index=True)
    paper_doc_id: Mapped[str | None] = mapped_column(ForeignKey("docs.id", ondelete="SET NULL"))
    arxiv_url: Mapped[str] = mapped_column(Text, default="")
    openreview_url: Mapped[str] = mapped_column(Text, default="")
    decision_date: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str] = mapped_column(Text, default="")  # markdown (the file body)


class ReviewPoint(ProjectScopedMixin, Base):
    """One reviewer point, addressed as "<reviewer>.<number>" (e.g. R1.3)."""

    __tablename__ = "review_points"
    __table_args__ = (UniqueConstraint("submission_id", "reviewer", "number"),)

    submission_id: Mapped[str] = mapped_column(
        ForeignKey("submissions.id", ondelete="CASCADE"), index=True
    )
    reviewer: Mapped[str] = mapped_column(String(32), default="R1")
    number: Mapped[int] = mapped_column(Integer, default=1)
    quote: Mapped[str] = mapped_column(Text, default="")  # the point, as the reviewer wrote it
    category: Mapped[str] = mapped_column(String(20), default="other")
    response: Mapped[str] = mapped_column(Text, default="")  # markdown: our answer
    status: Mapped[str] = mapped_column(
        String(16), default="todo"
    )  # todo/drafted/done/wont_address
    position: Mapped[float] = mapped_column(Float, default=0.0)
