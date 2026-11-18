"""Module K (GitHub): connected repos, a cache of their issues/PRs/commits, and per-user secrets.

`Repo` is project content (stored in the vault as repos/<owner>__<name>.md). `GhItem` and
`GhCommit` are a cache that can be rebuilt from GitHub (not in the vault). `UserSecret` holds
encrypted per-user tokens (GitHub, W&B); see cairn/secrets.py. Secrets are never returned by an API.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from cairn.db import Base, IdTimestampMixin, UTCDateTime
from cairn.models.core import ProjectScopedMixin


class Repo(ProjectScopedMixin, Base):
    """A GitHub repo connected to a project. Entity type "repo", key "<owner>/<name>"."""

    __tablename__ = "repos"
    __table_args__ = (UniqueConstraint("project_id", "owner", "name"),)

    owner: Mapped[str] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(200))
    why: Mapped[str] = mapped_column(Text, default="")  # markdown: why this repo matters
    default_branch: Mapped[str] = mapped_column(String(200), default="main")
    # whose token is used for reads (None = no token; public repos work without one)
    connected_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # options, e.g. {"auto_import_label": "cairn"}
    settings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    last_synced_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # ETag per GitHub endpoint, for If-None-Match: {"issues": "W/\"abc\"", ...}
    etag: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # last sync error shown on the repo page ("" = ok), e.g. rate limit or bad token
    last_error: Mapped[str] = mapped_column(Text, default="")
    # small cached extras: {"readme": "...", "releases": [...], "description": "...", ...}
    cache: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"


class GhItem(IdTimestampMixin, Base):
    """A cached GitHub issue or pull request. Entity type "github_issue",
    key "<owner>/<name>#<number>" (also used for PRs)."""

    __tablename__ = "gh_items"
    __table_args__ = (UniqueConstraint("repo_id", "number"),)

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    repo_id: Mapped[str] = mapped_column(ForeignKey("repos.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(8), default="issue")  # issue | pr
    title: Mapped[str] = mapped_column(String(1000), default="")
    state: Mapped[str] = mapped_column(String(16), default="open")  # open | closed (| merged)
    labels: Mapped[list[str]] = mapped_column(JSON, default=list)
    assignees: Mapped[list[str]] = mapped_column(JSON, default=list)
    author: Mapped[str] = mapped_column(String(200), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    comments: Mapped[int] = mapped_column(Integer, default=0)  # comment count
    url: Mapped[str] = mapped_column(Text, default="")
    gh_created_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    gh_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    gh_closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    repo: Mapped[Repo] = relationship(lazy="joined", viewonly=True)

    @property
    def ref_key(self) -> str:
        """The key used in refs and links: "<owner>/<name>#<number>"."""
        return f"{self.repo.owner}/{self.repo.name}#{self.number}"

    @property
    def status(self) -> str:
        """Same as `state`; lets the entity resolver show open/closed/merged like other types."""
        return self.state


class GhCommit(IdTimestampMixin, Base):
    """A cached commit on the default branch of a connected repo (last 100)."""

    __tablename__ = "gh_commits"
    __table_args__ = (UniqueConstraint("repo_id", "sha"),)

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    repo_id: Mapped[str] = mapped_column(ForeignKey("repos.id", ondelete="CASCADE"), index=True)
    sha: Mapped[str] = mapped_column(String(40), index=True)
    message: Mapped[str] = mapped_column(Text, default="")
    author: Mapped[str] = mapped_column(String(200), default="")
    date: Mapped[datetime | None] = mapped_column(UTCDateTime)
    url: Mapped[str] = mapped_column(Text, default="")


class UserSecret(IdTimestampMixin, Base):
    """An encrypted per-user secret (kind github | wandb). `ciphertext` = secrets.encrypt(token).
    `meta` holds what the API may show: {"login", "scopes", "last4", "checked_at"}."""

    __tablename__ = "user_secrets"
    __table_args__ = (UniqueConstraint("user_id", "kind"),)

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    ciphertext: Mapped[str] = mapped_column(Text)
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
