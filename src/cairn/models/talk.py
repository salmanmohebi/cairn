"""Module J (discussions): threads and posts. A thread can be about any entity (target_*)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from cairn.db import Base, UTCDateTime, utcnow
from cairn.models.core import ClientKeyMixin, ProjectScopedMixin, client_key_index


class Thread(ClientKeyMixin, ProjectScopedMixin, Base):
    __tablename__ = "threads"
    __table_args__ = (
        UniqueConstraint("project_id", "number"),
        Index("ix_threads_target", "target_type", "target_id"),
        client_key_index("threads"),
    )

    number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(500))
    # question | proposal | result | announcement | general | review
    category: Mapped[str] = mapped_column(String(16), default="general")
    status: Mapped[str] = mapped_column(
        String(16), default="open"
    )  # open | answered | resolved | closed
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    resolution: Mapped[str] = mapped_column(Text, default="")  # md summary
    resolved_decision_id: Mapped[str | None] = mapped_column(
        ForeignKey("decisions.id", ondelete="SET NULL")
    )
    target_type: Mapped[str | None] = mapped_column(String(32))
    target_id: Mapped[str | None] = mapped_column(String(64))
    # time of the newest post (or of creation); the list and the home feed sort by it
    last_activity_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class Post(ProjectScopedMixin, Base):
    __tablename__ = "posts"

    thread_id: Mapped[str] = mapped_column(ForeignKey("threads.id", ondelete="CASCADE"), index=True)
    parent_post_id: Mapped[str | None] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"))
    body: Mapped[str] = mapped_column(Text, default="")
    edited_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    is_answer: Mapped[bool] = mapped_column(Boolean, default=False)
