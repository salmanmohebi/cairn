"""Module M: the project story (SPEC-V2 M). Prefix: /api/projects/{slug}/story

The story is an abstract overview of the work with four zoom levels:

  1. the path: one row per stage (data -> ... -> release) with status, a one-line abstract,
     dates, counts and a "you are here" marker
  2. the chapters of one stage (cards with key items and counts), plus automatic "Not in a
     chapter" groups (per stage and month) for items that have no chapter
  3. the items of one chapter or group, in time order
  4. the entity page (the frontend links to it)

Items join a chapter with a link `part_of` (item -> chapter). Item types: step, run, finding,
decision, issue, meeting, task, idea, doc, submission. Automatic grouping uses only the "log"
types (AUTO_TYPES): tasks, ideas, docs and submissions show up only when they are in a chapter.

Stage of an item: its own stage (steps, results, tasks, issues), "train" for runs (or the stage
of their steps), "submit" for submissions; other items (decisions, meetings, ideas, docs, and
items with stage "other") get the stage the project was in at that time: the stage of the latest
item with a stage before it (or the first one after it). Items in a chapter follow the chapter's
stage.

Routes:
  GET    ""                         level 1: the path (StoryOut)
  GET    "/stages/{stage}"          level 2: chapters and automatic groups of a stage
  GET    "/groups/{key}"            level 3: items of a chapter (key = number or id) or of an
                                    automatic group (key = "unsorted:<stage>:<YYYY-MM>")
  GET    "/item?type=&id="          the chapters an entity is part of (ChapterChip)
  GET    "/chapters"                all chapters (for pickers), in story order
  POST   "/chapters"                create a chapter (optional `items` to put in it)
  GET    "/chapters/{key}"          one chapter
  PATCH  "/chapters/{key}"          change fields
  DELETE "/chapters/{key}"          delete (its items become unsorted again)
  POST   "/assign"                  {refs: ["step:<id>", ...], chapter: key | null}
  GET    "/suggestions"             deterministic chapter suggestions (stage + gaps > 10 days)
  POST   "/suggestions/accept"      {keys: [...]} create the suggested chapters

Service functions (build_story, stage_view, group_view, create_chapter, update_chapter,
assign_items, suggest_chapters, accept_suggestions) take a `visible(type, id) -> bool` filter
and do not commit, so the MCP tools and the share view (module L) can reuse them.
"""

from __future__ import annotations

import bisect
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cairn import search
from cairn.auth import Actor
from cairn.db import get_in_project, next_number, utcnow
from cairn.entities import REGISTRY, entity_title, entity_url, get_entity
from cairn.enums import ChapterStatus, Stage
from cairn.events import record_event
from cairn.links import add_link, remove_link, remove_links_of
from cairn.models.core import Link, Project
from cairn.models.data import Issue
from cairn.models.docs import Doc, Meeting
from cairn.models.ideas import Idea
from cairn.models.log import Finding, Run, Step
from cairn.models.story import Chapter
from cairn.models.submissions import Submission
from cairn.models.tasks import Decision, Task
from cairn.permissions import ProjectContext, can, project_dep, project_role
from cairn.schemas.core import ActorOut

router = APIRouter(tags=["story"])

# --------------------------------------------------------------------------- constants

PATH_STAGES: tuple[str, ...] = (
    "data",
    "design",
    "code",
    "train",
    "eval",
    "write",
    "submit",
    "review",
    "release",
)
ALL_STAGES: tuple[str, ...] = (*PATH_STAGES, "other")
ITEM_TYPES: tuple[str, ...] = (
    "step",
    "run",
    "finding",
    "decision",
    "issue",
    "meeting",
    "task",
    "idea",
    "doc",
    "submission",
)
# types that join automatic "Not in a chapter" groups (the log of what happened)
AUTO_TYPES: frozenset[str] = frozenset({"step", "run", "finding", "decision", "issue", "meeting"})
# types shown as highlighted rows and as key chips on chapter cards
KEY_TYPES: tuple[str, ...] = ("decision", "finding", "issue", "submission", "meeting")
GAP_DAYS = 10  # suggest a new chapter after a pause longer than this
RECENT_DAYS = 21  # a stage with activity in the last RECENT_DAYS days is "active"
MAX_KEY_ITEMS = 6
UNSORTED = "unsorted"

_MODELS: dict[str, Any] = {
    "step": Step,
    "run": Run,
    "finding": Finding,
    "decision": Decision,
    "issue": Issue,
    "meeting": Meeting,
    "task": Task,
    "idea": Idea,
    "doc": Doc,
    "submission": Submission,
}
_TYPE_ALIASES = {"result": "finding", "results": "finding"}
_WORDS: dict[str, tuple[str, str]] = {
    "step": ("step", "steps"),
    "run": ("run", "runs"),
    "finding": ("result", "results"),
    "decision": ("decision", "decisions"),
    "issue": ("issue", "issues"),
    "meeting": ("meeting", "meetings"),
    "task": ("task", "tasks"),
    "idea": ("idea", "ideas"),
    "doc": ("doc", "docs"),
    "submission": ("submission", "submissions"),
}
_OPEN = {
    "step": {"planned", "running"},
    "run": {"planned", "running"},
    "issue": {"open", "confirmed"},
    "task": {"backlog", "todo", "doing", "review"},
}
STAGE_STATUS_LABELS = {"not_started": "not started", "active": "active", "done": "done"}

Visible = Callable[[str, str], bool]


# --------------------------------------------------------------------------- schemas


class StoryItemOut(BaseModel):
    type: str
    id: str
    ref: str
    title: str
    url: str
    status: str | None = None
    stage: str
    when: datetime
    day: date
    number: int | None = None
    key: bool = False  # decisions, results, issues, meetings, submissions: highlighted rows
    open: bool = False
    created_by: ActorOut


class CountsOut(BaseModel):
    """Counts per item type (only types with items) and open issues."""

    by_type: dict[str, int] = {}
    open_issues: int = 0
    total: int = 0


class GroupOut(BaseModel):
    """A chapter card (kind "chapter") or an automatic group (kind "unsorted")."""

    kind: str
    key: str  # chapter number as text, or "unsorted:<stage>:<YYYY-MM>"
    id: str | None = None  # chapter id
    number: int | None = None
    title: str
    stage: str
    status: str  # chapter: planned/active/done; unsorted: "unsorted"
    summary: str = ""
    abstract: str = ""
    start_date: date | None = None
    end_date: date | None = None
    position: float | None = None
    counts: CountsOut
    key_items: list[StoryItemOut] = []
    url: str


class StageOut(BaseModel):
    stage: str
    status: str  # not_started | active | done
    abstract: str
    abstract_auto: bool = True  # the abstract was made from the counts (not a chapter summary)
    start_date: date | None = None
    end_date: date | None = None
    last_activity: datetime | None = None
    here: bool = False
    counts: CountsOut
    chapters: int = 0
    unsorted: int = 0  # items in this stage without a chapter


class StoryOut(BaseModel):
    """Level 1: the path."""

    stages: list[StageOut]
    here: str | None
    chapters: int
    unsorted: int
    counts: CountsOut
    start_date: date | None = None
    end_date: date | None = None


class StageViewOut(BaseModel):
    """Level 2: one stage with its chapters and automatic groups."""

    stage: StageOut
    chapters: list[GroupOut]
    unsorted: list[GroupOut]


class GroupViewOut(BaseModel):
    """Level 3: the items of one chapter or automatic group, oldest first."""

    group: GroupOut
    items: list[StoryItemOut]


class ChapterOut(BaseModel):
    id: str
    project_id: str
    number: int
    title: str
    stage: str | None
    summary: str
    status: str
    start_date: date | None
    end_date: date | None
    position: float
    created_at: datetime
    updated_at: datetime
    created_by: ActorOut
    url: str
    item_count: int = 0


class ChapterRefOut(BaseModel):
    id: str
    number: int
    title: str
    stage: str | None
    status: str
    url: str


class ItemChaptersOut(BaseModel):
    type: str
    id: str
    in_story: bool  # this type can be put in a chapter
    chapters: list[ChapterRefOut]
    stage: str | None = None  # the stage the item has in the story


def _clean_title(v: str | None) -> str | None:
    if v is None:
        return None
    v = " ".join(v.split())
    if not v:
        raise ValueError("Please give a title")
    return v


class ChapterIn(BaseModel):
    title: str = Field(max_length=300)
    stage: Stage | None = None
    summary: str = ""
    status: ChapterStatus = "planned"
    start_date: date | None = None
    end_date: date | None = None
    position: float | None = None
    items: list[str] = Field(default_factory=list, description='refs like "step:<id>"')

    _t = field_validator("title")(_clean_title)


class ChapterPatch(BaseModel):
    title: str | None = Field(None, max_length=300)
    stage: Stage | None = None
    summary: str | None = None
    status: ChapterStatus | None = None
    start_date: date | None = None
    end_date: date | None = None
    position: float | None = None

    _t = field_validator("title")(_clean_title)


class AssignIn(BaseModel):
    refs: list[str] = Field(min_length=1, max_length=500)
    chapter: str | None = Field(None, description="chapter number or id; null = no chapter")


class AssignOut(BaseModel):
    chapter: ChapterRefOut | None
    assigned: int
    moved: int
    unchanged: int


class SuggestionOut(BaseModel):
    key: str
    title: str
    stage: str
    summary: str
    status: str
    start_date: date
    end_date: date
    counts: CountsOut
    refs: list[str]
    key_items: list[StoryItemOut]


class AcceptIn(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=200)


# --------------------------------------------------------------------------- helpers


def _aware(ts: datetime) -> datetime:
    return ts if ts.tzinfo is not None else ts.replace(tzinfo=UTC)


def _at(d: date) -> datetime:
    return datetime.combine(d, time(12, 0), tzinfo=UTC)


def _when(item_type: str, row: Any) -> datetime:
    if item_type in ("step", "run") and row.started_at is not None:
        return _aware(row.started_at)
    if item_type == "decision" and row.decided_on is not None:
        return _at(row.decided_on)
    if item_type == "meeting" and row.date is not None:
        return _at(row.date)
    return _aware(row.created_at)


def _plural(item_type: str, n: int) -> str:
    one, many = _WORDS.get(item_type, (item_type, item_type + "s"))
    return f"{n} {one if n == 1 else many}"


def _month_label(d: date, today: date | None = None) -> str:
    today = today or utcnow().date()
    return d.strftime("%b") if d.year == today.year else d.strftime("%b %Y")


_MD = re.compile(r"[*_`>#~]|\[\[|\]\]|!\[[^\]]*\]\([^)]*\)|\[([^\]]*)\]\([^)]*\)")


def first_sentence(markdown: str, n: int = 160) -> str:
    """The first sentence of a Markdown text, as plain text (for one-line abstracts)."""
    for line in (markdown or "").splitlines():
        text = _MD.sub(lambda m: m.group(1) or "", line).strip(" -\t")
        if not text:
            continue
        m = re.search(r"(?<=[.!?])\s", text)
        if m:
            text = text[: m.start()]
        text = " ".join(text.split())
        return text if len(text) <= n else text[: n - 1].rstrip() + "…"
    return ""


def norm_ref(ref: str) -> tuple[str, str]:
    """'step:01ABC' / 'result:01X' / 'issue:12' -> (type, key). Raises ValueError."""
    t, sep, key = (ref or "").strip().partition(":")
    t = _TYPE_ALIASES.get(t.strip().lower(), t.strip().lower())
    key = key.strip()
    if not sep or not key:
        raise ValueError(f"Bad ref {ref!r}. Use type:id, for example step:01ABC or issue:12.")
    if t not in ITEM_TYPES:
        raise ValueError(
            f"A {t or 'thing'} cannot be part of a chapter. Use one of: {', '.join(ITEM_TYPES)}."
        )
    return t, key


def make_visible(db: Session, project: Project, actor: Actor) -> Visible:
    """visible(type, id): may `actor` read this item? (permissions.can, cached per section).

    For members and visitors of public projects this is "yes" for every section they can read.
    Guests (module L) are checked per item when the whole section is not theirs. Uses module
    L's `permissions.visibility_for` when it exists (one cached object per request).
    """
    from cairn import permissions
    from cairn.permissions import section_for_entity

    visibility_for = getattr(permissions, "visibility_for", None)
    if visibility_for is not None:
        vis = visibility_for(db, project, actor)
        return lambda item_type, item_id: bool(vis.allows(item_type, item_id))

    by_section: dict[str, bool] = {}
    role = project_role(db, project, actor)

    def visible(item_type: str, item_id: str) -> bool:
        section = section_for_entity(item_type)
        if section not in by_section:
            by_section[section] = can(actor, project, "read", section, db=db)
        if by_section[section]:
            return True
        if role != "guest":
            return False
        return can(actor, project, "read", (item_type, item_id), db=db)

    return visible


def _all_visible(_t: str, _i: str) -> bool:
    return True


# --------------------------------------------------------------------------- collected data


@dataclass
class _Item:
    type: str
    row: Any
    when: datetime
    own_stage: str | None
    stage: str = "other"  # effective stage (after inference / chapter)
    chapters: list[str] = field(default_factory=list)  # chapter ids

    @property
    def id(self) -> str:
        return self.row.id

    @property
    def status(self) -> str | None:
        s = getattr(self.row, "status", None)
        return s if isinstance(s, str) else None

    @property
    def is_open(self) -> bool:
        return (self.status or "") in _OPEN.get(self.type, set())

    @property
    def firm(self) -> bool:
        """The stage is the item's own (or its chapter's), not guessed from the time: only
        such items move a stage's status and the "you are here" marker."""
        return bool(self.chapters) or (self.own_stage is not None and self.type in AUTO_TYPES)


@dataclass
class _Data:
    project: Project
    chapters: list[Chapter]
    chapter_stage: dict[str, str]
    items: list[_Item]
    by_chapter: dict[str, list[_Item]]

    def unsorted(self) -> list[_Item]:
        return [i for i in self.items if not i.chapters and i.type in AUTO_TYPES]


def _run_stages(db: Session, project_id: str) -> dict[str, str]:
    """Run id -> the most common stage of its steps."""
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    rows = db.execute(
        select(Step.run_id, Step.stage).where(
            Step.project_id == project_id, Step.run_id.is_not(None)
        )
    ).all()
    for run_id, stage in rows:
        if stage and stage != "other":
            counts[run_id][stage] += 1
    return {rid: c.most_common(1)[0][0] for rid, c in counts.items() if c}


def _own_stage(item_type: str, row: Any, run_stages: dict[str, str]) -> str | None:
    if item_type in ("step", "finding", "task", "issue"):
        stage = getattr(row, "stage", None)
        return stage if stage and stage != "other" else None
    if item_type == "run":
        return run_stages.get(row.id, "train")
    if item_type == "submission":
        return "submit"
    return None


def _collect(db: Session, project: Project, visible: Visible) -> _Data:
    chapters = list(
        db.scalars(
            select(Chapter)
            .where(Chapter.project_id == project.id)
            .order_by(Chapter.position, Chapter.number)
        )
    )
    chapter_ids = {c.id for c in chapters}
    part_of: dict[tuple[str, str], list[str]] = defaultdict(list)
    for src_type, src_id, dst_id in db.execute(
        select(Link.src_type, Link.src_id, Link.dst_id)
        .where(
            Link.project_id == project.id,
            Link.rel == "part_of",
            Link.dst_type == "chapter",
        )
        .order_by(Link.created_at, Link.id)
    ).all():
        if dst_id in chapter_ids:
            part_of[(src_type, src_id)].append(dst_id)

    run_stages = _run_stages(db, project.id)
    items: list[_Item] = []
    for item_type in ITEM_TYPES:
        model = _MODELS[item_type]
        for row in db.scalars(select(model).where(model.project_id == project.id)):
            items.append(
                _Item(
                    type=item_type,
                    row=row,
                    when=_when(item_type, row),
                    own_stage=_own_stage(item_type, row, run_stages),
                    chapters=list(part_of.get((item_type, row.id), [])),
                )
            )
    items.sort(key=lambda i: (i.when, i.type, i.id))

    # infer the stage of items without one: the stage the project was in at that time. Only
    # the log (steps, runs, results, issues) and items in chapters say that; a task or an idea
    # with a stage is a plan, not where the work was. Stages are inferred from every item, so a
    # shared view (which hides some items) shows the same stages as the team's view.
    anchors = [
        (i.when, i.own_stage)
        for i in items
        if i.own_stage and (i.type in AUTO_TYPES or i.chapters)
    ]
    times = [a[0] for a in anchors]
    for i in items:
        if i.own_stage:
            i.stage = i.own_stage
        elif anchors:
            k = bisect.bisect_right(times, i.when)
            i.stage = anchors[k - 1][1] if k > 0 else anchors[0][1]  # type: ignore[assignment]
        else:
            i.stage = "other"

    by_chapter: dict[str, list[_Item]] = defaultdict(list)
    for i in items:
        for cid in i.chapters:
            by_chapter[cid].append(i)
    chapter_stage: dict[str, str] = {}
    for c in chapters:
        if c.stage:
            chapter_stage[c.id] = c.stage
        else:
            stages = Counter(i.stage for i in by_chapter.get(c.id, []))
            chapter_stage[c.id] = stages.most_common(1)[0][0] if stages else "other"
    # items in a chapter follow the chapter's stage (first chapter wins)
    for i in items:
        if i.chapters:
            i.stage = chapter_stage[i.chapters[0]]
    items = [i for i in items if visible(i.type, i.id)]
    by_chapter = defaultdict(list)
    for i in items:
        for cid in i.chapters:
            by_chapter[cid].append(i)
    return _Data(project, chapters, chapter_stage, items, by_chapter)


# --------------------------------------------------------------------------- output builders


def _item_out(db: Session, project: Project, i: _Item) -> StoryItemOut:
    row = i.row
    number = getattr(row, "number", None)
    return StoryItemOut(
        type=i.type,
        id=row.id,
        ref=f"{i.type}:{number if isinstance(number, int) else row.id}",
        title=entity_title(i.type, row),
        url=entity_url(db, project.slug, i.type, row),
        status=i.status,
        stage=i.stage,
        when=i.when,
        day=i.when.date(),
        number=number if isinstance(number, int) else None,
        key=i.type in KEY_TYPES,
        open=i.is_open,
        created_by=ActorOut.model_validate(row.created_by),
    )


def _counts(items: Iterable[_Item]) -> CountsOut:
    by_type: Counter[str] = Counter()
    open_issues = 0
    for i in items:
        by_type[i.type] += 1
        if i.type == "issue" and i.is_open:
            open_issues += 1
    ordered = {t: by_type[t] for t in ITEM_TYPES if by_type[t]}
    return CountsOut(by_type=ordered, open_issues=open_issues, total=sum(by_type.values()))


def auto_line(counts: CountsOut, since: date | None) -> str:
    """'9 steps, 2 decisions, 1 open issue since Sep' (empty when there is nothing)."""
    parts = []
    for t in ("step", "run", "finding", "decision", "meeting", "submission", "task", "idea", "doc"):
        n = counts.by_type.get(t, 0)
        if n:
            parts.append(_plural(t, n))
    if counts.open_issues:
        parts.append(f"{counts.open_issues} open issue{'s' if counts.open_issues != 1 else ''}")
    elif counts.by_type.get("issue"):
        parts.append(_plural("issue", counts.by_type["issue"]))
    if not parts:
        return ""
    line = ", ".join(parts[:4])
    return f"{line} since {_month_label(since)}" if since else line


def _key_items(db: Session, project: Project, items: list[_Item]) -> list[StoryItemOut]:
    keys = [i for i in items if i.type in KEY_TYPES]
    # newest first, decisions and results before the rest
    order = {"decision": 0, "finding": 1, "submission": 2, "issue": 3, "meeting": 4}
    keys.sort(key=lambda i: (order.get(i.type, 9), -i.when.timestamp()))
    return [_item_out(db, project, i) for i in keys[:MAX_KEY_ITEMS]]


def _span(items: list[_Item]) -> tuple[date | None, date | None]:
    if not items:
        return None, None
    return items[0].when.date(), items[-1].when.date()


def _chapter_url(project: Project, c: Chapter) -> str:
    return f"/p/{project.slug}/story?chapter={c.number}"


def _chapter_group(db: Session, data: _Data, c: Chapter) -> GroupOut:
    items = data.by_chapter.get(c.id, [])
    start, end = _span(items)
    counts = _counts(items)
    abstract = first_sentence(c.summary) or auto_line(counts, start)
    return GroupOut(
        kind="chapter",
        key=str(c.number),
        id=c.id,
        number=c.number,
        title=c.title,
        stage=data.chapter_stage[c.id],
        status=c.status,
        summary=c.summary,
        abstract=abstract,
        start_date=c.start_date or start,
        end_date=c.end_date or end,
        position=c.position,
        counts=counts,
        key_items=_key_items(db, data.project, items),
        url=_chapter_url(data.project, c),
    )


def _month_key(stage: str, d: date) -> str:
    return f"{UNSORTED}:{stage}:{d.year:04d}-{d.month:02d}"


def _unsorted_groups(data: _Data, stage: str) -> dict[str, list[_Item]]:
    groups: dict[str, list[_Item]] = defaultdict(list)
    for i in data.unsorted():
        if i.stage == stage:
            groups[_month_key(stage, i.when.date())].append(i)
    return dict(sorted(groups.items()))


def _unsorted_group(db: Session, data: _Data, key: str, items: list[_Item]) -> GroupOut:
    _, stage, month = key.split(":", 2)
    year, mon = (int(x) for x in month.split("-"))
    start, end = _span(items)
    counts = _counts(items)
    label = date(year, mon, 1).strftime("%B %Y")
    return GroupOut(
        kind=UNSORTED,
        key=key,
        title=label,
        stage=stage,
        status=UNSORTED,
        abstract=auto_line(counts, None),
        start_date=start,
        end_date=end,
        counts=counts,
        key_items=_key_items(db, data.project, items),
        url=f"/p/{data.project.slug}/story?stage={stage}&group={key}",
    )


def _stage_items(data: _Data, stage: str) -> list[_Item]:
    seen: set[tuple[str, str]] = set()
    out = []
    for i in data.items:
        if i.stage != stage:
            continue
        if not i.chapters and i.type not in AUTO_TYPES:
            continue
        if (i.type, i.id) not in seen:
            seen.add((i.type, i.id))
            out.append(i)
    return out


def _stage_out(
    data: _Data, stage: str, now: datetime, later_start: datetime | None = None
) -> StageOut:
    """One stage of the path. `later_start`: the latest item of any later stage on the path;
    when it is after the last item here, the work has moved on."""
    items = _stage_items(data, stage)
    chapters = [c for c in data.chapters if data.chapter_stage[c.id] == stage]
    counts = _counts(items)
    start, end = _span(items)
    dates = [d for c in chapters for d in (c.start_date, c.end_date) if d]
    if dates:
        start = min([start, *dates]) if start else min(dates)
        end = max([end, *dates]) if end else max(dates)
    last = items[-1].when if items else None
    firm = [i.when for i in items if i.firm]
    # status: from the items whose stage is sure (a decision dated today does not make an old
    # stage active again); a stage with only guessed items uses those
    last_firm = max(firm) if firm else last
    if last is None and chapters:
        active_starts = [c.start_date for c in chapters if c.status == "active" and c.start_date]
        last = _at(max(active_starts)) if active_starts else None

    has_open = any(i.is_open for i in items)
    if last_firm is None:
        last_firm = last
    recent = last_firm is not None and (now - last_firm) <= timedelta(days=RECENT_DAYS)
    moved_on = last_firm is not None and later_start is not None and later_start > last_firm
    started = [c for c in chapters if c.status != "planned"]
    if chapters and any(c.status == "active" for c in chapters):
        status = "active"
    elif started and all(c.status == "done" for c in started):
        # done chapters: only an open issue (a known problem) keeps the stage active, not
        # left-over tasks; items outside the chapters still count as usual
        open_issue = any(i.is_open and (i.type == "issue" or not i.chapters) for i in items)
        status = "active" if open_issue else "done"
    elif chapters and not started:
        # only planned chapters: the stage has not started, unless items outside them say so
        loose = [i for i in items if not i.chapters]
        loose_firm = [i.when for i in loose if i.firm]
        loose_last = max(loose_firm) if loose_firm else None
        if loose_last is None:
            status = "not_started"
        elif any(i.is_open for i in loose):
            status = "active"
        elif later_start is not None and later_start > loose_last:
            status = "done"
        elif (now - loose_last) <= timedelta(days=RECENT_DAYS):
            status = "active"
        else:
            status = "done"
    elif not items:
        status = "not_started"
    elif has_open:
        status = "active"
    elif moved_on:
        status = "done"  # a later stage has work after the last item here
    elif recent:
        status = "active"
    else:
        status = "done"

    # abstract: from the chapters' summaries (active first, else the latest), else automatic
    abstract = ""
    with_summary = [c for c in chapters if first_sentence(c.summary)]
    if with_summary:
        active = [c for c in with_summary if c.status == "active"]
        pick = (active or with_summary)[-1]
        abstract = first_sentence(pick.summary)
    abstract_auto = not abstract
    if not abstract:
        abstract = auto_line(counts, start)
    if not abstract and chapters:
        abstract = f"Planned: {chapters[0].title}"
    if not abstract:
        abstract = "Not started yet."
    return StageOut(
        stage=stage,
        status=status,
        abstract=abstract,
        abstract_auto=abstract_auto,
        start_date=start,
        end_date=end,
        last_activity=last,
        counts=counts,
        chapters=len(chapters),
        unsorted=sum(1 for i in items if not i.chapters),
    )


def _later_starts(data: _Data) -> dict[str, datetime | None]:
    """stage -> the latest item time of any later stage on the path (None if none)."""
    last: dict[str, datetime] = {}
    for i in data.items:  # in time order
        if i.firm:
            last[i.stage] = i.when
    out: dict[str, datetime | None] = {}
    for k, stage in enumerate(PATH_STAGES):
        later = [last[s] for s in PATH_STAGES[k + 1 :] if s in last]
        out[stage] = max(later) if later else None
    out["other"] = None
    return out


# How far a paper submission is (module O): its status puts it on the path.
_SUBMISSION_PHASE = {
    "submitted": "submit",
    "withdrawn": "submit",
    "under_review": "review",
    "rebuttal": "review",
    "accepted": "review",
    "rejected": "review",
    "camera_ready": "release",
    "published": "release",
}
_SUBMISSION_OPEN = {"submitted", "under_review", "rebuttal", "camera_ready"}
_SUBMISSION_WORDS = {
    "submitted": "submitted",
    "withdrawn": "withdrawn",
    "under_review": "under review",
    "rebuttal": "in rebuttal",
    "accepted": "accepted",
    "rejected": "rejected",
    "camera_ready": "camera-ready",
    "published": "published",
}


def _firm_last(data: _Data) -> dict[str, datetime]:
    """stage -> time of its latest sure item. Items that are only in planned chapters do not
    count: a plan is not activity."""
    planned = {c.id for c in data.chapters if c.status == "planned"}
    out: dict[str, datetime] = {}
    for i in data.items:  # in time order
        if i.chapters and all(cid in planned for cid in i.chapters):
            continue
        if i.firm and (i.chapters or i.type in AUTO_TYPES):
            out[i.stage] = i.when
    return out


def _submission_marks(data: _Data, by: dict[str, StageOut]) -> str | None:
    """Paper submissions say where a project is at the end of the path: a paper in rebuttal
    means the project is in Review, and Submit is done. Returns the stage of the furthest open
    submission (the "you are here" stage), or None."""
    here: str | None = None
    for i in data.items:
        if i.type != "submission":
            continue
        status = i.status or ""
        phase = _SUBMISSION_PHASE.get(status)
        if phase is None or phase not in by:
            continue
        k = PATH_STAGES.index(phase)
        for earlier in ("submit", "review"):
            st = by.get(earlier)
            if st is not None and PATH_STAGES.index(earlier) < k and st.status == "not_started":
                st.status = "done"
                if st.abstract_auto and not st.counts.total:
                    st.abstract = f"Done: {i.row.title}"
        st = by[phase]
        if status in _SUBMISSION_OPEN:
            st.status = "active"
            if here is None or PATH_STAGES.index(phase) > PATH_STAGES.index(here):
                here = phase
        elif st.status == "not_started":
            st.status = "done"
        if st.abstract_auto and (not st.counts.total or st.stage != "write"):
            word = _SUBMISSION_WORDS.get(status, status)
            st.abstract = f"{i.row.title}: {word}"
    return here


def _stages(data: _Data) -> list[StageOut]:
    now = utcnow()
    later = _later_starts(data)
    stages = [_stage_out(data, s, now, later[s]) for s in ALL_STAGES]
    stages = [s for s in stages if s.stage != "other" or s.counts.total or s.chapters]
    by = {s.stage: s for s in stages}
    firm_last = _firm_last(data)
    with_activity = [s for s in stages if s.stage in firm_last]
    # the stage with the latest sure activity is active unless its chapters say it is done
    if with_activity:
        latest = max(with_activity, key=lambda s: (firm_last[s.stage], ALL_STAGES.index(s.stage)))
        if latest.status == "done" and not latest.chapters:
            latest.status = "active"
    sub_here = _submission_marks(data, by)
    if sub_here is not None:
        by[sub_here].here = True
        return stages
    active = [s for s in stages if s.status == "active"]
    if active:
        epoch = datetime.min.replace(tzinfo=UTC)
        here = max(
            active,
            key=lambda s: (
                firm_last.get(s.stage) or s.last_activity or epoch,
                ALL_STAGES.index(s.stage),
            ),
        )
        here.here = True
    return stages


# --------------------------------------------------------------------------- services (read)


def build_story(db: Session, project: Project, visible: Visible = _all_visible) -> StoryOut:
    """Level 1: the path of stages."""
    data = _collect(db, project, visible)
    stages = _stages(data)
    story_items = [i for i in data.items if i.chapters or i.type in AUTO_TYPES]
    start, end = _span(story_items)
    here = next((s.stage for s in stages if s.here), None)
    return StoryOut(
        stages=stages,
        here=here,
        chapters=len(data.chapters),
        unsorted=len(data.unsorted()),
        counts=_counts(story_items),
        start_date=start,
        end_date=end,
    )


def _check_stage(stage: str) -> str:
    stage = (stage or "").strip().lower()
    if stage not in ALL_STAGES:
        raise HTTPException(404, f"Unknown stage {stage!r}. Use one of: {', '.join(ALL_STAGES)}.")
    return stage


def stage_view(
    db: Session, project: Project, stage: str, visible: Visible = _all_visible
) -> StageViewOut:
    """Level 2: the chapters and automatic groups of one stage."""
    stage = _check_stage(stage)
    data = _collect(db, project, visible)
    stage_out = next((s for s in _stages(data) if s.stage == stage), None) or _stage_out(
        data, stage, utcnow(), _later_starts(data)[stage]
    )
    chapters = [
        _chapter_group(db, data, c) for c in data.chapters if data.chapter_stage[c.id] == stage
    ]
    unsorted = [
        _unsorted_group(db, data, key, items)
        for key, items in _unsorted_groups(data, stage).items()
    ]
    return StageViewOut(stage=stage_out, chapters=chapters, unsorted=unsorted)


def find_chapter(db: Session, project: Project, key: str | None) -> Chapter | None:
    """A chapter by number ("3"), id, or wikilink-like "chapter:3" / "[[03-...]]" file stem."""
    key = (key or "").strip()
    if not key:
        return None
    if key.lower().startswith("chapter:"):
        key = key.split(":", 1)[1].strip()
    if key.startswith("[[") and key.endswith("]]"):
        key = key[2:-2].split("|", 1)[0].strip()
    row = get_in_project(db, Chapter, project.id, key)
    if row is None:
        m = re.match(r"^(\d+)-", key)  # a file stem like "03-global-dataset"
        if m:
            row = get_in_project(db, Chapter, project.id, str(int(m.group(1))))
    return row


def group_view(
    db: Session, project: Project, key: str, visible: Visible = _all_visible
) -> GroupViewOut:
    """Level 3: the items of a chapter (key = number or id) or of an automatic group."""
    data = _collect(db, project, visible)
    if key.startswith(f"{UNSORTED}:"):
        parts = key.split(":")
        if len(parts) != 3 or not re.fullmatch(r"\d{4}-\d{2}", parts[2]):
            raise HTTPException(404, "Group not found")
        stage = _check_stage(parts[1])
        items = _unsorted_groups(data, stage).get(f"{UNSORTED}:{stage}:{parts[2]}", [])
        if not items:
            raise HTTPException(404, "This group is empty now. Its items may be in a chapter.")
        group = _unsorted_group(db, data, f"{UNSORTED}:{stage}:{parts[2]}", items)
    else:
        chapter = find_chapter(db, project, key)
        if chapter is None:
            raise HTTPException(404, "Chapter not found")
        items = data.by_chapter.get(chapter.id, [])
        group = _chapter_group(db, data, chapter)
    return GroupViewOut(group=group, items=[_item_out(db, project, i) for i in items])


def chapter_out(
    db: Session, project: Project, c: Chapter, item_count: int | None = None
) -> ChapterOut:
    if item_count is None:
        item_count = (
            db.scalar(
                select(func.count())
                .select_from(Link)
                .where(Link.rel == "part_of", Link.dst_type == "chapter", Link.dst_id == c.id)
            )
            or 0
        )
    return ChapterOut(
        id=c.id,
        project_id=c.project_id,
        number=c.number,
        title=c.title,
        stage=c.stage,
        summary=c.summary,
        status=c.status,
        start_date=c.start_date,
        end_date=c.end_date,
        position=c.position,
        created_at=c.created_at,
        updated_at=c.updated_at,
        created_by=ActorOut.model_validate(c.created_by),
        url=_chapter_url(project, c),
        item_count=item_count,
    )


def _chapter_ref(project: Project, c: Chapter) -> ChapterRefOut:
    return ChapterRefOut(
        id=c.id,
        number=c.number,
        title=c.title,
        stage=c.stage,
        status=c.status,
        url=_chapter_url(project, c),
    )


def list_chapters(db: Session, project: Project) -> list[ChapterOut]:
    rows = list(
        db.scalars(
            select(Chapter)
            .where(Chapter.project_id == project.id)
            .order_by(Chapter.position, Chapter.number)
        )
    )
    counts = dict(
        db.execute(
            select(Link.dst_id, func.count())
            .where(
                Link.project_id == project.id,
                Link.rel == "part_of",
                Link.dst_type == "chapter",
            )
            .group_by(Link.dst_id)
        ).all()
    )
    rows.sort(key=lambda c: (_stage_rank(c.stage), c.position, c.number))
    return [chapter_out(db, project, c, int(counts.get(c.id, 0))) for c in rows]


def _stage_rank(stage: str | None) -> int:
    return ALL_STAGES.index(stage) if stage in ALL_STAGES else len(ALL_STAGES)


def chapters_of(db: Session, project: Project, item_type: str, item_id: str) -> list[Chapter]:
    ids = list(
        db.scalars(
            select(Link.dst_id)
            .where(
                Link.project_id == project.id,
                Link.src_type == item_type,
                Link.src_id == item_id,
                Link.rel == "part_of",
                Link.dst_type == "chapter",
            )
            .order_by(Link.created_at, Link.id)
        )
    )
    if not ids:
        return []
    by_id = {c.id: c for c in db.scalars(select(Chapter).where(Chapter.id.in_(ids)))}
    return [by_id[i] for i in ids if i in by_id]


# --------------------------------------------------------------------------- services (write)


def _index(db: Session, c: Chapter) -> None:
    search.index_entity(
        db, c.project_id, "chapter", c.id, f"Chapter {c.number}: {c.title}", c.summary
    )


def _check_dates(start: date | None, end: date | None) -> None:
    if start and end and end < start:
        raise HTTPException(422, "The end date must be on or after the start date.")


def _resolve_items(db: Session, project: Project, refs: Iterable[str]) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for ref in refs:
        try:
            item_type, key = norm_ref(ref)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        row = get_entity(db, project.id, item_type, key)
        if row is None:
            raise HTTPException(422, f"{ref} was not found in this project.")
        if (item_type, row.id) not in seen:
            seen.add((item_type, row.id))
            out.append((item_type, row))
    return out


def create_chapter(
    db: Session, project: Project, actor: Actor, body: ChapterIn, *, record: bool = True
) -> Chapter:
    """Create a chapter (and put `body.items` in it). Event + search index. No commit."""
    _check_dates(body.start_date, body.end_date)
    items = _resolve_items(db, project, body.items)
    position = body.position
    if position is None:
        top = db.scalar(select(func.max(Chapter.position)).where(Chapter.project_id == project.id))
        position = float(top or 0) + 1.0
    c = Chapter(
        project_id=project.id,
        number=next_number(db, Chapter, project.id),
        title=body.title,
        stage=body.stage,
        summary=body.summary or "",
        status=body.status,
        start_date=body.start_date,
        end_date=body.end_date,
        position=position,
        **actor.creator_fields(),
    )
    db.add(c)
    db.flush()
    if record:
        record_event(
            db,
            project.id,
            actor,
            "chapter.created",
            "chapter",
            c.id,
            {
                "active": f'Started chapter {c.number} "{c.title}"',
                "done": f'Added done chapter {c.number} "{c.title}"',
            }.get(c.status, f'Planned chapter {c.number} "{c.title}"'),
            {"stage": c.stage, "number": c.number, "title": c.title, "status": c.status},
            stage=c.stage,
        )
    _index(db, c)
    if items:
        _assign(db, project, actor, items, c)
    return c


def update_chapter(
    db: Session, project: Project, actor: Actor, c: Chapter, changes: dict[str, Any]
) -> Chapter:
    """Apply field changes (only keys present). Event + search index. No commit."""
    allowed = {"title", "stage", "summary", "status", "start_date", "end_date", "position"}
    changes = {k: v for k, v in changes.items() if k in allowed}
    if "title" in changes and not changes["title"]:
        raise HTTPException(422, "Please give a title")
    if "status" in changes and changes["status"] is None:
        changes.pop("status")
    if "position" in changes and changes["position"] is None:
        changes.pop("position")
    if "summary" in changes and changes["summary"] is None:
        changes["summary"] = ""
    _check_dates(changes.get("start_date", c.start_date), changes.get("end_date", c.end_date))
    changed = {k: v for k, v in changes.items() if getattr(c, k) != v}
    if not changed:
        return c
    old_status = c.status
    for k, v in changed.items():
        setattr(c, k, v)
    db.flush()
    fields = sorted(changed)
    if "status" in changed and changed["status"] == "done":
        summary = f'Finished chapter {c.number} "{c.title}"'
    elif "status" in changed and changed["status"] == "active" and old_status != "active":
        summary = f'Chapter {c.number} "{c.title}" is now active'
    elif fields == ["summary"]:
        summary = f'Updated the summary of chapter {c.number} "{c.title}"'
    else:
        summary = f'Updated chapter {c.number} "{c.title}" ({", ".join(fields)})'
    record_event(
        db,
        project.id,
        actor,
        "chapter.updated",
        "chapter",
        c.id,
        summary,
        {
            "stage": c.stage,
            "fields": fields,
            **{k: (v.isoformat() if isinstance(v, date) else v) for k, v in changed.items()},
        },
        stage=c.stage,
    )
    _index(db, c)
    return c


def delete_chapter(db: Session, project: Project, actor: Actor, c: Chapter) -> None:
    """Delete a chapter; its items become unsorted. Event, index removal. No commit."""
    record_event(
        db,
        project.id,
        actor,
        "chapter.deleted",
        "chapter",
        c.id,
        f'Deleted chapter {c.number} "{c.title}"',
        {"stage": c.stage, "number": c.number, "title": c.title},
        stage=c.stage,
    )
    remove_links_of(db, ("chapter", c.id))
    search.remove_entity(db, "chapter", c.id)
    db.delete(c)
    db.flush()


def _assign(
    db: Session,
    project: Project,
    actor: Actor,
    items: list[tuple[str, Any]],
    chapter: Chapter | None,
) -> tuple[int, int, int]:
    """Put items in `chapter` (None = take them out of every chapter).

    An item is in one chapter at a time: its other `part_of` links to chapters are removed.
    Returns (assigned, moved, unchanged). Records one event per chapter that changed.
    """
    assigned = moved = unchanged = 0
    removed_from: dict[str, int] = Counter()
    for item_type, row in items:
        links = list(
            db.scalars(
                select(Link).where(
                    Link.src_type == item_type,
                    Link.src_id == row.id,
                    Link.rel == "part_of",
                    Link.dst_type == "chapter",
                )
            )
        )
        has_target = chapter is not None and any(lk.dst_id == chapter.id for lk in links)
        others = [lk for lk in links if chapter is None or lk.dst_id != chapter.id]
        for lk in others:
            removed_from[lk.dst_id] += 1
            remove_link(db, project.id, actor, lk, record=False)
        if chapter is None:
            if others:
                moved += 1
            else:
                unchanged += 1
            continue
        if has_target:
            unchanged += 1 if not others else 0
            moved += 1 if others else 0
            continue
        add_link(
            db,
            project.id,
            actor,
            (item_type, row.id),
            "part_of",
            ("chapter", chapter.id),
            record=False,
        )
        if others:
            moved += 1
        else:
            assigned += 1
    refs = [f"{t}:{r.id}" for t, r in items]
    if chapter is not None and (assigned or moved):
        n = assigned + moved
        record_event(
            db,
            project.id,
            actor,
            "chapter.items_added",
            "chapter",
            chapter.id,
            f'Added {n} item{"s" if n != 1 else ""} to chapter {chapter.number} "{chapter.title}"',
            {"stage": chapter.stage, "refs": refs, "added": assigned, "moved": moved},
            stage=chapter.stage,
        )
        _index(db, chapter)
    for chapter_id, n in sorted(removed_from.items()):
        old = db.get(Chapter, chapter_id)
        if old is None:
            continue
        record_event(
            db,
            project.id,
            actor,
            "chapter.items_removed",
            "chapter",
            old.id,
            f'Took {n} item{"s" if n != 1 else ""} out of chapter {old.number} "{old.title}"',
            {"stage": old.stage, "refs": refs, "removed": n},
            stage=old.stage,
        )
    db.flush()
    return assigned, moved, unchanged


def assign_items(
    db: Session, project: Project, actor: Actor, refs: list[str], chapter_key: str | None
) -> AssignOut:
    """Service for POST /assign and the MCP tool. No commit."""
    chapter = None
    if chapter_key not in (None, ""):
        chapter = find_chapter(db, project, chapter_key)
        if chapter is None:
            raise HTTPException(422, f"Chapter {chapter_key!r} not found in this project.")
    items = _resolve_items(db, project, refs)
    assigned, moved, unchanged = _assign(db, project, actor, items, chapter)
    return AssignOut(
        chapter=_chapter_ref(project, chapter) if chapter else None,
        assigned=assigned,
        moved=moved,
        unchanged=unchanged,
    )


# --------------------------------------------------------------------------- suggestions


def _short(title: str, n: int = 80) -> str:
    return title if len(title) <= n else title[: n - 1].rstrip() + "…"


def _suggest_title(stage: str, items: list[_Item], start: date, end: date) -> str:
    """A result or decision names the group, but only when it can stand for it: in a long run
    of steps with one late decision (common after a git import), that decision says little
    about the other steps, so the title says the stage and time instead."""
    steps = [i for i in items if i.type == "step"]
    key = [i for i in items if i.type in ("finding", "decision")]
    if key and len(steps) <= 3 * len(key):
        for t in ("finding", "decision"):
            picks = [i for i in items if i.type == t]
            if picks:
                title = " ".join(entity_title(t, picks[-1].row).split())
                if t == "decision":
                    title = re.sub(r"^D\d+\s+", "", title)
                return _short(title)
    a, b = _month_label(start), _month_label(end)
    when = a if a == b else f"{a} to {b}"
    title = f"{stage.capitalize()} work, {when}"
    if len(steps) > 1:
        title += f" ({len(steps)} steps)"
    return _short(title)


def _clusters(data: _Data) -> list[tuple[str, list[_Item]]]:
    by_stage: dict[str, list[_Item]] = defaultdict(list)
    for i in data.unsorted():
        by_stage[i.stage].append(i)
    out: list[tuple[str, list[_Item]]] = []
    for stage in ALL_STAGES:
        items = by_stage.get(stage, [])
        current: list[_Item] = []
        for i in items:  # already in time order
            if current and (i.when - current[-1].when) > timedelta(days=GAP_DAYS):
                out.append((stage, current))
                current = []
            current.append(i)
        if current:
            out.append((stage, current))
    return [(s, c) for s, c in out if len(c) >= 2]


def suggest_chapters(
    db: Session, project: Project, visible: Visible = _all_visible
) -> list[SuggestionOut]:
    """Deterministic chapter suggestions: items without a chapter, split by stage and by pauses
    longer than GAP_DAYS days. Groups of one item are left out."""
    data = _collect(db, project, visible)
    now = utcnow()
    out = []
    for stage, items in _clusters(data):
        start, end = items[0].when.date(), items[-1].when.date()
        counts = _counts(items)
        open_ = any(i.is_open for i in items)
        recent = (now - items[-1].when) <= timedelta(days=GAP_DAYS)
        first = items[0]
        out.append(
            SuggestionOut(
                key=f"{stage}:{start.isoformat()}:{first.type}:{first.id}",
                title=_suggest_title(stage, items, start, end),
                stage=stage,
                summary=auto_line(counts, None).capitalize() + ".",
                status="active" if (open_ or recent) else "done",
                start_date=start,
                end_date=end,
                counts=counts,
                refs=[f"{i.type}:{i.id}" for i in items],
                key_items=_key_items(db, project, items),
            )
        )
    out.sort(key=lambda s: (s.start_date, _stage_rank(s.stage)))
    return out


def accept_suggestions(
    db: Session, project: Project, actor: Actor, keys: list[str]
) -> list[Chapter]:
    """Create chapters for the given suggestion keys (in time order). No commit."""
    suggestions = {s.key: s for s in suggest_chapters(db, project)}
    missing = [k for k in keys if k not in suggestions]
    if missing:
        raise HTTPException(
            409, "A suggestion changed since you loaded it. Reload the suggestions and try again."
        )
    picked = sorted(
        {k: suggestions[k] for k in keys}.values(),
        key=lambda s: (s.start_date, _stage_rank(s.stage)),
    )
    created = []
    for s in picked:
        created.append(
            create_chapter(
                db,
                project,
                actor,
                ChapterIn(
                    title=s.title,
                    stage=s.stage,  # type: ignore[arg-type]
                    summary=s.summary,
                    status=s.status,  # type: ignore[arg-type]
                    start_date=s.start_date,
                    end_date=s.end_date,
                    items=s.refs,
                ),
            )
        )
    return created


# --------------------------------------------------------------------------- routes

_READ = project_dep("viewer", "story")
_WRITE = project_dep("editor", "story")


def _visible(ctx: ProjectContext) -> Visible:
    return make_visible(ctx.db, ctx.project, ctx.actor)


@router.get("", response_model=StoryOut)
def get_story(ctx: ProjectContext = Depends(_READ)) -> StoryOut:
    return build_story(ctx.db, ctx.project, _visible(ctx))


@router.get("/stages/{stage}", response_model=StageViewOut)
def get_stage(stage: str, ctx: ProjectContext = Depends(_READ)) -> StageViewOut:
    return stage_view(ctx.db, ctx.project, stage, _visible(ctx))


@router.get("/groups/{key}", response_model=GroupViewOut)
def get_group(key: str, ctx: ProjectContext = Depends(_READ)) -> GroupViewOut:
    return group_view(ctx.db, ctx.project, key, _visible(ctx))


@router.get("/item", response_model=ItemChaptersOut)
def get_item_chapters(
    type: str = Query(..., description="entity type"),
    id: str = Query(..., description="entity id"),
    ctx: ProjectContext = Depends(_READ),
) -> ItemChaptersOut:
    item_type = _TYPE_ALIASES.get(type, type)
    if item_type not in ITEM_TYPES:
        return ItemChaptersOut(type=item_type, id=id, in_story=False, chapters=[])
    row = get_entity(ctx.db, ctx.project.id, item_type, id)
    if row is None or not _visible(ctx)(item_type, row.id):
        raise HTTPException(404, f"{item_type.capitalize()} not found")
    chapters = chapters_of(ctx.db, ctx.project, item_type, row.id)
    run_stages = _run_stages(ctx.db, ctx.project.id) if item_type == "run" else {}
    stage = (
        chapters[0].stage
        if chapters and chapters[0].stage
        else _own_stage(item_type, row, run_stages)
    )
    return ItemChaptersOut(
        type=item_type,
        id=row.id,
        in_story=True,
        chapters=[_chapter_ref(ctx.project, c) for c in chapters],
        stage=stage,
    )


@router.get("/chapters", response_model=list[ChapterOut])
def get_chapters(ctx: ProjectContext = Depends(_READ)) -> list[ChapterOut]:
    visible = _visible(ctx)
    return [c for c in list_chapters(ctx.db, ctx.project) if visible("chapter", c.id)]


def _get_chapter(db: Session, project: Project, key: str) -> Chapter:
    c = find_chapter(db, project, key)
    if c is None:
        raise HTTPException(404, "Chapter not found")
    return c


@router.post("/chapters", response_model=ChapterOut, status_code=201)
def post_chapter(body: ChapterIn, ctx: ProjectContext = Depends(_WRITE)) -> ChapterOut:
    c = create_chapter(ctx.db, ctx.project, ctx.actor, body)
    ctx.db.commit()
    return chapter_out(ctx.db, ctx.project, c)


@router.get("/chapters/{key}", response_model=ChapterOut)
def get_chapter(key: str, ctx: ProjectContext = Depends(_READ)) -> ChapterOut:
    c = _get_chapter(ctx.db, ctx.project, key)
    if not _visible(ctx)("chapter", c.id):
        raise HTTPException(404, "Chapter not found")
    return chapter_out(ctx.db, ctx.project, c)


@router.patch("/chapters/{key}", response_model=ChapterOut)
def patch_chapter(
    key: str, body: ChapterPatch, ctx: ProjectContext = Depends(_WRITE)
) -> ChapterOut:
    c = _get_chapter(ctx.db, ctx.project, key)
    update_chapter(ctx.db, ctx.project, ctx.actor, c, body.model_dump(exclude_unset=True))
    ctx.db.commit()
    return chapter_out(ctx.db, ctx.project, c)


@router.delete("/chapters/{key}", status_code=204)
def remove_chapter(key: str, ctx: ProjectContext = Depends(_WRITE)) -> None:
    c = _get_chapter(ctx.db, ctx.project, key)
    delete_chapter(ctx.db, ctx.project, ctx.actor, c)
    ctx.db.commit()


@router.post("/assign", response_model=AssignOut)
def post_assign(body: AssignIn, ctx: ProjectContext = Depends(_WRITE)) -> AssignOut:
    out = assign_items(ctx.db, ctx.project, ctx.actor, body.refs, body.chapter)
    ctx.db.commit()
    return out


@router.get("/suggestions", response_model=list[SuggestionOut])
def get_suggestions(ctx: ProjectContext = Depends(_READ)) -> list[SuggestionOut]:
    return suggest_chapters(ctx.db, ctx.project, _visible(ctx))


@router.post("/suggestions/accept", response_model=list[ChapterOut], status_code=201)
def post_accept(body: AcceptIn, ctx: ProjectContext = Depends(_WRITE)) -> list[ChapterOut]:
    created = accept_suggestions(ctx.db, ctx.project, ctx.actor, body.keys)
    ctx.db.commit()
    return [chapter_out(ctx.db, ctx.project, c) for c in created]


__all__ = [
    "ALL_STAGES",
    "AUTO_TYPES",
    "ITEM_TYPES",
    "PATH_STAGES",
    "accept_suggestions",
    "assign_items",
    "build_story",
    "chapter_out",
    "chapters_of",
    "create_chapter",
    "delete_chapter",
    "find_chapter",
    "group_view",
    "list_chapters",
    "make_visible",
    "stage_view",
    "suggest_chapters",
    "update_chapter",
]

# keep the import used (REGISTRY documents which types the resolver knows)
assert set(ITEM_TYPES) <= set(REGISTRY)
