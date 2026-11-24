"""Module C (docs): meetings. Prefix: /api/projects/{slug}/meetings

Routes:
  GET    ""                      list (?q=&limit=&offset=), newest first
  GET    "/template"             {notes: "..."}: the Markdown template for new meeting notes
  POST   "/parse"                {raw}: read pasted minutes (date, title, attendees, items); no write
  POST   ""                      create {date?, title?, attendees?, notes?, raw?, from_template?}
  GET    "/{id}"                 one meeting with the tasks and decisions extracted from it
  PATCH  "/{id}"                 {date?, title?, attendees?, notes?, raw?}
  DELETE "/{id}"
  POST   "/{id}/extract"         ?dry_run=true: action items -> tasks, "Decision:" lines -> decisions

The minutes format (the same one `cairn import minutes` reads):

    # Weekly sync                    <- title (optional)
    Date: 2026-11-03                 <- or a "## 2026-11-03" heading
    Attendees: Ana, Ben, Chen
    ## Notes
    - free text ...
    Decision: we use the 2 km grid   <- a decision, anywhere in the text
    ## Action items
    - [ ] Ana: rerun the baseline by 2026-11-10
    - Ben - check the snow mask
    - Fix the loader (Chen)

The extractor is deterministic. The owner of an action item is only *guessed* from the text
("Name:", "Name - ...", "@name", "(Name)", "Name to ..."). The guess is written into the task;
the task is only assigned when the guess matches exactly one project member. Users are never
created. Re-running the extractor does not duplicate items (same meeting + same title).
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from cairn import search
from cairn.auth import Actor, current_actor
from cairn.db import PageParams, get_db, next_number, page_params
from cairn.entities import entity_url
from cairn.events import record_event
from cairn.links import Ref, remove_links_of
from cairn.models.core import Membership, Project, User
from cairn.models.docs import Comment, Meeting
from cairn.models.tasks import Decision, Task
from cairn.permissions import require_project_role
from cairn.schemas.core import Page
from cairn.schemas.docs import (
    ExtractedItemOut,
    ExtractOut,
    MeetingIn,
    MeetingListItem,
    MeetingOut,
    MeetingPatch,
    ParsedItemOut,
)
from cairn.wikilinks import sync_mentions

router = APIRouter(tags=["docs"])

# "Discussion", not "Notes": in the app, "notes" are the comments in the margin (Cairn Lite).
TEMPLATE = """## Discussion

-

## Action items

- [ ] Name: what to do

## Decisions

Decision: what we decided
"""

# Lines of the template that must never become tasks or decisions.
_PLACEHOLDERS = {"name: what to do", "what to do", "what we decided"}

# --------------------------------------------------------------------------- parser

_ACTION_SECTIONS = {
    "action items",
    "action item",
    "actions",
    "action points",
    "next steps",
    "todo",
    "todos",
    "to do",
    "to-do",
    "tasks",
}
_DECISION_SECTIONS = {"decisions", "decisions made", "agreed"}
_KNOWN_SECTIONS = (
    _ACTION_SECTIONS
    | _DECISION_SECTIONS
    | {"notes", "discussion", "agenda", "summary", "minutes", "updates", "attendees", "date"}
)
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
_LABEL = re.compile(
    r"^\s*[*_]{0,2}([A-Za-z][A-Za-z -]{0,30}?)[*_]{0,2}\s*:\s*[*_]{0,2}\s*(.*?)\s*$"
)
_BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+")
_CHECKBOX = re.compile(r"^\[([ xX])\]\s*")
_DECISION_LINE = re.compile(
    r"^[*_]{0,2}(?:decision|decided|agreed)[*_]{0,2}\s*:[*_]{0,2}\s*(.+)$", re.I
)
_DUE = re.compile(r"\b(?:by|due|before|until)\s*:?\s*(\d{4}-\d{2}-\d{2})\b", re.I)

_NAME = r"[A-ZÀ-Ý][\w.'’-]*(?:\s+[A-ZÀ-Ý][\w.'’-]*){0,2}"
_OWNER_PATTERNS: list[tuple[re.Pattern[str], bool]] = [
    # (pattern, strong) - a strong pattern is trusted even if the name is not an attendee
    (re.compile(r"^@([\w.-]+)[:,]?\s+(.+)$"), True),
    (re.compile(rf"^({_NAME})\s*:\s*(.+)$"), True),
    (re.compile(rf"^({_NAME})\s+[-–—]\s+(.+)$"), False),
    (re.compile(rf"^({_NAME})\s+(?:to|will|should|must|needs to|can)\s+(.+)$"), False),
    # "lena: rerun eval": a handle as written in the project files (only a known name or handle)
    (re.compile(r"^([a-z][\w.-]{1,30})\s*:\s*(.+)$"), False),
]
_TRAILING_OWNER: list[tuple[re.Pattern[str], bool]] = [
    (re.compile(rf"^(.+?)\s*[(\[]\s*(?:owner\s*:\s*)?@?({_NAME})\s*[)\]]\s*$"), True),
    (re.compile(rf"^(.+?)\s*[,;]?\s*owner\s*:\s*@?({_NAME})\s*$", re.I), True),
    (re.compile(r"^(.+?)\s+@([\w.-]+)\s*$"), True),
    (re.compile(rf"^(.+?)\s+[-–—]\s+({_NAME})\s*$"), False),
]
_NOT_NAMES = {
    "todo",
    "to do",
    "note",
    "notes",
    "fyi",
    "done",
    "action",
    "actions",
    "decision",
    "next",
    "question",
    "idea",
    "update",
    "status",
    "owner",
    "due",
    "info",
    "tbd",
    "important",
    "data",
    "code",
    "check",
    "fix",
    "add",
    "remove",
    "write",
    "read",
    "run",
    "send",
    "ask",
    "review",
    "follow up",
    "followup",
    "all",
    "everyone",
    "team",
    "we",
    "they",
    "someone",
    "nobody",
    "maybe",
    "optional",
    "later",
    "blocked",
    "wip",
    "the",
    "this",
    "that",
    "it",
    "goal",
    "plan",
    "problem",
}


@dataclass
class ParsedItem:
    type: str  # task | decision
    title: str
    line: str
    text: str = ""  # full text (decision body)
    owner_guess: str | None = None
    strong_owner: bool = False
    due_date: dt.date | None = None
    done: bool = False


@dataclass
class ParsedMinutes:
    date: dt.date | None = None
    title: str = ""
    attendees: list[str] = field(default_factory=list)
    notes: str = ""
    items: list[ParsedItem] = field(default_factory=list)


_DATE_FORMATS = (
    "%Y-%m-%d",
    "%d.%m.%Y",
    "%d/%m/%Y",
    "%d %B %Y",
    "%d %b %Y",
    "%B %d, %Y",
    "%b %d, %Y",
    "%B %d %Y",
    "%b %d %Y",
)


def parse_date(text: str) -> dt.date | None:
    t = re.sub(r"[*_`]", "", text or "").strip().rstrip(".")
    m = re.search(r"\d{4}-\d{2}-\d{2}", t)
    if m:
        try:
            return dt.date.fromisoformat(m.group(0))
        except ValueError:
            return None
    t = re.sub(r"^(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+", "", t, flags=re.I)
    t = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", t)
    for fmt in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(t, fmt).date()
        except ValueError:
            continue
    return None


def split_names(text: str) -> list[str]:
    parts = re.split(r"\s*(?:,|;|\band\b|&)\s*", re.sub(r"[*_`]", "", text or ""))
    out: list[str] = []
    for p in parts:
        p = _BULLET.sub("", p).strip().strip(".").strip()
        if p and p not in out and len(p) <= 100:
            out.append(p)
    return out


def _norm_section(text: str) -> str:
    return re.sub(r"[*_:`]", "", text or "").strip().lower()


def _plausible_name(name: str) -> bool:
    n = name.strip().lower()
    if not n or n in _NOT_NAMES or n.split()[0] in _NOT_NAMES:
        return False
    return not any(ch.isdigit() for ch in n)


def _clean_title(text: str) -> str:
    text = " ".join(text.strip().strip("-–—:;,").split())
    if text and text[0].islower():
        text = text[0].upper() + text[1:]
    return text[:500]


def guess_owner(text: str, known: list[str] | None = None) -> tuple[str | None, str, bool]:
    """(owner guess, text without the owner part, strong?). Never invents a user."""
    known_l = {k.lower() for k in (known or [])} | {
        k.split()[0].lower() for k in (known or []) if k.split()
    }
    # "@Full Name task": a known name of two or more words after "@" (longest first)
    if text.startswith("@"):
        low = text[1:].lower()
        for k in sorted(known or [], key=len, reverse=True):
            name = k.strip()
            if len(name.split()) >= 2 and low.startswith(name.lower()):
                rest = text[1 + len(name) :]
                if not rest or not (rest[0].isalnum() or rest[0] == "_"):
                    return text[1 : 1 + len(name)], rest.lstrip(" :,-–—"), True
    for pat, strong in _OWNER_PATTERNS:
        m = pat.match(text)
        if m and _plausible_name(m.group(1)):
            name, rest = m.group(1).strip(), m.group(2)
            if strong or name.lower() in known_l:
                return name, rest, strong or name.lower() in known_l
    for pat, strong in _TRAILING_OWNER:
        m = pat.match(text)
        if m and _plausible_name(m.group(2)):
            rest, name = m.group(1), m.group(2).strip()
            if strong or name.lower() in known_l:
                return name, rest, strong or name.lower() in known_l
    return None, text, False


def parse_action_line(line: str, known: list[str] | None = None) -> ParsedItem | None:
    text = _BULLET.sub("", line).strip()
    done = False
    cb = _CHECKBOX.match(text)
    if cb:
        done = cb.group(1).lower() == "x"
        text = text[cb.end() :].strip()
    text = re.sub(r"^~~(.*)~~$", r"\1", text).strip()
    text = re.sub(r"^(?:todo|to do|action|action item|ai)\s*:\s*", "", text, flags=re.I)
    if not re.search(r"[A-Za-z0-9]", text) or text.lower() in _PLACEHOLDERS:
        return None
    dm = _DECISION_LINE.match(text)
    if dm:
        return _decision_item(line, dm.group(1))
    owner, rest, strong = guess_owner(text, known)
    due = None
    m = _DUE.search(rest)
    if m:
        try:
            due = dt.date.fromisoformat(m.group(1))
        except ValueError:
            due = None
        if due is not None:
            # the date is in `due_date`; the title is the work ("Ask the provider")
            rest = (rest[: m.start()] + rest[m.end() :]).strip()
            rest = re.sub(r"\s*\(\s*\)", "", rest)
    title = _clean_title(rest)
    if not title:
        return None
    return ParsedItem(
        type="task",
        title=title,
        line=line.strip(),
        text=text,
        owner_guess=owner,
        strong_owner=strong,
        due_date=due,
        done=done,
    )


def _decision_item(line: str, text: str) -> ParsedItem | None:
    text = " ".join(re.sub(r"[*_]{2}", "", text).split())
    if not text or text.lower() in _PLACEHOLDERS:
        return None
    title = text
    if len(title) > 200:
        cut = title[:200].rsplit(" ", 1)[0]
        title = cut + "…"
    return ParsedItem(type="decision", title=_clean_title(title), line=line.strip(), text=text)


def parse_minutes(text: str, known_names: list[str] | None = None) -> ParsedMinutes:
    """Read meeting minutes (see the module docstring for the format)."""
    out = ParsedMinutes()
    section = ""
    notes_lines: list[str] = []
    in_code = False
    attendees_section = False
    seen_text = False  # a non-empty line was read
    for raw in (text or "").splitlines():
        line = raw.rstrip()
        if line.strip().startswith(("```", "~~~")):
            in_code = not in_code
            notes_lines.append(line)
            continue
        if in_code:
            notes_lines.append(line)
            continue
        hm = _HEADING.match(line)
        if hm:
            seen_text = True
            head = hm.group(1)
            name = _norm_section(head)
            attendees_section = False
            d = parse_date(head) if not name.startswith(tuple(_KNOWN_SECTIONS)) else None
            if d and out.date is None and not section and not out.items:
                out.date = d
                rest = re.sub(r"\d{4}-\d{2}-\d{2}", "", re.sub(r"[*_`]", "", head))
                rest = " ".join(rest.strip(" -–—:|,").split())
                if not out.title and re.search(r"[A-Za-z]{3}", rest) and not parse_date(rest):
                    out.title = rest[:300]
                continue
            if name in ("attendees", "participants", "present"):
                attendees_section = True
                section = "attendees"
                continue
            if name in ("date",):
                section = "date"
                continue
            if name not in _KNOWN_SECTIONS and not out.title and not out.items and not section:
                out.title = " ".join(re.sub(r"[*_`]", "", head).split())[:300]
                continue
            section = name
            notes_lines.append(line)
            continue
        lm = _LABEL.match(line) if not _BULLET.match(line) else None
        first = line.strip()
        if first and not seen_text:
            seen_text = True
            # a usual first line without a heading: "Friday sync 2026-11-20"
            plain_line = not lm and not _BULLET.match(line) and len(first) <= 120
            if plain_line and not section and not out.title and not out.items:
                d = parse_date(first)
                rest = re.sub(r"\d{4}-\d{2}-\d{2}", "", re.sub(r"[*_`]", "", first))
                rest = " ".join(rest.strip(" -–—:|,").split())
                if d and out.date is None:
                    out.date = d
                short = len(rest) <= 60 and not rest.endswith((".", "?", "!"))
                if re.search(r"[A-Za-z]{3}", rest) and not parse_date(rest) and (d or short):
                    out.title = rest[:300]
                if d:
                    continue  # without a date the line also stays in the notes
        if lm:
            label, value = _norm_section(lm.group(1)), lm.group(2)
            if label in ("date", "when") and value and parse_date(value):
                out.date = out.date or parse_date(value)
                continue
            if label in ("attendees", "participants", "present", "who") and value:
                out.attendees.extend(n for n in split_names(value) if n not in out.attendees)
                continue
            if label == "title" and value:
                out.title = value[:300]
                continue
            if label in _KNOWN_SECTIONS and not value:
                section = label
                attendees_section = label == "attendees"
                if attendees_section:
                    continue
                notes_lines.append(line)
                continue
        stripped = line.strip()
        if section == "date" and stripped:
            d = parse_date(stripped)
            if d:
                out.date = out.date or d
                continue
        if attendees_section and stripped:
            out.attendees.extend(n for n in split_names(stripped) if n not in out.attendees)
            continue
        notes_lines.append(line)
        if not stripped:
            continue
        body = _BULLET.sub("", stripped)
        dm = _DECISION_LINE.match(body)
        if dm:
            item = _decision_item(stripped, dm.group(1))
            if item:
                out.items.append(item)
            continue
        if section in _ACTION_SECTIONS:
            item = parse_action_line(stripped, (known_names or []) + out.attendees)
            if item:
                out.items.append(item)
        elif section in _DECISION_SECTIONS and _BULLET.match(stripped):
            item = _decision_item(stripped, body)
            if item:
                out.items.append(item)
    out.notes = "\n".join(notes_lines).strip("\n") + ("\n" if notes_lines else "")
    out.notes = out.notes if out.notes.strip() else ""
    return out


# --------------------------------------------------------------------------- helpers


def _meeting_title(m: Meeting) -> str:
    return m.title or f"Meeting {m.date.isoformat()}"


def get_meeting_or_404(db: Session, project: Project, meeting_id: str) -> Meeting:
    m = db.get(Meeting, meeting_id)
    if m is None or m.project_id != project.id:
        raise HTTPException(404, "Meeting not found")
    return m


def _members(db: Session, project_id: str) -> list[User]:
    return list(
        db.scalars(
            select(User)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.project_id == project_id)
        )
    )


def match_member(guess: str | None, members: list[User]) -> User | None:
    """The one member whose full name, first name or email name is `guess` (else None)."""
    if not guess:
        return None
    g = guess.strip().lstrip("@").lower()
    exact = [u for u in members if u.name.strip().lower() == g]
    if len(exact) == 1:
        return exact[0]
    if exact:
        return None
    first = [u for u in members if u.name.split() and u.name.split()[0].lower() == g]
    if len(first) == 1:
        return first[0]
    if first:
        return None
    handle = [u for u in members if u.email.split("@")[0].lower() == g]
    return handle[0] if len(handle) == 1 else None


def _counts(db: Session, model: Any, meeting_ids: list[str]) -> dict[str, int]:
    if not meeting_ids:
        return {}
    return dict(
        db.execute(
            select(model.source_meeting_id, func.count())
            .where(model.source_meeting_id.in_(meeting_ids))
            .group_by(model.source_meeting_id)
        ).all()
    )


def _base_fields(m: Meeting) -> dict[str, Any]:
    return {
        "id": m.id,
        "project_id": m.project_id,
        "created_at": m.created_at,
        "updated_at": m.updated_at,
        "created_by": m.created_by,
        "date": m.date,
        "title": m.title,
        "attendees": list(m.attendees or []),
        "has_raw": bool((m.raw or "").strip()),
    }


def _extracted(db: Session, project: Project, m: Meeting) -> tuple[list[Any], list[Any]]:
    tasks = list(
        db.scalars(select(Task).where(Task.source_meeting_id == m.id).order_by(Task.number))
    )
    decisions = list(
        db.scalars(
            select(Decision).where(Decision.source_meeting_id == m.id).order_by(Decision.number)
        )
    )
    users = (
        {
            u.id: u
            for u in db.scalars(
                select(User).where(
                    User.id.in_({t.assignee_user_id for t in tasks if t.assignee_user_id})
                )
            )
        }
        if any(t.assignee_user_id for t in tasks)
        else {}
    )
    t_out = []
    for t in tasks:
        u = users.get(t.assignee_user_id) if t.assignee_user_id else None
        t_out.append(
            ExtractedItemOut(
                type="task",
                id=t.id,
                number=t.number,
                title=t.title,
                status=t.status,
                url=entity_url(db, project.slug, "task", t),
                owner_guess=_owner_from_body(t.body),
                assignee={"id": u.id, "name": u.name} if u else None,
            )
        )
    d_out = [
        ExtractedItemOut(
            type="decision",
            id=d.id,
            number=d.number,
            title=d.title,
            status=d.status,
            url=entity_url(db, project.slug, "decision", d),
        )
        for d in decisions
    ]
    return t_out, d_out


_QUOTE_MARKER = re.compile(r"^\s*(?:[-*+]\s+)?(?:\[[ xX]\]\s*)?")
_OWNER_LINE = re.compile(r"^Owner named in the notes: \*\*(.+?)\*\*", re.M)


def _owner_from_body(body: str) -> str | None:
    m = _OWNER_LINE.search(body or "")
    return m.group(1) if m else None


def meeting_out(db: Session, project: Project, m: Meeting) -> MeetingOut:
    tasks, decisions = _extracted(db, project, m)
    return MeetingOut(
        **_base_fields(m),
        task_count=len(tasks),
        decision_count=len(decisions),
        notes=m.notes,
        raw=m.raw,
        url=entity_url(db, project.slug, "meeting", m),
        tasks=tasks,
        decisions=decisions,
    )


def _index(db: Session, m: Meeting) -> None:
    body = "\n".join([", ".join(m.attendees or []), m.notes or "", m.raw or ""])
    search.index_entity(db, m.project_id, "meeting", m.id, _meeting_title(m), body)


# --------------------------------------------------------------------------- services


def create_meeting(
    db: Session,
    project: Project,
    actor: Actor | None,
    *,
    date: dt.date | None = None,
    title: str = "",
    attendees: list[str] | None = None,
    notes: str | None = None,
    raw: str = "",
    from_template: bool = False,
) -> Meeting:
    """Create a meeting. With `raw` minutes, missing date/title/attendees/notes come from it."""
    parsed = parse_minutes(raw) if raw.strip() else None
    if notes is None or not notes.strip():
        notes = parsed.notes if parsed else ""
    if not notes.strip() and from_template:
        notes = TEMPLATE
    m = Meeting(
        project_id=project.id,
        date=date or (parsed.date if parsed else None) or dt.date.today(),
        title=(title or (parsed.title if parsed else "")).strip()[:300],
        attendees=[
            a.strip() for a in (attendees or (parsed.attendees if parsed else [])) if a.strip()
        ],
        notes=notes,
        raw=raw or "",
        **(actor.creator_fields() if actor else {}),
    )
    db.add(m)
    db.flush()
    synced = sync_mentions(db, project.id, actor, Ref("meeting", m.id), m.notes)
    record_event(
        db,
        project.id,
        actor,
        "meeting.created",
        "meeting",
        m.id,
        f'Added meeting notes "{_meeting_title(m)}"',
        {
            "date": m.date.isoformat(),
            "title": m.title,
            "attendees": m.attendees,
            "from_raw": bool(raw.strip()),
            **synced.as_payload(),
        },
    )
    _index(db, m)
    return m


def _member_handles(db: Session, project_id: str, members: list[User]) -> dict[str, User]:
    """handle (lowercase, as in the project files, e.g. "lena") -> member."""
    from cairn.vault.context import handle_of

    out: dict[str, User] = {}
    for u in members:
        try:
            h = handle_of(db, project_id, u.id)
        except Exception:  # noqa: BLE001 - a handle is a nice extra, never a reason to fail
            h = None
        if h:
            out[h.lower()] = u
    return out


def task_key(title: str | None) -> str:
    """How an action item line and its task are matched: the title without a due date phrase,
    in lower case ("Ask the provider by 2026-11-24" = "ask the provider")."""
    text = _DUE.sub("", title or "")
    return " ".join(text.split()).strip(" -–—:;,").lower()


def _parsed_items(db: Session, project: Project, m: Meeting) -> tuple[ParsedMinutes, list, dict]:
    members = _members(db, project.id)
    handles = _member_handles(db, project.id, members)
    known = [u.name for u in members] + list(m.attendees or []) + list(handles)
    text = m.notes if (m.notes or "").strip() else m.raw
    return parse_minutes(text or "", known), members, handles


def sync_done_items(db: Session, project: Project, actor: Actor | None, m: Meeting) -> list[str]:
    """Action items ticked in the notes (`- [x] ...`) close their tasks: the meeting notes and
    the task list say the same. A box that is not ticked never reopens a task (people close
    tasks in the app too). Returns the ids of the tasks it closed."""
    from cairn.api.tasks import update_task
    from cairn.schemas.tasks import TaskPatch

    parsed, _members_, _handles = _parsed_items(db, project, m)
    done = {task_key(it.title) for it in parsed.items if it.type == "task" and it.done}
    if not done:
        return []
    closed: list[str] = []
    for t in db.scalars(
        select(Task).where(
            Task.project_id == project.id, Task.source_meeting_id == m.id, Task.status != "done"
        )
    ):
        if task_key(t.title) in done:
            update_task(db, project, actor, t, TaskPatch(status="done"))  # type: ignore[arg-type]
            closed.append(t.id)
    return closed


def extract_meeting(
    db: Session, project: Project, actor: Actor | None, m: Meeting, *, dry_run: bool = False
) -> ExtractOut:
    """Turn action items into tasks and "Decision:" lines into decisions (no duplicates). Ticked
    action items close the tasks made from them earlier."""
    parsed, members, handles = _parsed_items(db, project, m)
    if not dry_run:
        sync_done_items(db, project, actor, m)
    existing_tasks = {
        task_key(t) for t in db.scalars(select(Task.title).where(Task.source_meeting_id == m.id))
    }
    existing_decisions = {
        t.lower()
        for t in db.scalars(select(Decision.title).where(Decision.source_meeting_id == m.id))
    }
    items: list[ParsedItemOut] = []
    created: list[ExtractedItemOut] = []
    skipped = 0
    seen: set[tuple[str, str]] = set()
    mtitle = _meeting_title(m)
    for it in parsed.items:
        key = (it.type, it.title.lower())
        exists = key in seen or (
            task_key(it.title) in existing_tasks
            if it.type == "task"
            else it.title.lower() in existing_decisions
        )
        seen.add(key)
        member = match_member(it.owner_guess, members) if it.type == "task" else None
        if member is None and it.type == "task" and it.owner_guess:
            member = handles.get(it.owner_guess.lstrip("@").lower())
        items.append(
            ParsedItemOut(
                type=it.type,
                title=it.title,
                line=it.line,
                owner_guess=it.owner_guess,
                assignee={"id": member.id, "name": member.name} if member else None,
                due_date=it.due_date,
                done=it.done,
                exists=exists,
            )
        )
        if exists:
            skipped += 1
            continue
        if dry_run:
            continue
        if it.type == "task":
            created.append(_create_task(db, project, actor, m, mtitle, it, member))
        else:
            created.append(_create_decision(db, project, actor, m, mtitle, it))
    if created:
        n_t = sum(1 for c in created if c.type == "task")
        n_d = len(created) - n_t
        record_event(
            db,
            project.id,
            actor,
            "meeting.extracted",
            "meeting",
            m.id,
            f"Extracted {n_t} task{'s' if n_t != 1 else ''} and {n_d} decision"
            f'{"s" if n_d != 1 else ""} from "{mtitle}"',
            {
                "tasks": [c.id for c in created if c.type == "task"],
                "decisions": [c.id for c in created if c.type == "decision"],
                "skipped": skipped,
            },
        )
    return ExtractOut(dry_run=dry_run, items=items, created=created, skipped=skipped)


def meeting_link(db: Session, project: Project, m: Meeting, label: str) -> str:
    """`[[<meeting file name>|<label>]]` (SPEC-V2 S.5.3, D12): also works in Obsidian."""
    from cairn.vault import engine

    return engine.body_link(db, project, "meeting", m, label)


def _create_task(
    db: Session,
    project: Project,
    actor: Actor | None,
    m: Meeting,
    mtitle: str,
    it: ParsedItem,
    member: User | None,
) -> ExtractedItemOut:
    status = "done" if it.done else "todo"
    pos = db.scalar(
        select(func.max(Task.position)).where(Task.project_id == project.id, Task.status == status)
    )
    lines = [f"From the meeting {meeting_link(db, project, m, mtitle)} on {m.date.isoformat()}."]
    # the owner line only when no member matched (else it repeats the assignee)
    if it.owner_guess and member is None:
        lines.append(f"Owner named in the notes: **{it.owner_guess}**")
    # the quoted line without its list marker and checkbox: a "[ ]" here looked clickable
    lines.append(f"> {_QUOTE_MARKER.sub('', it.line)}")
    t = Task(
        project_id=project.id,
        number=next_number(db, Task, project.id),
        title=it.title,
        body="\n\n".join(lines),
        status=status,
        priority="normal",
        assignee_user_id=member.id if member else None,
        due_date=it.due_date,
        position=(pos or 0.0) + 1.0,
        source_meeting_id=m.id,
        **(actor.creator_fields() if actor else {}),
    )
    db.add(t)
    db.flush()
    record_event(
        db,
        project.id,
        actor,
        "task.created",
        "task",
        t.id,
        f'Created task #{t.number} "{t.title}" from meeting "{mtitle}"',
        {
            "number": t.number,
            "title": t.title,
            "status": t.status,
            "assignee_user_id": t.assignee_user_id,
            "owner_guess": it.owner_guess,
            "due_date": t.due_date.isoformat() if t.due_date else None,
            "source_meeting_id": m.id,
        },
    )
    search.index_entity(db, project.id, "task", t.id, f"#{t.number} {t.title}", t.body)
    return ExtractedItemOut(
        type="task",
        id=t.id,
        number=t.number,
        title=t.title,
        status=t.status,
        url=entity_url(db, project.slug, "task", t),
        owner_guess=it.owner_guess,
        assignee={"id": member.id, "name": member.name} if member else None,
    )


def _create_decision(
    db: Session, project: Project, actor: Actor | None, m: Meeting, mtitle: str, it: ParsedItem
) -> ExtractedItemOut:
    d = Decision(
        project_id=project.id,
        number=next_number(db, Decision, project.id),
        title=it.title,
        context=(
            f"Decided in the meeting {meeting_link(db, project, m, mtitle)} on "
            f"{m.date.isoformat()}."
        ),
        decision=it.text or it.title,
        alternatives="",
        status="accepted",
        decided_on=m.date,
        source_meeting_id=m.id,
        **(actor.creator_fields() if actor else {}),
    )
    db.add(d)
    db.flush()
    record_event(
        db,
        project.id,
        actor,
        "decision.created",
        "decision",
        d.id,
        f'Recorded decision D{d.number} "{d.title}" from meeting "{mtitle}"',
        {
            "number": d.number,
            "title": d.title,
            "status": d.status,
            "decided_on": d.decided_on.isoformat() if d.decided_on else None,
            "source_meeting_id": m.id,
        },
    )
    search.index_entity(
        db, project.id, "decision", d.id, f"D{d.number} {d.title}", f"{d.context}\n{d.decision}"
    )
    return ExtractedItemOut(
        type="decision",
        id=d.id,
        number=d.number,
        title=d.title,
        status=d.status,
        url=entity_url(db, project.slug, "decision", d),
    )


# --------------------------------------------------------------------------- routes


class ParseIn(BaseModel):
    raw: str


class ParseOut(BaseModel):
    date: dt.date | None
    title: str
    attendees: list[str]
    notes: str
    items: list[ParsedItemOut]


@router.get("", response_model=Page[MeetingListItem])
def list_meetings(
    slug: str,
    page: PageParams = Depends(page_params),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    project = require_project_role(db, slug, actor, "viewer", section="meetings")
    stmt = select(Meeting).where(Meeting.project_id == project.id)
    if page.q:
        like = f"%{page.q.strip()}%"
        stmt = stmt.where(
            Meeting.title.ilike(like) | Meeting.notes.ilike(like) | Meeting.raw.ilike(like)
        )
    stmt = stmt.order_by(Meeting.date.desc(), Meeting.created_at.desc())
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = list(db.scalars(stmt.limit(page.limit).offset(page.offset)))
    ids = [r.id for r in rows]
    tc, dc = _counts(db, Task, ids), _counts(db, Decision, ids)
    items = [
        MeetingListItem(
            **_base_fields(r), task_count=tc.get(r.id, 0), decision_count=dc.get(r.id, 0)
        )
        for r in rows
    ]
    return {"items": items, "total": total}


@router.get("/template")
def template(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> dict[str, str]:
    require_project_role(db, slug, actor, "viewer", section="meetings")
    return {"notes": TEMPLATE}


@router.post("/parse", response_model=ParseOut)
def parse(
    slug: str,
    body: ParseIn,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> ParseOut:
    """Preview what Cairn reads from pasted minutes. Nothing is saved."""
    project = require_project_role(db, slug, actor, "viewer", section="meetings")
    members = _members(db, project.id) if not actor.is_anonymous else []
    handles = _member_handles(db, project.id, members)
    parsed = parse_minutes(body.raw, [u.name for u in members] + list(handles))
    items = []
    for it in parsed.items:
        member = match_member(it.owner_guess, members) if it.type == "task" else None
        if member is None and it.type == "task" and it.owner_guess:
            member = handles.get(it.owner_guess.lstrip("@").lower())
        items.append(
            ParsedItemOut(
                type=it.type,
                title=it.title,
                line=it.line,
                owner_guess=it.owner_guess,
                assignee={"id": member.id, "name": member.name} if member else None,
                due_date=it.due_date,
                done=it.done,
            )
        )
    return ParseOut(
        date=parsed.date,
        title=parsed.title,
        attendees=parsed.attendees,
        notes=parsed.notes,
        items=items,
    )


@router.post("", response_model=MeetingOut, status_code=201)
def create_meeting_route(
    slug: str,
    body: MeetingIn,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> MeetingOut:
    project = require_project_role(db, slug, actor, "editor", section="meetings")
    m = create_meeting(
        db,
        project,
        actor,
        date=body.date,
        title=body.title,
        attendees=body.attendees,
        notes=body.notes,
        raw=body.raw,
        from_template=body.from_template,
    )
    db.commit()
    return meeting_out(db, project, m)


@router.get("/{meeting_id}", response_model=MeetingOut)
def get_meeting(
    slug: str,
    meeting_id: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> MeetingOut:
    project = require_project_role(db, slug, actor, "viewer", section="meetings")
    return meeting_out(db, project, get_meeting_or_404(db, project, meeting_id))


@router.patch("/{meeting_id}", response_model=MeetingOut)
def update_meeting(
    slug: str,
    meeting_id: str,
    body: MeetingPatch,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> MeetingOut:
    project = require_project_role(db, slug, actor, "editor", section="meetings")
    m = get_meeting_or_404(db, project, meeting_id)
    changes = body.model_dump(exclude_unset=True)
    if changes.get("date", m.date) is None:
        changes.pop("date")
    if "attendees" in changes and changes["attendees"] is not None:
        changes["attendees"] = [a.strip() for a in changes["attendees"] if a.strip()]
    changed = [k for k, v in changes.items() if v is not None and getattr(m, k) != v]
    if not changed:
        return meeting_out(db, project, m)
    for k in changed:
        setattr(m, k, changes[k])
    db.flush()
    payload: dict[str, Any] = {"fields": changed}
    if "notes" in changed:
        payload.update(
            sync_mentions(db, project.id, actor, Ref("meeting", m.id), m.notes).as_payload()
        )
    if "notes" in changed or "raw" in changed:
        closed = sync_done_items(db, project, actor, m)
        if closed:
            payload["closed_tasks"] = closed
    record_event(
        db,
        project.id,
        actor,
        "meeting.edited",
        "meeting",
        m.id,
        f'Edited meeting notes "{_meeting_title(m)}"',
        payload,
    )
    _index(db, m)
    db.commit()
    return meeting_out(db, project, m)


@router.delete("/{meeting_id}", status_code=204)
def delete_meeting(
    slug: str,
    meeting_id: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> None:
    project = require_project_role(db, slug, actor, "editor", section="meetings")
    m = get_meeting_or_404(db, project, meeting_id)
    comment_ids = list(
        db.scalars(
            select(Comment.id).where(Comment.target_type == "meeting", Comment.target_id == m.id)
        )
    )
    for cid in comment_ids:
        search.remove_entity(db, "comment", cid)
        remove_links_of(db, ("comment", cid))
    record_event(
        db,
        project.id,
        actor,
        "meeting.deleted",
        "meeting",
        m.id,
        f'Deleted meeting notes "{_meeting_title(m)}"',
        {"date": m.date.isoformat(), "title": m.title},
    )
    if comment_ids:
        db.execute(
            delete(Comment)
            .where(Comment.id.in_(comment_ids))
            .execution_options(synchronize_session=False)
        )
    # Tasks and decisions made from this meeting stay; they only lose the back reference.
    for model in (Task, Decision):
        for row in db.scalars(select(model).where(model.source_meeting_id == m.id)):
            row.source_meeting_id = None
    remove_links_of(db, ("meeting", m.id))
    search.remove_entity(db, "meeting", m.id)
    db.delete(m)
    db.commit()


@router.post("/{meeting_id}/extract", response_model=ExtractOut)
def extract(
    slug: str,
    meeting_id: str,
    dry_run: bool = Query(False, description="Only show what would be created"),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> ExtractOut:
    project = require_project_role(
        db, slug, actor, "viewer" if dry_run else "editor", section="meetings"
    )
    m = get_meeting_or_404(db, project, meeting_id)
    result = extract_meeting(db, project, actor, m, dry_run=dry_run)
    if not dry_run:
        db.commit()
    return result
