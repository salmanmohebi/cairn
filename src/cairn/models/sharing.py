"""Module L (sharing): invites, share links, and pinned projects.

Secrets (invite and share tokens) are stored only as sha256 hashes. Share-link settings (not the
secret) are also written to the vault as shares/<id>.md; invites and pins are instance state.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from cairn.db import Base, IdTimestampMixin, UTCDateTime
from cairn.models.core import ProjectScopedMixin


class Invite(ProjectScopedMixin, Base):
    """An invite link /invite/<token> to join a project with a role (and scopes for guests)."""

    __tablename__ = "invites"

    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    role: Mapped[str] = mapped_column(String(10), default="viewer")
    email: Mapped[str | None] = mapped_column(String(320))
    scopes: Mapped[list[str]] = mapped_column(JSON, default=list)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    max_uses: Mapped[int | None] = mapped_column(Integer)  # None = no limit
    uses: Mapped[int] = mapped_column(Integer, default=0)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Share(ProjectScopedMixin, Base):
    """A share link /s/<token> for people without an account.

    target: {"kind": "entity", "refs": ["doc:<id>"]} | {"kind": "section", "section": "results"}
            | {"kind": "collection", "refs": ["finding:<id>", "file:notes/a.md", ...]}
    """

    __tablename__ = "shares"

    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(300), default="")
    target: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    allow_comments: Mapped[bool] = mapped_column(Boolean, default=False)
    password_hash: Mapped[str | None] = mapped_column(String(255))  # argon2
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    views: Mapped[int] = mapped_column(Integer, default=0)
    last_viewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class ProjectPin(IdTimestampMixin, Base):
    """A user pinned (starred) a project in their project list."""

    __tablename__ = "project_pins"
    __table_args__ = (UniqueConstraint("user_id", "project_id"),)

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
