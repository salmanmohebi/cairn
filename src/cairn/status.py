"""Module P.1 (SPEC-V2 P): the Status page, "the current situation" of a project.

The page shows, without the history noise: the summary, the data in use now, the models (best run
per group against a baseline), the main results, the decisions in force, the open questions, the
next steps and the papers out.

Curation lives in the project folder as `status.md` (a free Markdown file that people can edit
in any editor). Example:

    ---
    title: Status
    summary_updated: 2026-11-18      # Cairn writes this when the summary is changed in the app
    data:
      pin: ["[[era5-global-surface]]"]
    models:
      metric: val/rmse               # goal is guessed from the name; write `goal: max` to change it
      groups:
        downscaling: { pin: "[[unet-v3]]", baseline: "[[persistence-baseline]]" }
    results:
      pin: ["[[orography-explains-most-gain]]"]
      auto: fill                     # pins first, then automatic picks up to the limit
    questions:
      hide: ["[[0007-which-loss]]"]  # never pick this one automatically
    ---
    ## Summary
    UNet v3 beats the baseline by 56 % RMSE on the Alps test set.

    ## Data now
    CERRA is used only for validation.

Rules:
- A section key may be a plain list (the pins; the short form Cairn writes) or a map with `pin`,
  `hide` and `auto: fill`. Cairn keeps the form a person chose, and keeps unknown keys and
  comments (round-trip YAML; only the changed key is written).
- If a section has pins, only the pins show, plus "N more" automatic picks behind a link.
  `auto: fill` shows the pins and then automatic picks up to the limit.
- The text under `## <Section>` in the body shows at the top of that section. Cairn changes a
  section text only when someone edits it in the app, and then only that section.
- The old v2 keys `metric` and `metric_goal` at the top level still work.

Writes go through the Files API (`files.put_raw`): editors only, one event and one git commit.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cairn import entities
from cairn.auth import Actor
from cairn.models import (
    Attachment,
    Dataset,
    Decision,
    Event,
    Finding,
    Idea,
    Issue,
    Link,
    Project,
    Run,
    Submission,
    Task,
    Thread,
    User,
)
from cairn.permissions import visibility_for
from cairn.vault import engine
from cairn.vault.fmt import parse_file
from cairn.vault.serializers_v1 import attachment_file

STATUS_PATH = "status.md"

# Status section (API name) -> key in status.md front matter
FILE_KEYS: dict[str, str] = {
    "data": "data",
    "models": "models",
    "results": "results",
    "decisions": "decisions",
    "questions": "questions",
    "next_steps": "next",
    "papers": "papers",
}
# item type -> status section (API name) it can be pinned to
PIN_SECTIONS: dict[str, str] = {
    "dataset": "data",
    "run": "models",
    "finding": "results",
    "decision": "decisions",
    "thread": "questions",
    "task": "next_steps",
    "idea": "next_steps",
    "submission": "papers",
}
# how many automatic picks a section shows before "show more"
LIMITS: dict[str, int] = {
    "data": 6,
    "models": 4,  # groups
    "results": 6,
    "decisions": 5,
    "questions": 5,
    "next_steps": 5,
    "papers": 50,
}
SECTION_HEADS: dict[str, str] = {
    "summary": "Summary",
    "data": "Data now",
    "models": "Models",
    "results": "Results",
    "decisions": "Decisions in force",
    "questions": "Open questions",
    "next_steps": "Next steps",
    "papers": "Paper status",
}
HEAD_ALIASES = {"main results": "results", "decisions": "decisions", "next": "next_steps"}

_MAX_HINTS = (
    "acc",
    "f1",
    "auc",
    "r2",
    "precision",
    "recall",
    "iou",
    "score",
    "ssim",
    "psnr",
    "map",
    "skill",
    "corr",
    "nse",
    "kge",
)
OPEN_TASKS = ("todo", "doing", "review")
OPEN_ISSUES = ("open", "confirmed")
CLOSED_PAPERS = ("rejected", "withdrawn", "published")
ROLE_ORDER = {"input": 0, "target": 1, "auxiliary": 2, "derived": 3, "output": 4, "other": 5}
STALE_DAYS = 14  # the summary is "old" after this many days with changes since
RECENT_DAYS = 60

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
    pinned: bool = False  # the section has pins (status.md)
    hidden: int = 0  # items behind "show old" / "show drafts" / "show failed"
    text: str = ""  # the section text from status.md
    more: int = 0  # automatic picks not shown (over the limit, or folded away by pins)
    auto_fill: bool = False  # `auto: fill`: pins, then automatic picks up to the limit
    limit: int = 0
    hidden_refs: list[str] = []  # "type:id" of items hidden from the automatic picks


class ModelGroup(BaseModel):
    group: str
    best: StatusItem | None = None
    baseline: StatusItem | None = None
    metrics: list[dict[str, Any]] = []  # [{name, best, baseline}]
    runs: int = 0
    metric: str | None = None  # the metric of this group (the chosen one, or its own)
    goal: str = "min"
    delta_pct: float | None = None  # best vs baseline on the metric, in % (negative = lower)
    better: bool | None = None  # the best run is better than the baseline
    counts: dict[str, int] = {}  # {"running": 2, "failed": 1, "done": 5, "planned": 0}
    pinned: bool = False  # the best run was picked by hand (status.md models.groups.<g>.pin)
    baseline_pinned: bool = False  # the baseline was picked by hand (models.groups.<g>.baseline)
    # The baseline was picked by hand or has "baseline" in its name. False: an automatic pick
    # (e.g. the best run's compare_to), shown as "compared to", not "baseline".
    baseline_named: bool = True
    last_activity: str | None = None


class ModelsSection(BaseModel):
    metric: str | None = None
    goal: str = "min"
    goal_guessed: bool = True  # the direction comes from the metric name (not status.md)
    metric_from_file: bool = False
    metrics: list[str] = []  # all metric names, most common first (for a picker)
    groups: list[ModelGroup] = []
    pinned: list[StatusItem] = []
    hidden: int = 0
    text: str = ""
    more: int = 0  # groups not shown (over the limit)


class StatusOut(BaseModel):
    project: str
    goal: str = ""
    summary: str = ""  # `## Summary` in status.md (else empty; `goal` is the fallback)
    summary_updated: str | None = None  # date the summary was last written
    changes_since: int = 0  # changes in the project since then
    stale: bool = False  # the summary is old and much changed since
    data: StatusSection
    models: ModelsSection
    results: StatusSection
    decisions: StatusSection
    questions: StatusSection
    next_steps: StatusSection
    papers: StatusSection
    file: str = STATUS_PATH
    file_exists: bool = False
    can_edit: bool = False
    problem: str | None = None  # status.md could not be read (bad YAML); the page still works


class PinIn(BaseModel):
    ref: str = Field(min_length=3, max_length=300, description='"run:<id>" or a wikilink')
    pinned: bool = True


class HideIn(BaseModel):
    ref: str = Field(min_length=3, max_length=300)
    hidden: bool = True


class TextIn(BaseModel):
    section: str = Field(
        pattern="^(summary|data|models|results|decisions|questions|next_steps|papers)$"
    )
    text: str = Field("", max_length=20_000)


class ConfigIn(BaseModel):
    """Status settings in status.md. Only the given fields change; "" removes a setting."""

    metric: str | None = Field(None, max_length=200)
    goal: str | None = Field(None, pattern="^(min|max|zero|)$")
    section: str | None = Field(
        None, pattern="^(data|results|decisions|questions|next_steps|papers)$"
    )
    auto_fill: bool | None = None
    group: str | None = Field(None, max_length=200)
    baseline: str | None = Field(None, max_length=300)  # a run ref; "" = automatic
    best: str | None = Field(None, max_length=300)  # a run ref; "" = automatic


class SnapshotOut(BaseModel):
    path: str
    url: str | None = None


# --------------------------------------------------------------------------- status.md


def status_file(project: Project) -> tuple[dict[str, Any], str, str | None, str | None]:
    """(front matter, body, raw text or None, problem or None) of status.md."""
    full = engine.project_dir(project.slug) / STATUS_PATH
    if not full.is_file():
        return {}, "", None, None
    text = full.read_text("utf-8", errors="replace")
    try:
        fm, body = parse_file(text)
    except ValueError as exc:
        return {}, "", text, str(exc) or "status.md has a problem."
    return fm, body, text, None


def section_key(heading: str) -> str | None:
    h = heading.strip().lower()
    for k, v in SECTION_HEADS.items():
        if v.lower() == h:
            return k
    return HEAD_ALIASES.get(h)


def section_texts(body: str) -> dict[str, str]:
    out: dict[str, str] = {}
    parts = re.split(r"(?m)^## +(.+?)\s*$", body or "")
    for i in range(1, len(parts) - 1, 2):
        key = section_key(parts[i])
        if key and key not in out:
            out[key] = parts[i + 1].strip()
    return out


def _as_link_text(v: Any) -> str:
    if isinstance(v, list):  # [[x]] read as a nested YAML list
        inner = v[0] if v else ""
        if isinstance(inner, list):
            inner = inner[0] if inner else ""
        return f"[[{inner}]]" if inner else ""
    return "" if v is None else str(v)


def resolve_ref(db: Session, project: Project, text: Any) -> tuple[str, str] | None:
    """(type, id) for "[[file-name]]", "[[type:key]]", "type:key" or a bare file name."""
    from cairn.vault import context as vctx

    s = _as_link_text(text).strip()
    if not s:
        return None
    ref = vctx.parse_ref(db, project.id, s)
    if ref is None and ":" in s and not s.startswith("[["):
        t, _, k = s.partition(":")
        t = {"result": "finding", "discussion": "thread"}.get(t.strip(), t.strip())
        row = entities.get_entity(db, project.id, t, k.strip())
        ref = (t, row.id) if row is not None else None
    return ref


def _ref_list(raw: Any) -> list[Any]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, list) and not (len(raw) == 1 and isinstance(raw[0], list)):
        return list(raw)
    return [raw]


def section_conf(fm: dict[str, Any], section: str) -> dict[str, Any]:
    """{pin: [...], hide: [...], auto: "fill"|None, form: "list"|"map"|None} of a section."""
    raw = fm.get(FILE_KEYS.get(section, section))
    if isinstance(raw, dict):
        return {
            "pin": _ref_list(raw.get("pin")),
            "hide": _ref_list(raw.get("hide")),
            "auto": str(raw.get("auto") or "").lower() or None,
            "form": "map",
            "raw": raw,
        }
    if raw is None:
        return {"pin": [], "hide": [], "auto": None, "form": None, "raw": None}
    return {"pin": _ref_list(raw), "hide": [], "auto": None, "form": "list", "raw": raw}


def _refs(db: Session, project: Project, values: list[Any]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for v in values:
        ref = resolve_ref(db, project, v)
        if ref is not None and ref not in out:
            out.append(ref)
    return out


# --------------------------------------------------------------------------- helpers


def first_line(text: str | None, n: int = 160) -> str:
    for line in (text or "").splitlines():
        line = line.strip().lstrip("#").strip()
        if line and not line.startswith(("[//]", "<!--", "|", "```", "---")):
            return line if len(line) <= n else line[: n - 1].rstrip() + "…"
    return ""


def first_paragraph(text: str | None, n: int = 600) -> str:
    para: list[str] = []
    for line in (text or "").splitlines():
        s = line.strip()
        if s.startswith("#") and not para:
            continue
        if not s:
            if para:
                break
            continue
        if s.startswith(("[//]", "<!--", "|", "```")):
            if para:
                break
            continue
        para.append(s)
    out = " ".join(para)
    return out if len(out) <= n else out[: n - 1].rstrip() + "…"


def lead_text(text: str | None, n: int = 160) -> str:
    """The first paragraph with its wrapped lines joined (hand-written Markdown is often wrapped
    at about 100 columns), or the first line when the text is only a heading."""
    return first_paragraph(text, n) or first_line(text, n)


def num(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int | float):
        return float(v)
    try:
        return float(str(v))
    except (TypeError, ValueError):
        return None


def flat_metrics(run: Run) -> dict[str, float]:
    out: dict[str, float] = {}
    for k, v in (run.metrics or {}).items():
        if isinstance(v, dict):
            for k2, v2 in v.items():
                n = num(v2)
                if n is not None:
                    out[f"{k}.{k2}"] = n
        else:
            n = num(v)
            if n is not None:
                out[str(k)] = n
    return out


# signed error metrics: the best value is the one closest to 0 (goal "zero"), not the lowest
_ZERO_HINTS = ("bias", "mean_error", "mean-error", "meanerror", "offset", "drift")
# metrics that summarize quality well; preferred as the default metric over the others
_MAIN_HINTS = (
    "rmse",
    "mse",
    "mae",
    "skill",
    "crps",
    "acc",
    "f1",
    "auc",
    "r2",
    "corr",
    "iou",
    "loss",
)
GOALS = ("min", "max", "zero")


def is_zero_metric(metric: str) -> bool:
    m = metric.lower()
    return any(h in m for h in _ZERO_HINTS)


def goal_for(metric: str, explicit: Any = None) -> str:
    """ "min" (lower is better), "max" (higher is better) or "zero" (closest to 0 is better, for
    signed errors such as a bias)."""
    if str(explicit or "").lower() in GOALS:
        return str(explicit).lower()
    m = metric.lower()
    if is_zero_metric(m):
        return "zero"
    return "max" if any(h in m for h in _MAX_HINTS) else "min"


def goal_key(goal: str) -> Callable[[float], float]:
    """Sort key: smaller is better."""
    if goal == "max":
        return lambda v: -v
    if goal == "zero":
        return abs
    return lambda v: v


def best_value(values: list[Any], goal: str, key: Callable[[Any], float]) -> Any:
    """The best of `values` (key gives the metric value) for `goal`."""
    k = goal_key(goal)
    return min(values, key=lambda x: k(key(x)))


def goal_label(goal: str) -> str:
    return {"max": "higher is better", "zero": "closest to 0 is better"}.get(
        goal, "lower is better"
    )


def goal_arrow(goal: str) -> str:
    return {"max": "↑", "zero": "→0"}.get(goal, "↓")


def metric_counts(runs: list[Run]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for r in runs:
        for k in flat_metrics(r):
            counts[k] = counts.get(k, 0) + 1
    return counts


def pick_metric(runs: list[Run]) -> str | None:
    """The default metric: the most common one, but a signed error (a bias) only when there is
    nothing else, and a main quality metric (RMSE, skill, accuracy ...) before other ones that
    are as common."""
    counts = metric_counts(runs)
    if not counts:
        return None

    def rank(k: str) -> tuple[int, int, int, int, str]:
        low = k.lower()
        main = 0 if any(h in low for h in _MAIN_HINTS) else 1
        # the test split is the headline, then validation ("test_rmse" before "mae")
        split = 0 if "test" in low else 1 if "val" in low else 2
        return (1 if is_zero_metric(low) else 0, -counts[k], main, split, k)

    return sorted(counts, key=rank)[0]


def fmt_num(v: float | None) -> str:
    if v is None:
        return ""
    a = abs(v)
    if a != 0 and (a < 0.001 or a >= 1e6):
        return f"{v:.2e}"
    return f"{v:g}" if a >= 1 or a == 0 else f"{round(v, 4):g}"


def delta_pct(best: float | None, base: float | None, goal: str = "min") -> float | None:
    """Change of best vs baseline in %. For goal "zero" the change of the distance to 0."""
    if best is None or base is None or base == 0:
        return None
    if goal == "zero":
        return round((abs(best) - abs(base)) / abs(base) * 100, 1)
    return round((best - base) / abs(base) * 100, 1)


def _aware(d: datetime | None) -> datetime | None:
    if d is None:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _item(db: Session, project: Project, t: str, row: Any, **kw: Any) -> StatusItem:
    info = entities.info_for(db, project.slug, t, row)
    return StatusItem(**info.as_dict(), **kw)


def place(v: Any) -> str:
    """Spatial coverage as words ("Alps"), never raw numbers such as a bounding box."""
    if isinstance(v, dict):
        for key in ("description", "region", "name", "area", "label"):
            if isinstance(v.get(key), str) and v[key].strip():
                return first_line(v[key], 100)
        return ""
    if isinstance(v, list):
        return ""  # a bounding box or a list of numbers
    return plain(v)


def plain(v: Any) -> str:
    """A card value as short text: dicts like {spatial: 1 km, temporal: daily} become "1 km, daily"."""
    if isinstance(v, dict):
        v = ", ".join(plain(x) for x in v.values() if x not in (None, "", [], {}))
    elif isinstance(v, list):
        v = ", ".join(plain(x) for x in v if x not in (None, "", [], {}))
    return first_line(str(v), 100) if v not in (None, "") else ""


def dataset_parts(d: Dataset) -> dict[str, str]:
    """{what, resolution, coverage, where} of a dataset, as short text."""
    card = d.card if isinstance(d.card, dict) else {}
    tc = card.get("temporal_coverage")
    when = ""
    if isinstance(tc, dict):
        if tc.get("start") or tc.get("end"):
            when = f"{tc.get('start') or '…'} to {tc.get('end') or '…'}"
        else:
            when = plain(tc.get("description"))
    elif isinstance(tc, str) and tc.strip():
        # An ISO 8601 interval such as "1941-01-01/1978-12-31" (v1 manifests).
        a, sep, b = tc.strip().partition("/")
        when = f"{a.strip() or '…'} to {b.strip() or '…'}" if sep else plain(tc)
    return {
        "what": plain(card.get("summary")) or first_line(d.description, 100),
        "resolution": plain(card.get("resolution")),
        "coverage": when or plain(card.get("coverage") or card.get("time_range")),
        "where": place(card.get("spatial_coverage")),
    }


def line_for(t: str, row: Any) -> str:
    if row is None:
        return ""
    if t == "dataset":
        p = dataset_parts(row)
        return " · ".join(b for b in (p["what"], p["resolution"], p["coverage"], p["where"]) if b)
    if t == "run":
        return first_line(row.intent, 120) or (row.model_summary or "")[:120]
    if t == "finding":
        return lead_text(row.body)
    if t == "decision":
        return lead_text(row.decision)
    for attr in ("summary", "body", "description", "why"):
        v = getattr(row, attr, None)
        if isinstance(v, str) and v.strip():
            return first_line(v, 120)
    return ""


def open_issue_map(db: Session, pid: str, dst_type: str) -> dict[str, list[Issue]]:
    """{item id: open issues that affect it}."""
    out: dict[str, list[Issue]] = {}
    rows = db.execute(
        select(Link.dst_id, Issue)
        .join(Issue, Issue.id == Link.src_id)
        .where(
            Link.project_id == pid,
            Link.src_type == "issue",
            Link.rel == "affects",
            Link.dst_type == dst_type,
            Issue.status.in_(OPEN_ISSUES),
        )
    )
    for dst, issue in rows:
        out.setdefault(dst, []).append(issue)
    return out


def figure_of(db: Session, project: Project, f: Finding) -> dict[str, Any]:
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
    return {"figure": figure_dict(project, a)}


def figure_dict(project: Project, a: Attachment) -> dict[str, Any]:
    return {
        "id": a.id,
        "caption": a.caption or a.filename,
        "url": f"/api/projects/{project.slug}/attachments/{a.id}/download",
        # the path in the project folder, relative to presentations/ (works in Obsidian and Marp
        # CLI too; the app maps it to the download URL)
        "file": "../" + attachment_file(a),
    }


def evidence_of(db: Session, project: Project, f: Finding, vis: Any) -> list[dict[str, str]]:
    rows = db.scalars(
        select(Link).where(
            Link.project_id == project.id,
            Link.src_type == "finding",
            Link.src_id == f.id,
            Link.rel == "evidence",
        )
    )
    refs = [(x.dst_type, x.dst_id) for x in rows]
    if not refs:
        return []
    infos = entities.resolve_many(db, project, refs)
    return [
        {"type": r[0], "id": r[1], "title": infos[r].title, "url": infos[r].url}
        for r in refs
        if r in infos and vis.allows(*r)
    ]


# --------------------------------------------------------------------------- building


def build_status(
    db: Session,
    project: Project,
    actor: Actor,
    *,
    old: bool = False,
    drafts: bool = False,
    failed: bool = False,
    metric: str | None = None,
    full: bool = False,
) -> StatusOut:
    """The status of a project for `actor` (a guest sees only their part). `full` lifts the
    limits ("show more")."""
    vis = visibility_for(db, project, actor)
    fm, body, raw, problem = status_file(project)
    texts = section_texts(body)
    pid = project.id

    def visible(t: str, row: Any) -> bool:
        return bool(vis.allows(t, row.id))

    def limit_of(section: str) -> int:
        return 10_000 if full else LIMITS[section]

    def curate(
        section: str,
        auto_rows: list[tuple[str, Any]],
        make: Callable[[str, Any, bool], StatusItem],
        types: tuple[str, ...],
        sec: StatusSection,
    ) -> None:
        """Fill `sec` with pins (status.md) and automatic picks (the rules in the module doc)."""
        conf = section_conf(fm, section)
        hide = set(_refs(db, project, conf["hide"]))
        sec.hidden_refs = [f"{t}:{i}" for t, i in hide]
        sec.auto_fill = conf["auto"] == "fill"
        sec.limit = LIMITS[section]
        pins: list[StatusItem] = []
        pinned_keys: set[tuple[str, str]] = set()
        for t, rid in _refs(db, project, conf["pin"]):
            if t not in types:
                continue
            row = entities.get_entity(db, pid, t, rid)
            if row is not None and visible(t, row):
                pins.append(make(t, row, True))
                pinned_keys.add((t, row.id))
        autos = [
            (t, r) for t, r in auto_rows if (t, r.id) not in pinned_keys and (t, r.id) not in hide
        ]
        lim = limit_of(section)
        if pins and not sec.auto_fill:
            sec.items, sec.pinned, sec.more = pins, True, len(autos)
            return
        room = max(0, lim - len(pins))
        sec.pinned = bool(pins)
        sec.items = pins + [make(t, r, False) for t, r in autos[:room]]
        sec.more = max(0, len(autos) - room)

    # ---- Data now
    data = StatusSection(text=texts.get("data", ""))
    ds_rows = [
        d
        for d in db.scalars(select(Dataset).where(Dataset.project_id == pid))
        if visible("dataset", d)
    ]
    active = [d for d in ds_rows if d.status == "active" or old]
    data.hidden = len(ds_rows) - len(active)
    issues_by_ds = open_issue_map(db, pid, "dataset")
    used = _derived_counts(db, pid)
    active.sort(key=lambda d: (ROLE_ORDER.get(d.role, 9), -used.get(d.id, 0), d.name.lower()))

    def make_ds(t: str, d: Any, pinned: bool) -> StatusItem:
        iss = [i for i in issues_by_ds.get(d.id, []) if visible("issue", i)]
        return _item(
            db,
            project,
            "dataset",
            d,
            pinned=pinned,
            line=line_for("dataset", d),
            extra={
                "open_issues": len(iss),
                "issues": [
                    {
                        "title": entities.entity_title("issue", i),
                        "url": entities.entity_url(db, project.slug, "issue", i),
                        "severity": i.severity,
                    }
                    for i in iss[:3]
                ],
                "role": d.role,
                **dataset_parts(d),
                "runs": used.get(d.id, 0),
            },
        )

    curate("data", [("dataset", d) for d in active], make_ds, ("dataset",), data)

    # ---- Models
    runs_all = [
        r for r in db.scalars(select(Run).where(Run.project_id == pid)) if visible("run", r)
    ]
    runs = [r for r in runs_all if failed or r.status not in ("failed", "discarded")]
    mconf = fm.get("models") if isinstance(fm.get("models"), dict) else {}
    file_metric = mconf.get("metric") or fm.get("metric")
    file_goal = mconf.get("goal") or fm.get("metric_goal")
    chosen = metric or (str(file_metric) if file_metric else None) or pick_metric(runs)
    goal = goal_for(chosen or "", file_goal if not metric or metric == file_metric else None)
    counts = metric_counts(runs)
    models = ModelsSection(
        metric=chosen,
        goal=goal,
        goal_guessed=str(file_goal or "").lower() not in GOALS
        or bool(metric and metric != file_metric),
        metric_from_file=bool(file_metric) and not metric,
        metrics=sorted(counts, key=lambda k: (-counts[k], k))[:30],
        hidden=len(runs_all) - len(runs),
        text=texts.get("models", ""),
    )
    mpins = section_conf(fm, "models")
    if isinstance(fm.get("models"), dict) and "pin" not in fm["models"]:
        mpins["pin"] = []  # a models map without `pin`: groups/metric settings only
    hide_runs = set(_refs(db, project, mpins["hide"]))
    for t, rid in _refs(db, project, mpins["pin"]):
        row = entities.get_entity(db, pid, t, rid) if t == "run" else None
        if row is not None and visible("run", row):
            models.pinned.append(
                _item(db, project, "run", row, pinned=True, line=line_for("run", row))
            )
    group_conf = mconf.get("groups") if isinstance(mconf.get("groups"), dict) else {}
    groups: dict[str, list[Run]] = {}
    for r in runs:
        if ("run", r.id) in hide_runs:
            continue
        groups.setdefault(r.group or "", []).append(r)
    all_by_group: dict[str, list[Run]] = {}
    for r in runs_all:
        all_by_group.setdefault(r.group or "", []).append(r)

    def last_act(rs: list[Run]) -> datetime:
        return max(
            (_aware(r.ended_at or r.started_at or r.created_at) or datetime.min.replace(tzinfo=UTC))
            for r in rs
        )

    order = sorted(groups, key=lambda g: (g == "", -last_act(groups[g]).timestamp(), g.lower()))
    lim = limit_of("models")
    models.more = max(0, len(order) - lim)
    for name in order[:lim]:
        models.groups.append(
            _model_group(
                db,
                project,
                name,
                groups[name],
                all_by_group.get(name, []),
                chosen,
                goal,
                group_conf.get(name) or {},
                last_act(groups[name]),
            )
        )

    # ---- Results
    results = StatusSection(text=texts.get("results", ""))
    f_rows = [
        f
        for f in db.scalars(select(Finding).where(Finding.project_id == pid))
        if visible("finding", f)
    ]
    shown = [
        f
        for f in f_rows
        if f.status in ("checked", "published") or (drafts and f.status == "draft")
    ]
    # what worked first (a negative or inconclusive result is kept, after them), then
    # published before checked, then the newest
    shown.sort(
        key=lambda f: (
            0 if (f.outcome or "positive") == "positive" else 1,
            {"published": 0, "checked": 1}.get(f.status, 2),
            -(_aware(f.created_at) or datetime.min.replace(tzinfo=UTC)).timestamp(),
        )
    )
    results.hidden = len([f for f in f_rows if f.status == "draft"]) if not drafts else 0

    def make_f(t: str, f: Any, pinned: bool) -> StatusItem:
        extra = figure_of(db, project, f)
        extra["evidence"] = evidence_of(db, project, f, vis)[:4]
        if f.checked_by_user_id:
            who = db.get(User, f.checked_by_user_id)
            extra["checked_by"] = who.name if who is not None else None
        extra["checked"] = f.status == "checked" or f.checked_at is not None
        extra["outcome"] = f.outcome or "positive"
        return _item(db, project, "finding", f, pinned=pinned, line=lead_text(f.body), extra=extra)

    curate("results", [("finding", f) for f in shown], make_f, ("finding",), results)

    # ---- Decisions in force
    decisions = StatusSection(text=texts.get("decisions", ""))
    d_rows = [
        d
        for d in db.scalars(
            select(Decision).where(Decision.project_id == pid, Decision.status == "accepted")
        )
        if d.superseded_by_id is None and visible("decision", d)
    ]
    d_rows.sort(key=lambda d: (d.decided_on or date.min, d.number), reverse=True)

    def make_d(t: str, d: Any, pinned: bool) -> StatusItem:
        return _item(
            db,
            project,
            "decision",
            d,
            pinned=pinned,
            line=lead_text(d.decision),
            extra={"decided_on": d.decided_on.isoformat() if d.decided_on else None},
        )

    curate("decisions", [("decision", d) for d in d_rows], make_d, ("decision",), decisions)

    # ---- Open questions: open discussions (threads) only, by last activity. Issues are not
    # questions: they show on the Data page ("Open issues").
    questions = StatusSection(text=texts.get("questions", ""))
    q_rows: list[tuple[datetime, str, Any]] = []
    for t in db.scalars(select(Thread).where(Thread.project_id == pid, Thread.status == "open")):
        # a pinned or announcement thread ("Welcome! How we work") is not a question
        if t.pinned or t.category == "announcement" or not visible("thread", t):
            continue
        q_rows.append((_aware(t.last_activity_at or t.created_at), "thread", t))
    q_rows.sort(key=lambda x: x[0] or datetime.min.replace(tzinfo=UTC), reverse=True)

    def make_q(t: str, row: Any, pinned: bool) -> StatusItem:
        return _item(db, project, t, row, pinned=pinned, extra={"category": row.category})

    curate("questions", [(t, r) for _, t, r in q_rows], make_q, ("thread",), questions)

    # ---- Next steps: open tasks (doing first, then priority and due date), then planned ideas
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
    ideas = [
        i
        for i in db.scalars(
            select(Idea)
            .where(Idea.project_id == pid, Idea.status == "planned")
            .order_by(Idea.number)
        )
        if visible("idea", i)
    ]
    next_steps = StatusSection(text=texts.get("next_steps", ""))

    def make_n(t: str, row: Any, pinned: bool) -> StatusItem:
        if t == "task":
            who = (
                row.assignee_user.name if getattr(row, "assignee_user", None) is not None else None
            )
            extra = {
                "due": row.due_date.isoformat() if row.due_date else None,
                "priority": row.priority,
                "assignee": who,
            }
        else:
            extra = {"kind": "idea"}
        return _item(db, project, t, row, pinned=pinned, extra=extra)

    curate(
        "next_steps",
        [("task", t) for t in tasks] + [("idea", i) for i in ideas],
        make_n,
        ("task", "idea"),
        next_steps,
    )

    # ---- Paper status
    papers = StatusSection(text=texts.get("papers", ""))
    p_rows = [
        s
        for s in db.scalars(select(Submission).where(Submission.project_id == pid))
        if s.status not in CLOSED_PAPERS and visible("submission", s)
    ]
    p_rows.sort(key=lambda s: (s.deadline or date.max, s.title.lower()))

    def make_p(t: str, s: Any, pinned: bool) -> StatusItem:
        days = (s.deadline - date.today()).days if s.deadline else None
        return _item(
            db,
            project,
            "submission",
            s,
            pinned=pinned,
            line=" · ".join(x for x in (s.venue, s.status.replace("_", " ")) if x),
            extra={
                "deadline": s.deadline.isoformat() if s.deadline else None,
                "days_left": days,
                "venue": s.venue,
            },
        )

    curate("papers", [("submission", s) for s in p_rows], make_p, ("submission",), papers)

    # ---- what may make a shown number or result wrong (open issues, fixes since, checks)
    add_warnings(db, project, vis, models, results, f_rows)

    # ---- Summary and how old it is
    summary = texts.get("summary", "")
    updated = _summary_date(fm, raw is not None and summary != "", project)
    changes = _changes_since(db, pid, updated) if updated else 0
    age = (date.today() - updated).days if updated else None
    return StatusOut(
        project=project.slug,
        goal=first_paragraph(project.description, 300) or first_paragraph(project.start_here, 300),
        summary=summary,
        summary_updated=updated.isoformat() if updated else None,
        changes_since=changes,
        stale=bool(summary) and age is not None and age >= STALE_DAYS and changes >= 5,
        data=data,
        models=models,
        results=results,
        decisions=decisions,
        questions=questions,
        next_steps=next_steps,
        papers=papers,
        file_exists=raw is not None,
        problem=problem,
    )


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def add_warnings(
    db: Session,
    project: Project,
    vis: Any,
    models: ModelsSection,
    results: StatusSection,
    f_rows: list[Finding],
) -> None:
    """Flags on the best runs, baselines and results that the Status page and the decks show
    (the same trail as the run and result pages): open issues on their data or evidence, a fix
    made after they were made ("made before a fix"), a check that needs to be done again, and
    a published result that nobody else checked (decision D5). Each item gets `extra.warnings`
    (short lines) plus the counts."""
    from cairn.api.findings import needs_recheck
    from cairn.api.steps import fixed_issues, known_issues
    from cairn.links import Ref

    items: list[StatusItem] = []
    for g in models.groups:
        items += [x for x in (g.best, g.baseline) if x is not None]
    items += models.pinned
    items += [i for i in results.items if i.type == "finding"]
    refs = list(dict.fromkeys(Ref(i.type, i.id) for i in items))
    if not refs:
        return
    open_hits = known_issues(db, project, refs)
    fixed_hits = fixed_issues(db, project, refs)
    by_id = {f.id: f for f in f_rows}
    shown_f = [by_id[i.id] for i in items if i.type == "finding" and i.id in by_id]
    recheck = needs_recheck(db, project, shown_f) if shown_f else set()

    def issue_list(hits: list[Any]) -> list[dict[str, Any]]:
        out = []
        for h in hits:
            if not vis.allows("issue", h.issue.id):
                continue
            out.append({"title": h.issue.title, "url": h.issue.url, "number": h.issue.number})
        return out

    for it in items:
        ref = Ref(it.type, it.id)
        warns: list[str] = []
        opened = issue_list(open_hits.get(ref, []))
        fixed = issue_list(fixed_hits.get(ref, []))
        if opened:
            names = ", ".join(f"#{x['number']}" if x["number"] else x["title"] for x in opened[:3])
            warns.append(f"{_plural(len(opened), 'open issue')} may affect this ({names})")
        if fixed:
            names = ", ".join(f"#{x['number']}" if x["number"] else x["title"] for x in fixed[:3])
            warns.append(f"Made before a fix ({names}); may need a re-run")
        extra = dict(it.extra or {})
        extra["open_issues"] = len(opened)
        extra["issues"] = opened[:3]
        extra["fixed_issues"] = len(fixed)
        extra["fixed"] = fixed[:3]
        if it.type == "finding":
            f = by_id.get(it.id)
            if it.id in recheck:
                extra["needs_recheck"] = True
                warns.append("Needs a new check: an issue changed after the check")
            if f is not None and f.status == "published" and f.checked_at is None:
                extra["not_checked"] = True
                warns.append("Not checked by a teammate")
        extra["warnings"] = warns
        it.extra = extra


def _derived_counts(db: Session, pid: str) -> dict[str, int]:
    """{dataset id: number of runs from the last 60 days derived from it}."""
    since = datetime.now(UTC) - timedelta(days=RECENT_DAYS)
    rows = db.execute(
        select(Link.dst_id, func.count())
        .join(Run, Run.id == Link.src_id)
        .where(
            Link.project_id == pid,
            Link.src_type == "run",
            Link.dst_type == "dataset",
            Link.rel == "derived_from",
            Run.created_at >= since,
        )
        .group_by(Link.dst_id)
    )
    return {dst: int(n) for dst, n in rows}


def metric_rows(metrics: dict[str, Any], chosen: str | None, n: int = 8) -> list[str]:
    """The metric names of a group table: the chosen metric first, then the metrics of the same
    variable (``tas/*`` for ``tas/skill``), then the rest. Reference values such as
    ``tas/rmse_baseline`` are not model scores and are left out."""
    prefix = chosen.rsplit("/", 1)[0] + "/" if chosen and "/" in chosen else None

    def rank(k: str) -> tuple[int, str]:
        if k == chosen:
            return (0, k)
        if prefix and k.startswith(prefix):
            return (1, k)
        return (2, k)

    keys = [k for k in metrics if k == chosen or not k.endswith("_baseline")]
    return sorted(keys, key=rank)[:n]


def _model_group(
    db: Session,
    project: Project,
    name: str,
    rs: list[Run],
    all_runs: list[Run],
    chosen: str | None,
    goal: str,
    conf: dict[str, Any],
    last: datetime,
) -> ModelGroup:
    rs = sorted(rs, key=lambda r: (_aware(r.created_at) or datetime.min.replace(tzinfo=UTC), r.id))
    m = chosen
    has_chosen = bool(m) and any(m in flat_metrics(r) for r in rs)
    if not has_chosen:  # this group does not log the chosen metric: use its own
        own = pick_metric(rs)
        if own:
            m = own
    g_goal = goal_for(m or "", conf.get("goal")) if m != chosen or conf.get("goal") else goal
    by_id = {r.id: r for r in rs}
    pinned_best = resolve_ref(db, project, conf.get("pin")) if conf.get("pin") else None
    best = by_id.get(pinned_best[1]) if pinned_best and pinned_best[0] == "run" else None
    if best is None:
        scored = [(r, flat_metrics(r).get(m or "")) for r in rs]
        done = [(r, v) for r, v in scored if v is not None and r.status == "done"]
        scored = done or [(r, v) for r, v in scored if v is not None]
        if scored:
            best = best_value(scored, g_goal, key=lambda rv: rv[1])[0]
    base = None
    base_ref = resolve_ref(db, project, conf.get("baseline")) if conf.get("baseline") else None
    if base_ref and base_ref[0] == "run":
        base = by_id.get(base_ref[1]) or db.get(Run, base_ref[1])
    base_by_hand = base is not None
    if base is None:
        base = next((r for r in rs if "baseline" in (r.name or "").lower()), None)
    if base is None and best is not None and best.compare_to:
        for key in best.compare_to:
            base = by_id.get(str(key)) or next((r for r in rs if r.name == str(key)), None)
            if base is not None:
                break
    if base is None:
        base = next((r for r in rs if r.status == "done"), None) or (rs[0] if rs else None)
    if best is not None and base is not None and base.id == best.id:
        base = None
    table: list[dict[str, Any]] = []
    dp = None
    better = None
    if best is not None:
        bm = flat_metrics(best)
        am = flat_metrics(base) if base is not None else {}
        keys = metric_rows(bm, m)
        table = [{"name": k, "best": bm[k], "baseline": am.get(k)} for k in keys]
        dp = delta_pct(bm.get(m or ""), am.get(m or ""), g_goal)
        if dp is not None:
            better = dp > 0 if g_goal == "max" else dp < 0
    counts = {s: 0 for s in ("done", "running", "planned", "failed")}
    for r in all_runs:
        key = "failed" if r.status in ("failed", "discarded") else r.status
        counts[key] = counts.get(key, 0) + 1
    return ModelGroup(
        group=name or "(no group)",
        best=_item(
            db, project, "run", best, line=line_for("run", best), pinned=pinned_best is not None
        )
        if best
        else None,
        baseline=_item(db, project, "run", base, line=line_for("run", base))
        if base is not None
        else None,
        metrics=table,
        runs=len(rs),
        metric=m,
        goal=g_goal,
        delta_pct=dp,
        better=better,
        counts=counts,
        pinned=pinned_best is not None and best is not None,
        baseline_pinned=base_by_hand and base is not None,
        baseline_named=base is None or base_by_hand or "baseline" in (base.name or "").lower(),
        last_activity=last.date().isoformat() if last.year > 1 else None,
    )


def _summary_date(fm: dict[str, Any], has_summary: bool, project: Project) -> date | None:
    from cairn.vault.fmt import parse_date

    if not has_summary:
        return None
    for key in ("summary_updated", "updated_by_hand"):
        d = parse_date(fm.get(key)) if fm.get(key) else None
        if d is not None:
            return d
    full = engine.project_dir(project.slug) / STATUS_PATH
    try:
        return datetime.fromtimestamp(full.stat().st_mtime, tz=UTC).date()
    except OSError:
        return None


def _changes_since(db: Session, pid: str, since: date) -> int:
    start = datetime(since.year, since.month, since.day, tzinfo=UTC) + timedelta(days=1)
    n = db.scalar(
        select(func.count())
        .select_from(Event)
        .where(Event.project_id == pid, Event.ts >= start, Event.entity_id != STATUS_PATH)
    )
    return int(n or 0)


# --------------------------------------------------------------------------- writing status.md

_DELETE = object()


def save_file(db: Session, project: Project, actor: Actor, path: str, text: str) -> Any:
    """Write a project file through the Files API (permission, event, index, git commit)."""
    from cairn.api.files import RawIn, put_raw
    from cairn.vault.fmt import sha256_bytes

    full = engine.project_dir(project.slug) / path
    base = sha256_bytes(full.read_bytes()) if full.is_file() else None
    return put_raw(project.slug, RawIn(path=path, content=text, base_sha=base), actor, db)


def edit_front_matter(
    text: str | None, edits: list[tuple[tuple[str, ...], Any]], *, new_body: str = ""
) -> str:
    """Change only the given keys of a Markdown file's front matter (round-trip YAML: order,
    comments, quotes and unknown keys stay). `edits` = [(path, value | _DELETE)], where `path`
    is a key path such as ("models", "groups", "unet", "baseline"). Empty maps that an edit
    leaves behind are removed. A file without front matter gets one; `new_body` is the body of
    a new file."""
    import io

    from ruamel.yaml.comments import CommentedMap

    from cairn.vault.fmt import _ruamel, dump_yaml, list_indent, load_yaml, split_front_matter

    if text is None:
        fm_text, body = "", new_body
    else:
        fm_text_or_none, body, _ = split_front_matter(text)
        fm_text = fm_text_or_none or ""
    y = _ruamel(*list_indent(fm_text))
    if fm_text.strip():
        load_yaml(fm_text)  # refuses alias bombs before ruamel walks the tree
        doc = y.load(fm_text)
    else:
        doc = None
    if doc is None or not hasattr(doc, "items"):
        doc = CommentedMap()
    for path, value in edits:
        parents = [doc]
        node = doc
        for k in path[:-1]:
            nxt = node.get(k) if hasattr(node, "get") else None
            if not hasattr(nxt, "items"):
                if value is _DELETE:
                    node = None
                    break
                nxt = CommentedMap()
                node[k] = nxt
            node = nxt
            parents.append(node)
        if node is None:
            continue
        last = path[-1]
        if value is _DELETE:
            if last in node:
                del node[last]
        else:
            node[last] = y.load(dump_yaml({last: value}))[last]
        # remove maps that became empty (from the deepest up)
        for depth in range(len(path) - 1, 0, -1):
            parent = parents[depth - 1]
            key = path[depth - 1]
            child = parent.get(key)
            if hasattr(child, "items") and len(child) == 0:
                del parent[key]
    buf = io.StringIO()
    y.dump(doc, buf)
    out = buf.getvalue()
    if out.strip() in ("{}", ""):
        out = ""
    if out and not out.endswith("\n"):
        out += "\n"
    return "---\n" + out + "---\n" + ("\n" + body.rstrip("\n") + "\n" if body.strip() else "")


NEW_STATUS_BODY = (
    "The current situation of the project. Pin items in the app, or list them above. Text under "
    "a heading (## Summary, ## Data now, ## Models, ## Results, ...) shows in that section."
)


def _write_status(
    db: Session,
    project: Project,
    actor: Actor,
    edits: list[tuple[tuple[str, ...], Any]],
    body: str | None = None,
) -> None:
    fm, old_body, raw, problem = status_file(project)
    if problem:
        raise HTTPException(409, f"status.md has a problem, so Cairn did not change it: {problem}")
    if raw is None and not any(path == ("title",) for path, _v in edits):
        edits = [(("title",), "Status"), *edits]
    text = edit_front_matter(raw, edits, new_body=NEW_STATUS_BODY)
    if body is not None:
        from cairn.vault.fmt import split_front_matter

        fm_text, _b, _ = split_front_matter(text)
        text = (
            "---\n"
            + (fm_text or "")
            + "---\n"
            + ("\n" + body.strip("\n") + "\n" if body.strip() else "")
        )
    save_file(db, project, actor, STATUS_PATH, text)


def _links(db: Session, project: Project, refs: list[tuple[str, str]]) -> list[str]:
    from cairn.vault import context as vctx

    return [vctx.ref_link(db, project.id, t, i) for t, i in refs]


def _list_edit(
    fm: dict[str, Any], section: str, which: str, refs: list[str]
) -> tuple[tuple[str, ...], Any]:
    """The edit that sets the `pin` (or `hide`) list of a section, in the form the file uses."""
    key = FILE_KEYS[section]
    conf = section_conf(fm, section)
    if which == "pin" and conf["form"] != "map":
        return (key,), refs if refs else _DELETE  # short form: the section key is the list
    return (key, which), refs if refs else _DELETE


def set_pin(
    db: Session, project: Project, actor: Actor, ref: str, on: bool, section: str | None = None
) -> StatusOut:
    hit = resolve_ref(db, project, ref)
    if hit is None:
        raise HTTPException(404, "This item was not found.")
    row = entities.get_entity(db, project.id, hit[0], hit[1])
    if row is None or not visibility_for(db, project, actor).allows(*hit):
        raise HTTPException(404, "This item was not found.")
    section = section or PIN_SECTIONS.get(hit[0])
    if section is None or PIN_SECTIONS.get(hit[0]) != section:
        raise HTTPException(
            422,
            "Only datasets, runs, results, decisions, discussions, issues, tasks, planned ideas "
            "and papers can be pinned.",
        )
    fm, _body, _raw, problem = status_file(project)
    if problem:
        raise HTTPException(409, f"status.md has a problem, so Cairn did not change it: {problem}")
    conf = section_conf(fm, section)
    if section == "models" and conf["form"] == "map" and "pin" not in (conf["raw"] or {}):
        conf["pin"] = []
    current = _refs(db, project, conf["pin"])
    if on and hit not in current:
        current.append(hit)
    if not on:
        current = [r for r in current if r != hit]
    edits = [_list_edit(fm, section, "pin", _links(db, project, current))]
    if on:  # a pinned item is not hidden
        hidden = [r for r in _refs(db, project, conf["hide"]) if r != hit]
        if len(hidden) != len(conf["hide"]):
            edits.append(_list_edit(fm, section, "hide", _links(db, project, hidden)))
    _write_status(db, project, actor, edits)
    return build_status(db, project, actor)


def set_hidden(db: Session, project: Project, actor: Actor, ref: str, hidden: bool) -> StatusOut:
    """Hide an item from the automatic picks of its section (`hide:` in status.md), or show it
    again. Hiding a pinned item also unpins it."""
    hit = resolve_ref(db, project, ref)
    if hit is None or entities.get_entity(db, project.id, *hit) is None:
        raise HTTPException(404, "This item was not found.")
    section = PIN_SECTIONS.get(hit[0])
    if section is None:
        raise HTTPException(422, "This kind of item is not on the Status page.")
    fm, _body, _raw, problem = status_file(project)
    if problem:
        raise HTTPException(409, f"status.md has a problem, so Cairn did not change it: {problem}")
    conf = section_conf(fm, section)
    pins = _refs(db, project, conf["pin"])
    hides = _refs(db, project, conf["hide"])
    if hidden:
        hides = hides if hit in hides else [*hides, hit]
        pins = [r for r in pins if r != hit]
    else:
        hides = [r for r in hides if r != hit]
    key = FILE_KEYS[section]
    pin_links, hide_links = _links(db, project, pins), _links(db, project, hides)
    if conf["form"] == "map":
        edits: list[tuple[tuple[str, ...], Any]] = []
        if "pin" in (conf["raw"] or {}) or pin_links:
            edits.append(((key, "pin"), pin_links or _DELETE))
        edits.append(((key, "hide"), hide_links or _DELETE))
    elif hide_links:  # the short form (a plain list) cannot hold `hide`: use the map form
        value: dict[str, Any] = {"pin": pin_links} if pin_links else {}
        value["hide"] = hide_links
        edits = [((key,), value)]
    else:
        edits = [((key,), pin_links or _DELETE)]
    _write_status(db, project, actor, edits)
    return build_status(db, project, actor)


def replace_section(body: str, section: str, text: str) -> str:
    """The body with the text under `## <Section>` replaced (added when missing; removed when
    the new text is empty). Other text is kept as it is."""
    head = SECTION_HEADS[section]
    text = text.strip("\n")
    parts = re.split(r"(?m)^(## +.+?\s*)$", body or "")
    # parts: [before, head1, chunk1, head2, chunk2, ...]
    for i in range(1, len(parts), 2):
        if section_key(parts[i].lstrip("#").strip()) == section:
            if text:
                parts[i + 1] = "\n\n" + text + "\n" + ("\n" if i + 2 < len(parts) else "")
                return "".join(parts)
            del parts[i : i + 2]
            return "".join(parts).rstrip("\n") + ("\n" if "".join(parts).strip() else "")
    if not text:
        return body
    block = f"## {head}\n\n{text}\n"
    if section == "summary":  # the summary goes first, after any intro text
        intro = parts[0]
        rest = "".join(parts[1:])
        return (
            (intro.rstrip("\n") + "\n\n" if intro.strip() else "")
            + block
            + ("\n" + rest.lstrip("\n") if rest else "")
        )
    return (body.rstrip("\n") + "\n\n" if body.strip() else "") + block


def set_text(db: Session, project: Project, actor: Actor, section: str, text: str) -> StatusOut:
    fm, body, raw, problem = status_file(project)
    if problem:
        raise HTTPException(409, f"status.md has a problem, so Cairn did not change it: {problem}")
    if raw is None:
        body = NEW_STATUS_BODY
    new_body = replace_section(body, section, text)
    edits: list[tuple[tuple[str, ...], Any]] = []
    if section == "summary":
        edits.append((("summary_updated",), date.today().isoformat() if text.strip() else _DELETE))
    if raw is None:
        edits.insert(0, (("title",), "Status"))
    _write_status(db, project, actor, edits, body=new_body)
    return build_status(db, project, actor)


def set_config(db: Session, project: Project, actor: Actor, body: ConfigIn) -> StatusOut:
    fm, _b, _raw, problem = status_file(project)
    if problem:
        raise HTTPException(409, f"status.md has a problem, so Cairn did not change it: {problem}")
    edits: list[tuple[tuple[str, ...], Any]] = []
    legacy = isinstance(
        fm.get("models"), list
    )  # models: [pins] (short form) -> keep top-level keys
    if body.metric is not None:
        if legacy or ("metric" in fm and not isinstance(fm.get("models"), dict)):
            edits.append((("metric",), body.metric or _DELETE))
        else:
            edits.append((("models", "metric"), body.metric or _DELETE))
            if "metric" in fm:
                edits.append((("metric",), _DELETE))
    if body.goal is not None:
        if legacy or ("metric_goal" in fm and not isinstance(fm.get("models"), dict)):
            edits.append((("metric_goal",), body.goal or _DELETE))
        else:
            edits.append((("models", "goal"), body.goal or _DELETE))
            if "metric_goal" in fm:
                edits.append((("metric_goal",), _DELETE))
    if body.group is not None and (body.baseline is not None or body.best is not None):
        if legacy:
            raise HTTPException(
                409,
                "status.md lists the pinned runs as `models: [...]`. Change it to "
                "`models: {pin: [...]}` to set a baseline per group.",
            )
        for field, value in (("baseline", body.baseline), ("pin", body.best)):
            if value is None:
                continue
            if value:
                hit = resolve_ref(db, project, value)
                if hit is None or hit[0] != "run":
                    raise HTTPException(404, "This run was not found.")
                edits.append(
                    (("models", "groups", body.group, field), _links(db, project, [hit])[0])
                )
            else:
                edits.append((("models", "groups", body.group, field), _DELETE))
    if body.section is not None and body.auto_fill is not None:
        key = FILE_KEYS[body.section]
        conf = section_conf(fm, body.section)
        if body.auto_fill:
            if conf["form"] == "list":
                edits.append(
                    (
                        (key,),
                        {
                            "pin": _links(db, project, _refs(db, project, conf["pin"])),
                            "auto": "fill",
                        },
                    )
                )
            else:
                edits.append(((key, "auto"), "fill"))
        elif conf["form"] == "map":
            edits.append(((key, "auto"), _DELETE))
    if edits:
        _write_status(db, project, actor, edits)
    return build_status(db, project, actor)


# --------------------------------------------------------------------------- snapshot


def status_markdown(st: StatusOut, project: Project) -> str:
    """The status as plain Markdown (a frozen copy, and the `md` format of get_status)."""
    out: list[str] = [f"# Status of {project.name}", ""]
    summary = st.summary or st.goal
    if summary:
        out += [summary, ""]

    def section(title: str, sec: StatusSection, fmt: Callable[[StatusItem], str]) -> None:
        out.extend([f"## {title}", ""])
        if sec.text:
            out.extend([sec.text, ""])
        if sec.items:
            out.extend(f"- {fmt(i)}" for i in sec.items)
        else:
            out.append("- (none)")
        out.append("")

    section(
        "Data now",
        st.data,
        lambda i: (
            f"**{i.title}**"
            + (f" — {i.line}" if i.line else "")
            + (
                f" (⚠ {i.extra.get('open_issues')} open issues)"
                if i.extra.get("open_issues")
                else ""
            )
        ),
    )
    out += ["## Models", ""]
    if st.models.text:
        out += [st.models.text, ""]
    groups = [g for g in st.models.groups if g.best is not None]
    if groups:
        out += [
            "| Group | Metric | Best run | Value | Baseline | Value | Change |",
            "|---|---|---|---|---|---|---|",
        ]
        for g in groups:
            bv = next((x["best"] for x in g.metrics if x["name"] == g.metric), None)
            av = next((x["baseline"] for x in g.metrics if x["name"] == g.metric), None)
            arrow = goal_arrow(g.goal)
            flag = " ⚠" if g.best is not None and (g.best.extra or {}).get("warnings") else ""
            out.append(
                f"| {g.group} | {g.metric or ''} {arrow} | {g.best.title if g.best else ''}{flag} | {fmt_num(bv)} | "
                f"{g.baseline.title if g.baseline else ''} | {fmt_num(av)} | "
                f"{'' if g.delta_pct is None else f'{g.delta_pct:+g} %'} |"
            )
    else:
        out.append("- (no runs with metrics)")
    out.append("")
    section(
        "Results",
        st.results,
        lambda i: (
            f"**{i.title}**"
            + (f" — {i.line}" if i.line else "")
            + "".join(f" ⚠ {w}." for w in (i.extra or {}).get("warnings") or [])
        ),
    )
    section("Decisions in force", st.decisions, lambda i: i.title)
    section("Open questions", st.questions, lambda i: i.title)
    section(
        "Next steps",
        st.next_steps,
        lambda i: i.title + (f" (due {i.extra['due']})" if i.extra.get("due") else ""),
    )
    section("Paper status", st.papers, lambda i: i.title + (f" — {i.line}" if i.line else ""))
    return "\n".join(out).rstrip("\n") + "\n"


def save_snapshot(db: Session, project: Project, actor: Actor) -> SnapshotOut:
    """A frozen, dated copy of the status as a doc: docs/status-YYYY-MM-DD.md (a normal doc)."""
    import json

    st = build_status(db, project, actor)
    today = date.today().isoformat()
    path = f"docs/status-{today}.md"
    n = 2
    while (engine.project_dir(project.slug) / path).exists():
        path = f"docs/status-{today}-{n}.md"
        n += 1
    body = status_markdown(st, project).split("\n", 2)[2]  # without the "# Status of" heading
    text = f"---\ntitle: {json.dumps(f'Status on {today}', ensure_ascii=False)}\n---\n\n{body}"
    out = save_file(db, project, actor, path, text)
    url = out.entity.get("url") if isinstance(getattr(out, "entity", None), dict) else None
    if url is None and getattr(out, "entity", None) is not None:
        url = getattr(out.entity, "url", None)
    return SnapshotOut(path=path, url=url)
