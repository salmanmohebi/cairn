"""Module B (log): findings router (shown in the UI as **Results**). Prefix: /api/projects/{slug}/findings.

A result is a claim (title) with a Markdown body, figures (attachments) and evidence links
(finding -evidence-> run / dataset / idea / step / paper ...).

Routes:
  GET    ""                       list (?status=&stage=&evidence=type:id&has_figures=&actor=&q=)
  POST   ""                       share a result {title, body, status, stage?, evidence: [refs]}
  GET    "/{finding_id}"
  PATCH  "/{finding_id}"          `evidence` replaces the evidence set when given
  GET    "/trust?refs=run:a,finding:b"       the trust chips of results and runs (Lane 2)
  GET    "/{finding_id}/check-card"          numbers vs run metrics, tick boxes, what changed
  POST   "/{finding_id}/request-check"       ask teammates to check it {user_ids, note}
  POST   "/{finding_id}/evidence"            add one evidence ref {type, id}
  DELETE "/{finding_id}/evidence/{type}/{id}" remove one evidence ref
  DELETE "/{finding_id}"

Figures are uploaded with the core attachments API (target_type "finding").

Checked results (PLAN C3, decision D5): only a person other than the author may set status
"checked", with a short `check_note`; agents may not (they ask with request-check). The API
stores who checked it and when. `needs_recheck` is true when an issue that affects the evidence
was opened or fixed after the check. PATCH with status "checked" and a new `check_note` on a
checked result records a new check (for example after a re-check).

Lane 2 trust (M2, M5, D2; rules in cairn.trust):
- A check pins the version it approved (checked_sha, checked_evidence_sha, checked_commit) and
  saves the ticked boxes (`check_items`). A later edit gives "Needs a new check: edited after
  check"; nothing is locked.
- A result without evidence stays a draft: a new one is saved as a draft, and it cannot be
  published or checked until it has evidence.
- A published or retracted result changes only with a one-line `amend_reason` ("Amend…"); the
  event is `finding.amended`. Checks and check notes do not need one.
- `outcome`: positive (default), negative or inconclusive; `?outcome=negative` lists what did
  not work.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from cairn import entities, search, trust
from cairn.api.steps import (
    LINK_COLUMNS,
    existing_by_client_key,
    fixed_issues,
    infos,
    issue_fixed_times,
    issue_keys,
    known_issues,
    ref_strings,
    resolve_refs,
    set_links,
    split_csv,
)
from cairn.attachments import delete_file
from cairn.auth import Actor
from cairn.db import PageParams, page_params, utcnow
from cairn.events import record_event
from cairn.links import (
    LinkError,
    Ref,
    add_link,
    issue_impact,
    open_issue_impact,
    remove_link,
    remove_links_of,
)
from cairn.models.core import Attachment, Link, Membership, Project, User
from cairn.models.data import Issue
from cairn.models.log import Finding
from cairn.permissions import ProjectContext, project_dep
from cairn.schemas.core import Page, UserRef
from cairn.schemas.log import EvidenceOut, FigureOut, FindingIn, FindingOut, FindingPatch, RefIn
from cairn.schemas.trust import CheckCardOut, PaperCheck, TrustOut
from cairn.wikilinks import sync_mentions_safe

router = APIRouter(tags=["log"])


def _evidence_links(db: Session, ids: list[str]) -> list[Link]:
    if not ids:
        return []
    return list(
        db.scalars(
            select(Link)
            .where(Link.src_type == "finding", Link.src_id.in_(ids), Link.rel == "evidence")
            .order_by(Link.created_at)
        )
    )


def findings_out(db: Session, project: Project, rows: list[Finding]) -> list[FindingOut]:
    ids = [r.id for r in rows]
    links = (
        list(
            db.execute(
                select(*LINK_COLUMNS)
                .where(Link.src_type == "finding", Link.src_id.in_(ids), Link.rel == "evidence")
                .order_by(Link.created_at)
            )
        )
        if ids
        else []
    )
    me = [Ref("finding", i) for i in ids]
    impact_map = open_issue_impact(db, project.id, me) if me else {}
    info = infos(
        db,
        project,
        [(link.dst_type, link.dst_id) for link in links] + issue_keys(impact_map, me),
    )
    ev: dict[str, list[EvidenceOut]] = defaultdict(list)
    hidden: dict[str, dict[str, int]] = defaultdict(dict)
    for link in links:
        if (i := info.get((link.dst_type, link.dst_id))) is not None:
            ev[link.src_id].append(EvidenceOut(**i.model_dump(), link_id=link.id, note=link.note))
        elif entities.exists(db, project.id, link.dst_type, link.dst_id):
            # it exists but this reader may not see it: say so, never "no evidence"
            h = hidden[link.src_id]
            h[link.dst_type] = h.get(link.dst_type, 0) + 1
    figs: dict[str, list[FigureOut]] = defaultdict(list)
    if ids:
        for a in db.scalars(
            select(Attachment)
            .where(
                Attachment.project_id == project.id,
                Attachment.target_type == "finding",
                Attachment.target_id.in_(ids),
            )
            .order_by(Attachment.created_at)
        ):
            figs[a.target_id].append(
                FigureOut(
                    id=a.id,
                    filename=a.filename,
                    content_type=a.content_type,
                    caption=a.caption,
                    url=f"/api/projects/{project.slug}/attachments/{a.id}/download",
                )
            )
    issues = known_issues(db, project, me, impact_map, info)
    old_issues = fixed_issues(db, project, me)
    recheck = needs_recheck(db, project, rows)
    chips = trust.finding_trust_states(db, project, rows, recheck)
    checker_ids = {r.checked_by_user_id for r in rows if r.checked_by_user_id}
    checkers = (
        dict(db.execute(select(User.id, User.name).where(User.id.in_(checker_ids))).all())
        if checker_ids
        else {}
    )
    out = []
    for r in rows:
        o = FindingOut.model_validate(r)
        o.needs_recheck = r.id in recheck
        o.trust = chips.get(r.id)
        # from the id (the relationship may still hold the old person right after a check)
        uid = r.checked_by_user_id
        o.checked_by = UserRef(id=uid, name=checkers[uid]) if uid in checkers else None
        o.evidence = ev.get(r.id, [])
        o.hidden_evidence = hidden.get(r.id, {})
        o.figures = figs.get(r.id, [])
        o.open_issues = issues.get(Ref("finding", r.id), [])
        o.fixed_issues = old_issues.get(Ref("finding", r.id), [])
        out.append(o)
    return out


# issue statuses that can make a checked result need a new check
RECHECK_STATUSES = ("open", "confirmed", "fixed")


def needs_recheck(db: Session, project: Project, rows: list[Finding]) -> set[str]:
    """Ids of checked results with an issue on their evidence (or anything the evidence was
    made from) that was opened, or fixed, after the result was checked. One walk query."""
    checked = {r.id: _aware(r.checked_at) for r in rows if r.checked_at is not None}
    if not checked:
        return set()
    impact_map = issue_impact(
        db, project.id, RECHECK_STATUSES, refs=[Ref("finding", i) for i in checked]
    )
    issue_ids = {h[0] for hits in impact_map.values() for h in hits}
    if not issue_ids:
        return set()
    info = {
        iid: (status, _aware(created))
        for iid, status, created in db.execute(
            select(Issue.id, Issue.status, Issue.created_at).where(Issue.id.in_(issue_ids))
        )
    }
    fixed_ids = [i for i, (status, _) in info.items() if status == "fixed"]
    fixed_at = {k: _aware(v) for k, v in issue_fixed_times(db, project.id, fixed_ids).items()}
    out: set[str] = set()
    for ref, hits in impact_map.items():
        when = checked.get(ref.id)
        for issue_id, _depth, _via in hits:
            status, opened = info.get(issue_id, ("", None))
            changed = fixed_at.get(issue_id) if status == "fixed" else opened
            if when is not None and changed is not None and changed > when:
                out.add(ref.id)
                break
    return out


def _aware(ts: datetime | None) -> datetime | None:
    if ts is None:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


CHECK_ASK = "Ask a teammate to check this result."


def check_refusal(actor: Actor, f: Finding) -> str | None:
    """Why `actor` may not mark the result as checked, or None when they may (decision D5).
    MCP tools use it too."""
    if actor.agent is not None:
        return f"An agent cannot mark a result as checked. {CHECK_ASK} (request_check)"
    if actor.user_id is None:
        return CHECK_ASK
    if actor.user_id == f.created_by_user_id:
        return f"You wrote this result, so you cannot check it yourself. {CHECK_ASK}"
    return None


def request_check(
    db: Session, project: Project, actor: Actor, f: Finding, user_ids: list[str], note: str = ""
) -> list[str]:
    """Ask members to check a result: records `finding.check_requested`, and each person gets
    a "review requested" notification. Returns the user ids. Raises HTTPException(422) for
    people who are not members (or guests), the author, or a person asking themselves (an agent
    may ask its own person). MCP's request_check calls this."""
    wanted = list(dict.fromkeys(u for u in user_ids if u))
    if not wanted:
        raise HTTPException(422, "Pick at least one teammate to check the result")
    roles = dict(
        db.execute(
            select(Membership.user_id, Membership.role).where(
                Membership.project_id == project.id, Membership.user_id.in_(wanted)
            )
        ).all()
    )
    names = dict(db.execute(select(User.id, User.name).where(User.id.in_(wanted))).all())
    for uid in wanted:
        if roles.get(uid) in (None, "guest"):
            raise HTTPException(422, f"User {uid} is not a member of this project")
        if uid == f.created_by_user_id:
            raise HTTPException(422, f"{names.get(uid, uid)} wrote this result; pick someone else")
        if uid == actor.user_id and actor.agent is None:
            # (an agent may ask its own person to check the result)
            raise HTTPException(422, "You cannot ask yourself; pick a teammate")
    who = ", ".join(names.get(u, u) for u in wanted)
    record_event(
        db,
        project.id,
        actor,
        "finding.check_requested",
        "finding",
        f.id,
        f'Asked {who} to check result "{f.title}"',
        {
            "stage": f.stage,
            "title": f.title,
            "review_requested_user_ids": wanted,
            "note": note,
        },
    )
    return wanted


class RequestCheckIn(BaseModel):
    """Who should check the result, and an optional note for them."""

    user_ids: list[str] = Field(min_length=1, max_length=20)
    note: str = Field("", max_length=2000)


def finding_out(db: Session, project: Project, row: Finding) -> FindingOut:
    return findings_out(db, project, [row])[0]


def _get(db: Session, project: Project, finding_id: str) -> Finding:
    row = db.scalar(
        select(Finding).where(Finding.project_id == project.id, Finding.id == finding_id)
    )
    if row is None:
        raise HTTPException(404, "Result not found")
    return row


def _index(db: Session, f: Finding) -> None:
    search.index_entity(db, f.project_id, "finding", f.id, f.title, f.body)


def _check_evidence(refs: list[Ref], me: str | None = None) -> None:
    if me and Ref("finding", me) in refs:
        raise HTTPException(422, "A result cannot be evidence for itself")


# --------------------------------------------------------------------------- read


@router.get("", response_model=Page[FindingOut])
def list_findings(
    status: str | None = Query(None, description="comma-separated statuses"),
    stage: str | None = Query(None, description="comma-separated stages"),
    evidence: str | None = Query(None, description="only results with this evidence: type:id"),
    has_figures: bool | None = None,
    actor_id: str | None = Query(None, alias="actor"),
    outcome: str | None = Query(
        None, description="comma-separated: positive, negative, inconclusive"
    ),
    sort: str = Query("new", pattern="^(new|old|title)$"),
    page: PageParams = Depends(page_params),
    ctx: ProjectContext = Depends(project_dep("viewer", "results")),
) -> Page[FindingOut]:
    db, project = ctx.db, ctx.project
    stmt = select(Finding).where(Finding.project_id == project.id)
    if statuses := split_csv(status):
        stmt = stmt.where(Finding.status.in_(statuses))
    if stages := split_csv(stage):
        stmt = stmt.where(Finding.stage.in_(stages))
    if outcomes := split_csv(outcome):
        stmt = stmt.where(Finding.outcome.in_(outcomes))
    if actor_id:
        stmt = stmt.where(
            or_(Finding.created_by_user_id == actor_id, Finding.created_by_agent_id == actor_id)
        )
    if evidence:
        ref = RefIn.model_validate(evidence) if ":" in evidence else None
        if ref is None:
            raise HTTPException(422, 'evidence must be "type:id"')
        row = entities.get_entity(db, project.id, ref.type, ref.id)
        target_id = row.id if row is not None else ref.id
        stmt = stmt.where(
            exists().where(
                Link.src_type == "finding",
                Link.src_id == Finding.id,
                Link.rel == "evidence",
                Link.dst_type == ref.type,
                Link.dst_id == target_id,
            )
        )
    if has_figures is not None:
        has = exists().where(
            Attachment.target_type == "finding", Attachment.target_id == Finding.id
        )
        stmt = stmt.where(has if has_figures else ~has)
    if page.q:
        like = f"%{page.q.strip()}%"
        stmt = stmt.where(or_(Finding.title.ilike(like), Finding.body.ilike(like)))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    order = {
        "new": (Finding.created_at.desc(), Finding.id.desc()),
        "old": (Finding.created_at.asc(), Finding.id.asc()),
        "title": (Finding.title.asc(), Finding.id.asc()),
    }[sort]
    rows = list(db.scalars(stmt.order_by(*order).limit(page.limit).offset(page.offset)))
    return Page(items=findings_out(db, project, rows), total=total)


@router.get("/trust", response_model=dict[str, TrustOut])
def get_trust(
    refs: str = Query(
        ..., max_length=8000, description='comma-separated "run:<id>", "finding:<id>"'
    ),
    ctx: ProjectContext = Depends(project_dep("viewer", "results")),
) -> dict[str, Any]:
    """The one trust chip of each result and run (for lists, Home and share views)."""
    wanted = split_csv(refs)[:200]
    return trust.trust_for_refs(ctx.db, ctx.project, wanted)


@router.get("/{finding_id}/check-card", response_model=CheckCardOut)
def get_check_card(
    finding_id: str, ctx: ProjectContext = Depends(project_dep("viewer", "results"))
) -> CheckCardOut:
    """What a checker needs: the chip, the numbers of the claim against the run metrics, the
    default tick boxes (with hints), what changed since the last check, and papers that a
    person must confirm."""
    return check_card(ctx.db, ctx.project, ctx.actor, _get(ctx.db, ctx.project, finding_id))


def check_card(db: Session, project: Project, actor: Actor, f: Finding) -> CheckCardOut:
    """The check card of a result (the REST route and MCP review_result use it)."""
    from cairn.api.papers import paper_lookup_states
    from cairn.models.data import Dataset
    from cairn.models.lit import Paper
    from cairn.models.log import Run
    from cairn.vault import context as vctx

    refs = trust.evidence_refs(db, [f.id]).get(f.id, [])
    ids = defaultdict(list)
    for t, i in refs:
        ids[t].append(i)
    runs = list(db.scalars(select(Run).where(Run.id.in_(ids["run"])))) if ids["run"] else []
    sets = (
        list(db.scalars(select(Dataset).where(Dataset.id.in_(ids["dataset"]))))
        if ids["dataset"]
        else []
    )
    papers: list[PaperCheck] = []
    if ids["paper"]:
        states = paper_lookup_states(db, project.id, ids["paper"])
        for p in db.scalars(select(Paper).where(Paper.id.in_(ids["paper"]))):
            st = states.get(p.id)
            if st is None:
                continue
            text = {
                "found": "Found in a paper index",
                "not_found": "Not found: a person must confirm",
                "confirmed": "Confirmed by a person",
            }[st]
            papers.append(PaperCheck(ref=f"paper:{p.id}", title=p.title, state=st, text=text))
    chip = trust.finding_trust_states(db, project, [f])[f.id]
    blocker = check_refusal(actor, f)
    if blocker is None and not refs:
        blocker = trust.NO_EVIDENCE
    since = None
    if f.checked_at is not None:
        try:
            path = vctx.path_of(db, project.id, "finding", f.id)
        except Exception:  # noqa: BLE001 - no file yet (vault off)
            path = None
        since = trust.since_check(db, project, f, path)
    return CheckCardOut(
        trust=chip,
        can_check=blocker is None and f.status != "retracted",
        blocker=blocker,
        # the claim and the body: agents put the numbers in the body (AGENTS.md)
        numbers=trust.number_checks(f"{f.title}\n{f.body or ''}", runs),
        items=trust.check_item_hints(runs, sets),
        since_check=since,
        papers=papers,
    )


@router.get("/{finding_id}", response_model=FindingOut)
def get_finding(
    finding_id: str, ctx: ProjectContext = Depends(project_dep("viewer", "results"))
) -> FindingOut:
    return finding_out(ctx.db, ctx.project, _get(ctx.db, ctx.project, finding_id))


# --------------------------------------------------------------------------- write


@router.post("", response_model=FindingOut, status_code=201)
def create_finding(
    body: FindingIn, ctx: ProjectContext = Depends(project_dep("editor", "results"))
) -> FindingOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    if body.status == "checked":
        raise HTTPException(
            403, f"A new result cannot start as checked. Share it, then: {CHECK_ASK}"
        )
    if body.status != "draft" and getattr(actor, "log_only", False):
        raise HTTPException(
            403, "This token can only log work: a new result starts as a draft. A person shares it."
        )
    if (old := existing_by_client_key(db, Finding, project, actor, body.client_key)) is not None:
        return finding_out(db, project, old)
    evidence = resolve_refs(db, project, body.evidence, "Evidence")
    f = Finding(
        project_id=project.id,
        title=body.title.strip(),
        body=body.body,
        # a claim without evidence stays a draft (Lane 2 trust)
        status=body.status if evidence else "draft",
        stage=body.stage,
        outcome=body.outcome,
        client_key=body.client_key,
        **actor.creator_fields(),
    )
    db.add(f)
    db.flush()
    me = Ref("finding", f.id)
    set_links(db, project, actor, [(me, "evidence", r) for r in evidence])
    mentions = sync_mentions_safe(db, project.id, actor, me, f.body)
    record_event(
        db,
        project.id,
        actor,
        "finding.created",
        "finding",
        f.id,
        f'Shared result "{f.title}"',
        {
            "stage": f.stage,
            "title": f.title,
            "body": f.body,
            "status": f.status,
            "outcome": f.outcome,
            "evidence": ref_strings(evidence),
            **mentions,
        },
    )
    _index(db, f)
    db.commit()
    return finding_out(db, project, f)


_STATUS_KIND = {
    "published": "finding.published",
    "retracted": "finding.retracted",
    "checked": "finding.checked",
}


# a change to these needs a one-line reason when the result is published or retracted
AMEND_FIELDS = ("title", "body", "status", "outcome", "evidence")
LOCKED_STATUSES = ("published", "retracted")
AMEND_HINT = "Use Amend with a one-line reason (amend_reason)."


def amend_refusal(f: Finding, changed: Iterable[str], reason: str | None) -> str | None:
    """Why this change to a published or retracted result needs a reason (None = fine)."""
    if f.status not in LOCKED_STATUSES or (reason or "").strip():
        return None
    fields = sorted(set(changed) & set(AMEND_FIELDS))
    if not fields:
        return None
    return f"This result is {f.status}: a change ({', '.join(fields)}) needs a reason. {AMEND_HINT}"


def _clean_items(items: list[str] | None) -> list[str]:
    out = [str(x).strip() for x in items or [] if str(x).strip()]
    unknown = sorted(set(out) - trust.CHECK_ITEM_KEYS)
    if unknown:
        keys = ", ".join(k for k, _ in trust.CHECK_ITEMS)
        raise HTTPException(422, f"Unknown check items: {', '.join(unknown)}. Use: {keys}")
    return [k for k, _ in trust.CHECK_ITEMS if k in out]


@router.patch("/{finding_id}", response_model=FindingOut)
def update_finding(
    finding_id: str,
    body: FindingPatch,
    ctx: ProjectContext = Depends(project_dep("editor", "results")),
) -> FindingOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    f = _get(db, project, finding_id)
    if apply_patch(db, project, actor, f, body):
        db.commit()
    return finding_out(db, project, f)


def apply_patch(
    db: Session, project: Project, actor: Actor, f: Finding, body: FindingPatch
) -> bool:
    """Change a result (the PATCH route and MCP amend_result): checks, the evidence rule and the
    "Amend" rule. Records the event; does not commit. False when nothing changed."""
    data = body.model_dump(exclude_unset=True, exclude={"evidence", "check_items", "amend_reason"})
    for k in ("title", "body", "status", "outcome"):
        if k in data and data[k] is None:
            data.pop(k)
    if "title" in data:
        data["title"] = data["title"].strip()
    reason = (body.amend_reason or "").strip() or None
    note = data.pop("check_note", None)
    note = note.strip() if isinstance(note, str) else None
    items = _clean_items(body.check_items) if body.check_items is not None else None
    # a check: status becomes "checked", or a new check note (or boxes) on a checked result
    checking = data.get("status") == "checked" and (
        f.status != "checked" or bool(note) or items is not None
    )
    if checking:
        if (problem := check_refusal(actor, f)) is not None:
            raise HTTPException(403, problem)
        if not note and not items:
            raise HTTPException(
                422,
                "Add a check note: one line on what you checked (for example a re-run), "
                "or tick what you checked",
            )
    elif note is not None and f.status == "checked" and note != f.check_note:
        if actor.agent is not None or actor.user_id != f.checked_by_user_id:
            raise HTTPException(403, "Only the person who checked the result can edit the note")
        data["check_note"] = note
    old_status = f.status
    changed = {k: v for k, v in data.items() if getattr(f, k) != v}
    new_refs = (
        resolve_refs(db, project, body.evidence, "Evidence") if body.evidence is not None else None
    )
    if new_refs is not None:
        _check_evidence(new_refs, f.id)
    ev_changes = new_refs is not None and {(r.type, r.id) for r in new_refs} != set(
        trust.evidence_refs(db, [f.id]).get(f.id, [])
    )
    amended = [*changed, *(["evidence"] if ev_changes else [])]
    if checking:
        amended = [k for k in amended if k != "status"]
    if (problem := amend_refusal(f, amended, reason)) is not None:
        raise HTTPException(409, problem)
    for k, v in changed.items():
        setattr(f, k, v)
    payload: dict[str, Any] = {"stage": f.stage, "changed": sorted(changed)}
    if new_refs is not None:
        me = Ref("finding", f.id)
        added, removed = set_links(
            db,
            project,
            actor,
            [(me, "evidence", r) for r in new_refs],
            keep=_evidence_links(db, [f.id]),
        )
        if added or removed:
            payload["evidence"] = ref_strings(new_refs)
            payload["changed"] = sorted({*changed, "evidence"})
    has_evidence = bool(trust.evidence_refs(db, [f.id]).get(f.id))
    if not has_evidence and (checking or ("status" in changed and f.status == "published")):
        raise HTTPException(422, trust.NO_EVIDENCE)
    if checking:
        f.checked_by_user_id, f.checked_at, f.check_note = actor.user_id, utcnow(), note or ""
        f.check_items = items or []
        changed["checked_by_user_id"] = f.checked_by_user_id
        payload["changed"] = sorted({*payload["changed"], "checked_by_user_id"})
    elif "status" in changed and f.status == "draft":
        # back to draft: the old check does not hold any more
        f.checked_by_user_id, f.checked_at, f.check_note = None, None, ""
        trust.clear_pin(f)
    if not payload["changed"]:
        return False
    if "body" in changed:
        payload["body"] = f.body
        payload.update(sync_mentions_safe(db, project.id, actor, ("finding", f.id), f.body))
    if "outcome" in changed:
        payload["outcome"] = f.outcome
    kind, summary = "finding.updated", f'Updated result "{f.title}"'
    if "status" in changed:
        payload["status"], payload["from"] = f.status, old_status
        if f.status in _STATUS_KIND:
            kind = _STATUS_KIND[f.status]
            summary = f'Marked result "{f.title}" as {f.status}'
    if checking:
        kind, summary = "finding.checked", f'Checked result "{f.title}"'
        payload.update(
            {
                "status": "checked",
                "from": old_status,
                "check_note": f.check_note,
                "check_items": f.check_items,
                "pin": trust.pin(db, project, f),
            },
            checked_by_user_id=f.checked_by_user_id,
        )
        payload["checked_sha"] = f.checked_sha
    elif old_status in LOCKED_STATUSES and reason and amended:
        kind, summary = "finding.amended", f'Amended result "{f.title}": {reason}'
        payload["reason"] = reason
    f.updated_at = utcnow()
    record_event(db, project.id, actor, kind, "finding", f.id, summary, payload)
    if checking and actor.user_id:
        _close_check_requests(db, project, f, actor.user_id)
    _index(db, f)
    return True


def _close_check_requests(db: Session, project: Project, f: Finding, user_id: str) -> None:
    """The checker did what was asked: their "asks you to check" rows on this result are read
    (they leave "Needs you" and Home)."""
    from cairn.models.core import Event, Notification

    ids = select(Event.id).where(
        Event.project_id == project.id, Event.entity_type == "finding", Event.entity_id == f.id
    )
    for n in db.scalars(
        select(Notification).where(
            Notification.user_id == user_id,
            Notification.reason == "review_requested",
            Notification.read_at.is_(None),
            Notification.event_id.in_(ids),
        )
    ):
        n.read_at = utcnow()


@router.post("/{finding_id}/request-check", response_model=FindingOut)
def post_request_check(
    finding_id: str,
    body: RequestCheckIn,
    ctx: ProjectContext = Depends(project_dep("editor", "results")),
) -> FindingOut:
    """Ask teammates to check the result (agents use this instead of checking it)."""
    db, project = ctx.db, ctx.project
    f = _get(db, project, finding_id)
    request_check(db, project, ctx.actor, f, body.user_ids, body.note.strip())
    db.commit()
    return finding_out(db, project, f)


@router.post("/{finding_id}/evidence", response_model=FindingOut)
def add_evidence(
    finding_id: str, body: RefIn, ctx: ProjectContext = Depends(project_dep("editor", "results"))
) -> FindingOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    f = _get(db, project, finding_id)
    [ref] = resolve_refs(db, project, [body], "Evidence")
    _check_evidence([ref], f.id)
    already = db.scalar(
        select(Link.id).where(
            Link.src_type == "finding",
            Link.src_id == f.id,
            Link.rel == "evidence",
            Link.dst_type == ref.type,
            Link.dst_id == ref.id,
        )
    )
    if already is not None:  # the same evidence again: nothing changes, no second event
        return finding_out(db, project, f)
    try:
        add_link(db, project.id, actor, ("finding", f.id), "evidence", ref, record=False)
    except LinkError as e:
        raise HTTPException(422, str(e)) from e
    record_event(
        db,
        project.id,
        actor,
        "finding.evidence_added",
        "finding",
        f.id,
        f'Added evidence to result "{f.title}"',
        {"stage": f.stage, "evidence": str(ref)},
    )
    db.commit()
    return finding_out(db, project, f)


@router.delete("/{finding_id}/evidence/{entity_type}/{entity_id}", response_model=FindingOut)
def remove_evidence(
    finding_id: str,
    entity_type: str,
    entity_id: str,
    reason: str | None = Query(None, max_length=300, description="needed when published"),
    ctx: ProjectContext = Depends(project_dep("editor", "results")),
) -> FindingOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    f = _get(db, project, finding_id)
    if (problem := amend_refusal(f, ["evidence"], reason)) is not None:
        raise HTTPException(409, problem)
    row = entities.get_entity(db, project.id, entity_type, entity_id)
    target_id = row.id if row is not None else entity_id
    link = db.scalar(
        select(Link).where(
            Link.src_type == "finding",
            Link.src_id == f.id,
            Link.rel == "evidence",
            Link.dst_type == entity_type,
            Link.dst_id == target_id,
        )
    )
    if link is None:
        raise HTTPException(404, "This evidence is not linked to the result")
    if f.status != "draft" and len(trust.evidence_refs(db, [f.id]).get(f.id, [])) <= 1:
        raise HTTPException(
            422, "This is the last evidence of a shared result. Add other evidence first."
        )
    remove_link(db, project.id, actor, link, record=False)
    record_event(
        db,
        project.id,
        actor,
        "finding.evidence_removed",
        "finding",
        f.id,
        f'Removed evidence from result "{f.title}"',
        {
            "stage": f.stage,
            "evidence": f"{entity_type}:{target_id}",
            **({"reason": reason.strip()} if (reason or "").strip() else {}),
        },
    )
    db.commit()
    return finding_out(db, project, f)


@router.delete("/{finding_id}", status_code=204)
def delete_finding(
    finding_id: str, ctx: ProjectContext = Depends(project_dep("editor", "results"))
) -> None:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    f = _get(db, project, finding_id)
    record_event(
        db,
        project.id,
        actor,
        "finding.deleted",
        "finding",
        f.id,
        f'Deleted result "{f.title}"',
        {"stage": f.stage, "title": f.title},
    )
    files = list(
        db.scalars(
            select(Attachment).where(
                Attachment.project_id == project.id,
                Attachment.target_type == "finding",
                Attachment.target_id == f.id,
            )
        )
    )
    for a in files:
        search.remove_entity(db, "attachment", a.id)
        db.delete(a)
    remove_links_of(db, ("finding", f.id))
    search.remove_entity(db, "finding", f.id)
    db.delete(f)
    db.commit()
    for a in files:
        delete_file(a)
