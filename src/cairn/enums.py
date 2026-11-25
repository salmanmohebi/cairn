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
    # v2 (SPEC-V2): story chapters (M), GitHub repos and issues (K), submissions (O),
    # free Markdown files of the project folder (S/N; key = path inside the folder)
    "chapter",
    "repo",
    "github_issue",
    "submission",
    "review_point",
    "file",
]
Rel = Literal[
    "derived_from",
    "produced_by",
    "affects",
    "fixes",
    "mentions",
    "evidence",
    "relates",
    # v2: item -> chapter (M); Cairn entity -> github_issue (K)
    "part_of",
    "tracks",
]
# Rels that only Cairn itself makes (never through POST /links or the MCP add_link, which take
# `Rel`). night build (item 9): run -> the run it redoes or reproduces, kept from
# runs.rerun_of_id; in files as `rerun_of:` / `rerun_kind:`, not as a relation list, so a
# `reruns` link made by hand would vanish on the next reconcile. Set rerun_of on the run.
INTERNAL_RELS: tuple[str, ...] = ("reruns",)
# Role ladder (SPEC-V2 L): guest < viewer < commenter < editor < owner.
# A guest reads (and maybe comments on) only the sections/refs in Membership.scopes.
Role = Literal["owner", "editor", "commenter", "viewer", "guest"]
Visibility = Literal["private", "public"]
# "log" (final round, PLAN D6): add work (steps, runs, draft results, comments, ideas, issues,
# notes), but no status changes, closing, accepting decisions or overwriting others' text.
Scope = Literal["read", "write", "log"]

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
# v2 story (M)
ChapterStatus = Literal["planned", "active", "done"]
# v2 GitHub (K)
GhItemKind = Literal["issue", "pr"]
SecretKind = Literal["github", "wandb"]
# v2 sharing (L): what a guest membership or a share link may see
Section = Literal[
    "home",
    "ideas",
    "boards",
    "discussions",
    "literature",
    "results",
    "tasks",
    "meetings",
    "decisions",
    "docs",
    "files",
    "data",
    "issues",
    "runs",
    "steps",
    "story",
    "repos",
    "submissions",
]
ShareTargetKind = Literal["entity", "section", "collection"]
# v2 submissions (O1)
SubmissionStatus = Literal[
    "drafting",
    "submitted",
    "under_review",
    "rebuttal",
    "accepted",
    "rejected",
    "withdrawn",
    "camera_ready",
    "published",
]
ReviewCategory = Literal["clarity", "experiment", "related_work", "novelty", "other"]
ReviewPointStatus = Literal["todo", "drafted", "done", "wont_address"]
# v2 document view (N)
SuggestionState = Literal["open", "accepted", "rejected"]
# talk
ThreadCategory = Literal["question", "proposal", "result", "announcement", "general", "review"]
ThreadStatus = Literal["open", "answered", "resolved", "closed"]

STAGES: tuple[str, ...] = get_args(Stage)
ENTITY_TYPES: tuple[str, ...] = get_args(EntityType)
RELS: tuple[str, ...] = (*get_args(Rel), *INTERNAL_RELS)  # every rel a link can have
ROLES: tuple[str, ...] = get_args(Role)
REACTION_KINDS: tuple[str, ...] = get_args(ReactionKind)
NOTIFICATION_REASONS: tuple[str, ...] = get_args(NotificationReason)
SECTIONS: tuple[str, ...] = get_args(Section)
# guest == viewer for rank checks; module L limits guests to their scopes (permissions.can).
ROLE_RANK = {"guest": 1, "viewer": 1, "commenter": 2, "editor": 3, "owner": 4}


# The words people read for a status in event summaries (the same as `statusWord` in the web
# app): "To do", "Done", "Won't fix". Unknown values: the value with "_" as spaces, capitalised.
STATUS_WORDS = {
    "todo": "To do",
    "backlog": "Backlog",
    "doing": "Doing",
    "review": "Review",
    "done": "Done",
    "raw": "New",
    "wontfix": "Won't fix",
    "wont_address": "Won't address",
    "to_read": "To read",
    "not_relevant": "Not relevant",
    "under_review": "Under review",
    "camera_ready": "Camera ready",
    "no_access": "No access",
}


def status_word(status: str | None) -> str:
    s = status or ""
    w = STATUS_WORDS.get(s) or s.replace("_", " ")
    return w[:1].upper() + w[1:]
