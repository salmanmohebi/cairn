"""Module I (ideas & brainstorm): ideas, idea votes, brainstorm boards and their sticky notes."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from cairn.db import Base, IdTimestampMixin, UTCDateTime
from cairn.models.core import ClientKeyMixin, ProjectScopedMixin, client_key_index


class Idea(ClientKeyMixin, ProjectScopedMixin, Base):
    """An idea. Tested by runs/steps/tasks through links (`relates` / `evidence`)."""

    __tablename__ = "ideas"
    __table_args__ = (UniqueConstraint("project_id", "number"), client_key_index("ideas"))

    number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(500))
    body: Mapped[str] = mapped_column(Text, default="")  # the idea (md)
    motivation: Mapped[str] = mapped_column(Text, default="")
    hypothesis: Mapped[str] = mapped_column(Text, default="")
    expected_outcome: Mapped[str] = mapped_column(Text, default="")
    effort: Mapped[str | None] = mapped_column(String(4))  # s | m | l
    risk: Mapped[str | None] = mapped_column(String(16))  # low | medium | high
    status: Mapped[str] = mapped_column(String(16), default="raw", index=True)
    owner_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    score: Mapped[int] = mapped_column(Integer, default=0)  # cached sum of votes
    parent_idea_id: Mapped[str | None] = mapped_column(ForeignKey("ideas.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(
        String(16), default="web"
    )  # web | meeting | agent | brainstorm
    source_meeting_id: Mapped[str | None] = mapped_column(
        ForeignKey("meetings.id", ondelete="SET NULL")
    )


class IdeaVote(IdTimestampMixin, Base):
    __tablename__ = "idea_votes"
    __table_args__ = (UniqueConstraint("idea_id", "user_id"),)

    idea_id: Mapped[str] = mapped_column(ForeignKey("ideas.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    value: Mapped[int] = mapped_column(Integer)  # +1 or -1


class Board(ProjectScopedMixin, Base):
    """A brainstorm board: a prompt question and a canvas of sticky notes."""

    __tablename__ = "boards"

    title: Mapped[str] = mapped_column(String(300))
    prompt: Mapped[str] = mapped_column(Text, default="")  # the question being brainstormed (md)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | voting | closed
    votes_per_person: Mapped[int] = mapped_column(Integer, default=3)
    closes_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class BoardNote(ProjectScopedMixin, Base):
    """A sticky note on a board (entity type `note`). Author = created_by_* columns."""

    __tablename__ = "notes"

    board_id: Mapped[str] = mapped_column(ForeignKey("boards.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(Text, default="")
    color: Mapped[str] = mapped_column(String(16), default="yellow")
    x: Mapped[float] = mapped_column(Float, default=0.0)
    y: Mapped[float] = mapped_column(Float, default=0.0)
    cluster: Mapped[str] = mapped_column(String(200), default="")
    votes: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # user_id -> count
    promoted_idea_id: Mapped[str | None] = mapped_column(
        ForeignKey("ideas.id", ondelete="SET NULL")
    )
    # The id of the note's node in the Obsidian Canvas file when a person made it there (e.g.
    # "handnode01"). Cairn keeps that id in the file; None = the node id is the note id.
    node_id: Mapped[str | None] = mapped_column(String(64), default=None)


Note = BoardNote  # SPEC name
