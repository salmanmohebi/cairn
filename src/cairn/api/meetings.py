"""Module C (docs): meetings. Prefix: /api/projects/{slug}/meetings

Routes:
  GET    ""                      list (?q=&limit=&offset=), newest first
  GET    "/template"             {notes: "..."}: the Markdown template for new meeting notes
  POST   ""                      create {date?, title?, attendees?, notes?, raw?, from_template?}
  GET    "/{id}"                 one meeting with the tasks and decisions extracted from it
  PATCH  "/{id}"                 {date?, title?, attendees?, notes?, raw?}
  DELETE "/{id}"
  POST   "/{id}/extract"         ?dry_run=true: action items -> tasks, "Decision:" lines -> decisions
  GET    "/follow-up?of=&title=&attendees="   M8: the notes a follow-up starts with (preview);
                                 of = a meeting id, else the newest meeting with `title`

Follow-ups (M8, pro round): a meeting can follow up an earlier one (`follow_up_of`, front matter
`follow_up_of: [[file]]`). Its notes start with "Open from last time" (tasks from the earlier
meeting, or carried in its own "Open from last time", that are not done; ticking one closes the
task) and "Since last time" (per attendee: results, decisions, data issues and finished steps
since the earlier meeting's date, as plain wikilinks that also work in Obsidian).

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
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from cairn import search
from cairn.auth import Actor, current_actor
from cairn.db import PageParams, existing_by_client_key, get_db, next_number, page_params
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
    FollowUpOut,
    MeetingIn,
    MeetingListItem,
    MeetingOut,
    MeetingPatch,
    MeetingRef,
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
    | {"open from last time", "since last time"}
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
        "client_key": m.client_key,
        "follow_up_of_id": m.follow_up_of_id,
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


def meeting_ref(db: Session, project: Project, m: Meeting | None) -> MeetingRef | None:
    if m is None:
        return None
    return MeetingRef(
        id=m.id,
        title=_meeting_title(m),
        date=m.date,
        url=entity_url(db, project.slug, "meeting", m),
    )


def meeting_out(db: Session, project: Project, m: Meeting) -> MeetingOut:
    tasks, decisions = _extracted(db, project, m)
    prev = db.get(Meeting, m.follow_up_of_id) if m.follow_up_of_id else None
    nxt = db.scalar(
        select(Meeting)
        .where(Meeting.project_id == project.id, Meeting.follow_up_of_id == m.id)
        .order_by(Meeting.date.desc(), Meeting.created_at.desc())
        .limit(1)
    )
    return MeetingOut(
        **_base_fields(m),
        task_count=len(tasks),
        decision_count=len(decisions),
        notes=m.notes,
        raw=m.raw,
        url=entity_url(db, project.slug, "meeting", m),
        tasks=tasks,
        decisions=decisions,
        follow_up_of=meeting_ref(
            db, project, prev if prev and prev.project_id == project.id else None
        ),
        next_meeting=meeting_ref(db, project, nxt),
    )


def _index(db: Session, m: Meeting) -> None:
    body = "\n".join([", ".join(m.attendees or []), m.notes or "", m.raw or ""])
    search.index_entity(db, m.project_id, "meeting", m.id, _meeting_title(m), body)


# --------------------------------------------------------------------------- follow-ups (M8)

FOLLOW_OPEN = "Open from last time"
FOLLOW_SINCE = "Since last time"
_SINCE_CAP = 5  # links per kind and person; the rest is "+N more"
_TICKED = re.compile(r"^\s*(?:[-*+]\s+)\[[xX]\]")
_OPEN_LINE = re.compile(r"^\s*(?:[-*+]\s+)\[[ xX]\]")


def latest_with_title(
    db: Session, project: Project, title: str, *, exclude_id: str | None = None
) -> Meeting | None:
    """The newest meeting with this title (case and spaces ignored), else None."""
    want = " ".join((title or "").split()).lower()
    if not want:
        return None
    stmt = (
        select(Meeting)
        .where(Meeting.project_id == project.id, func.lower(Meeting.title) == want)
        .order_by(Meeting.date.desc(), Meeting.created_at.desc())
    )
    if exclude_id:
        stmt = stmt.where(Meeting.id != exclude_id)
    return db.scalar(stmt.limit(1))


def resolve_follow_up(
    db: Session, project: Project, key: str | None, *, title: str = ""
) -> Meeting | None:
    """The meeting a new one follows up: an id, a [[wikilink]] or a meeting title; "last" (or
    "auto") = the newest meeting with `title`. Raises 404 when a key names no meeting."""
    key = (key or "").strip()
    if not key:
        return None
    if key.lower() in ("last", "auto", "latest"):
        return latest_with_title(db, project, title)
    m = db.get(Meeting, key)
    if m is not None and m.project_id == project.id:
        return m
    from cairn.wikilinks import parse_wikilinks, resolve_wikilink

    refs = parse_wikilinks(key if key.startswith("[[") else f"[[meeting:{key}]]")
    for ref in refs:
        hit = resolve_wikilink(db, project.id, ref)
        if hit is not None and hit[0] == "meeting":
            return hit[1]
    m = latest_with_title(db, project, key)
    if m is None:
        raise HTTPException(404, "Meeting to follow up not found")
    return m


def _section_lines(notes: str, heading: str) -> list[str]:
    """The lines under `## <heading>` (until the next heading of the same or a higher level)."""
    out: list[str] = []
    level = 0
    in_code = False
    for line in (notes or "").splitlines():
        if line.strip().startswith(("```", "~~~")):
            in_code = not in_code
        hm = None if in_code else re.match(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if hm:
            if level and len(hm.group(1)) <= level:
                break
            if not level and _norm_section(hm.group(2)) == heading.lower():
                level = len(hm.group(1))
                continue
        if level:
            out.append(line)
    return out


def _open_section_tasks(
    db: Session, project: Project, notes: str, *, ticked: bool | None = None
) -> list[Task]:
    """Tasks linked from checkbox lines under "Open from last time" (ticked=True: only ticked
    lines, False: only open boxes, None: all)."""
    from cairn.wikilinks import parse_wikilinks, resolve_wikilink

    out: list[Task] = []
    seen: set[str] = set()
    for line in _section_lines(notes, FOLLOW_OPEN):
        if not _OPEN_LINE.match(line):
            continue
        is_ticked = bool(_TICKED.match(line))
        if ticked is not None and is_ticked != ticked:
            continue
        for ref in parse_wikilinks(line)[:1]:
            hit = resolve_wikilink(db, project.id, ref)
            if hit is not None and hit[0] == "task" and hit[1].id not in seen:
                seen.add(hit[1].id)
                out.append(hit[1])
    return out


def open_tasks_of(db: Session, project: Project, prev: Meeting) -> list[Task]:
    """Tasks that are not done: made from `prev`, or carried in its "Open from last time"."""
    rows = list(
        db.scalars(
            select(Task)
            .where(
                Task.project_id == project.id,
                Task.source_meeting_id == prev.id,
                Task.status != "done",
            )
            .order_by(Task.number)
        )
    )
    have = {t.id for t in rows}
    for t in _open_section_tasks(db, project, prev.notes):
        if t.id not in have and t.status != "done" and t.project_id == project.id:
            have.add(t.id)
            rows.append(t)
    return rows


def _task_line(db: Session, project: Project, t: Task) -> str:
    bits = []
    if t.assignee_user_id:
        u = db.get(User, t.assignee_user_id)
        if u is not None and u.name:
            bits.append(u.name)
    elif _owner_from_body(t.body):
        bits.append(str(_owner_from_body(t.body)))
    if t.status in ("doing", "review"):
        bits.append("in progress" if t.status == "doing" else "in review")
    if t.due_date:
        bits.append(f"due {_day(t.due_date, year=False)}")
    label = f"#{t.number}"
    from cairn.vault import engine

    link = engine.body_link(db, project, "task", t, label)
    tail = f" ({', '.join(bits)})" if bits else ""
    return f"- [ ] {link} {_one_line(t.title)}{tail}"


def _day(d: dt.date, year: bool = True) -> str:
    """18 Nov 2026 (or 18 Nov): how people write dates in notes."""
    return f"{d.day} {d.strftime('%b')}" + (f" {d.year}" if year else "")


def _one_line(text: str, n: int = 120) -> str:
    text = " ".join((text or "").split()).replace("[[", "(").replace("]]", ")")
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _since_items(
    db: Session, project: Project, user_id: str, since: dt.datetime, prev: Meeting | None = None
) -> list[tuple[str, list[str]]]:
    """[(kind label, [links])] of what one person (and their agents) recorded since `since`."""
    from cairn.models.data import Issue
    from cairn.models.log import Finding, Step
    from cairn.vault import engine

    def links(etype: str, rows: list[Any], label: Any) -> list[str]:
        out = [engine.body_link(db, project, etype, r, _one_line(label(r), 80)) for r in rows]
        if len(rows) > _SINCE_CAP:
            out = out[:_SINCE_CAP] + [f"+{len(rows) - _SINCE_CAP} more"]
        return out

    def rows(model: Any, *extra: Any, when: Any = None) -> list[Any]:
        col = when if when is not None else model.created_at
        return list(
            db.scalars(
                select(model)
                .where(
                    model.project_id == project.id,
                    model.created_by_user_id == user_id,
                    col >= since,
                    *extra,
                )
                .order_by(col)
                .limit(_SINCE_CAP + 50)
            )
        )

    out: list[tuple[str, list[str]]] = []
    results = rows(Finding)
    if results:
        out.append(("Results", links("finding", results, lambda r: r.title)))
    # not the decisions taken in the earlier meeting itself (they are not news since then)
    decisions = [
        d
        for d in rows(Decision)
        if prev is None or getattr(d, "source_meeting_id", None) != prev.id
    ]
    if decisions:
        out.append(("Decisions", links("decision", decisions, lambda r: f"D{r.number} {r.title}")))
    issues = rows(Issue)
    if issues:
        out.append(("Data issues", links("issue", issues, lambda r: f"#{r.number} {r.title}")))
    steps = rows(Step, Step.status == "done", when=func.coalesce(Step.ended_at, Step.created_at))
    if steps:
        out.append(("Finished steps", links("step", steps, lambda r: r.title)))
    return out


def follow_up_text(
    db: Session,
    project: Project,
    prev: Meeting,
    *,
    attendees: list[str] | None = None,
    now: dt.datetime | None = None,
) -> str:
    """The start of a follow-up's notes: "Open from last time" and "Since last time".

    Plain Markdown: checkbox lines with a task wikilink (ticking one closes the task), and per
    attendee one line per kind (results, decisions, data issues, finished steps) with
    wikilinks. Names that match no member are left out of "Since last time"; without attendees
    it lists every member who recorded something."""
    lines = [f"## {FOLLOW_OPEN}", ""]
    open_rows = open_tasks_of(db, project, prev)
    if open_rows:
        lines += [_task_line(db, project, t) for t in open_rows]
    else:
        lines.append("Nothing open.")
    since = dt.datetime.combine(prev.date, dt.time.min, tzinfo=dt.UTC)
    lines += ["", f"## {FOLLOW_SINCE}", ""]
    members = _members(db, project.id)
    handles = _member_handles(db, project.id, members)
    people: list[User] = []
    for name in attendees if attendees is not None else list(prev.attendees or []):
        u = match_member(name, members) or handles.get(name.strip().lstrip("@").lower())
        if u is not None and u not in people:
            people.append(u)
    if not people:
        people = sorted(members, key=lambda u: (u.name or "").lower())
        only_active = True
    else:
        only_active = False
    wrote = False
    for u in people:
        items = _since_items(db, project, u.id, since, prev)
        if not items and only_active:
            continue
        wrote = True
        lines.append(f"**{u.name}**")
        lines.append("")
        if items:
            lines += [f"- {kind}: {', '.join(found)}" for kind, found in items]
        else:
            lines.append("- Nothing new in Cairn.")
        lines.append("")
    if not wrote:
        lines += [f"Nothing new in Cairn since {_day(prev.date)}.", ""]
    return "\n".join(lines).rstrip("\n") + "\n"


def follow_up_preview(
    db: Session, project: Project, prev: Meeting | None, attendees: list[str] | None = None
) -> FollowUpOut:
    if prev is None:
        return FollowUpOut()
    names = [a for a in (attendees or prev.attendees or []) if a.strip()]
    tasks = open_tasks_of(db, project, prev)
    return FollowUpOut(
        previous=meeting_ref(db, project, prev),
        attendees=names,
        notes=follow_up_text(db, project, prev, attendees=names),
        open_tasks=[
            ExtractedItemOut(
                type="task",
                id=t.id,
                number=t.number,
                title=t.title,
                status=t.status,
                url=entity_url(db, project.slug, "task", t),
            )
            for t in tasks
        ],
    )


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
    client_key: str | None = None,
    follow_up_of: Meeting | None = None,
) -> Meeting:
    """Create a meeting. With `raw` minutes, missing date/title/attendees/notes come from it.

    With `follow_up_of` (M8) the title and attendees default to the earlier meeting's, and the
    notes start with "Open from last time" and "Since last time" (unless they have them)."""
    parsed = parse_minutes(raw) if raw.strip() else None
    if notes is None or not notes.strip():
        notes = parsed.notes if parsed else ""
    if not notes.strip() and from_template:
        notes = TEMPLATE
    names = [a.strip() for a in (attendees or (parsed.attendees if parsed else [])) if a.strip()]
    if follow_up_of is not None:
        if not names:
            names = [a for a in (follow_up_of.attendees or []) if a.strip()]
        title = title or (parsed.title if parsed else "") or follow_up_of.title
        if FOLLOW_OPEN.lower() not in notes.lower():
            intro = follow_up_text(db, project, follow_up_of, attendees=names)
            notes = intro + ("\n" + notes if notes.strip() else "\n" + TEMPLATE)
    m = Meeting(
        project_id=project.id,
        date=date or (parsed.date if parsed else None) or dt.date.today(),
        title=(title or (parsed.title if parsed else "")).strip()[:300],
        attendees=names,
        notes=notes,
        raw=raw or "",
        client_key=client_key,
        follow_up_of_id=follow_up_of.id if follow_up_of is not None else None,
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
            **({"follow_up_of": follow_up_of.id} if follow_up_of is not None else {}),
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
    closed: list[str] = []
    # M8: a ticked line under "Open from last time" closes the task it links to
    for t in _open_section_tasks(db, project, m.notes, ticked=True):
        if t.status != "done":
            update_task(db, project, actor, t, TaskPatch(status="done"))  # type: ignore[arg-type]
            closed.append(t.id)
    if not done:
        return closed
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
    lines = [f"From the meeting {meeting_link(db, project, m, mtitle)} on {_day(m.date)}."]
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
            f"Decided in the meeting {meeting_link(db, project, m, mtitle)} on {_day(m.date)}."
        ),
        # the line is the title; repeat it in the body only when it says more (a long line
        # whose title was cut)
        decision=it.text if it.text and it.text != it.title else "",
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


@router.get("/follow-up", response_model=FollowUpOut)
def follow_up(
    slug: str,
    of: str | None = Query(None, description='meeting id, or "last" with `title`'),
    title: str = Query("", description="the title of the new meeting"),
    attendees: str | None = Query(None, description="comma-separated names"),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> FollowUpOut:
    """M8: the meeting a new one would follow up and the notes it starts with. Without `of`, the
    newest meeting with the same title (none: an empty answer)."""
    project = require_project_role(db, slug, actor, "viewer", section="meetings")
    prev = resolve_follow_up(db, project, of or ("last" if title.strip() else None), title=title)
    names = [a.strip() for a in (attendees or "").split(",") if a.strip()] or None
    return follow_up_preview(db, project, prev, names)


@router.post("", response_model=MeetingOut, status_code=201)
def create_meeting_route(
    slug: str,
    body: MeetingIn,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> MeetingOut:
    project = require_project_role(db, slug, actor, "editor", section="meetings")
    old = existing_by_client_key(db, Meeting, project, actor, body.client_key)
    if old is not None:  # a retry with the same client_key: no second meeting
        return meeting_out(db, project, old)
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
        client_key=body.client_key,
        follow_up_of=resolve_follow_up(db, project, body.follow_up_of, title=body.title),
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
