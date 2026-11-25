"""Lane 2 trust: one computed trust chip per result and run, and the version a check pins.

Rules (built in, nothing to configure):
- A check pins the version it approved: `checked_sha` (hash of the claim, the text and the
  outcome), `checked_evidence_sha` (hash of the evidence refs and what they hold: run metrics,
  config, code and status; step outcome and commit; dataset version) and `checked_commit` (the
  commit of the project folder at the check, when git is on). The `finding.checked` event keeps
  a small snapshot, so "What changed since the check" can be shown later.
- Any later edit (in the app, by an agent, or by hand in the file) makes the hashes differ: the
  chip says "Needs a new check: edited after check" (or "evidence changed after check"). An issue
  on the evidence that was opened or fixed after the check says "Needs a new check: data issue".
  This is a soft signal: nothing is locked (git keeps the old version).
- The chip: "Checked by Tom" / "Needs a new check: <reason>" / "Made by agent, not reviewed" /
  "Not checked" ("Retracted" for a retracted result). A run gets the chip of the checked results
  that use it as evidence.

Other modules call `trust_state(db, project, type, row)` (one item) or `finding_trust_states` /
`run_trust_states` (many, a few queries), or `trust_for_refs(db, project, ["run:<id>", ...])`.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn.models.core import Event, Link, Project, User
from cairn.models.log import Finding, Run, Step
from cairn.schemas.core import UserRef
from cairn.schemas.trust import (
    CheckItemOut,
    FieldChange,
    NumberCheck,
    SinceCheckOut,
    TrustOut,
)

OUTCOMES: tuple[str, ...] = ("positive", "negative", "inconclusive")
OUTCOME_WORDS = {"positive": "Worked", "negative": "Did not work", "inconclusive": "Inconclusive"}

# The default tick boxes of "Mark checked" (saved with the check; none is required).
CHECK_ITEMS: tuple[tuple[str, str], ...] = (
    ("data_version", "Right data version"),
    ("baseline", "Fair baseline"),
    ("commit", "Commit present"),
    ("numbers", "Numbers re-read"),
    ("claim", "Claim matches evidence"),
)
CHECK_ITEM_KEYS = frozenset(k for k, _ in CHECK_ITEMS)

REASON_EDITED = "edited after check"
REASON_EVIDENCE = "evidence changed after check"
REASON_ISSUE = "data issue"
REASON_DATA = "data changed"  # a run in the evidence used data that changed since (Lane 1 pins)
# Night build (item 9): reruns as evidence
REASON_NOT_REPRODUCED = "did not reproduce"  # a reproduction of an evidence run differs
REASON_NEWER = "newer run available"  # an evidence run has a newer redo (the reason adds which)

NO_EVIDENCE = (
    "A result without evidence stays a draft and cannot be checked. "
    "Add a run, dataset or step as evidence first."
)


# --------------------------------------------------------------------------- hashing


def _norm_text(s: str | None) -> str:
    """Whitespace that a file round trip may change does not count as an edit."""
    lines = (s or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(line.rstrip() for line in lines).strip()


def _sha(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def content_parts(f: Finding) -> dict[str, str]:
    return {
        "title": " ".join((f.title or "").split()),
        "body": _norm_text(f.body),
        "outcome": f.outcome or "positive",
    }


def content_sha(f: Finding) -> str:
    return _sha(content_parts(f))


def _num(v: Any) -> Any:
    """1 and 1.0 hash the same (a file may write either)."""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(float(v)) else str(v)
    if isinstance(v, dict):
        return {str(k): _num(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_num(x) for x in v]
    return v


# `finding -evidence-> idea|thread` is a "tests" link (the result tests the idea, see
# links.is_tests_link): it is not what the result rests on, so a check does not pin it.
_TESTED_TYPES = ("idea", "thread")


def evidence_refs(
    db: Session, finding_ids: list[str], tests: bool = True
) -> dict[str, list[tuple[str, str]]]:
    """finding id -> its evidence refs (type, id), sorted. One query. `tests=False` leaves out
    the tests links (to an idea or a question): what a check relies on."""
    out: dict[str, list[tuple[str, str]]] = defaultdict(list)
    if not finding_ids:
        return out
    for src, t, i in db.execute(
        select(Link.src_id, Link.dst_type, Link.dst_id).where(
            Link.src_type == "finding", Link.src_id.in_(finding_ids), Link.rel == "evidence"
        )
    ):
        if tests or t not in _TESTED_TYPES:
            out[src].append((t, i))
    for k in out:
        out[k] = sorted(set(out[k]))
    return out


def check_refs(db: Session, finding_ids: list[str]) -> dict[str, list[tuple[str, str]]]:
    """finding id -> the evidence a check relies on (no tests links to ideas or questions)."""
    return evidence_refs(db, finding_ids, tests=False)


def _evidence_holds(
    pinned_sha: str,
    refs: list[tuple[str, str]],
    fps: dict[tuple[str, str], dict],
) -> bool:
    """The pinned evidence hash still matches. `refs` holds all evidence links (tests links
    too): a check pinned before tests links were left out hashed them, so the hash with them
    counts as well."""
    rest = [x for x in refs if x[0] not in _TESTED_TYPES]
    if pinned_sha == evidence_sha(rest, fps):
        return True
    return len(rest) != len(refs) and pinned_sha == evidence_sha(refs, fps)


def fingerprints(db: Session, refs: Iterable[tuple[str, str]]) -> dict[tuple[str, str], dict]:
    """What a check of evidence relies on, per ref (a few queries). Refs of other types (ideas,
    papers, docs ...) count by their ref only."""
    by_type: dict[str, set[str]] = defaultdict(set)
    for t, i in refs:
        by_type[t].add(i)
    out: dict[tuple[str, str], dict] = {}
    if ids := by_type.get("run"):
        for r in db.scalars(select(Run).where(Run.id.in_(ids))):
            out[("run", r.id)] = {
                "status": r.status,
                "metrics": _num(r.metrics or {}),
                "config": _sha(_num(r.config or {})),
                "commit": (r.code or {}).get("commit") or "",
                "seed": _num(r.seed),
            }
    if ids := by_type.get("step"):
        for s in db.scalars(select(Step).where(Step.id.in_(ids))):
            out[("step", s.id)] = {
                "status": s.status,
                "outcome": _norm_text(s.outcome),
                "commit": s.git_commit or "",
            }
    if ids := by_type.get("dataset"):
        from cairn.models.data import Dataset

        for d in db.scalars(select(Dataset).where(Dataset.id.in_(ids))):
            out[("dataset", d.id)] = {"version": d.version or "", "status": d.status}
    return out


def evidence_sha(refs: list[tuple[str, str]], fps: dict[tuple[str, str], dict]) -> str:
    return _sha([[t, i, fps.get((t, i), {})] for t, i in sorted(refs)])


def vault_commit(project: Project) -> str | None:
    """The commit of the project folder now (None when git is off)."""
    try:
        from cairn.vault import engine, gitops

        if not gitops.enabled():
            return None
        last = gitops.last_commit(engine.project_dir(project.slug))
        return (last or {}).get("sha") or None
    except Exception:  # noqa: BLE001 - a missing commit never blocks a check
        return None


def pin(db: Session, project: Project, f: Finding) -> dict[str, Any]:
    """Pin the version a check approves: sets checked_sha, checked_evidence_sha and
    checked_commit on `f` and returns the snapshot for the `finding.checked` event."""
    refs = check_refs(db, [f.id]).get(f.id, [])
    fps = fingerprints(db, refs)
    f.checked_sha = content_sha(f)
    f.checked_evidence_sha = evidence_sha(refs, fps)
    f.checked_commit = vault_commit(project)
    snap = content_parts(f)
    snap["evidence"] = {f"{t}:{i}": fps.get((t, i), {}) for t, i in refs}
    return snap


def clear_pin(f: Finding) -> None:
    f.checked_sha = f.checked_evidence_sha = f.checked_commit = None
    f.check_items = []


# --------------------------------------------------------------------------- trust chips


def _is_checked(f: Finding) -> bool:
    return f.checked_at is not None and f.status not in ("draft", "retracted")


def _names(db: Session, ids: set[str]) -> dict[str, str]:
    if not ids:
        return {}
    return dict(db.execute(select(User.id, User.name).where(User.id.in_(ids))).all())


def stale_reasons(
    db: Session, project: Project, rows: list[Finding], recheck: set[str] | None = None
) -> dict[str, str]:
    """finding id -> why its check does not hold any more (only checked results)."""
    checked = [r for r in rows if _is_checked(r)]
    if not checked:
        return {}
    if recheck is None:
        from cairn.api.findings import needs_recheck

        recheck = needs_recheck(db, project, checked)
    pinned = [r for r in checked if r.checked_sha]
    refs = evidence_refs(db, [r.id for r in pinned])
    fps = fingerprints(db, [x for v in refs.values() for x in v])
    out: dict[str, str] = {}
    for r in checked:
        if r.checked_sha and r.checked_sha != content_sha(r):
            out[r.id] = REASON_EDITED
        elif r.checked_evidence_sha and not _evidence_holds(
            r.checked_evidence_sha, refs.get(r.id, []), fps
        ):
            out[r.id] = REASON_EVIDENCE
        elif r.id in recheck:
            out[r.id] = REASON_ISSUE
    issue_hit = [r for r in checked if out.get(r.id) == REASON_ISSUE]
    if issue_hit:
        _prefer_newer_run(db, project, issue_hit, out)
    rest = [r for r in checked if r.id not in out]
    if rest:
        ev = check_refs(db, [r.id for r in rest])
        run_ids = {i for r in rest for t, i in ev.get(r.id, []) if t == "run"}
        changed = _runs_with_changed_data(db, project, run_ids)
        for r in rest:
            if any(t == "run" and i in changed for t, i in ev.get(r.id, [])):
                out[r.id] = REASON_DATA
        rest = [r for r in rest if r.id not in out]
        if rest and run_ids:
            facts = rerun_facts(db, project, run_ids)
            for r in rest:
                mine = [i for t, i in ev.get(r.id, []) if t == "run"]
                # only what came after the check: a person who checked the result again after
                # seeing the redo or the verdict keeps the evidence on purpose
                checked_at = _aware(r.checked_at)
                if any(
                    facts.verdicts.get(i, {}).get("verdict") == "differs"
                    and _after(facts.verdicts[i].get("at"), checked_at)
                    for i in mine
                ):
                    out[r.id] = REASON_NOT_REPRODUCED
                    continue
                for i in mine:
                    redo = facts.redos.get(i)
                    if (
                        redo is not None
                        and redo.id not in mine
                        and _after(redo.ended_at or redo.created_at, checked_at)
                    ):
                        out[r.id] = facts.newer_text(i)
                        break
    return out


def _after(ts: Any, checked_at: Any) -> bool:
    """True when `ts` is after the check (or one of the two times is unknown). Compared in
    whole seconds, as the project files keep them, so a vault rebuild gives the same answer;
    the same second counts as after (a re-check is never that fast)."""
    ts = _aware(ts)
    if ts is None or checked_at is None:
        return True
    try:
        return ts.replace(microsecond=0) >= checked_at.replace(microsecond=0)
    except (AttributeError, TypeError):
        return True


def _prefer_newer_run(
    db: Session, project: Project, rows: list[Finding], out: dict[str, str]
) -> None:
    """Item 9 acceptance flow: an issue on the evidence, then the issue is fixed and the run is
    redone. When no unresolved issue hits the result any more (only fixed ones) and an
    evidence run has a done redo made after the check, the reason names the redo ("newer run
    available: ...") instead of "data issue": that is what the person has to act on."""
    from cairn.links import OPEN_ISSUE_STATUSES, Ref, issue_impact

    still_open = {
        ref.id
        for ref, hits in issue_impact(
            db, project.id, OPEN_ISSUE_STATUSES, refs=[Ref("finding", r.id) for r in rows]
        ).items()
        if hits
    }
    rows = [r for r in rows if r.id not in still_open]
    if not rows:
        return
    ev = check_refs(db, [r.id for r in rows])
    run_ids = {i for r in rows for t, i in ev.get(r.id, []) if t == "run"}
    if not run_ids:
        return
    facts = rerun_facts(db, project, run_ids)
    for r in rows:
        mine = [i for t, i in ev.get(r.id, []) if t == "run"]
        checked_at = _aware(r.checked_at)
        for i in mine:
            redo = facts.redos.get(i)
            if redo is None or redo.id in mine:
                continue
            made = _aware(redo.created_at)
            if checked_at is None or made is None or made > checked_at:
                out[r.id] = facts.newer_text(i)
                break


def _aware(ts: Any) -> Any:
    if ts is None or getattr(ts, "tzinfo", None) is not None:
        return ts
    from datetime import UTC

    return ts.replace(tzinfo=UTC)


class RerunFacts:
    """Night build (item 9): for evidence runs, the newest done redo and the newest
    reproduction verdict (from the `run.reproduced` events)."""

    def __init__(self, db: Session, project: Project, run_ids: set[str]):
        from cairn import experiments as xp

        self.project = project
        self.redos: dict[str, Run] = xp.newest_done_redos(db, run_ids) if run_ids else {}
        self.verdicts: dict[str, dict[str, Any]] = {}
        self.runs: dict[str, Run] = {}
        if run_ids:
            for ev in db.scalars(
                select(Event)
                .where(
                    Event.project_id == project.id,
                    Event.entity_type == "run",
                    Event.entity_id.in_(run_ids),
                    Event.kind == "run.reproduced",
                )
                .order_by(Event.seq.desc())
            ):
                if ev.entity_id not in self.verdicts:
                    self.verdicts[ev.entity_id] = {
                        **(ev.payload or {}),
                        "actor_user_id": ev.actor_user_id,
                        "at": ev.ts,
                    }
            need = set(self.redos) | set(self.verdicts)
            if need:
                self.runs = {r.id: r for r in db.scalars(select(Run).where(Run.id.in_(need)))}
        self._models: dict[str, Any] | None = None

    def newer_text(self, run_id: str) -> str:
        from cairn import experiments as xp

        orig, redo = self.runs.get(run_id), self.redos.get(run_id)
        if orig is None or redo is None:
            return REASON_NEWER
        if self._models is None:
            self._models = xp._status_models(self.project)
        return xp.newer_run_text(self.project, orig, redo, self._models)[0]

    def reproduced_by(self, run_ids: Iterable[str]) -> list[str]:
        """The user ids of people (not the run's own person) whose reproduction matched."""
        out: list[str] = []
        for i in run_ids:
            v = self.verdicts.get(i)
            run = self.runs.get(i)
            if not v or v.get("verdict") != "reproduced" or not v.get("actor_user_id"):
                continue
            if run is not None and v["actor_user_id"] == run.created_by_user_id:
                continue
            if v["actor_user_id"] not in out:
                out.append(v["actor_user_id"])
        return out


def rerun_facts(db: Session, project: Project, run_ids: set[str]) -> RerunFacts:
    return RerunFacts(db, project, set(run_ids))


def _runs_with_changed_data(db: Session, project: Project, run_ids: set[str]) -> set[str]:
    """The runs (of `run_ids`) whose input data changed since they used it (Lane 1 pins)."""
    if not run_ids:
        return set()
    from types import SimpleNamespace

    from cairn.experiments import data_use_out, maybe_changed

    # plain columns (no Run rows with their creators), then a cheap first pass
    runs = [
        SimpleNamespace(id=rid, data_used=used)
        for rid, used in db.execute(select(Run.id, Run.data_used).where(Run.id.in_(run_ids)))
        if used
    ]
    uses = data_use_out(db, project, maybe_changed(db, project.id, runs))
    return {rid for rid, items in uses.items() if any(u.changed for u in items)}


def _from_finding(r: Finding, reason: str | None, names: dict[str, str]) -> TrustOut:
    if r.status == "retracted":
        return TrustOut(state="retracted", label="Retracted")
    uid = r.checked_by_user_id
    by = UserRef(id=uid, name=names.get(uid, "a teammate")) if uid else None
    if _is_checked(r):
        common = {
            "by": by,
            "at": r.checked_at,
            "note": r.check_note or "",
            "items": list(r.check_items or []),
            "pinned": bool(r.checked_sha),
        }
        if reason:
            return TrustOut(
                state="needs_check", label=f"Needs a new check: {reason}", reason=reason, **common
            )
        who = by.name if by else "a teammate"
        return TrustOut(state="checked", label=f"Checked by {who}", **common)
    if r.created_by_agent_id:
        return TrustOut(state="agent", label="Made by agent, not reviewed")
    return TrustOut(state="unchecked", label="Not checked")


def finding_trust_states(
    db: Session, project: Project, rows: list[Finding], recheck: set[str] | None = None
) -> dict[str, TrustOut]:
    """Result id -> its trust chip. Pass `recheck` (needs_recheck ids) when you have it."""
    reasons = stale_reasons(db, project, rows, recheck)
    names = _names(db, {r.checked_by_user_id for r in rows if r.checked_by_user_id})
    out = {r.id: _from_finding(r, reasons.get(r.id), names) for r in rows}
    # night build (item 9): "reproduced by Lena" in the chip of a checked result (no 2nd chip)
    good = [r for r in rows if out[r.id].state == "checked"]
    if good:
        ev = check_refs(db, [r.id for r in good])
        run_ids = {i for r in good for t, i in ev.get(r.id, []) if t == "run"}
        if run_ids:
            facts = rerun_facts(db, project, run_ids)
            for r in good:
                who = facts.reproduced_by([i for t, i in ev.get(r.id, []) if t == "run"])
                if who:
                    people = _names(db, set(who))
                    words = ", ".join(people.get(u, "a teammate") for u in who[:2])
                    out[r.id] = out[r.id].model_copy(
                        update={"label": f"{out[r.id].label} · reproduced by {words}"}
                    )
    return out


def run_trust_states(db: Session, project: Project, runs: list[Run]) -> dict[str, TrustOut]:
    """Run id -> its chip: the chip of the checked results that use the run as evidence (a valid
    check wins over a stale one); otherwise "Made by agent, not reviewed" or "Not checked"."""
    ids = [r.id for r in runs]
    cites: dict[str, list[str]] = defaultdict(list)
    if ids:
        for fid, rid in db.execute(
            select(Link.src_id, Link.dst_id).where(
                Link.src_type == "finding",
                Link.rel == "evidence",
                Link.dst_type == "run",
                Link.dst_id.in_(ids),
            )
        ):
            cites[rid].append(fid)
    fids = {f for v in cites.values() for f in v}
    results = (
        list(
            db.scalars(
                select(Finding).where(
                    Finding.project_id == project.id,
                    Finding.id.in_(fids),
                    Finding.checked_at.is_not(None),
                )
            )
        )
        if fids
        else []
    )
    states = finding_trust_states(db, project, results) if results else {}
    newest = sorted(results, key=lambda r: r.checked_at or r.created_at, reverse=True)
    changed = _runs_with_changed_data(db, project, {r.id for r in runs if r.data_used})
    out: dict[str, TrustOut] = {}
    for run in runs:
        mine = [r for r in newest if r.id in cites.get(run.id, [])]
        # an edit of the result's text does not touch the run: the check of the run holds
        good = [
            r
            for r in mine
            if states[r.id].state == "checked"
            or (states[r.id].state == "needs_check" and states[r.id].reason == REASON_EDITED)
        ]
        stale = [r for r in mine if r not in good and states[r.id].state == "needs_check"]
        if good:
            g = states[good[0].id]
            if g.state != "checked":
                who = g.by.name if g.by else "a teammate"
                g = g.model_copy(
                    update={"state": "checked", "label": f"Checked by {who}", "reason": None}
                )
            t = g.model_copy(update={"via": f"finding:{good[0].id}"})
        elif stale:
            t = states[stale[0].id].model_copy(update={"via": f"finding:{stale[0].id}"})
        elif run.created_by_agent_id:
            t = TrustOut(state="agent", label="Made by agent, not reviewed")
        else:
            t = TrustOut(state="unchecked", label="Not checked")
        if t.state == "checked" and run.id in changed:
            t = t.model_copy(
                update={
                    "state": "needs_check",
                    "label": f"Needs a new check: {REASON_DATA}",
                    "reason": REASON_DATA,
                }
            )
        out[run.id] = t
    return out


def trust_state(db: Session, project: Project, entity_type: str, row: Any) -> dict | None:
    """The chip of one result or run as a plain dict (None for other types). For MCP answers,
    Home and share views."""
    if entity_type == "finding":
        return finding_trust_states(db, project, [row])[row.id].model_dump(mode="json")
    if entity_type == "run":
        return run_trust_states(db, project, [row])[row.id].model_dump(mode="json")
    return None


def trust_for_refs(db: Session, project: Project, refs: Iterable[str]) -> dict[str, dict]:
    """{"finding:<id>" | "run:<id>": chip} for the refs that are results or runs of the project
    ("result:<id>" works too). Unknown refs are left out."""
    want: dict[str, set[str]] = defaultdict(set)
    for ref in refs:
        t, _, i = str(ref).partition(":")
        t = "finding" if t == "result" else t
        if t in ("finding", "run") and i:
            want[t].add(i)
    out: dict[str, dict] = {}
    if ids := want.get("finding"):
        rows = list(
            db.scalars(select(Finding).where(Finding.project_id == project.id, Finding.id.in_(ids)))
        )
        for k, v in finding_trust_states(db, project, rows).items():
            out[f"finding:{k}"] = v.model_dump(mode="json")
    if ids := want.get("run"):
        rows = list(db.scalars(select(Run).where(Run.project_id == project.id, Run.id.in_(ids))))
        for k, v in run_trust_states(db, project, rows).items():
            out[f"run:{k}"] = v.model_dump(mode="json")
    return out


# --------------------------------------------------------------------------- numbers


_NUMBER = re.compile(r"(?<![\w.])([-+]?\d+(?:,\d{3})*(?:\.\d+)?)(\s*%)?(?![\w])")


def _metric_values(metrics: Any, prefix: str = "") -> list[tuple[str, float]]:
    out: list[tuple[str, float]] = []
    if isinstance(metrics, dict):
        for k, v in metrics.items():
            out += _metric_values(v, f"{prefix}{k}" if not prefix else f"{prefix}.{k}")
    elif isinstance(metrics, (int, float)) and not isinstance(metrics, bool):
        if math.isfinite(float(metrics)):
            out.append((prefix or "value", float(metrics)))
    return out


def _words(text: str) -> set[str]:
    return {w for w in re.split(r"[^a-z0-9]+", text.lower()) if len(w) >= 2}


def _fmt(v: float) -> str:
    return f"{v:.6g}"


_RELATIVE_SIGNS = ("±", "+", "Δ", "+/-")
_RELATIVE_WORDS = (["by"], ["within"])


def number_checks(claim: str, runs: list[Run]) -> list[NumberCheck]:
    """Numbers with a decimal point in the claim, compared with the metrics of the runs.
    A metric whose name is in the claim is compared first; else the closest value. A value
    matches when it rounds to the claim's number (0.181 matches 0.1812). Whole numbers and
    percentages are relative changes or counts: they are not compared."""
    metrics = [(run, name, v) for run in runs for name, v in _metric_values(run.metrics or {})]
    claim_words = _words(claim)
    out: list[NumberCheck] = []
    for m in _NUMBER.finditer(claim or ""):
        text, pct = m.group(1), m.group(2)
        if pct or "." not in text:
            continue
        before = (claim or "")[: m.start(1)].rstrip()
        if before.endswith(_RELATIVE_SIGNS) or before.lower().split()[-1:] in _RELATIVE_WORDS:
            continue  # "by 0.04", "within 0.005", "± 0.003": a change or a spread, not a value
        n = float(text.replace(",", ""))
        places = len(text.split(".", 1)[1])
        if not metrics:
            out.append(
                NumberCheck(
                    claim=text, verdict="not_found", text=f"claim {text}: no run metrics to compare"
                )
            )
            continue

        def same(v: float, n: float = n, places: int = places) -> bool:
            return abs(v - n) <= 10 ** (-places) / 2 + 1e-9

        exact = [x for x in metrics if same(x[2])]
        named = [x for x in metrics if _words(x[1].replace("_", " ")) & claim_words]
        pick = None
        if exact:
            pick = next((x for x in exact if x in named), exact[0])
        else:
            # a metric named in the claim counts only when its value is of the same size (a
            # claim number far from every logged value is likely not that metric)
            near_named = [x for x in named if abs(x[2] - n) <= max(abs(n) * 0.5, 1e-9)]
            pool = near_named or [x for x in metrics if abs(x[2] - n) <= max(abs(n) * 0.2, 1e-9)]
            if pool:
                pick = min(pool, key=lambda x: abs(x[2] - n))
        if pick is None:
            out.append(
                NumberCheck(
                    claim=text,
                    verdict="not_found",
                    text=f"claim {text}: no run logged a value like it",
                )
            )
            continue
        run, name, v = pick
        verdict = "match" if same(v) else "mismatch"
        out.append(
            NumberCheck(
                claim=text,
                verdict=verdict,
                metric=name,
                logged=v,
                run=f"run:{run.id}",
                run_title=run.name,
                text=f"claim {text} / {run.name} logged {name} {_fmt(v)}: {verdict}",
            )
        )
    return out


# --------------------------------------------------------------------------- check card


def check_item_hints(runs: list[Run], datasets: list[Any]) -> list[CheckItemOut]:
    commits = [(r.name, (r.code or {}).get("commit") or "") for r in runs]
    with_commit = [f"{n} ({c[:7]})" for n, c in commits if c]
    without = [n for n, c in commits if not c]
    hints = {
        "data_version": (
            "Data: " + ", ".join(f"{d.name} {d.version}".strip() for d in datasets)
            if datasets
            else ""
        ),
        "commit": (
            ("Commit: " + ", ".join(with_commit) if with_commit else "")
            + ("; no commit: " + ", ".join(without) if without else "")
        ).strip("; "),
    }
    return [CheckItemOut(key=k, label=label, hint=hints.get(k, "")) for k, label in CHECK_ITEMS]


def last_check_snapshot(db: Session, project: Project, f: Finding) -> dict | None:
    ev = db.scalar(
        select(Event)
        .where(
            Event.project_id == project.id,
            Event.entity_type == "finding",
            Event.entity_id == f.id,
            Event.kind == "finding.checked",
        )
        .order_by(Event.seq.desc())
        .limit(1)
    )
    pin_ = (ev.payload or {}).get("pin") if ev is not None else None
    return pin_ if isinstance(pin_, dict) else None


def since_check(db: Session, project: Project, f: Finding, path: str | None) -> SinceCheckOut:
    """What changed since the check, against the snapshot the check kept."""
    snap = last_check_snapshot(db, project, f)
    if not f.checked_sha or snap is None:
        return SinceCheckOut(pinned=False, file=path, commit=f.checked_commit)
    now = content_parts(f)
    changes: list[FieldChange] = []
    labels = {"title": "Claim", "outcome": "Outcome", "body": "Interpretation and limits"}
    for k in ("title", "outcome", "body"):
        if snap.get(k, "") != now[k]:
            changes.append(FieldChange(field=k, label=labels[k], before=snap.get(k), after=now[k]))
    refs = check_refs(db, [f.id]).get(f.id, [])
    fps = fingerprints(db, refs)
    # tests links (to ideas or questions) are not evidence of the check (old snapshots had them)
    before_ev: dict = {
        k: v
        for k, v in (snap.get("evidence") or {}).items()
        if str(k).partition(":")[0] not in _TESTED_TYPES
    }
    now_keys = {f"{t}:{i}" for t, i in refs}
    for k in sorted(now_keys - set(before_ev)):
        changes.append(FieldChange(field="evidence", label="Evidence added", after=k))
    for k in sorted(set(before_ev) - now_keys):
        changes.append(FieldChange(field="evidence", label="Evidence removed", before=k))
    for t, i in refs:
        key = f"{t}:{i}"
        if key not in before_ev:
            continue
        old = before_ev[key] or {}
        new = fps.get((t, i), {})
        for field in sorted(set(old) | set(new)):
            if old.get(field) != new.get(field):
                changes.append(
                    FieldChange(
                        field=f"{key}.{field}",
                        label=f"{key} {field}",
                        before=old.get(field),
                        after=new.get(field),
                    )
                )
    return SinceCheckOut(pinned=True, changes=changes, file=path, commit=f.checked_commit)


# --------------------------------------------------------------------------- briefing


def briefing_trust(
    db: Session, project: Project, user_id: str | None, agent_id: str | None, limit: int = 5
) -> dict[str, Any]:
    """What `briefing` tells an agent about trust (Lane 5 adds it to the answer):
    - needs_new_check: results of its person (made by them or checked by them) whose check does
      not hold any more, with the reason;
    - not_reviewed: how many results this agent made that no person checked yet;
    - papers_not_found: papers this agent added that the lookup did not find."""
    from sqlalchemy import or_

    from cairn.api.papers import paper_lookup_states
    from cairn.models.lit import Paper

    mine = [Finding.checked_by_user_id == user_id] if user_id else []
    if user_id:
        mine.append(Finding.created_by_user_id == user_id)
    rows = (
        list(
            db.scalars(
                select(Finding)
                .where(
                    Finding.project_id == project.id,
                    Finding.checked_at.is_not(None),
                    or_(*mine),
                )
                .order_by(Finding.checked_at.desc())
                .limit(50)
            )
        )
        if mine
        else []
    )
    states = finding_trust_states(db, project, rows)
    stale = [
        {"ref": f"result:{r.id}", "title": r.title, "reason": states[r.id].reason}
        for r in rows
        if states[r.id].state == "needs_check"
    ][:limit]
    not_reviewed = 0
    papers: list[dict[str, str]] = []
    if agent_id:
        made = list(
            db.scalars(
                select(Finding).where(
                    Finding.project_id == project.id,
                    Finding.created_by_agent_id == agent_id,
                    Finding.checked_at.is_(None),
                    Finding.status != "retracted",
                )
            )
        )
        not_reviewed = len(made)
        mine_papers = list(
            db.scalars(
                select(Paper).where(
                    Paper.project_id == project.id, Paper.created_by_agent_id == agent_id
                )
            )
        )
        found = paper_lookup_states(db, project.id, [p.id for p in mine_papers])
        papers = [
            {"ref": f"paper:{p.id}", "title": p.title, "state": "Not found: a person must confirm"}
            for p in mine_papers
            if found.get(p.id) == "not_found"
        ][:limit]
    return {"needs_new_check": stale, "not_reviewed": not_reviewed, "papers_not_found": papers}
