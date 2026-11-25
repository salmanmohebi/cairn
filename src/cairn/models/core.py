"""Core tables: users, sessions, projects, memberships, agents, API tokens, events, links."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, declared_attr, mapped_column, relationship

from cairn.db import Base, IdTimestampMixin, UTCDateTime, utcnow


class User(IdTimestampMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(255))
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    # Final round (L0): set when an admin disables the account. A disabled user cannot log in,
    # and their sessions and tokens stop working. Null = active.
    disabled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class UserSession(IdTimestampMixin, Base):
    __tablename__ = "sessions"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    # indexed: expired sessions are cleaned up by expires_at
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)

    user: Mapped[User] = relationship(lazy="joined")


class Agent(IdTimestampMixin, Base):
    __tablename__ = "agents"

    owner_user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(
        String(50), default="custom"
    )  # claude-code, codex, cursor, custom
    description: Mapped[str] = mapped_column(Text, default="")
    # Set when the owner "deletes" an agent that has history: it is kept for the record (events
    # point to it and are hash-chained), hidden from lists and can get no new tokens.
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Final round (L0): set when the owner pauses the agent. A paused agent's tokens are refused
    # until it is resumed (null = running). Unlike archived_at, nothing is hidden.
    paused_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    owner: Mapped[User] = relationship(lazy="joined")


class ApiToken(IdTimestampMixin, Base):
    __tablename__ = "api_tokens"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(200))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    prefix: Mapped[str] = mapped_column(String(32))
    # "read", "write", and (final round, PLAN D6) "log": add steps, runs, draft results,
    # comments, ideas, issues and notes, but no status changes, closing or overwriting.
    scopes: Mapped[list[str]] = mapped_column(JSON, default=lambda: ["read", "write"])
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Final round (L0): the projects (ids) this token may use. Null = all the user's projects.
    project_ids: Mapped[list[str] | None] = mapped_column(JSON)
    # Final round (L0): the token stops working after this time. Null = never expires.
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    user: Mapped[User] = relationship(lazy="joined")
    agent: Mapped[Agent | None] = relationship(lazy="joined")


class Project(IdTimestampMixin, Base):
    __tablename__ = "projects"

    slug: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    visibility: Mapped[str] = mapped_column(String(10), default="private")  # private | public
    start_here: Mapped[str] = mapped_column(Text, default="")  # markdown
    created_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # An archived project is read-only: editor writes give 409 until an owner unarchives it.
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # v2 (SPEC-V2 S.2): optional git remote of the project folder, e.g. a private GitHub repo URL.
    vault_remote: Mapped[str | None] = mapped_column(String(500))
    # v2: small per-project options (e.g. {"editors_can_invite": true}); modules document their keys.
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, server_default=text("'{}'")
    )
    # Final round (L0, PLAN C2): "Rules for agents" (Markdown), shown to every agent at the start
    # of a session (MCP `briefing`) and on the Connect page. Editable in project settings.
    agent_rules: Mapped[str] = mapped_column(Text, default="", server_default=text("''"))
    # Final round (L0, PLAN C1): when the owner hid the "first steps" checklist on Home.
    checklist_dismissed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Membership(IdTimestampMixin, Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("project_id", "user_id"),)

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(10))  # owner | editor | commenter | viewer | guest
    # v2 (SPEC-V2 L): for guests, the sections ("results", "story", ...) and entity refs
    # ("doc:<id>") they may see. Empty for other roles.
    scopes: Mapped[list[str]] = mapped_column(JSON, default=list, server_default=text("'[]'"))
    # v2 (SPEC-V2 S.0.2): the member's short name in project files ("lena"); unique per project.
    # Written to project.md members; entity files name people by handle, never by user id.
    handle: Mapped[str | None] = mapped_column(String(64))
    # v2: per-member options, e.g. {"digest_email": true} (module O weekly digest opt-in)
    prefs: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, server_default=text("'{}'"))
    # Final round (L0, PLAN C1): the member's last visit of the project Home, for
    # "since your last visit". Null = never visited.
    last_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    user: Mapped[User] = relationship(lazy="joined")


def actor_dict(user: User | None, agent: Agent | None) -> dict[str, Any]:
    """JSON shape of an actor: {"user": {id, name} | None, "agent": {id, name, kind} | None}."""
    return {
        "user": {"id": user.id, "name": user.name} if user else None,
        "agent": {"id": agent.id, "name": agent.name, "kind": agent.kind} if agent else None,
    }


class ProjectScopedMixin(IdTimestampMixin):
    """Columns every project-scoped row has: project_id and the creating actor.

    Rows get a `created_by` property ({user, agent}) used by the response schemas.
    Set the creator with `Model(..., **actor.creator_fields())`.
    """

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    created_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_by_agent_id: Mapped[str | None] = mapped_column(
        ForeignKey("agents.id", ondelete="SET NULL")
    )

    @declared_attr
    def created_by_user(cls) -> Mapped[User | None]:
        return relationship(
            User, foreign_keys=f"{cls.__name__}.created_by_user_id", lazy="selectin", viewonly=True
        )

    @declared_attr
    def created_by_agent(cls) -> Mapped[Agent | None]:
        return relationship(
            Agent,
            foreign_keys=f"{cls.__name__}.created_by_agent_id",
            lazy="selectin",
            viewonly=True,
        )

    @property
    def created_by(self) -> dict[str, Any]:
        return actor_dict(self.created_by_user, self.created_by_agent)


class ClientKeyMixin:
    """`client_key`: an optional key the client (usually an agent) sends with a create call, so a
    retried call does not make a second row (final round, L0). Unique per (project, creating
    agent) when set; add `client_key_index("<table>")` to the table's __table_args__."""

    client_key: Mapped[str | None] = mapped_column(String(100))


def client_key_index(table: str) -> Index:
    """The unique index on (project_id, created_by_agent_id, client_key). SQL NULLs never collide,
    so rows without a client_key (or made by a person) are not limited."""
    return Index(
        f"uq_{table}_client_key", "project_id", "created_by_agent_id", "client_key", unique=True
    )


class Event(IdTimestampMixin, Base):
    """Append-only, hash-chained log row. Only events.record_event() writes these."""

    __tablename__ = "events"
    __table_args__ = (UniqueConstraint("project_id", "seq"),)

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    seq: Mapped[int] = mapped_column(Integer)  # 1, 2, 3 ... per project
    ts: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    actor_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    actor_agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(64), index=True)  # e.g. dataset.created
    entity_type: Mapped[str] = mapped_column(String(32), index=True)
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    stage: Mapped[str | None] = mapped_column(String(16))
    summary: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64), default="")
    hash: Mapped[str] = mapped_column(String(64))

    actor_user: Mapped[User | None] = relationship(
        foreign_keys=[actor_user_id], lazy="selectin", viewonly=True
    )
    actor_agent: Mapped[Agent | None] = relationship(
        foreign_keys=[actor_agent_id], lazy="selectin", viewonly=True
    )

    @property
    def actor(self) -> dict[str, Any]:
        return actor_dict(self.actor_user, self.actor_agent)


class Link(ProjectScopedMixin, Base):
    """Typed edge between two entity refs. See SPEC section 3 for the meaning of each rel."""

    __tablename__ = "links"
    __table_args__ = (
        UniqueConstraint("src_type", "src_id", "rel", "dst_type", "dst_id"),
        # final round (L0): the impact walk and backlinks look links up by one end + rel
        Index("ix_links_dst_rel", "dst_type", "dst_id", "rel"),
        Index("ix_links_src_rel", "src_type", "src_id", "rel"),
    )

    src_type: Mapped[str] = mapped_column(String(32))
    src_id: Mapped[str] = mapped_column(String(200), index=True)
    rel: Mapped[str] = mapped_column(String(32), index=True)
    dst_type: Mapped[str] = mapped_column(String(32))
    dst_id: Mapped[str] = mapped_column(String(200), index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    # Connections (conn_A_stance): how an `evidence` link bears on its target, set by a person
    # or an agent: supports | opposes | informs. Null = computed from the result's outcome
    # (cairn.connections.effective_stance). Written to files as `supports:` / `opposes:` /
    # `informs:` instead of `evidence:`.
    stance: Mapped[str | None] = mapped_column(String(16))


# --------------------------------------------------------------------------- social (core)


class Reaction(IdTimestampMixin, Base):
    """A reaction (like, idea, question, agree, disagree, celebrate) on any entity.

    One row per (target, kind, user, agent). Toggle with cairn.api.social. Note: SQL NULLs do not
    collide in unique constraints, so the API also checks for duplicates itself.
    """

    __tablename__ = "reactions"
    __table_args__ = (
        UniqueConstraint("target_type", "target_id", "kind", "user_id", "agent_id"),
        Index("ix_reactions_target", "target_type", "target_id"),
    )

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    target_type: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"))


class Follow(IdTimestampMixin, Base):
    """A user follows one entity (target set) or a whole project (target_type/target_id null)."""

    __tablename__ = "follows"
    __table_args__ = (
        UniqueConstraint("user_id", "project_id", "target_type", "target_id"),
        Index("ix_follows_target", "target_type", "target_id"),
    )

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    target_type: Mapped[str | None] = mapped_column(String(32))
    target_id: Mapped[str | None] = mapped_column(String(64))


class Attachment(ProjectScopedMixin, Base):
    """A small file (figure, PDF) attached to an entity. Bytes live under CAIRN_ATTACHMENTS_DIR."""

    __tablename__ = "attachments"
    __table_args__ = (Index("ix_attachments_target", "target_type", "target_id"),)

    target_type: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[str] = mapped_column(String(64))
    filename: Mapped[str] = mapped_column(String(300))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    storage_path: Mapped[str] = mapped_column(Text)  # relative to CAIRN_ATTACHMENTS_DIR
    caption: Mapped[str] = mapped_column(Text, default="")
    # Night build, item 8: the run that made this file (`cairn run --save`, POST
    # /runs/{id}/attachments, an upload URL for a run). In the file as `produced_by: run:<id>`.
    produced_by_run_id: Mapped[str | None] = mapped_column(String(64), index=True)


class Notification(IdTimestampMixin, Base):
    """One notification for one user about one event. Created by cairn.notify (module J)."""

    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("user_id", "event_id"),
        Index("ix_notifications_user_read", "user_id", "read_at"),
    )

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), index=True)
    reason: Mapped[str] = mapped_column(
        String(32)
    )  # mention | follow | assigned | reply | review_requested | run
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Pro round, lane 3 (M7 "an Inbox you can empty"). Personal state, kept only in the DB
    # (like read_at): Done hides the row from "Needs you" / "Everything else"; a snoozed row is
    # hidden until snooze_until and then comes back unread; Save keeps it in "Saved".
    done_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    snooze_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    saved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # M6: when this item was sent by e-mail (null = not sent; it is never sent twice)
    emailed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    event: Mapped[Event] = relationship(lazy="joined")


class NotifyPrefs(IdTimestampMixin, Base):
    """Per person (not per project): how Cairn e-mails your own unread Inbox items (M6).

    `email`: "off" | "daily" | "now"; null = the default (daily for members, off for people who
    are only guests). Used only when SMTP is configured (CAIRN_SMTP_HOST).
    """

    __tablename__ = "notify_prefs"

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True
    )
    email: Mapped[str | None] = mapped_column(String(10))
    # the last daily e-mail (one a day at most)
    last_digest_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class MemberProgress(IdTimestampMixin, Base):
    """A new member's "first week" list (P1): which items they did, as {key: ISO time}.

    Personal state like notifications (only in the DB). Items that Cairn can see by itself
    (an agent connected, a dataset location opened) tick themselves off without a row here.
    """

    __tablename__ = "member_progress"
    __table_args__ = (UniqueConstraint("user_id", "project_id"),)

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    done: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
