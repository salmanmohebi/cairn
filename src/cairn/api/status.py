"""Module P (SPEC-V2 P): the Status page ("the current situation") and presentations.

Routes (prefix /api/projects/{slug}):
  GET  /status                     data now, models (best run per group), results, decisions in
                                   force, open questions, next steps, paper status
  POST /status/pins                {ref, pinned}: pin an item to the status (or unpin it)
  GET  /presentations              the decks (presentations/<slug>.md)
  POST /presentations              {title, source: "status"|"refs"|"empty", refs}: make a draft
                                   deck ("empty": the title slide only)
  POST /presentations/slides       {deck, ref | markdown}: add a slide at the end of a deck
  POST /presentations/refresh      {deck, dry_run, take}: refresh the data blocks from the data

Curation lives in the project folder as `status.md` (a free Markdown file, easy to edit): front
matter lists of pinned items per section (`data`, `models`, `results`, `decisions`) and the
metric used to rank runs (`metric`, `metric_goal: min|max`). The body may hold text per section
(`## Data now` ...). When nothing is pinned, the page picks items automatically.

Decks are Marp-compatible Markdown files (`marp: true`, `---` between slides). Machine markers
are hidden link-reference lines `[//]: # (cairn:ref run:<id>)`, never HTML comments (Marp turns
those into speaker notes). Decks and status.md are written through the Files API
(`files.put_raw`): editors only, with an event and a git commit like any file edit.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn import entities
from cairn.auth import Actor, current_actor
from cairn.db import get_db
from cairn.models import (
    Attachment,
    Dataset,
    Decision,
    Finding,
    Issue,
    Link,
    Project,
    Run,
    Submission,
    Task,
    Thread,
)
from cairn.permissions import PROJECT_WIDE, require_project_role, visibility_for
from cairn.vault import engine
from cairn.vault.fmt import parse_file, slugify
from cairn.vault.serializers_v1 import attachment_file

router = APIRouter(tags=["status"])

STATUS_PATH = "status.md"
DECKS_DIR = "presentations"
PIN_SECTIONS: dict[str, str] = {
    "dataset": "data",
    "run": "models",
    "finding": "results",
    "decision": "decisions",
}
_MAX_HINTS = ("acc", "f1", "auc", "r2", "precision", "recall", "iou", "score", "ssim", "psnr")
OPEN_TASKS = ("todo", "doing", "review")
OPEN_ISSUES = ("open", "confirmed")
CLOSED_PAPERS = ("rejected", "withdrawn", "published")


# --------------------------------------------------------------------------- schemas


class StatusItem(BaseModel):
    type: str
    id: str
    title: str
    url: str
    status: str | None = None
    number: int | None = None
    stage: str | None = None
    pinned: bool = False
    line: str = ""  # one short line: what it is
    extra: dict[str, Any] = {}


class StatusSection(BaseModel):
    items: list[StatusItem] = []
    pinned: bool = False  # the items were picked by hand (status.md)
    hidden: int = 0  # items behind "show old" / "show drafts" / "show failed"
    text: str = ""  # the section text from status.md


class ModelGroup(BaseModel):
    group: str
    best: StatusItem | None = None
    baseline: StatusItem | None = None
    metrics: list[dict[str, Any]] = []  # [{name, best, baseline}]
    runs: int = 0


class ModelsSection(BaseModel):
    metric: str | None = None
    goal: str = "min"
    groups: list[ModelGroup] = []
    pinned: list[StatusItem] = []
    hidden: int = 0
    text: str = ""


class StatusOut(BaseModel):
    project: str
    goal: str = ""
    data: StatusSection
    models: ModelsSection
    results: StatusSection
    decisions: StatusSection
    questions: StatusSection
    next_steps: StatusSection
    papers: StatusSection
    file: str = STATUS_PATH
    can_edit: bool = False


class PinIn(BaseModel):
    ref: str = Field(min_length=3, max_length=300, description='"run:<id>" or a wikilink')
    pinned: bool = True


class DeckIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    source: str = Field("status", pattern="^(status|refs|empty)$")
    refs: list[str] = Field(default_factory=list, max_length=100)


class SlideIn(BaseModel):
    deck: str = Field(min_length=1, max_length=300, description="deck path or slug")
    ref: str | None = Field(None, max_length=300)
    markdown: str | None = Field(None, max_length=50_000)


class DeckOut(BaseModel):
    path: str
    title: str
    slides: int
    url: str


# --------------------------------------------------------------------------- status.md


def _status_file(project: Project) -> tuple[dict[str, Any], str, str | None]:
    """(front matter, body, raw text or None) of status.md."""
    full = engine.project_dir(project.slug) / STATUS_PATH
    if not full.is_file():
        return {}, "", None
    text = full.read_text("utf-8", errors="replace")
    try:
        fm, body = parse_file(text)
    except ValueError:
        return {}, "", text
    return fm, body, text


_SECTION_HEADS = {
    "data": "Data now",
    "models": "Models",
    "results": "Results",
    "decisions": "Decisions in force",
    "questions": "Open questions",
    "next_steps": "Next steps",
    "papers": "Paper status",
}


def _section_texts(body: str) -> dict[str, str]:
    out: dict[str, str] = {}
    names = {v.lower(): k for k, v in _SECTION_HEADS.items()}
    parts = re.split(r"(?m)^## +(.+?)\s*$", body or "")
    for i in range(1, len(parts) - 1, 2):
        key = names.get(parts[i].strip().lower())
        if key:
            out[key] = parts[i + 1].strip()
    return out


def _pinned_refs(db: Session, project: Project, fm: dict[str, Any], key: str) -> list[tuple]:
    from cairn.vault import context as vctx

    raw = fm.get(key) or []
    if not isinstance(raw, list):
        raw = [raw]
    out = []
    for v in raw:
        if isinstance(v, list):  # [[x]] read as a nested YAML list
            v = f"[[{v[0][0] if v and isinstance(v[0], list) else v[0]}]]" if v else ""
        ref = vctx.parse_ref(db, project.id, str(v)) if v else None
        if ref is None and isinstance(v, str) and ":" in v and not v.startswith("[["):
            t, _, k = v.partition(":")
            row = entities.get_entity(db, project.id, t.strip(), k.strip())
            ref = (t.strip(), row.id) if row is not None else None
        if ref is not None and ref not in out:
            out.append(ref)
    return out


# --------------------------------------------------------------------------- building


def _first_line(text: str | None, n: int = 160) -> str:
    for line in (text or "").splitlines():
        line = line.strip().lstrip("#").strip()
        if line and not line.startswith(("[//]", "<!--", "|", "```")):
            return line if len(line) <= n else line[: n - 1].rstrip() + "…"
    return ""


def _item(db: Session, project: Project, t: str, row: Any, **kw: Any) -> StatusItem:
    info = entities.info_for(db, project.slug, t, row)
    return StatusItem(**info.as_dict(), **kw)


def _num(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int | float):
        return float(v)
    try:
        return float(str(v))
    except (TypeError, ValueError):
        return None


def _flat_metrics(run: Run) -> dict[str, float]:
    out: dict[str, float] = {}
    for k, v in (run.metrics or {}).items():
        if isinstance(v, dict):
            for k2, v2 in v.items():
                n = _num(v2)
                if n is not None:
                    out[f"{k}.{k2}"] = n
        else:
            n = _num(v)
            if n is not None:
                out[str(k)] = n
    return out


def goal_for(metric: str, explicit: Any = None) -> str:
    if str(explicit or "").lower() in ("min", "max"):
        return str(explicit).lower()
    m = metric.lower()
    return "max" if any(h in m for h in _MAX_HINTS) else "min"


def _pick_metric(runs: list[Run]) -> str | None:
    counts: dict[str, int] = {}
    for r in runs:
        for k in _flat_metrics(r):
            counts[k] = counts.get(k, 0) + 1
    if not counts:
        return None
    return sorted(counts, key=lambda k: (-counts[k], k))[0]


def build_status(
    db: Session,
    project: Project,
    actor: Actor,
    *,
    old: bool = False,
    drafts: bool = False,
    failed: bool = False,
    metric: str | None = None,
) -> StatusOut:
    vis = visibility_for(db, project, actor)
    fm, body, _raw = _status_file(project)
    texts = _section_texts(body)
    pid = project.id

    def visible(t: str, row: Any) -> bool:
        return bool(vis.allows(t, row.id))

    def pinned(key: str, t: str) -> list[StatusItem]:
        out = []
        for rt, rid in _pinned_refs(db, project, fm, key):
            if rt != t:
                continue
            row = entities.get_entity(db, pid, rt, rid)
            if row is not None and visible(rt, row):
                out.append(_item(db, project, rt, row, pinned=True, line=_line(rt, row)))
        return out

    # Data now
    data = StatusSection(text=texts.get("data", ""))
    pins = pinned("data", "dataset")
    if pins:
        data.items, data.pinned = pins, True
    else:
        rows = [
            d
            for d in db.scalars(select(Dataset).where(Dataset.project_id == pid))
            if visible("dataset", d)
        ]
        active = [d for d in rows if d.status == "active" or old]
        data.hidden = len(rows) - len(active)
        open_issues = _open_issue_count(db, pid, "dataset")
        data.items = [
            _item(
                db,
                project,
                "dataset",
                d,
                line=_line("dataset", d),
                extra={"open_issues": open_issues.get(d.id, 0)},
            )
            for d in sorted(active, key=lambda d: d.name.lower())
        ]

    # Models
    runs_all = [
        r for r in db.scalars(select(Run).where(Run.project_id == pid)) if visible("run", r)
    ]
    runs = [r for r in runs_all if failed or r.status not in ("failed", "discarded")]
    chosen = metric or (str(fm["metric"]) if fm.get("metric") else None) or _pick_metric(runs)
    goal = goal_for(chosen or "", fm.get("metric_goal"))
    models = ModelsSection(
        metric=chosen,
        goal=goal,
        hidden=len(runs_all) - len(runs),
        text=texts.get("models", ""),
        pinned=pinned("models", "run"),
    )
    groups: dict[str, list[Run]] = {}
    for r in runs:
        groups.setdefault(r.group or "", []).append(r)
    for name in sorted(groups, key=lambda g: (g == "", g.lower())):
        rs = sorted(groups[name], key=lambda r: (r.created_at, r.id))
        scored = [(r, _flat_metrics(r).get(chosen or "")) for r in rs]
        scored = [(r, v) for r, v in scored if v is not None]
        best = None
        if scored:
            best = (min if goal == "min" else max)(scored, key=lambda rv: rv[1])[0]
        base = next((r for r in rs if "baseline" in (r.name or "").lower()), None) or rs[0]
        if best is not None and base.id == best.id:
            base = None
        table = []
        if best is not None:
            bm, am = _flat_metrics(best), _flat_metrics(base) if base is not None else {}
            for k in sorted(bm)[:8]:
                table.append({"name": k, "best": bm[k], "baseline": am.get(k)})
        models.groups.append(
            ModelGroup(
                group=name or "(no group)",
                best=_item(db, project, "run", best, line=_line("run", best)) if best else None,
                baseline=_item(db, project, "run", base, line=_line("run", base))
                if base is not None
                else None,
                metrics=table,
                runs=len(rs),
            )
        )

    # Results
    results = StatusSection(text=texts.get("results", ""))
    pins = pinned("results", "finding")
    if pins:
        results.items, results.pinned = pins, True
    else:
        rows = [
            f
            for f in db.scalars(select(Finding).where(Finding.project_id == pid))
            if visible("finding", f)
        ]
        shown = [
            f
            for f in rows
            if f.status in ("checked", "published") or (drafts and f.status == "draft")
        ]
        results.hidden = len([f for f in rows if f.status == "draft"]) if not drafts else 0
        results.items = [
            _item(
                db, project, "finding", f, line=_first_line(f.body), extra=_figure(db, project, f)
            )
            for f in sorted(shown, key=lambda f: f.created_at, reverse=True)
        ]

    # Decisions in force
    decisions = StatusSection(text=texts.get("decisions", ""))
    pins = pinned("decisions", "decision")
    if pins:
        decisions.items, decisions.pinned = pins, True
    else:
        rows = db.scalars(
            select(Decision)
            .where(Decision.project_id == pid, Decision.status == "accepted")
            .order_by(Decision.number.desc())
        )
        decisions.items = [
            _item(db, project, "decision", d, line=_first_line(d.decision))
            for d in rows
            if d.superseded_by_id is None and visible("decision", d)
        ]

    # Open questions: open discussions and open issues
    questions = StatusSection(text=texts.get("questions", ""))
    for t in db.scalars(
        select(Thread)
        .where(Thread.project_id == pid, Thread.status == "open")
        .order_by(Thread.last_activity_at.desc())
        .limit(20)
    ):
        # a pinned or announcement thread ("Welcome! How we work") is not a question
        if t.pinned or t.category == "announcement":
            continue
        if visible("thread", t):
            questions.items.append(_item(db, project, "thread", t))
    for i in db.scalars(
        select(Issue)
        .where(Issue.project_id == pid, Issue.status.in_(OPEN_ISSUES))
        .order_by(Issue.number.desc())
        .limit(20)
    ):
        if visible("issue", i):
            questions.items.append(_item(db, project, "issue", i, extra={"severity": i.severity}))

    # Next steps: open tasks, doing first, then by priority and due date
    prio = {"urgent": 0, "high": 1, "normal": 2, "low": 3}
    state = {"doing": 0, "review": 1, "todo": 2}
    tasks = [
        t
        for t in db.scalars(select(Task).where(Task.project_id == pid, Task.status.in_(OPEN_TASKS)))
        if visible("task", t)
    ]
    tasks.sort(
        key=lambda t: (
            state.get(t.status, 9),
            prio.get(t.priority, 2),
            t.due_date or date.max,
            t.number,
        )
    )
    next_steps = StatusSection(
        text=texts.get("next_steps", ""),
        items=[
            _item(
                db,
                project,
                "task",
                t,
                extra={"due": t.due_date.isoformat() if t.due_date else None},
            )
            for t in tasks[:10]
        ],
        hidden=max(0, len(tasks) - 10),
    )

    # Paper status
    papers = StatusSection(text=texts.get("papers", ""))
    for s in db.scalars(select(Submission).where(Submission.project_id == pid)):
        if s.status in CLOSED_PAPERS or not visible("submission", s):
            continue
        papers.items.append(
            _item(
                db,
                project,
                "submission",
                s,
                line=" · ".join(x for x in (s.venue, s.status.replace("_", " ")) if x),
                extra={"deadline": s.deadline.isoformat() if s.deadline else None},
            )
        )

    return StatusOut(
        project=project.slug,
        goal=_first_line(project.description) or _first_line(project.start_here),
        data=data,
        models=models,
        results=results,
        decisions=decisions,
        questions=questions,
        next_steps=next_steps,
        papers=papers,
    )


def _line(t: str, row: Any) -> str:
    if row is None:
        return ""
    if t == "dataset":
        card = row.card if isinstance(row.card, dict) else {}
        tc = card.get("temporal_coverage")
        when = ""
        if isinstance(tc, dict):
            if tc.get("start") or tc.get("end"):
                when = f"{tc.get('start') or '…'} to {tc.get('end') or '…'}"
            else:
                when = _plain(tc.get("description"))
        bits = [
            _plain(card.get("summary")) or _first_line(row.description, 100),
            _plain(card.get("resolution")),
            when or _plain(card.get("coverage") or card.get("time_range")),
            _place(card.get("spatial_coverage")),
        ]
        return " · ".join(b for b in bits if b)
    if t == "run":
        return _first_line(row.intent, 120) or (row.model_summary or "")[:120]
    if t == "finding":
        return _first_line(row.body)
    if t == "decision":
        return _first_line(row.decision)
    return ""


def _place(v: Any) -> str:
    """Spatial coverage as words ("Alps"), never raw numbers such as a bounding box."""
    if isinstance(v, dict):
        for key in ("description", "region", "name", "area", "label"):
            if isinstance(v.get(key), str) and v[key].strip():
                return _first_line(v[key], 100)
        return ""
    if isinstance(v, list):
        return ""  # a bounding box or a list of numbers
    return _plain(v)


def _plain(v: Any) -> str:
    """A card value as short text: dicts like {spatial: 1 km, temporal: daily} become "1 km, daily"."""
    if isinstance(v, dict):
        v = ", ".join(_plain(x) for x in v.values() if x not in (None, "", [], {}))
    elif isinstance(v, list):
        v = ", ".join(_plain(x) for x in v if x not in (None, "", [], {}))
    return _first_line(str(v), 100) if v not in (None, "") else ""


def _open_issue_count(db: Session, pid: str, dst_type: str) -> dict[str, int]:
    """{dataset id: number of open issues that affect it}."""
    out: dict[str, int] = {}
    rows = db.execute(
        select(Link.dst_id)
        .join(Issue, Issue.id == Link.src_id)
        .where(
            Link.project_id == pid,
            Link.src_type == "issue",
            Link.rel == "affects",
            Link.dst_type == dst_type,
            Issue.status.in_(OPEN_ISSUES),
        )
    )
    for (dst,) in rows:
        out[dst] = out.get(dst, 0) + 1
    return out


def _figure(db: Session, project: Project, f: Finding) -> dict[str, Any]:
    a = db.scalar(
        select(Attachment)
        .where(
            Attachment.project_id == project.id,
            Attachment.target_type == "finding",
            Attachment.target_id == f.id,
            Attachment.content_type.like("image/%"),
        )
        .order_by(Attachment.created_at)
        .limit(1)
    )
    if a is None:
        return {}
    return {
        "figure": {
            "id": a.id,
            "caption": a.caption or a.filename,
            "url": f"/api/projects/{project.slug}/attachments/{a.id}/download",
            # the path in the project folder, relative to presentations/ (works in Obsidian
            # and Marp CLI too; the app maps it to the download URL)
            "file": "../" + attachment_file(a),
        }
    }


# --------------------------------------------------------------------------- writing files


def _save(db: Session, project: Project, actor: Actor, path: str, text: str) -> Any:
    from cairn.api.files import RawIn, put_raw
    from cairn.vault.fmt import sha256_bytes

    full = engine.project_dir(project.slug) / path
    base = sha256_bytes(full.read_bytes()) if full.is_file() else None
    return put_raw(project.slug, RawIn(path=path, content=text, base_sha=base), actor, db)


def set_pin(db: Session, project: Project, actor: Actor, ref: str, on: bool) -> StatusOut:
    from cairn.vault import context as vctx
    from cairn.vault.fmt import dump_yaml, merge_front_matter, split_front_matter

    hit = vctx.parse_ref(db, project.id, ref)
    if hit is None and ":" in ref:
        t, _, k = ref.partition(":")
        row = entities.get_entity(db, project.id, t.strip(), k.strip())
        hit = (t.strip(), row.id) if row is not None else None
    if hit is None:
        raise HTTPException(404, "This item was not found.")
    section = PIN_SECTIONS.get(hit[0])
    if section is None:
        raise HTTPException(422, "Only datasets, runs, results and decisions can be pinned.")
    fm, body, raw = _status_file(project)
    current = _pinned_refs(db, project, fm, section)
    if on and hit not in current:
        current.append(hit)
    if not on:
        current = [r for r in current if r != hit]
    links = [vctx.ref_link(db, project.id, t, i) for t, i in current]
    new = dict(fm)
    new.setdefault("title", "Status")
    if links:
        new[section] = links
    else:
        new.pop(section, None)
    if raw is not None:
        fm_text, old_body, _ = split_front_matter(raw)
        yaml = (
            merge_front_matter(fm_text or "", new, {section})
            if fm_text is not None
            else dump_yaml(new)
        )
        text = "---\n" + yaml + "---\n" + ("\n" + old_body + "\n" if old_body else "")
    else:
        text = (
            "---\n"
            + dump_yaml(new)
            + "---\n\nThe current situation of the project. Pin items in the app, or list them "
            "above. Text under a heading (## Data now, ## Models, ## Results, ...) shows in that "
            "section.\n"
        )
    _save(db, project, actor, STATUS_PATH, text)
    return build_status(db, project, actor)


def _deck_path(project: Project, key: str) -> str:
    key = key.strip().strip("/")
    if not key.startswith(f"{DECKS_DIR}/"):
        key = f"{DECKS_DIR}/{key}"
    if not key.endswith(".md"):
        key += ".md"
    if ".." in key.split("/"):
        raise HTTPException(400, "Use a deck name such as presentations/group-meeting.md.")
    return key


def count_slides(text: str) -> int:
    try:
        _fm, body = parse_file(text)
    except ValueError:
        body = text
    body = re.sub(r"(?ms)^```.*?^```", "", body)
    return len([s for s in re.split(r"(?m)^---\s*$", body) if s.strip()])


def slide_for(
    db: Session, project: Project, actor: Actor, ref: str, *, blocks: bool = True
) -> str:
    """One Marp slide (no separator) for an item: its title, main text, figure and numbers.
    With `blocks`, the generated part is a data block (see refresh_deck)."""
    from cairn.vault import context as vctx

    hit = vctx.parse_ref(db, project.id, ref)
    if hit is None and ":" in ref:
        t, _, k = ref.partition(":")
        row = entities.get_entity(db, project.id, t.strip(), k.strip())
        hit = (t.strip(), row.id) if row is not None else None
    if hit is None:
        raise HTTPException(404, "This item was not found.")
    t, rid = hit
    row = entities.get_entity(db, project.id, t, rid)
    vis = visibility_for(db, project, actor)
    if row is None or not vis.allows(t, row.id):
        raise HTTPException(404, "This item was not found.")
    title = entities.entity_title(t, row)
    head = [f"[//]: # (cairn:ref {t}:{row.id})", "", f"## {title}", ""]
    lines: list[str] = []
    if t == "finding":
        if row.body:
            lines += [_first_line(row.body, 300), ""]
        fig = _figure(db, project, row).get("figure")
        if fig:
            lines += [f"![w:700]({fig.get('file') or fig['url']})", ""]
        ev = db.scalars(
            select(Link).where(
                Link.project_id == project.id,
                Link.src_type == "finding",
                Link.src_id == row.id,
                Link.rel == "evidence",
            )
        )
        refs = [(x.dst_type, x.dst_id) for x in ev]
        if refs:
            infos = entities.resolve_many(db, project, refs)
            names = [infos[r].title for r in refs if r in infos and vis.allows(*r)]
            if names:
                lines += ["Evidence: " + ", ".join(names), ""]
    elif t == "run":
        m = _flat_metrics(row)
        if m:
            lines += ["| Metric | Value |", "|---|---|"]
            lines += [f"| {k} | {v:g} |" for k, v in sorted(m.items())[:10]]
            lines.append("")
        if row.intent:
            lines += [_first_line(row.intent, 300), ""]
    else:
        text = ""
        for attr in ("summary", "decision", "description", "body", "why", "prompt"):
            v = getattr(row, attr, None)
            if isinstance(v, str) and v.strip():
                text = _first_line(v, 300)
                break
        if text:
            lines += [text, ""]
    body = "\n".join(lines).strip("\n")
    if blocks and body:
        body = data_block(f"item:{t}:{row.id}", body)
    return "\n".join(head) + "\n" + (body + "\n" if body else "")


# --------------------------------------------------------------------------- data blocks
#
# Generated numbers and lists live in data blocks (SPEC-V2 P.2):
#   [//]: # (cairn:data models sha:1a2b3c4d5e6f)
#   | Group | Best run | ... |
#   [//]: # (cairn:end)
# The sha is of the text Cairn wrote. "Refresh from data" replaces a block only when its text
# still has that sha (nobody edited it); an edited block is kept unless the person picks "take
# new". Text outside blocks, notes and the slide order are never touched.

DATA_BLOCK = re.compile(
    r"(?m)^\[//\]: # \(cairn:data (?P<key>[^\s)]+) sha:(?P<sha>[0-9a-f]{6,64})\)[ \t]*\n"
    r"(?P<body>(?:.*\n)*?)"
    r"\[//\]: # \(cairn:end\)[ \t]*$"
)
NEXT_STEPS_ON_A_SLIDE = 5


def _block_sha(body: str) -> str:
    import hashlib

    return hashlib.sha256(body.strip("\n").encode("utf-8")).hexdigest()[:12]


def data_block(key: str, body: str) -> str:
    body = body.strip("\n")
    return f"[//]: # (cairn:data {key} sha:{_block_sha(body)})\n{body}\n[//]: # (cairn:end)"


def _status_block(st: StatusOut, key: str) -> str | None:
    """The generated text of one status block (None = nothing to show now)."""
    if key == "data":
        if not st.data.items:
            return None
        return "\n".join(
            f"- **{i.title}**" + (f" — {i.line}" if i.line else "") for i in st.data.items[:8]
        )
    if key == "models":
        groups = [g for g in st.models.groups if g.best is not None]
        if not groups:
            return None
        m = st.models.metric or "metric"
        rows = [f"| Group | Best run | {m} | Baseline | {m} |", "|---|---|---|---|---|"]
        for g in groups[:8]:
            best = next((x["best"] for x in g.metrics if x["name"] == m), None)
            base = next((x["baseline"] for x in g.metrics if x["name"] == m), None)
            rows.append(
                f"| {g.group} | {g.best.title if g.best else ''} | "
                f"{'' if best is None else f'{best:g}'} | "
                f"{g.baseline.title if g.baseline else ''} | "
                f"{'' if base is None else f'{base:g}'} |"
            )
        return "\n".join(rows)
    if key == "decisions":
        return "\n".join(f"- {i.title}" for i in st.decisions.items[:8]) or None
    if key == "questions":
        return "\n".join(f"- {i.title}" for i in st.questions.items[:8]) or None
    if key == "next":
        items = st.next_steps.items[:NEXT_STEPS_ON_A_SLIDE]
        if not items:
            return None
        more = len(st.next_steps.items) + st.next_steps.hidden - len(items)
        tail = [f"- … and {more} more on the Tasks page"] if more > 0 else []
        return "\n".join([f"- {i.title}" for i in items] + tail)
    return None


def _item_block(db: Session, project: Project, actor: Actor, key: str) -> str | None:
    """The generated body of an item slide (key "item:<type>:<id>")."""
    ref = key.removeprefix("item:")
    try:
        slide = slide_for(db, project, actor, ref, blocks=False)
    except HTTPException:
        return None
    parts = slide.split("\n\n", 2)  # marker line, "## title", body
    return parts[2].strip("\n") if len(parts) > 2 else ""


class RefreshIn(BaseModel):
    deck: str = Field(min_length=1, max_length=300, description="deck path or slug")
    dry_run: bool = True  # only show what would change
    take: list[str] = Field(default_factory=list, max_length=200)  # edited blocks: take new


class BlockChange(BaseModel):
    key: str
    # same: no change; update: new data, the block was not edited; edited: the person changed
    # the block (kept unless in `take`); take: edited, but the new data was taken; gone: the
    # item or section has no data now (the block is kept)
    status: str
    old: str
    new: str | None = None


class RefreshOut(BaseModel):
    path: str
    blocks: list[BlockChange]
    diff: str  # unified diff of the file (what a refresh writes)
    written: bool


def refresh_deck(
    db: Session, project: Project, actor: Actor, deck: str, *, dry_run: bool, take: list[str]
) -> RefreshOut:
    import difflib

    path = _deck_path(project, deck)
    full = engine.project_dir(project.slug) / path
    if not full.is_file():
        raise HTTPException(404, "This presentation does not exist.")
    text = full.read_text("utf-8")
    st: StatusOut | None = None
    changes: list[BlockChange] = []
    pieces: list[str] = []
    pos = 0
    for m in DATA_BLOCK.finditer(text):
        key, sha, body = m.group("key"), m.group("sha"), m.group("body").strip("\n")
        if key.startswith("item:"):
            new = _item_block(db, project, actor, key)
        else:
            if st is None:
                st = build_status(db, project, actor)
            new = _status_block(st, key)
        edited = _block_sha(body) != sha
        if new is None:
            status, out = "gone", m.group(0)
        elif new.strip("\n") == body and not edited:
            status, out = "same", m.group(0)
        elif not edited:
            status, out = "update", data_block(key, new)
        elif key in take:
            status, out = "take", data_block(key, new)
        else:
            status, out = "edited", m.group(0)
        changes.append(BlockChange(key=key, status=status, old=body, new=new))
        pieces += [text[pos : m.start()], out]
        pos = m.end()
    pieces.append(text[pos:])
    new_text = "".join(pieces)
    diff = "".join(
        difflib.unified_diff(
            text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            fromfile=f"a/{path}",
            tofile=f"b/{path}",
        )
    )
    written = False
    if not dry_run and new_text != text:
        _save(db, project, actor, path, new_text)  # one edit: one event, one git commit
        written = True
    return RefreshOut(path=path, blocks=changes, diff=diff, written=written)


def make_deck(
    db: Session, project: Project, actor: Actor, title: str, source: str, refs: list[str]
) -> DeckOut:
    slug = slugify(title, 60, "presentation")
    path = f"{DECKS_DIR}/{slug}.md"
    n = 2
    while (engine.project_dir(project.slug) / path).exists():
        path = f"{DECKS_DIR}/{slug}-{n}.md"
        n += 1
    today = date.today().isoformat()
    slides = [f"# {title}\n\n{project.name} · {today}\n"]
    if source == "status":
        st = build_status(db, project, actor)
        if st.goal:
            slides.append(f"## Goal\n\n{st.goal}\n")

        def section(heading: str, key: str) -> None:
            body = _status_block(st, key)
            if body is not None:
                slides.append(f"## {heading}\n\n{data_block(key, body)}\n")

        section("Data now", "data")
        section("Models", "models")
        for r in st.results.items[:8]:
            slides.append(slide_for(db, project, actor, f"finding:{r.id}"))
        section("Decisions", "decisions")
        section("Open questions", "questions")
        section("Next steps", "next")
    elif source == "refs":
        if not refs:
            raise HTTPException(422, "Pick at least one item for the slides.")
        for ref in refs:
            slides.append(slide_for(db, project, actor, ref))
    front = f"---\nmarp: true\ntheme: default\npaginate: true\ntitle: {_yaml_str(title)}\n---\n\n"
    text = front + "\n---\n\n".join(s.rstrip() + "\n" for s in slides)
    _save(db, project, actor, path, text)
    return DeckOut(path=path, title=title, slides=len(slides), url=_deck_url(project, path))


def add_slide(
    db: Session, project: Project, actor: Actor, deck: str, ref: str | None, markdown: str | None
) -> DeckOut:
    if not ref and not (markdown or "").strip():
        raise HTTPException(422, "Give an item (ref) or the Markdown of the slide.")
    path = _deck_path(project, deck)
    full = engine.project_dir(project.slug) / path
    if not full.is_file():
        raise HTTPException(404, "This presentation does not exist. Make it first.")
    slide = slide_for(db, project, actor, ref) if ref else (markdown or "").strip() + "\n"
    text = full.read_text("utf-8").rstrip("\n") + "\n\n---\n\n" + slide
    _save(db, project, actor, path, text)
    try:
        title = str(parse_file(text)[0].get("title") or path)
    except ValueError:
        title = path
    return DeckOut(path=path, title=title, slides=count_slides(text), url=_deck_url(project, path))


def list_decks(project: Project) -> list[DeckOut]:
    pdir = engine.project_dir(project.slug) / DECKS_DIR
    out = []
    if not pdir.is_dir():
        return out
    for f in sorted(pdir.glob("*.md")):
        text = f.read_text("utf-8", errors="replace")
        try:
            title = str(parse_file(text)[0].get("title") or f.stem)
        except ValueError:
            title = f.stem
        path = f"{DECKS_DIR}/{f.name}"
        out.append(
            DeckOut(path=path, title=title, slides=count_slides(text), url=_deck_url(project, path))
        )
    return out


def _deck_url(project: Project, path: str) -> str:
    """The deck page (slides and Present mode); the file itself is under All files."""
    name = path.removeprefix(f"{DECKS_DIR}/").removesuffix(".md")
    return f"/p/{project.slug}/presentations/{name}"


def _yaml_str(s: str) -> str:
    import json

    return json.dumps(s, ensure_ascii=False)


# --------------------------------------------------------------------------- routes


@router.get("/status", response_model=StatusOut)
def get_status(
    slug: str,
    old: bool = Query(False, description="also legacy and deprecated datasets"),
    drafts: bool = Query(False, description="also draft results"),
    failed: bool = Query(False, description="also failed and discarded runs"),
    metric: str | None = Query(None, max_length=200, description="rank runs by this metric"),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> StatusOut:
    project = require_project_role(db, slug, actor, "viewer", section=PROJECT_WIDE)
    out = build_status(db, project, actor, old=old, drafts=drafts, failed=failed, metric=metric)
    from cairn.permissions import can

    out.can_edit = can(actor, project, "write", "files", db=db)
    return out


@router.post("/status/pins", response_model=StatusOut)
def pin(
    slug: str, body: PinIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> StatusOut:
    project = require_project_role(db, slug, actor, "editor", section="files")
    out = set_pin(db, project, actor, body.ref, body.pinned)
    out.can_edit = True  # editors only reach this point
    return out


@router.get("/presentations", response_model=list[DeckOut])
def presentations(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> list[DeckOut]:
    project = require_project_role(db, slug, actor, "viewer", section="files")
    vis = visibility_for(db, project, actor)
    # a guest sees only decks shared with them by name (decks quote items of every section)
    return [d for d in list_decks(project) if vis.allows("file", d.path)]


@router.post("/presentations", response_model=DeckOut, status_code=201)
def new_presentation(
    slug: str, body: DeckIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> DeckOut:
    project = require_project_role(db, slug, actor, "editor", section="files")
    return make_deck(db, project, actor, body.title, body.source, body.refs)


@router.post("/presentations/refresh", response_model=RefreshOut)
def refresh_presentation(
    slug: str, body: RefreshIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> RefreshOut:
    """Refresh the data blocks of a deck from the current data. dry_run=true (the default)
    shows the changes and a diff; edited blocks are kept unless listed in `take`."""
    project = require_project_role(db, slug, actor, "editor", section="files")
    return refresh_deck(db, project, actor, body.deck, dry_run=body.dry_run, take=body.take)


@router.post("/presentations/slides", response_model=DeckOut)
def new_slide(
    slug: str, body: SlideIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> DeckOut:
    project = require_project_role(db, slug, actor, "editor", section="files")
    return add_slide(db, project, actor, body.deck, body.ref, body.markdown)
