"""Module S (vault): the index of the project folders.

The project folder (Markdown files in git) is the source of truth (SPEC-V2 S). These tables are
instance state: they say which file holds which entity, with the sha256 Cairn last wrote or read,
and which files could not be parsed ("Vault health").
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from cairn.db import Base, IdTimestampMixin, UTCDateTime, utcnow


class VaultFile(IdTimestampMixin, Base):
    """One file of a project folder. `path` is relative to the project folder (POSIX, no "..")."""

    __tablename__ = "vault_files"
    __table_args__ = (
        UniqueConstraint("project_id", "path"),
        Index("ix_vault_files_entity", "entity_type", "entity_id"),
    )

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    path: Mapped[str] = mapped_column(String(1000))
    sha256: Mapped[str] = mapped_column(String(64))
    # None for free Markdown files (not entities) and for binary attachments
    entity_type: Mapped[str | None] = mapped_column(String(32))
    entity_id: Mapped[str | None] = mapped_column(String(64))


class VaultProblem(IdTimestampMixin, Base):
    """A file that could not be parsed. The DB keeps the last good state; the UI lists these."""

    __tablename__ = "vault_problems"
    __table_args__ = (UniqueConstraint("project_id", "path"),)

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    path: Mapped[str] = mapped_column(String(1000))
    error: Mapped[str] = mapped_column(Text, default="")
    seen_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
