"""Lane 2 trust: the one trust chip of a result or run (see cairn.trust), and the check card."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from cairn.schemas.core import UserRef

TrustStateName = Literal["checked", "needs_check", "agent", "unchecked", "retracted"]
Outcome = Literal["positive", "negative", "inconclusive"]


class TrustOut(BaseModel):
    """One computed chip: "Checked by Tom" / "Needs a new check: <reason>" /
    "Made by agent, not reviewed" / "Not checked" (and "Retracted")."""

    state: TrustStateName
    label: str
    reason: str | None = None  # needs_check: "edited after check", "evidence changed", ...
    by: UserRef | None = None  # who checked it
    at: datetime | None = None  # when
    note: str = ""  # the check note
    items: list[str] = []  # the tick boxes of the check (keys of trust.CHECK_ITEMS)
    pinned: bool = False  # the check holds the version it approved (checked_sha)
    via: str | None = None  # runs: the result whose check covers the run ("finding:<id>")


class NumberCheck(BaseModel):
    """A number in the claim compared with the metrics of the linked runs."""

    claim: str  # the number as written in the claim ("0.91")
    verdict: Literal["match", "mismatch", "not_found"]
    metric: str | None = None
    logged: float | None = None
    run: str | None = None  # "run:<id>"
    run_title: str | None = None
    text: str  # "claim 0.91 / run logged 0.89: mismatch"


class FieldChange(BaseModel):
    field: str  # title, outcome, body, evidence, run:<id> metrics ...
    label: str
    before: Any = None
    after: Any = None


class SinceCheckOut(BaseModel):
    """What changed since the check: field changes against the version the check approved."""

    pinned: bool  # false: the check was made before checks were pinned
    changes: list[FieldChange] = []
    file: str | None = None  # the result's file in the project folder (for its History)
    commit: str | None = None  # the commit of the project folder at the check


class CheckItemOut(BaseModel):
    key: str
    label: str
    hint: str = ""  # a hint computed from the evidence ("run unet has commit 1a2b3c4")


class PaperCheck(BaseModel):
    ref: str
    title: str
    state: Literal["found", "not_found", "confirmed"]
    text: str


class CheckCardOut(BaseModel):
    """GET /findings/{id}/check-card: all the checker needs, in one answer (also MCP)."""

    trust: TrustOut
    can_check: bool
    blocker: str | None = None  # why the reader may not check it
    numbers: list[NumberCheck] = []
    items: list[CheckItemOut] = []
    since_check: SinceCheckOut | None = None
    papers: list[PaperCheck] = []


class AmendIn(BaseModel):
    reason: str = Field(min_length=1, max_length=300)
