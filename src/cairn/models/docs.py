"""Module C (docs): docs with versions, meetings, comments."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

from cairn.db import Base, IdTimestampMixin, UTCDateTime
from cairn.models.core import ClientKeyMixin, ProjectScopedMixin, client_key_index


class Doc(ProjectScopedMixin, Base):
    __tablename__ = "docs"
    __table_args__ = (UniqueConstraint("project_id", "slug"),)

    title: Mapped[str] = mapped_column(String(300))
    slug: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    kind: Mapped[str] = mapped_column(String(16), default="note")


class DocVersion(IdTimestampMixin, Base):
    __tablename__ = "doc_versions"
    __table_args__ = (UniqueConstraint("doc_id", "version"),)

    doc_id: Mapped[str] = mapped_column(ForeignKey("docs.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(300), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    author_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    author_agent_id: Mapped[str | None] = mapped_column(
        ForeignKey("agents.id", ondelete="SET NULL")
    )
    kind: Mapped[str] = mapped_column(String(16), default="note")
    message: Mapped[str] = mapped_column(String(300), default="")  # short "what changed" note


class Meeting(ClientKeyMixin, ProjectScopedMixin, Base):
    __tablename__ = "meetings"
    __table_args__ = (client_key_index("meetings"),)

    date: Mapped[date] = mapped_column(Date)
    title: Mapped[str] = mapped_column(String(300), default="")
    attendees: Mapped[list[str]] = mapped_column(JSON, default=list)
    notes: Mapped[str] = mapped_column(Text, default="")
    raw: Mapped[str] = mapped_column(Text, default="")
    # M8 (pro, lane 4): the meeting this one follows up (a series: weekly sync -> next sync).
    # Its open tasks and what happened since are written into the new notes.
    follow_up_of_id: Mapped[str | None] = mapped_column(
        ForeignKey("meetings.id", ondelete="SET NULL"), index=True
    )


class Comment(ClientKeyMixin, ProjectScopedMixin, Base):
    __tablename__ = "comments"
    __table_args__ = (client_key_index("comments"),)

    target_type: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[str] = mapped_column(String(64), index=True)
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("comments.id", ondelete="CASCADE"))
    # {quote, prefix, suffix} (v1) + optional heading_path: list[str] (v2, module N)
    anchor: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    body: Mapped[str] = mapped_column(Text, default="")
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    resolved_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    edited_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # v2 (SPEC-V2 N, L): a comment from a share-link visitor has no user; it keeps the name the
    # visitor typed and the share it came through ("external").
    guest_name: Mapped[str | None] = mapped_column(String(200))
    share_id: Mapped[str | None] = mapped_column(ForeignKey("shares.id", ondelete="SET NULL"))
    # v2 (N): "suggest edit": the proposed replacement for anchor.quote, and its state
    # (open / accepted / rejected). None for plain comments.
    suggestion: Mapped[str | None] = mapped_column(Text)
    suggestion_status: Mapped[str | None] = mapped_column(String(16))
    # P9 (pro, lane 4): this reply is the answer to the question its thread asks.
    is_answer: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
