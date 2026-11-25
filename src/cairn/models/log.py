"""Module B (log): steps, runs, findings. Step inputs/outputs are links (derived_from / produced_by)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Date, ForeignKey, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from cairn.db import Base, UTCDateTime
from cairn.models.core import ClientKeyMixin, ProjectScopedMixin, User, client_key_index


class Run(ClientKeyMixin, ProjectScopedMixin, Base):
    __tablename__ = "runs"
    __table_args__ = (client_key_index("runs"),)

    name: Mapped[str] = mapped_column(String(300))
    group: Mapped[str] = mapped_column(String(200), default="", index=True)
    intent: Mapped[str] = mapped_column(Text, default="")  # why the run exists (md)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    model_summary: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="planned")
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    compare_to: Mapped[list[str]] = mapped_column(JSON, default=list)
    tracker_url: Mapped[str] = mapped_column(Text, default="")
    # Final round (L0, PLAN C4): the reproducible trail. All null = not known.
    # code: {repo, commit, branch, dirty, diff_sha256}
    code: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # environment: {python, lockfile: {name, sha256}, container_image, uenv, cuda, gpu, host,
    #               slurm_job_id}
    environment: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # seed: an int, or a list of ints (one per repeat)
    seed: Mapped[Any | None] = mapped_column(JSON)
    # compute: {gpu_hours, nodes, wall_s}
    compute: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # Lane 1 (pro M3/M4): runs you can rerun and trust. All in the run's file (VAULT.md).
    # patch: the uncommitted `git diff HEAD` of the run (max 1 MB, secrets removed)
    patch: Mapped[str] = mapped_column(Text, default="", server_default=text("''"))
    # output_tail: the last lines of the command's output (secrets removed)
    output_tail: Mapped[str] = mapped_column(Text, default="", server_default=text("''"))
    # end_reason: why a run ended early, e.g. "killed (time limit or preempted)"
    end_reason: Mapped[str] = mapped_column(String(300), default="", server_default=text("''"))
    # data_used: the version of each dataset / data file at the time the run used it:
    # [{type, id, version, checksum, size_bytes, mtime, at}] (see cairn.experiments)
    data_used: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, server_default=text("'[]'")
    )
    # last sign of life of a running run (`cairn run` sends one every few minutes). Churn: it
    # stays in the database, like a pointer's last check (S.5.11).
    heartbeat_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Night build, item 3: where the run record came from: web | cli | mcp | import | sync
    # ("sync" = sent later from the CLI outbox; "" = not known, older runs). In the run file.
    source: Mapped[str] = mapped_column(String(16), default="", server_default=text("''"))
    # Night build, item 9: this run redoes (after a fix or a failure) or reproduces another run.
    # In the run file as `rerun_of: "[[run]]"` and `rerun_kind: redo|reproduce`; a `reruns`
    # link (run -> the run it reruns) is kept from these two columns for Connections.
    rerun_of_id: Mapped[str | None] = mapped_column(String(64), index=True)
    rerun_kind: Mapped[str | None] = mapped_column(String(16))


class Step(ClientKeyMixin, ProjectScopedMixin, Base):
    __tablename__ = "steps"
    __table_args__ = (client_key_index("steps"),)

    stage: Mapped[str] = mapped_column(String(16), default="other", index=True)
    title: Mapped[str] = mapped_column(String(500))  # what
    why: Mapped[str] = mapped_column(Text, default="")
    how: Mapped[str] = mapped_column(Text, default="")
    command: Mapped[str] = mapped_column(Text, default="")
    cwd: Mapped[str] = mapped_column(Text, default="")
    git_repo: Mapped[str] = mapped_column(Text, default="")
    git_commit: Mapped[str] = mapped_column(String(64), default="")
    env: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="done")
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    exit_code: Mapped[int | None] = mapped_column(Integer)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(16), default="web")
    # Final round (L0, PLAN C4): what came out of the step (Markdown), and the day the work was
    # done when it differs from the day it was logged (lists sort by done_on when set).
    outcome: Mapped[str] = mapped_column(Text, default="", server_default=text("''"))
    done_on: Mapped[date | None] = mapped_column(Date)
    # Lane 1 (pro M4): the version of each dataset / data file when the step used it
    data_used: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, server_default=text("'[]'")
    )


class Finding(ClientKeyMixin, ProjectScopedMixin, Base):
    __tablename__ = "findings"
    __table_args__ = (client_key_index("findings"),)

    title: Mapped[str] = mapped_column(String(500))  # the claim
    body: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="draft")
    stage: Mapped[str | None] = mapped_column(String(16))
    # Final round (L0, PLAN C3 / D5): who checked the result (a person other than the author),
    # when, and the short check note. All null = not checked.
    checked_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    check_note: Mapped[str] = mapped_column(Text, default="", server_default=text("''"))
    # Lane 2 trust (M2, M5, D2): what the result says (positive / negative / inconclusive), and
    # the version a check approved: the content hash of the claim, the hash of its evidence, the
    # git commit of the project folder at the check, and the tick boxes the checker ticked.
    # Null hashes = checked before checks were pinned (or never checked). See cairn.trust.
    outcome: Mapped[str] = mapped_column(
        String(16), default="positive", server_default=text("'positive'")
    )
    checked_sha: Mapped[str | None] = mapped_column(String(64))
    checked_evidence_sha: Mapped[str | None] = mapped_column(String(64))
    checked_commit: Mapped[str | None] = mapped_column(String(64))
    check_items: Mapped[list[str]] = mapped_column(JSON, default=list)

    checked_by_user: Mapped[User | None] = relationship(
        User, foreign_keys=[checked_by_user_id], lazy="selectin", viewonly=True
    )

    @property
    def checked_by(self) -> dict[str, str] | None:
        """{id, name} of the person who checked the result, or None."""
        u = self.checked_by_user
        return {"id": u.id, "name": u.name} if u is not None else None
