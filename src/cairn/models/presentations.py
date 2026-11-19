"""Module P (SPEC-V2 P): index rows of the presentations (final round, L0).

The decks themselves are Markdown files in the project folder (`presentations/<slug>.md`,
Marp-compatible); the files are the truth. This table is only an index (fast lists, search, links)
and can be rebuilt from the files. Status pins live in the vault file `status.md` and have no
table.
"""

from __future__ import annotations

from sqlalchemy import ForeignKey, Integer, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from cairn.db import Base, IdTimestampMixin


class Presentation(IdTimestampMixin, Base):
    __tablename__ = "presentations"
    __table_args__ = (UniqueConstraint("project_id", "slug"),)

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    slug: Mapped[str] = mapped_column(String(200))  # file name without .md
    title: Mapped[str] = mapped_column(String(500), default="")
    path: Mapped[str] = mapped_column(String(500))  # e.g. presentations/group-meeting.md
    slide_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
