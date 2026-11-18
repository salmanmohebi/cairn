"""Allowed values for enum-like string columns (SPEC sections 3 and 4).

Columns are stored as plain strings. Use the Literal types in pydantic schemas to validate input.
"""

from __future__ import annotations

from typing import Literal, get_args

Stage = Literal[
    "data", "design", "code", "train", "eval", "write", "submit", "review", "release", "other"
]
EntityType = Literal[
    "project",
    "location",
    "dataset",
    "pointer",
    "issue",
    "annotation",
    "step",
    "run",
    "finding",
    "decision",
    "task",
    "meeting",
    "doc",
    "comment",
    "paper",
    "suggestion",
    "idea",
    "board",
    "note",
    "thread",
    "post",
    "attachment",
]
Rel = Literal["derived_from", "produced_by", "affects", "fixes", "mentions", "evidence", "relates"]
Role = Literal["owner", "editor", "viewer"]
Visibility = Literal["private", "public"]
Scope = Literal["read", "write"]

# data
LocationKind = Literal["hpc", "s3", "hf", "http", "share", "git", "local", "other"]
PointerKind = Literal[
    "file", "dir", "zarr", "parquet", "netcdf", "geotiff", "table", "url", "other"
]
PointerStatus = Literal["unknown", "ok", "missing", "changed", "no_access"]
DatasetRole = Literal["input", "target", "auxiliary", "derived", "output", "other"]
DatasetStatus = Literal["active", "legacy", "deprecated"]
IssueKind = Literal["data_bug", "code_bug", "question", "erratum", "other"]
Severity = Literal["low", "medium", "high", "critical"]
IssueStatus = Literal["open", "confirmed", "fixed", "wontfix", "closed"]
# log
StepStatus = Literal["planned", "running", "done", "failed", "abandoned"]
StepSource = Literal["web", "cli", "mcp", "import"]
RunStatus = Literal["planned", "running", "done", "failed", "discarded"]
FindingStatus = Literal["draft", "checked", "published", "retracted"]
# tasks
TaskStatus = Literal["backlog", "todo", "doing", "review", "done"]
Priority = Literal["low", "normal", "high"]
DecisionStatus = Literal["proposed", "accepted", "superseded", "rejected"]
# docs
DocKind = Literal["note", "report", "paper", "rebuttal", "readme", "other"]
# lit
PaperStatus = Literal["to_read", "reading", "read", "relevant", "used", "not_relevant"]
SuggestionSource = Literal["radar", "user", "agent"]
SuggestionStatus = Literal["pending", "accepted", "rejected"]
# core social
ReactionKind = Literal["like", "idea", "question", "agree", "disagree", "celebrate"]
NotificationReason = Literal["mention", "follow", "assigned", "reply", "review_requested"]
# ideas
IdeaStatus = Literal["raw", "discussing", "planned", "testing", "validated", "rejected", "parked"]
Effort = Literal["s", "m", "l"]
Risk = Literal["low", "medium", "high"]
IdeaSource = Literal["web", "meeting", "agent", "brainstorm"]
BoardStatus = Literal["open", "voting", "closed"]
# talk
ThreadCategory = Literal["question", "proposal", "result", "announcement", "general", "review"]
ThreadStatus = Literal["open", "answered", "resolved", "closed"]

STAGES: tuple[str, ...] = get_args(Stage)
ENTITY_TYPES: tuple[str, ...] = get_args(EntityType)
RELS: tuple[str, ...] = get_args(Rel)
ROLES: tuple[str, ...] = get_args(Role)
REACTION_KINDS: tuple[str, ...] = get_args(ReactionKind)
NOTIFICATION_REASONS: tuple[str, ...] = get_args(NotificationReason)
ROLE_RANK = {"viewer": 1, "editor": 2, "owner": 3}
