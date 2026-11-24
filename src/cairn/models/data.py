"""Module A (data): locations, datasets, pointers, issues, annotations."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from cairn.db import Base, UTCDateTime
from cairn.models.core import ClientKeyMixin, ProjectScopedMixin, client_key_index


class Location(ProjectScopedMixin, Base):
    __tablename__ = "locations"
    __table_args__ = (UniqueConstraint("project_id", "name"),)

    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(16), default="other")
    root: Mapped[str] = mapped_column(Text, default="")
    env_var: Mapped[str] = mapped_column(String(100), default="")
    access_note: Mapped[str] = mapped_column(Text, default="")


class Dataset(ClientKeyMixin, ProjectScopedMixin, Base):
    __tablename__ = "datasets"
    __table_args__ = (UniqueConstraint("project_id", "slug"), client_key_index("datasets"))

    name: Mapped[str] = mapped_column(String(300))
    slug: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    role: Mapped[str] = mapped_column(String(16), default="input")
    source_url: Mapped[str] = mapped_column(Text, default="")
    license: Mapped[str] = mapped_column(String(200), default="")
    version: Mapped[str] = mapped_column(String(100), default="")
    status: Mapped[str] = mapped_column(String(16), default="active")
    # Croissant-like fields: variables, units, temporal/spatial coverage, resolution, known_limitations
    card: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class Pointer(ClientKeyMixin, ProjectScopedMixin, Base):
    __tablename__ = "pointers"
    __table_args__ = (client_key_index("pointers"),)

    owner_type: Mapped[str] = mapped_column(String(32))  # dataset | run
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    location_id: Mapped[str | None] = mapped_column(ForeignKey("locations.id", ondelete="SET NULL"))
    path: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16), default="file")
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    checksum: Mapped[str] = mapped_column(String(200), default="")
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="unknown")
    last_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    note: Mapped[str] = mapped_column(Text, default="")


class Issue(ClientKeyMixin, ProjectScopedMixin, Base):
    __tablename__ = "issues"
    __table_args__ = (UniqueConstraint("project_id", "number"), client_key_index("issues"))

    number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(500))
    body: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(16), default="data_bug")
    severity: Mapped[str] = mapped_column(String(16), default="medium")
    status: Mapped[str] = mapped_column(String(16), default="open")
    stage: Mapped[str | None] = mapped_column(String(16))
    assignee_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    workaround: Mapped[str] = mapped_column(Text, default="")


class Annotation(ProjectScopedMixin, Base):
    __tablename__ = "annotations"

    target_type: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[str] = mapped_column(String(64), index=True)
    # e.g. {"samples": [...]}, {"region": {"bbox": [...]}, "time": [from, to]}, {"column": "pp"}
    selector: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    label: Mapped[str] = mapped_column(String(200), default="")
    body: Mapped[str] = mapped_column(Text, default="")
