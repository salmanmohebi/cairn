"""Module M (story): chapters of the project story.

Items (step, run, finding, decision, issue, meeting, task, idea, doc, submission) join a chapter
with a link `part_of` from the item to the chapter. Vault file: story/<NN>-<slug>.md.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import Date, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from cairn.db import Base
from cairn.models.core import ProjectScopedMixin


class Chapter(ProjectScopedMixin, Base):
    __tablename__ = "chapters"
    __table_args__ = (UniqueConstraint("project_id", "number"),)

    number: Mapped[int] = mapped_column(Integer)  # per project (db.next_number)
    title: Mapped[str] = mapped_column(String(300))
    stage: Mapped[str | None] = mapped_column(String(16))
    summary: Mapped[str] = mapped_column(Text, default="")  # markdown
    status: Mapped[str] = mapped_column(String(16), default="planned")  # planned|active|done
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    position: Mapped[float] = mapped_column(Float, default=0.0)
