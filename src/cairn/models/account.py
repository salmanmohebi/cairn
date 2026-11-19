"""Account tables (final round, L0): private calendar feed links.

A calendar feed is a secret URL `/api/calendar/<secret>.ics` that a calendar app polls. Only the
SHA-256 of the secret is stored. `project_id` null = all the user's projects. A revoked feed
(revoked_at set) answers 404.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from cairn.db import Base, IdTimestampMixin, UTCDateTime


class CalendarFeed(IdTimestampMixin, Base):
    __tablename__ = "calendar_feeds"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    secret_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
