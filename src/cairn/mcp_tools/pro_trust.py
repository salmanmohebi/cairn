"""Lane 2 trust: MCP tools for the honest record (rules in cairn.trust).

Tools:
- get_trust(project, refs): the one trust chip of results and runs ("Checked by Tom",
  "Needs a new check: edited after check", "Made by agent, not reviewed", "Not checked").
- review_result(project, result): the check card: the chip, the numbers of the claim against the
  run metrics ("claim 0.91 / unet logged val_iou 0.89: mismatch"), the default check list with
  hints, what changed since the last check, and papers a person must confirm.
- amend_result(project, result, reason, ...): change a result. A published or retracted result
  changes only with a one-line reason. A log-only token may change only its own drafts.
Agents never mark a result checked: they ask a person with request_check.
"""

from __future__ import annotations

from typing import Any, Literal

from cairn import entities, trust
from cairn.api import findings as findings_service
from cairn.mcp_tools import Actor, Session, ToolFailed, info, project_for, tool
from cairn.models.log import Finding
from cairn.schemas.log import FindingPatch

SECTION = "results"

# amend_result: a log-only token may use it for its own drafts (checked in the tool)
LOG_TOOLS = frozenset({"amend_result"})
DESTRUCTIVE_TOOLS = frozenset({"amend_result"})


def _log_only(actor: Actor) -> bool:
    """A "log" token (the MCP wrapper adds "write" for log tools, so ask the token itself)."""
    scopes = set(getattr(actor.token, "scopes", None) or actor.scopes)
    return "log" in scopes and "write" not in scopes


def _finding(db: Session, project: Any, key: str) -> Finding:
    k = str(key or "").strip()
    if ":" in k:
        t, _, k = k.partition(":")
        if t not in ("finding", "result"):
            raise ToolFailed(f'Give the result as "result:<id>", not {key!r}.')
    row = entities.get_entity(db, project.id, "finding", k) if k else None
    if row is None:
        raise ToolFailed(f"No result {key!r} in project {project.slug}. Use search or read_log.")
    return row


def _result_brief(db: Session, project: Any, f: Finding) -> dict[str, Any]:
    refs = trust.evidence_refs(db, [f.id]).get(f.id, [])
    return info(
        db,
        project,
        "finding",
        f,
        ref=f"result:{f.id}",
        claim=f.title,
        outcome=f.outcome,
        evidence=[f"{t}:{i}" for t, i in refs],
        trust=trust.trust_state(db, project, "finding", f),
    )


@tool(write=False, title="Trust of results and runs")
def get_trust(db: Session, actor: Actor, project: str, refs: list[str]) -> dict[str, Any]:
    """The one trust chip of each result or run: "Checked by <person>" (the check pins the
    version it approved), "Needs a new check: <reason>" (edited after check, evidence changed
    after check, data issue), "Made by agent, not reviewed" or "Not checked". Say this chip when
    you report a number to your person.

    Args:
        project: the project slug.
        refs: up to 100 refs, e.g. ["result:<id>", "run:<id>"].
    """
    p = project_for(db, actor, project, "viewer", section=SECTION)
    if not refs:
        raise ToolFailed('Give refs like ["result:<id>", "run:<id>"].')
    chips = trust.trust_for_refs(db, p, [str(r) for r in refs[:100]])
    out = {}
    for ref in refs[:100]:
        t, _, i = str(ref).partition(":")
        key = f"{'finding' if t == 'result' else t}:{i}"
        out[str(ref)] = chips.get(key) or {"error": "not a result or run of this project"}
    return {"project": p.slug, "trust": out}


@tool(write=False, title="Review a result")
def review_result(db: Session, actor: Actor, project: str, result: str) -> dict[str, Any]:
    """Everything a checker needs for one result: its trust chip, each number in the claim
    compared with the metrics of the linked runs ("claim 0.91 / unet logged val_iou 0.89:
    mismatch"), the default check list (right data version, fair baseline, commit present,
    numbers re-read, claim matches evidence) with hints, what changed since the last check, and
    papers in the evidence that a person must confirm. Use it before you ask for a check
    (request_check) and fix mismatches first. Only a person can mark a result checked.

    Args:
        project: the project slug.
        result: the result, e.g. "result:<id>".
    """
    p = project_for(db, actor, project, "viewer", section=SECTION)
    f = _finding(db, p, result)
    card = findings_service.check_card(db, p, actor, f)
    out = _result_brief(db, p, f)
    out.update(
        numbers=[n.model_dump(mode="json") for n in card.numbers],
        check_list=[i.model_dump(mode="json") for i in card.items],
        since_check=card.since_check.model_dump(mode="json") if card.since_check else None,
        papers=[x.model_dump(mode="json") for x in card.papers],
        can_check=card.can_check,
        why_not=card.blocker,
    )
    return out


@tool(write=True, title="Amend a result")
def amend_result(
    db: Session,
    actor: Actor,
    project: str,
    result: str,
    reason: str = "",
    title: str | None = None,
    body: str | None = None,
    outcome: Literal["positive", "negative", "inconclusive"] | None = None,
    evidence: list[str] | None = None,
    status: Literal["draft", "published", "retracted"] | None = None,
    swap_redo: bool = False,
) -> dict[str, Any]:
    """Change a result: the claim, the interpretation text, the outcome, the evidence or the
    status. A published or retracted result changes only with a one-line `reason` (it is kept in
    the log). A change to a checked result makes it "Needs a new check: edited after check".
    A result without evidence stays a draft. A token that can only log work may change only its
    own draft results. Agents cannot mark a result checked (use request_check).

    Args:
        project: the project slug.
        result: the result, e.g. "result:<id>".
        reason: one line, why (needed for a published or retracted result).
        title: the new claim (one sentence). body: the new "Interpretation and limits" text.
        outcome: positive (it worked), negative (it did not work) or inconclusive.
        evidence: the new evidence refs (they replace the old ones), e.g. ["run:<id>"].
        status: draft, published or retracted.
        swap_redo: replace each evidence run that has a newer finished redo by that redo
            ("Use the new runs" on the result page). A published result needs a `reason`
            (default "Use the new runs").
    """
    p = project_for(db, actor, project, "editor", section=SECTION)
    f = _finding(db, p, result)
    log_only = _log_only(actor)
    if log_only and not (
        f.status == "draft" and actor.agent is not None and f.created_by_agent_id == actor.agent.id
    ):
        raise ToolFailed(
            "This token can only log work: it may change only its own draft results. "
            "Ask your person to amend this result in Cairn."
        )
    if log_only and status not in (None, "draft"):
        raise ToolFailed("This token can only log work: a person publishes or retracts a result.")
    if swap_redo:
        if evidence is not None:
            raise ToolFailed("Give evidence or swap_redo, not both.")
        from cairn.api.runs import evidence_reruns

        swapped = evidence_reruns(db, p, f.id)
        if not swapped.newer:
            raise ToolFailed("No evidence run of this result has a newer finished redo.")
        evidence = list(swapped.evidence_after_swap)
        reason = reason.strip() or "Use the new runs"
    fields: dict[str, Any] = {
        k: v
        for k, v in {
            "title": title,
            "body": body,
            "outcome": outcome,
            "evidence": evidence,
            "status": status,
        }.items()
        if v is not None
    }
    if not fields:
        raise ToolFailed(
            "Nothing to change: give title, body, outcome, evidence, status or swap_redo."
        )
    if reason.strip():
        fields["amend_reason"] = reason.strip()[:300]
    patch = FindingPatch.model_validate(fields)
    changed = findings_service.apply_patch(db, p, actor, f, patch)
    out = _result_brief(db, p, f)
    out["changed"] = changed
    return out


def register(mcp: Any) -> None:  # tools need nothing here
    return None
