"""Module P.2 (SPEC-V2 P): presentations as Markdown files.

A deck is `presentations/<slug>.md` in the project folder: a Marp-compatible Markdown file that
opens in any editor (Obsidian, VS Code with Marp, `npx @marp-team/marp-cli deck.md --pdf`).

    ---
    title: "Group meeting"
    status: draft                 # draft | ready | presented
    owner: lena
    date: 2026-11-20
    duration: 15                  # minutes, for the presenter timer
    marp: true
    theme: cairn                  # Cairn's clean 16:9 theme (Marp uses `default` if it is missing)
    paginate: true
    size: "16:9"
    math: katex
    footer: "Snow lab"
    sources: ["[[unet-v3]]"]      # backlinks for Obsidian; Marp ignores unknown keys
    freeze: false                 # true = "Refresh from data" is off (the talk was given)
    ---

    <!-- _class: lead -->

    # Group meeting

    ---

    [//]: # (cairn:ref run:01JD...)

    ## UNet v3 is the best model so far

    [//]: # (cairn:data item:run:01JD... sha:7c1e9a2b3c4d)
    | Metric | Value |
    |---|---|
    | rmse | 0.84 |
    [//]: # (cairn:end)

    Most of the gain is over mountains.

    <!--
    Speaker notes are plain HTML comments (the Marp convention).
    -->

Rules (from the research notes, SPEC-V2 P.2):
- Slides are split by a `---` line with blank lines around it.
- Machine markers are hidden link-reference lines `[//]: # (cairn:...)`, never HTML comments:
  Marp turns every HTML comment that is not a directive into a speaker note.
- Generated tables and lists live in data blocks (`cairn:data <key> sha:<hash>` ... `cairn:end`).
  "Refresh from data" replaces a block only when its text still has that hash (nobody edited
  it). An edited block is kept unless the person picks "take new"; "keep mine" writes `pinned`
  into the marker, so the next refresh does not ask again. Text outside blocks, notes and the
  slide order are never changed. `freeze: true` or `status: presented` turns refresh off.
- Every write goes through the Files API (`files.put_raw`): editors only, one event, one commit.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from datetime import date
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn import entities
from cairn.auth import Actor
from cairn.models import Attachment, Issue, Link, Presentation, Project, Run
from cairn.permissions import visibility_for
from cairn.status import (
    OPEN_ISSUES,
    StatusOut,
    build_status,
    edit_front_matter,
    figure_dict,
    figure_of,
    flat_metrics,
    fmt_num,
    goal_arrow,
    lead_text,
    resolve_ref,
    save_file,
)
from cairn.vault import engine
from cairn.vault.fmt import parse_file, slugify

DECKS_DIR = "presentations"
DECK_STATUSES = ("draft", "ready", "presented")
SLIDE_TYPES = (
    "finding",
    "run",
    "dataset",
    "decision",
    "chapter",
    "attachment",
    "submission",
    "issue",
    "idea",
    "task",
    "doc",
    "paper",
    "thread",
)
NEXT_STEPS_ON_A_SLIDE = 5
RESULT_SLIDES = 6
MODEL_GROUP_SLIDES = 3
EVIDENCE_ON_A_SLIDE = 4  # names on a result slide, then "and N more"
GROUP_METRIC_ROWS = 6  # metric rows on a group slide
RUNS_PER_BACKUP_SLIDE = 9  # rows of the "Backup: all runs" table per slide
BACKUP_RUN_SLIDES = 3
# Generated slides with tables use the `dense` class (smaller text, so long run names fit).
# The deck's `style:` defines it too, so it also works in Marp CLI and older themes.
DENSE = "<!-- _class: dense -->"
DENSE_STYLE = (
    "section.dense { font-size: 22px; padding: 48px 64px; } "
    "section.dense h2 { font-size: 1.3em; } "
    "section.dense table { font-size: 0.85em; }"
)

# --------------------------------------------------------------------------- schemas


class DeckIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    source: str = Field("status", pattern="^(status|refs|empty)$")
    refs: list[str] = Field(default_factory=list, max_length=100)
    event: str = Field("", max_length=200)
    duration: int | None = Field(None, ge=1, le=600)


class SlideIn(BaseModel):
    deck: str = Field(min_length=1, max_length=300, description="deck path or slug")
    ref: str | None = Field(None, max_length=300)
    markdown: str | None = Field(None, max_length=50_000)
    figure: str | None = Field(None, max_length=64, description="an image attachment of the item")
    after: int | None = Field(None, ge=0, description="put the slide after this slide (1 = first)")


class DeckOut(BaseModel):
    path: str
    title: str
    slides: int
    url: str
    status: str = "draft"
    date: str | None = None
    event: str = ""
    updated: str | None = None


class RefreshIn(BaseModel):
    deck: str = Field(min_length=1, max_length=300, description="deck path or slug")
    dry_run: bool = True  # only show what would change
    take: list[str] = Field(default_factory=list, max_length=200)  # edited blocks: take new
    keep: list[str] = Field(default_factory=list, max_length=200)  # edited blocks: keep mine


class BlockChange(BaseModel):
    key: str
    # same: no change; update: new data, the block was not edited; edited: the person changed
    # the block (kept unless in `take`); take: edited, but the new data is taken; keep: edited,
    # kept, and marked `pinned`; pinned: kept earlier with "keep mine" (not asked again);
    # gone: the item or section has no data now, or it is private (the block is kept)
    status: str
    old: str
    new: str | None = None
    slide: int | None = None  # 1-based slide number


class RefreshOut(BaseModel):
    path: str
    blocks: list[BlockChange]
    diff: str  # unified diff of the file (what a refresh writes)
    written: bool
    frozen: bool = False  # freeze: true or status: presented -> nothing is refreshed
    warnings: list[str] = []  # e.g. old numbers in your own text


class LintItem(BaseModel):
    slide: int | None = None
    level: str = "warn"  # warn | info
    message: str


class Talk(BaseModel):
    date: str
    by: str = ""
    commit: str = ""
    event: str = ""


class DeckInfo(DeckOut):
    owner: str = ""
    duration: int | None = None
    freeze: bool = False
    theme: str = ""
    presented: list[Talk] = []
    sources: list[str] = []
    blocks: int = 0
    warnings: list[LintItem] = []
    # image paths in the deck (relative to presentations/) -> URL in the app, for the preview
    images: dict[str, str] = {}


class MetaIn(BaseModel):
    status: str | None = Field(None, pattern="^(draft|ready|presented)$")
    freeze: bool | None = None
    duration: int | None = Field(None, ge=0, le=600)  # 0 = remove
    event: str | None = Field(None, max_length=200)
    date: str | None = Field(None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    title: str | None = Field(None, min_length=1, max_length=200)


class PresentedIn(BaseModel):
    event: str = Field("", max_length=200)


class DuplicateIn(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=200)


# --------------------------------------------------------------------------- file helpers


def deck_path(key: str) -> str:
    key = (key or "").strip().strip("/")
    if not key.startswith(f"{DECKS_DIR}/"):
        key = f"{DECKS_DIR}/{key}"
    if not key.endswith(".md"):
        key += ".md"
    parts = key.split("/")
    if ".." in parts or len(parts) != 2 or not parts[1][:-3].strip() or parts[1].startswith("."):
        raise HTTPException(400, "Use a deck name such as presentations/group-meeting.md.")
    return key


def deck_url(project: Project, path: str) -> str:
    """The deck page (slides, editor and Present mode); the file itself is under All files."""
    name = path.removeprefix(f"{DECKS_DIR}/").removesuffix(".md")
    return f"/p/{project.slug}/presentations/{name}"


def _read_deck(project: Project, path: str) -> str:
    full = engine.project_dir(project.slug) / path
    if not full.is_file():
        raise HTTPException(404, "This presentation does not exist.")
    return full.read_text("utf-8", errors="replace")


def _front(text: str) -> dict[str, Any]:
    try:
        return parse_file(text)[0]
    except ValueError:
        return {}


_HR = re.compile(r"^ {0,3}(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def split_slides(text: str) -> tuple[str, list[str]]:
    """(front matter block incl. its `---` lines, [raw slide texts]). Like Marp: a slide break
    is a thematic break (`---`, `***`, `___`) outside code; `---` right under a text line is a
    heading underline, not a break."""
    body = text.replace("\r\n", "\n")
    head = ""
    m = re.match(r"^---\n(?:.*\n)*?(?:---|\.\.\.)[ \t]*(?:\n|$)", body)
    if m:
        head, body = body[: m.end()], body[m.end() :]
    slides: list[list[str]] = [[]]
    fence: str | None = None
    prev_blank = True
    for line in body.split("\n"):
        f = _FENCE.match(line)
        if f:
            mark = f.group(1)
            if fence is None:
                fence = mark[0] * 3
            elif line.strip().startswith(fence):
                fence = None
        if (
            fence is None
            and not f
            and _HR.match(line)
            and (prev_blank or not line.lstrip().startswith("-"))
        ):
            slides.append([])
            prev_blank = True
            continue
        slides[-1].append(line)
        prev_blank = not line.strip()
    return head, ["\n".join(s) for s in slides]


def count_slides(text: str) -> int:
    _head, slides = split_slides(text)
    return len([s for s in slides if s.strip()])


def _title_of(text: str, fallback: str) -> str:
    t = _front(text).get("title")
    return str(t) if t else fallback


# --------------------------------------------------------------------------- data blocks
#
#   [//]: # (cairn:data models sha:1a2b3c4d5e6f)
#   | Group | Best run | ... |
#   [//]: # (cairn:end)
#
# "pinned" after the sha ("keep mine") means: never replace this block in a refresh.

DATA_BLOCK = re.compile(
    r"(?m)^\[//\]: # \(cairn:data (?P<key>[^\s)]+) sha:(?P<sha>[0-9a-f]{6,64})(?P<flags>(?: [a-z]+)*)\)[ \t]*\n"
    r"(?P<body>(?:.*\n)*?)"
    r"\[//\]: # \(cairn:end\)[ \t]*$"
)
REF_MARKER = re.compile(r"(?m)^\[//\]: # \(cairn:ref (?P<type>[a-z_]+):(?P<id>[^\s)]+)\)[ \t]*$")


def block_sha(body: str) -> str:
    return hashlib.sha256(body.strip("\n").encode("utf-8")).hexdigest()[:12]


def data_block(key: str, body: str, *, pinned: bool = False) -> str:
    body = body.strip("\n")
    flag = " pinned" if pinned else ""
    # blank lines around the body: a marker line right after text would be shown as text
    return (
        f"[//]: # (cairn:data {key} sha:{block_sha(body)}{flag})\n\n{body}\n\n[//]: # (cairn:end)"
    )


# --------------------------------------------------------------------------- generated text


def _cell(s: Any) -> str:
    return str(s if s is not None else "").replace("|", "\\|").replace("\n", " ").strip()


def join_wrapped(text: str | None) -> str:
    """Join the soft-wrapped lines of each paragraph. Marp turns a single newline into a line
    break, so text wrapped at about 100 columns would show ragged lines on a slide. Lists,
    headings, tables, quotes and code keep their lines."""
    out: list[str] = []
    in_code = False
    for line in (text or "").splitlines():
        s = line.strip()
        if s.startswith("```"):
            in_code = not in_code
            out.append(line)
            continue
        structural = in_code or not s or bool(re.match(r"([-*+>|#]|\d+[.)])\s?", s))
        prev = out[-1].strip() if out else ""
        prev_plain = bool(prev) and not re.match(r"([-*+>|#]|\d+[.)]|```)", prev)
        if not structural and prev_plain and not out[-1].endswith("  ") and not in_code:
            out[-1] = out[-1].rstrip() + " " + s
        else:
            out.append(line)
    return "\n".join(out)


def signed_metric(name: str, best: float, base: float) -> bool:
    """True for a metric whose sign matters (a bias, a mean error) or a value that crosses 0:
    then the deck shows an absolute difference, not a % change."""
    low = name.lower().rsplit("/", 1)[-1]
    return "bias" in low or low in ("me", "mean_error") or best < 0 or base < 0


class _Gen:
    """Builds the generated text of data blocks for one deck (status computed once)."""

    def __init__(self, db: Session, project: Project, actor: Actor) -> None:
        self.db, self.project, self.actor = db, project, actor
        self._st: StatusOut | None = None

    @property
    def st(self) -> StatusOut:
        if self._st is None:
            self._st = build_status(self.db, self.project, self.actor)
        return self._st

    def block(self, key: str) -> str | None:
        """The generated text of block `key` now (None = no data now, or not visible)."""
        if key.startswith("item:"):
            return self.item(key.removeprefix("item:"))
        if key.startswith("group:"):
            return self.group(key.removeprefix("group:"))
        if key.startswith("metrics:") and key.removeprefix("metrics:").isdigit():
            return self.b_metrics(int(key.removeprefix("metrics:")))
        fn = getattr(self, f"b_{key}", None)
        return fn() if fn is not None else None

    # ---- status blocks
    def b_goal(self) -> str | None:
        """The project goal (description or Start here), then the Status summary ("where we
        stand") when there is one."""
        goal = join_wrapped(self.st.goal).strip()
        summary = join_wrapped(self.st.summary).strip()
        if goal and summary and goal != summary:
            return f"{goal}\n\n**Where we stand:** {summary}"
        return goal or summary or None

    def b_tldr(self) -> str | None:
        st = self.st
        lines: list[str] = []
        for g in [g for g in st.models.groups if g.best is not None and g.delta_pct is not None][
            :2
        ]:
            bv = next((x["best"] for x in g.metrics if x["name"] == g.metric), None)
            av = next((x["baseline"] for x in g.metrics if x["name"] == g.metric), None)
            arrow = goal_arrow(g.goal)
            lines.append(
                f"- **{g.best.title if g.best else ''}**: {g.metric} {arrow} {fmt_num(bv)} vs "
                f"{fmt_num(av)} for {g.baseline.title if g.baseline else 'the baseline'} "
                f"({g.delta_pct:+g} %)" + _warn_suffix(g.best)
            )
        shown = [i for i in st.results.items if i.status in ("checked", "published")]
        n_res = len(shown) + (st.results.more if not st.results.pinned else 0)
        n_ok = len([i for i in shown if (i.extra or {}).get("checked")])
        if n_res:
            line = f"- {n_res} result{'s' if n_res != 1 else ''} shared"
            if n_ok == n_res:
                line = f"- {n_res} checked result{'s' if n_res != 1 else ''}"
            elif n_ok:
                line += f", {n_ok} checked by a teammate"
            else:
                line += ", none checked by a teammate yet"
            n_warn = len([i for i in shown if (i.extra or {}).get("warnings")])
            if n_warn:
                line += f" (⚠ {n_warn} with a caveat)"
            lines.append(line)
        n_data = len(st.data.items) + (st.data.more if not st.data.pinned else 0)
        if n_data:
            lines.append(f"- {n_data} dataset{'s' if n_data != 1 else ''} in use")
        n_q = len(st.questions.items) + st.questions.more
        if n_q:
            lines.append(f"- {n_q} open question{'s' if n_q != 1 else ''}")
        return "\n".join(lines) or None

    def b_data(self) -> str | None:
        items = self.st.data.items[:8]
        if not items:
            return None
        cols = [
            (label, fn)
            for label, fn in (
                ("Resolution", lambda e: e.get("resolution")),
                (
                    "Coverage",
                    lambda e: " · ".join(x for x in (e.get("coverage"), e.get("where")) if x),
                ),
                ("Role", lambda e: e.get("role")),
            )
            if any(fn(i.extra or {}) for i in items)
        ]
        rows = [
            "| Dataset | " + " | ".join(c[0] for c in cols) + " |",
            "|---|" + "---|" * len(cols),
        ]
        warn: list[str] = []
        for i in items:
            e = i.extra or {}
            rows.append(
                f"| **{_cell(i.title)}** | " + " | ".join(_cell(fn(e)) for _l, fn in cols) + " |"
            )
            n = int(e.get("open_issues") or 0)
            if n:
                warn.append(f"⚠ {i.title}: {n} open issue{'s' if n != 1 else ''}")
        if warn:
            rows += ["", *(w + "  " for w in warn[:-1]), warn[-1]]
        return "\n".join(rows)

    def b_models(self) -> str | None:
        st = self.st
        groups = [g for g in st.models.groups if g.best is not None]
        if not groups:
            return None
        m = st.models.metric or "metric"
        rows = [f"| Group | Best run | {m} | Baseline | {m} |", "|---|---|---|---|---|"]
        warn: list[str] = []
        for g in groups[:8]:
            best = next((x["best"] for x in g.metrics if x["name"] == m), None)
            base = next((x["baseline"] for x in g.metrics if x["name"] == m), None)
            flag = " ⚠" if g.best is not None and (g.best.extra or {}).get("warnings") else ""
            rows.append(
                f"| {_cell(g.group)} | {_cell(g.best.title if g.best else '')}{flag} | "
                f"{'' if best is None else fmt_num(best)} | "
                f"{_cell(g.baseline.title if g.baseline else '')} | "
                f"{'' if base is None else fmt_num(base)} |"
            )
            if flag and g.best is not None:
                warn.append(f"⚠ {g.best.title}: {(g.best.extra or {})['warnings'][0]}")
        if warn:
            rows += [
                "",
                *(w + "  " for w in warn[:2]),
                *([] if len(warn) <= 2 else [f"⚠ and {len(warn) - 2} more"]),
            ]
            rows[-1] = rows[-1].rstrip()
        return "\n".join(rows)

    def group(self, gslug: str) -> str | None:
        g = next((g for g in self.st.models.groups if slugify(g.group, 60, "group") == gslug), None)
        if g is None or g.best is None:
            return None
        arrow = goal_arrow(g.goal)
        base = g.baseline.title if g.baseline else "Baseline"
        if g.baseline is not None and not g.baseline_named:
            base = f"Compared to: {base}"
        rows = [f"| Metric | {_cell(g.best.title)} | {_cell(base)} | Change |", "|---|---|---|---|"]
        metrics = sorted(g.metrics, key=lambda x: x["name"] != g.metric)[:GROUP_METRIC_ROWS]
        for x in metrics:
            change = ""
            b, a = x["best"], x["baseline"]
            if b is not None and a is not None and signed_metric(x["name"], b, a):
                # A % change of a signed value near 0 (a bias) has no clear meaning.
                change = f"{b - a:+.3g}"
            elif b is not None and a not in (None, 0):
                d = round((b - a) / abs(a) * 100, 1)
                if x["name"] == g.metric and g.delta_pct is not None:
                    d = g.delta_pct
                change = f"{d:+g} %"
            name = f"**{x['name']}** {arrow}" if x["name"] == g.metric else x["name"]
            rows.append(f"| {_cell(name)} | {fmt_num(b)} | {fmt_num(a)} | {change} |")
        c = g.counts
        extra = ", ".join(f"{c[k]} {k}" for k in ("running", "failed") if c.get(k))
        hidden = len(g.metrics) - len(metrics)
        more = (
            f" {hidden} more metric{'s' if hidden != 1 else ''} on the run page."
            if hidden > 0
            else ""
        )
        tail = f"\n\n{g.runs} runs in this group" + (f" ({extra})" if extra else "") + "." + more
        warns = (g.best.extra or {}).get("warnings") or []
        if warns:
            tail += "\n\n" + "  \n".join(f"⚠ {w}" for w in warns[:2])
        return "\n".join(rows) + tail

    def b_decisions(self) -> str | None:
        return "\n".join(f"- {i.title}" for i in self.st.decisions.items[:8]) or None

    def b_questions(self) -> str | None:
        def line(i: Any) -> str:
            kind = {"thread": "discussion", "issue": "issue"}.get(i.type, i.type)
            title = re.sub(r"^#\d+ ", "", i.title)
            return f"- {title} ({kind}" + (f" #{i.number})" if i.number else ")")

        return "\n".join(line(i) for i in self.st.questions.items[:8]) or None

    def b_next(self) -> str | None:
        sec = self.st.next_steps
        items = sec.items[:NEXT_STEPS_ON_A_SLIDE]
        if not items:
            return None
        more = len(sec.items) + sec.hidden + sec.more - len(items)
        tail = [f"- … and {more} more on the Tasks page"] if more > 0 else []

        def line(i: Any) -> str:
            bits = [x for x in ((i.extra or {}).get("assignee"), (i.extra or {}).get("due")) if x]
            return f"- {i.title}" + (f" ({', '.join(bits)})" if bits else "")

        return "\n".join([line(i) for i in items] + tail)

    def b_metrics(self, page: int = 1) -> str | None:
        """Backup slides: the done runs of the groups on the status, with their main metric,
        RUNS_PER_BACKUP_SLIDE rows per slide (`metrics`, `metrics:2`, ...)."""
        runs, cols = self._backup_runs()
        if not runs or not cols:
            return None
        per = RUNS_PER_BACKUP_SLIDE
        chunk = runs[(page - 1) * per : page * per]
        if not chunk:
            return None
        rows = ["| Run | Group | " + " | ".join(cols) + " |", "|---|---|" + "---|" * len(cols)]
        for r in chunk:
            fm = flat_metrics(r)
            rows.append(
                f"| {_cell(r.name)} | {_cell(r.group)} | "
                + " | ".join(fmt_num(fm.get(c)) for c in cols)
                + " |"
            )
        last_page = min(BACKUP_RUN_SLIDES, -(-len(runs) // per))
        if page == last_page and len(runs) > page * per:
            rows += ["", f"… and {len(runs) - page * per} more runs on the Runs page."]
        return "\n".join(rows)

    def metric_pages(self) -> int:
        runs, cols = self._backup_runs()
        if not runs or not cols:
            return 0
        return min(BACKUP_RUN_SLIDES, -(-len(runs) // RUNS_PER_BACKUP_SLIDE))

    def _backup_runs(self) -> tuple[list[Run], list[str]]:
        if getattr(self, "_runs_cache", None) is not None:
            return self._runs_cache  # type: ignore[has-type]
        self._runs_cache = self._backup_runs_now()
        return self._runs_cache

    def _backup_runs_now(self) -> tuple[list[Run], list[str]]:
        st = self.st
        vis = visibility_for(self.db, self.project, self.actor)
        names = {g.group for g in st.models.groups}
        runs = [
            r
            for r in self.db.scalars(
                select(Run).where(Run.project_id == self.project.id, Run.status == "done")
            )
            if (r.group or "(no group)") in names and vis.allows("run", r.id)
        ]
        runs.sort(key=lambda r: ((r.group or "").lower(), r.name.lower()))
        m = st.models.metric
        if not runs or not m:
            return [], []
        others: list[str] = []
        for r in runs:
            for k in flat_metrics(r):
                if k != m and k not in others:
                    others.append(k)
        cols = [m, *others[:2]]
        # Runs that log none of these metrics (another group's own metric) would be empty rows.
        runs = [r for r in runs if any(c in flat_metrics(r) for c in cols)]
        return runs, cols

    def b_issues(self) -> str | None:
        """Backup slide: open issues that affect the data in use."""
        vis = visibility_for(self.db, self.project, self.actor)
        ids = {i.id for i in self.st.data.items}
        rows = self.db.execute(
            select(Issue, Link.dst_id)
            .join(Link, Link.src_id == Issue.id)
            .where(
                Link.project_id == self.project.id,
                Link.src_type == "issue",
                Link.rel == "affects",
                Link.dst_type == "dataset",
                Issue.status.in_(OPEN_ISSUES),
            )
        )
        names = {i.id: i.title for i in self.st.data.items}
        out = ["| Issue | Dataset | Severity |", "|---|---|---|"]
        seen = 0
        for issue, dst in rows:
            if dst in ids and vis.allows("issue", issue.id):
                out.append(
                    f"| {_cell(entities.entity_title('issue', issue))} | {_cell(names.get(dst))} | {_cell(issue.severity)} |"
                )
                seen += 1
        return "\n".join(out) if seen else None

    # ---- item slides
    def item(self, ref: str, figure: str | None = None) -> str | None:
        try:
            return item_slide(self.db, self.project, self.actor, ref, figure=figure)[2]
        except HTTPException:
            return None


def item_slide(
    db: Session, project: Project, actor: Actor, ref: str, *, figure: str | None = None
) -> tuple[str, str, str]:
    """(type:id, title, generated body) of a slide about an item: its main text, figure,
    numbers and evidence. Raises 404 when the item is gone or not visible to `actor`."""
    hit = resolve_ref(db, project, ref)
    if hit is None:
        raise HTTPException(404, "This item was not found.")
    t, rid = hit
    row = entities.get_entity(db, project.id, t, rid)
    vis = visibility_for(db, project, actor)
    if row is None or not vis.allows(t, row.id):
        raise HTTPException(404, "This item was not found.")
    title = entities.entity_title(t, row)
    lines: list[str] = []
    fig: dict[str, Any] | None = None
    if figure:
        a = db.get(Attachment, figure)
        ok = a is not None and a.project_id == project.id and a.content_type.startswith("image/")
        if ok and not (a.target_type == t and a.target_id == row.id) and t != "attachment":
            ok = False
        if not ok:
            raise HTTPException(404, "This figure was not found.")
        fig = figure_dict(project, a)
    if t == "finding":
        if row.body:
            lines += [lead_text(row.body, 300), ""]
        fig = fig or figure_of(db, project, row).get("figure")
        if fig:
            lines += [f"![bg right:42% fit]({fig.get('file') or fig['url']})", ""]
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
                shown = names[:EVIDENCE_ON_A_SLIDE]
                more = len(names) - len(shown)
                tail = f" and {more} more" if more > 0 else ""
                lines += ["Evidence: " + ", ".join(shown) + tail, ""]
        if fig and fig.get("caption"):
            lines += [f"*Figure: {fig['caption']}*", ""]
        lines += caveats(db, project, vis, t, row)
    elif t == "run":
        m = flat_metrics(row)
        if m:
            lines += ["| Metric | Value |", "|---|---|"]
            lines += [f"| {k} | {v:g} |" for k, v in sorted(m.items())[:10]]
            lines.append("")
        if row.intent:
            lines += [lead_text(row.intent, 300), ""]
        if fig:
            lines += [f"![bg right:42% fit]({fig.get('file') or fig['url']})", ""]
        lines += caveats(db, project, vis, t, row)
    elif t == "attachment":
        if not row.content_type.startswith("image/"):
            raise HTTPException(422, "Only images can become a slide.")
        f = figure_dict(project, row)
        lines += [f"![h:460]({f['file']})", ""]
        if row.caption:
            lines += [f"*{row.caption}*", ""]
    else:
        text = ""
        for attr in ("summary", "decision", "description", "body", "why", "prompt", "abstract"):
            v = getattr(row, attr, None)
            if isinstance(v, str) and v.strip():
                text = lead_text(v, 300)
                break
        if text:
            lines += [text, ""]
        if fig:
            lines += [f"![bg right:42% fit]({fig.get('file') or fig['url']})", ""]
    return f"{t}:{row.id}", title, "\n".join(lines).strip("\n")


def _warn_suffix(item: Any) -> str:
    warns = ((item.extra or {}).get("warnings") or []) if item is not None else []
    return f" ⚠ {warns[0]}" if warns else ""


def caveats(db: Session, project: Project, vis: Any, t: str, row: Any) -> list[str]:
    """Warning lines for a run or result slide: open issues on its data or evidence, a fix made
    after it was made, a check to do again, a published result nobody else checked."""
    from cairn.api.findings import needs_recheck
    from cairn.api.steps import fixed_issues, known_issues
    from cairn.links import Ref

    ref = Ref(t, row.id)
    out: list[str] = []

    def names(hits: list[Any]) -> list[str]:
        return [
            f"#{h.issue.number}" if h.issue.number else h.issue.title
            for h in hits
            if vis.allows("issue", h.issue.id)
        ]

    opened = names(known_issues(db, project, [ref]).get(ref, []))
    if opened:
        n = len(opened)
        out.append(
            f"⚠ {n} open issue{'s' if n != 1 else ''} may affect this ({', '.join(opened[:3])})"
        )
    fixed = names(fixed_issues(db, project, [ref]).get(ref, []))
    if fixed:
        out.append(f"⚠ Made before a fix ({', '.join(fixed[:3])}); may need a re-run")
    if t == "finding":
        if row.checked_at is not None and row.id in needs_recheck(db, project, [row]):
            out.append("⚠ Needs a new check: an issue changed after the check")
        if row.status == "published" and row.checked_at is None:
            out.append("⚠ Not checked by a teammate yet")
        elif row.status == "draft":
            out.append("⚠ Draft: not shared as a result yet")
    if not out:
        return []
    return ["  \n".join(out), ""]


def slide_for(
    db: Session,
    project: Project,
    actor: Actor,
    ref: str,
    *,
    blocks: bool = True,
    figure: str | None = None,
) -> str:
    """One Marp slide (no separator) for an item. With `blocks`, the generated part is a data
    block (see refresh_deck)."""
    key, title, body = item_slide(db, project, actor, ref, figure=figure)
    head = [f"[//]: # (cairn:ref {key})", "", f"## {title}", ""]
    if blocks and body:
        body = data_block(f"item:{key}", body)
    return "\n".join(head) + "\n" + (body + "\n" if body else "")


# --------------------------------------------------------------------------- make, add


def _front_matter(
    project: Project,
    actor: Actor,
    db: Session,
    title: str,
    *,
    event: str = "",
    duration: int | None = None,
    sources: list[str] | None = None,
) -> str:
    from cairn.vault import context as vctx

    owner = vctx.handle_of(db, project.id, actor.user_id) if actor.user_id else None
    lines = [
        "---",
        f"title: {json.dumps(title, ensure_ascii=False)}",
        "status: draft",
    ]
    if owner:
        lines.append(f"owner: {json.dumps(owner, ensure_ascii=False)}")
    if event:
        lines.append(f"event: {json.dumps(event, ensure_ascii=False)}")
    lines.append(f"date: {date.today().isoformat()}")
    lines.append(f"duration: {duration or 15}")
    lines += [
        "marp: true",
        "theme: cairn",
        "paginate: true",
        'size: "16:9"',
        "math: katex",
        f"footer: {json.dumps(project.name, ensure_ascii=False)}",
        f"style: {json.dumps(DENSE_STYLE)}",
    ]
    if sources:
        lines.append(
            "sources: [" + ", ".join(json.dumps(s, ensure_ascii=False) for s in sources[:40]) + "]"
        )
    lines += ["freeze: false", "---", ""]
    return "\n".join(lines) + "\n"


def _new_path(project: Project, title: str) -> str:
    slug = slugify(title, 60, "presentation")
    path = f"{DECKS_DIR}/{slug}.md"
    n = 2
    while (engine.project_dir(project.slug) / path).exists():
        path = f"{DECKS_DIR}/{slug}-{n}.md"
        n += 1
    return path


def _sources(db: Session, project: Project, refs: list[tuple[str, str]]) -> list[str]:
    from cairn.vault import context as vctx

    out: list[str] = []
    for t, i in refs:
        link = vctx.ref_link(db, project.id, t, i)
        if link and link not in out:
            out.append(str(link))
    return out


def make_deck(
    db: Session,
    project: Project,
    actor: Actor,
    title: str,
    source: str,
    refs: list[str],
    *,
    event: str = "",
    duration: int | None = None,
) -> DeckOut:
    """A new draft deck. source "status": the 10-slide "from Status" template; "refs": one slide
    per item; "empty": the title slide only."""
    path = _new_path(project, title)
    today = date.today().isoformat()
    who = (actor.user.name if actor.user is not None else "") or ""
    byline = " · ".join(x for x in (who, event or project.name, today) if x)
    slides = [f"<!-- _class: lead -->\n<!-- _paginate: false -->\n\n# {title}\n\n{byline}\n"]
    used: list[tuple[str, str]] = []
    if source == "status":
        gen = _Gen(db, project, actor)
        st = gen.st

        def section(heading: str, key: str, dense: bool = False) -> None:
            body = gen.block(key)
            if body is not None:
                cls = f"{DENSE}\n\n" if dense else ""
                slides.append(f"{cls}## {heading}\n\n{data_block(key, body)}\n")

        section("Goal", "goal")
        section("TL;DR", "tldr")
        section("Data now", "data", dense=len(st.data.items) > 4)
        section("Models", "models", dense=True)
        for g in [g for g in st.models.groups if g.best is not None and g.baseline is not None][
            :MODEL_GROUP_SLIDES
        ]:
            key = f"group:{slugify(g.group, 60, 'group')}"
            body = gen.block(key)
            if body is not None and g.best is not None:
                other = "the baseline" if g.baseline_named else "another run"
                head = f"{g.group}: {g.best.title} vs {other}"
                if len(head) > 48:  # one line on the slide; the table names the run
                    head = f"{g.group}: best run vs {other}"
                slides.append(
                    f"[//]: # (cairn:ref run:{g.best.id})\n\n{DENSE}\n\n"
                    f"## {head}\n\n{data_block(key, body)}\n"
                )
        for r in st.results.items[:RESULT_SLIDES]:
            slides.append(slide_for(db, project, actor, f"finding:{r.id}"))
            used.append(("finding", r.id))
        section("Decisions in force", "decisions")
        section("Where we need input", "questions")
        section("Next steps", "next")
        pages = gen.metric_pages()
        backup = [
            (
                "Backup: all runs" + (f" ({p} of {pages})" if pages > 1 else ""),
                "metrics" if p == 1 else f"metrics:{p}",
            )
            for p in range(1, pages + 1)
        ]
        backup.append(("Backup: open data issues", "issues"))
        extra = [(h, k, gen.block(k)) for h, k in backup]
        extra = [(h, k, b) for h, k, b in extra if b is not None]
        if extra:
            slides.append("<!-- _class: lead -->\n<!-- _paginate: false -->\n\n# Backup\n")
            for h, k, b in extra:
                slides.append(f"{DENSE}\n\n## {h}\n\n{data_block(k, b or '')}\n")
        used += [("dataset", i.id) for i in st.data.items[:8]]
        used += [("run", g.best.id) for g in st.models.groups if g.best is not None][:4]
    elif source == "refs":
        if not refs:
            raise HTTPException(422, "Pick at least one item for the slides.")
        for ref in refs:
            slides.append(slide_for(db, project, actor, ref))
            hit = resolve_ref(db, project, ref)
            if hit:
                used.append(hit)
    front = _front_matter(
        project,
        actor,
        db,
        title,
        event=event,
        duration=duration,
        sources=_sources(db, project, used),
    )
    text = front + "\n---\n\n".join(s.rstrip() + "\n" for s in slides)
    save_file(db, project, actor, path, text)
    sync_index(db, project)
    return _deck_out(project, path, text)


def add_slide(
    db: Session,
    project: Project,
    actor: Actor,
    deck: str,
    ref: str | None,
    markdown: str | None,
    *,
    figure: str | None = None,
    after: int | None = None,
) -> DeckOut:
    """Add a slide about an item (or with the given Markdown) at the end of a deck, or after
    slide `after`. The item is added to `sources:` in the front matter."""
    if not ref and not (markdown or "").strip():
        raise HTTPException(422, "Give an item (ref) or the Markdown of the slide.")
    path = deck_path(deck)
    full = engine.project_dir(project.slug) / path
    if not full.is_file():
        raise HTTPException(404, "This presentation does not exist. Make it first.")
    slide = (
        slide_for(db, project, actor, ref, figure=figure)
        if ref
        else (markdown or "").strip() + "\n"
    )
    text = full.read_text("utf-8")
    if after is None:
        new = text.rstrip("\n") + "\n\n---\n\n" + slide
    else:
        head, slides = split_slides(text)
        pos = min(max(after, 0), len(slides))
        chunks = [s.strip("\n") for s in slides]
        chunks.insert(pos, slide.strip("\n"))
        chunks = [c for c in chunks if c.strip()]
        new = head + "\n" + "\n\n---\n\n".join(chunks) + "\n"
    if ref:
        hit = resolve_ref(db, project, ref)
        link = _sources(db, project, [hit])[0] if hit else None
        fm = _front(new)
        cur = fm.get("sources") if isinstance(fm.get("sources"), list) else []
        if link and link not in [str(x) for x in cur] and len(cur) < 60:
            new = edit_front_matter(new, [(("sources",), [*map(str, cur), link])])
    save_file(db, project, actor, path, new)
    sync_index(db, project)
    return _deck_out(project, path, new)


def _deck_out(project: Project, path: str, text: str) -> DeckOut:
    fm = _front(text)
    status = str(fm.get("status") or "draft")
    d = fm.get("date")
    return DeckOut(
        path=path,
        title=str(fm.get("title") or path.removeprefix(f"{DECKS_DIR}/").removesuffix(".md")),
        slides=count_slides(text),
        url=deck_url(project, path),
        status=status if status in DECK_STATUSES else "draft",
        date=str(d) if d else None,
        event=str(fm.get("event") or ""),
    )


def list_decks(project: Project) -> list[DeckOut]:
    from datetime import UTC, datetime

    pdir = engine.project_dir(project.slug) / DECKS_DIR
    out: list[DeckOut] = []
    if not pdir.is_dir():
        return out
    for f in sorted(pdir.glob("*.md")):
        if f.is_symlink() or not f.is_file():
            continue
        text = f.read_text("utf-8", errors="replace")
        d = _deck_out(project, f"{DECKS_DIR}/{f.name}", text)
        d.updated = datetime.fromtimestamp(f.stat().st_mtime, tz=UTC).isoformat()
        out.append(d)
    out.sort(key=lambda d: d.updated or "", reverse=True)
    return out


def sync_index(db: Session, project: Project) -> None:
    """Keep the `presentations` table (an index of the deck files) in step with the folder."""
    try:
        decks = {d.path: d for d in list_decks(project)}
        rows = {
            r.path: r
            for r in db.scalars(select(Presentation).where(Presentation.project_id == project.id))
        }
        changed = False
        for path, d in decks.items():
            slug = path.removeprefix(f"{DECKS_DIR}/").removesuffix(".md")[:200]
            r = rows.get(path)
            if r is None:
                db.add(
                    Presentation(
                        project_id=project.id,
                        slug=slug,
                        title=d.title[:500],
                        path=path,
                        slide_count=d.slides,
                    )
                )
                changed = True
            elif (r.title, r.slide_count, r.slug) != (d.title[:500], d.slides, slug):
                r.title, r.slide_count, r.slug = d.title[:500], d.slides, slug
                changed = True
        for path, r in rows.items():
            if path not in decks:
                db.delete(r)
                changed = True
        if changed:
            db.commit()
    except Exception:  # noqa: BLE001 - the index is a cache; the files are the truth
        db.rollback()


# --------------------------------------------------------------------------- refresh


def _slide_number(text: str, offset: int) -> int:
    """The 1-based number of the slide at `offset` (empty slides are not counted)."""
    _head, before = split_slides(text[:offset])
    return len([x for x in before[:-1] if x.strip()]) + 1


_NUM = re.compile(r"(?<![\w.])[-−]?\d+(?:\.\d+)?(?![\w.])")


def _numbers(text: str) -> set[str]:
    return {
        m.group(0).replace("−", "-")
        for m in _NUM.finditer(text or "")
        if any(c in m.group(0) for c in ".")
    }


def frozen(fm: dict[str, Any]) -> bool:
    return fm.get("freeze") is True or str(fm.get("status") or "") == "presented"


def refresh_deck(
    db: Session,
    project: Project,
    actor: Actor,
    deck: str,
    *,
    dry_run: bool,
    take: list[str],
    keep: list[str] | None = None,
) -> RefreshOut:
    keep = keep or []
    path = deck_path(deck)
    text = _read_deck(project, path)
    if frozen(_front(text)):
        return RefreshOut(path=path, blocks=[], diff="", written=False, frozen=True)
    gen = _Gen(db, project, actor)
    changes: list[BlockChange] = []
    pieces: list[str] = []
    warnings: list[str] = []
    pos = 0
    for m in DATA_BLOCK.finditer(text):
        key, sha, body = m.group("key"), m.group("sha"), m.group("body").strip("\n")
        is_pinned = "pinned" in (m.group("flags") or "").split()
        new = gen.block(key)
        edited = block_sha(body) != sha
        slide = _slide_number(text, m.start())
        if new is None:
            status, out = "gone", m.group(0)
        elif new.strip("\n") == body and not edited:
            status, out = "same", m.group(0)
        elif key in take:
            status, out = "take", data_block(key, new)
        elif is_pinned:
            status, out = "pinned", m.group(0)
        elif not edited:
            status, out = "update", data_block(key, new)
        elif key in keep:
            # keep the person's text; mark it so the next refresh does not ask again
            status, out = (
                "keep",
                f"[//]: # (cairn:data {key} sha:{sha} pinned)\n\n{body}\n\n[//]: # (cairn:end)",
            )
        else:
            status, out = "edited", m.group(0)
        if new is None and key.startswith("item:"):
            warnings.append(
                f"Slide {slide}: the item of this slide was deleted or is private. The slide was not changed."
            )
        if status in ("update", "take") and new is not None:
            old_nums = _numbers(body) - _numbers(new)
            if old_nums:
                outside = _outside_blocks_of_slide(text, slide)
                stale = sorted(
                    n for n in old_nums if re.search(rf"(?<![\w.]){re.escape(n)}(?![\w.])", outside)
                )
                if stale:
                    warnings.append(
                        f"Slide {slide}: your text still says {', '.join(stale[:4])}, but the "
                        "numbers changed. Check the text around the table."
                    )
        changes.append(BlockChange(key=key, status=status, old=body, new=new, slide=slide))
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
        save_file(db, project, actor, path, new_text)  # one edit: one event, one git commit
        sync_index(db, project)
        written = True
    return RefreshOut(path=path, blocks=changes, diff=diff, written=written, warnings=warnings)


def _outside_blocks_of_slide(text: str, slide: int) -> str:
    _head, slides = split_slides(text)
    real = [s for s in slides if s.strip()]
    if not 1 <= slide <= len(real):
        return ""
    s = DATA_BLOCK.sub("", real[slide - 1] + "\n")
    return re.sub(r"<!--[\s\S]*?-->", "", s)


# --------------------------------------------------------------------------- info, lint, meta

DIRECTIVES = {
    "theme", "author", "description", "headingDivider", "image", "keywords", "lang", "marp",
    "math", "size", "style", "title", "url", "paginate", "header", "footer", "class",
    "backgroundColor", "backgroundImage", "backgroundPosition", "backgroundRepeat",
    "backgroundSize", "color", "transition", "fit",
}  # fmt: skip


def lint_deck(db: Session, project: Project, text: str) -> list[LintItem]:
    """Problems to fix before presenting (shown on the deck page; never changes the file)."""
    out: list[LintItem] = []
    pdir = engine.project_dir(project.slug)
    _head, slides = split_slides(text)
    real = [s for s in slides if s.strip()]
    for n, s in enumerate(real, start=1):
        for cm in re.finditer(r"<!--([\s\S]*?)-->", s):
            inner = cm.group(1).strip()
            lines = [ln.strip() for ln in inner.splitlines() if ln.strip()]
            if not lines:
                continue
            keyish = [re.match(r"^(_?)([A-Za-z][\w-]*)\s*:", ln) for ln in lines]
            is_directive = [bool(k and k.group(2) in DIRECTIVES) for k in keyish]
            if any(is_directive) and not all(is_directive):
                out.append(
                    LintItem(
                        slide=n,
                        message="A speaker note has a line like “class: …”. Marp may read it as a setting. Start the note with other text.",
                    )
                )
            elif (
                not any(is_directive)
                and keyish[0] is not None
                and len(lines) == 1
                and keyish[0].group(2).lower() not in ("note", "notes")
            ):
                out.append(
                    LintItem(
                        slide=n,
                        level="info",
                        message=f"The note “{lines[0][:40]}” looks like a setting (key: value). Marp shows it as a note, which is fine if you meant that.",
                    )
                )
            if inner.startswith("[agent draft]"):
                out.append(
                    LintItem(
                        slide=n,
                        level="info",
                        message="The speaker notes are an agent draft. Read them before the talk.",
                    )
                )
        for im in re.finditer(r"!\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)", s):
            src = im.group(1).strip("<>")
            if re.match(r"^(https?:)?//", src):
                out.append(
                    LintItem(
                        slide=n,
                        message=f"The image {src[:60]} is on another website. Cairn does not load it (privacy). Upload it to the project instead.",
                    )
                )
            elif not src.startswith(("data:", "/api/", "attachment:")):
                target = (pdir / DECKS_DIR / src).resolve()
                inside = str(target).startswith(str(pdir.resolve()))
                if not inside or not target.is_file():
                    out.append(
                        LintItem(
                            slide=n,
                            message=f"The image {src[:60]} was not found in the project folder.",
                        )
                    )
        if re.search(r"!\[\[[^\]]+\]\]", s):
            out.append(
                LintItem(
                    slide=n,
                    message="Marp cannot show Obsidian embeds like ![[figure.png]]. Write ![](../attachments/figure.png) instead.",
                )
            )
        for rm in REF_MARKER.finditer(s):
            if entities.get_entity(db, project.id, rm.group("type"), rm.group("id")) is None:
                out.append(
                    LintItem(
                        slide=n,
                        message="The item of this slide was deleted. The slide stays as it is.",
                    )
                )
        for bad in re.finditer(r"(?m)^\[//\]: # \(cairn:[^\n]*\)[^\n]*\)[ \t]*$", s):
            out.append(
                LintItem(
                    slide=n,
                    message=f"The marker line “{bad.group(0)[:50]}” has a “)” inside. Remove it, or Cairn cannot read the line.",
                )
            )
    # `---` right under a text line is a heading underline in Markdown, not a slide break
    lines = text.replace("\r\n", "\n").split("\n")
    body_start = 0
    if lines and lines[0] == "---":
        for i in range(1, len(lines)):
            if lines[i] in ("---", "..."):
                body_start = i + 1
                break
    fence = False
    for i in range(body_start + 1, len(lines)):
        if _FENCE.match(lines[i]):
            fence = not fence
        if (
            not fence
            and lines[i].strip() == "---"
            and lines[i - 1].strip()
            and not _HR.match(lines[i - 1])
            and not lines[i - 1].startswith(("[//]", "<!--", "|"))
        ):
            out.append(
                LintItem(
                    level="warn",
                    message=f"Line {i + 1}: add an empty line before “---”, so it splits the slides (now it makes the line above a heading).",
                )
            )
    return out


IMAGE_SRC = re.compile(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")


def image_urls(db: Session, project: Project, actor: Actor, text: str) -> dict[str, str]:
    """{image path as written in the deck: download URL} for images in the project folder
    (`../attachments/2026-11-19-map.png`), so the app can show them. Paths stay as they are in
    the file (Obsidian and Marp CLI read them directly)."""
    import posixpath

    from cairn.vault import context as vctx

    vis = visibility_for(db, project, actor)
    out: dict[str, str] = {}
    for m in IMAGE_SRC.finditer(text):
        src = m.group(1)
        if src in out or re.match(r"^([a-z]+:|/)", src):
            continue
        rel = posixpath.normpath(posixpath.join(DECKS_DIR, src))
        if rel.startswith("..") or not rel.startswith("attachments/"):
            continue
        ref = vctx.ref_of_path(db, project.id, rel)
        if ref and ref[0] == "attachment" and ref[1] and vis.allows("attachment", ref[1]):
            out[src] = f"/api/projects/{project.slug}/attachments/{ref[1]}/download"
    return out


def deck_info(db: Session, project: Project, deck: str, actor: Actor | None = None) -> DeckInfo:
    path = deck_path(deck)
    text = _read_deck(project, path)
    base = _deck_out(project, path, text)
    fm = _front(text)
    talks: list[Talk] = []
    for t in fm.get("presented") or []:
        if isinstance(t, dict) and t.get("date"):
            talks.append(
                Talk(
                    date=str(t.get("date")),
                    by=str(t.get("by") or ""),
                    commit=str(t.get("commit") or ""),
                    event=str(t.get("event") or ""),
                )
            )
    dur = fm.get("duration")
    return DeckInfo(
        **base.model_dump(),
        owner=str(fm.get("owner") or ""),
        duration=int(dur) if isinstance(dur, int | float) and not isinstance(dur, bool) else None,
        freeze=fm.get("freeze") is True,
        theme=str(fm.get("theme") or ""),
        presented=talks,
        sources=[str(s) for s in (fm.get("sources") or []) if s]
        if isinstance(fm.get("sources"), list)
        else [],
        blocks=len(DATA_BLOCK.findall(text)),
        warnings=lint_deck(db, project, text),
        images=image_urls(db, project, actor, text) if actor is not None else {},
    )


def set_meta(db: Session, project: Project, actor: Actor, deck: str, body: MetaIn) -> DeckInfo:
    path = deck_path(deck)
    text = _read_deck(project, path)
    edits: list[tuple[tuple[str, ...], Any]] = []
    from cairn.status import _DELETE

    if body.status is not None:
        edits.append((("status",), body.status))
    if body.freeze is not None:
        edits.append((("freeze",), body.freeze))
    if body.duration is not None:
        edits.append((("duration",), body.duration or _DELETE))
    if body.event is not None:
        edits.append((("event",), body.event or _DELETE))
    if body.date is not None:
        edits.append((("date",), body.date or _DELETE))
    if body.title is not None:
        edits.append((("title",), body.title))
    if edits:
        save_file(db, project, actor, path, edit_front_matter(text, edits))
        sync_index(db, project)
    return deck_info(db, project, path, actor)


def mark_presented(
    db: Session, project: Project, actor: Actor, deck: str, event: str = ""
) -> DeckInfo:
    """Add {date, by, commit} to `presented:` and set `status: presented` (talk history; the
    commit is the version of the project folder that was shown)."""
    from cairn.vault import context as vctx
    from cairn.vault import gitops

    path = deck_path(deck)
    text = _read_deck(project, path)
    fm = _front(text)
    commit = ""
    try:
        last = gitops.last_commit(engine.project_dir(project.slug))
        commit = (last or {}).get("sha", "")[:10]
    except Exception:  # noqa: BLE001 - git is optional
        commit = ""
    by = (vctx.handle_of(db, project.id, actor.user_id) if actor.user_id else None) or ""
    talk: dict[str, Any] = {"date": date.today().isoformat()}
    if by:
        talk["by"] = by
    if commit:
        talk["commit"] = commit
    if event:
        talk["event"] = event
    talks = [t for t in (fm.get("presented") or []) if isinstance(t, dict)]
    edits: list[tuple[tuple[str, ...], Any]] = [
        (("presented",), [*talks, talk]),
        (("status",), "presented"),
    ]
    save_file(db, project, actor, path, edit_front_matter(text, edits))
    sync_index(db, project)
    return deck_info(db, project, path, actor)


def duplicate_deck(
    db: Session, project: Project, actor: Actor, deck: str, title: str | None
) -> DeckOut:
    """A copy as a new draft (e.g. of a deck that was presented, to update it for the next talk)."""
    from cairn.status import _DELETE

    path = deck_path(deck)
    text = _read_deck(project, path)
    old_title = _title_of(text, path)
    new_title = title or f"{old_title} (copy)"
    new_path = _new_path(project, new_title)
    edits: list[tuple[tuple[str, ...], Any]] = [
        (("title",), new_title),
        (("status",), "draft"),
        (("presented",), _DELETE),
        (("date",), date.today().isoformat()),
    ]
    if "freeze" in _front(text):
        edits.append((("freeze",), False))
    new = edit_front_matter(text, edits)
    save_file(db, project, actor, new_path, new)
    sync_index(db, project)
    return _deck_out(project, new_path, new)


# --------------------------------------------------------------------------- demo seed


def demo_status_and_deck(
    db: Session, project: Project, actor: Actor | None = None
) -> dict[str, Any]:
    """Demo content for module P (called by cairn/demo.py): a status.md with a summary, a
    section text and the best run pinned, plus a draft deck made from the Status page.
    `actor` defaults to the project owner. Safe to call twice (the deck gets a new name)."""
    from cairn.auth import FULL_SCOPES
    from cairn.models import Membership, User
    from cairn.status import ConfigIn, build_status, set_config, set_pin, set_text

    if actor is None:
        owner = db.scalar(
            select(User)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.project_id == project.id, Membership.role == "owner")
            .limit(1)
        )
        if owner is None:
            return {}
        actor = Actor(user=owner, scopes=FULL_SCOPES)
    set_text(
        db,
        project,
        actor,
        "summary",
        "The U-Net with snow masks is the best model so far. The data for the first paper is "
        "final; the open question is the loss for rare heavy-snow days.",
    )
    set_text(db, project, actor, "data", "Station data is used only to check the results.")
    st = build_status(db, project, actor)
    if st.models.metric:  # first, so `models:` is a map (metric + pin)
        st = set_config(db, project, actor, ConfigIn(metric=st.models.metric))
    best = next((g.best for g in st.models.groups if g.best is not None), None)
    if best is not None:
        set_pin(db, project, actor, f"run:{best.id}", True)
    from cairn.models import Finding

    main_result = db.scalar(
        select(Finding)
        .where(Finding.project_id == project.id, Finding.status == "published")
        .order_by(Finding.created_at)
        .limit(1)
    )
    if main_result is not None:
        set_pin(db, project, actor, f"finding:{main_result.id}", True)
    deck = make_deck(
        db, project, actor, "Group meeting: where we stand", "status", [], event="Group meeting"
    )
    return {"status": "status.md", "deck": deck.path}
