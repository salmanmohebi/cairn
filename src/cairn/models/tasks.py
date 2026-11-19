"""Module D (tasks): tasks (kanban) and decisions (ADR-style)."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import JSON, Date, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from cairn.db import Base
from cairn.models.core import (
    Agent,
    ClientKeyMixin,
    ProjectScopedMixin,
    User,
    actor_dict,
    client_key_index,
)


class Task(ClientKeyMixin, ProjectScopedMixin, Base):
    """A unit of work. The assignee is an actor: a user, or an agent acting for its user."""

    __tablename__ = "tasks"
    __table_args__ = (UniqueConstraint("project_id", "number"), client_key_index("tasks"))

    number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(500))
    body: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="todo", index=True)
    priority: Mapped[str] = mapped_column(String(16), default="normal")
    assignee_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    assignee_agent_id: Mapped[str | None] = mapped_column(
        ForeignKey("agents.id", ondelete="SET NULL")
    )
    due_date: Mapped[date | None] = mapped_column(Date)
    stage: Mapped[str | None] = mapped_column(String(16))
    position: Mapped[float] = mapped_column(Float, default=0.0)
    labels: Mapped[list[str]] = mapped_column(JSON, default=list)
    source_meeting_id: Mapped[str | None] = mapped_column(
        ForeignKey("meetings.id", ondelete="SET NULL")
    )

    assignee_user: Mapped[User | None] = relationship(
        User, foreign_keys=[assignee_user_id], lazy="selectin", viewonly=True
    )
    assignee_agent: Mapped[Agent | None] = relationship(
        Agent, foreign_keys=[assignee_agent_id], lazy="selectin", viewonly=True
    )

    @property
    def assignee(self) -> dict[str, Any] | None:
        if self.assignee_user_id is None and self.assignee_agent_id is None:
            return None
        return actor_dict(self.assignee_user, self.assignee_agent)


class Decision(ClientKeyMixin, ProjectScopedMixin, Base):
    """An ADR-style decision. `superseded_by_id` points to the newer decision that replaced it."""

    __tablename__ = "decisions"
    __table_args__ = (UniqueConstraint("project_id", "number"), client_key_index("decisions"))

    number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(500))
    context: Mapped[str] = mapped_column(Text, default="")
    decision: Mapped[str] = mapped_column(Text, default="")
    alternatives: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="proposed")
    decided_on: Mapped[date | None] = mapped_column(Date)
    source_meeting_id: Mapped[str | None] = mapped_column(
        ForeignKey("meetings.id", ondelete="SET NULL")
    )
    superseded_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("decisions.id", ondelete="SET NULL")
    )
