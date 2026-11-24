"""Import meeting minutes written in the Cairn meeting format (SPEC 6.C).

A file holds one or more meetings. Each meeting is a block of sections:

    # Weekly sync            <- optional title (a Markdown heading that is not a section name)
    Date
    Nov 3, 2026
    Attendees
    Sara, Tom, Lea
    Notes
    - We looked at the new loss.
    - Decision: use the 2020 split.
    Action items
    - Re-run the baseline - Tom
    - [x] Fix the loader - Sara

A new meeting starts at each "Date" section. Section names may be written as plain lines, Markdown
headings or bold text, with or without a colon ("Date: Nov 3, 2026" also works).

What it creates (idempotent, matched on natural keys):
- a meeting per block (key: date + title); the raw block text is kept in `raw`
- a task per action item (key: meeting + title); status `todo`, or `done` when the line says so
  ("[x]", "(done)", "done", "✅", "was done", ...). The owner ("Task - Owner", "Owner: task",
  "(Owner)", "@owner", an email, or a member's full name at the start of the line) is matched
  to project members by name or email.
- a decision per "Decision: ..." line (key: meeting + title), status `accepted`.

Template placeholders such as "[Task] - [Owner]", "[Name]" or "[Date]" are skipped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from cairn.auth import Actor
from cairn.db import next_number
from cairn.entities import entity_title
from cairn.enums import status_word
from cairn.importers.common import ImportFormatError, ImportResult, index, record, short
from cairn.models.core import Membership, Project, User
from cairn.models.docs import Meeting
from cairn.models.tasks import Decision, Task

NAME = "minutes"

SECTION_ALIASES = {
    "date": "date",
    "when": "date",
    "attendees": "attendees",
    "attendee": "attendees",
    "participants": "attendees",
    "present": "attendees",
    "people": "attendees",
    "notes": "notes",
    "note": "notes",
    "discussion": "notes",
    "minutes": "notes",
    "action items": "actions",
    "action item": "actions",
    "actions": "actions",
    "next steps": "actions",
    "todo": "actions",
    "to do": "actions",
    "to-do": "actions",
    "todos": "actions",
    "decisions": "decisions",
}
INLINE_RE = re.compile(r"^(date|when|attendees|participants|present)\s*:\s*(.+)$", re.I)
BULLET_RE = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+")
CHECKBOX_RE = re.compile(r"^\[( |x|X)\]\s*")
PLACEHOLDER_RE = re.compile(r"^(?:\[[^\]]*\]|[\s\-–—:,;/|&•*.]|and|or)+$", re.I)
SEPARATOR_RE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,}|={3,})\s*$")
DECISION_RE = re.compile(r"^\s*(?:[-*+•]\s+)?\**decision\**\s*:\s*\**\s*(.+)$", re.I)

DONE_PATTERNS = [
    r"\(\s*done\s*\)",
    r"\[\s*done\s*\]",
    r"✅",
    r"✔️?",
    r"☑️?",
    r"(?:^|[\s\-–—:,])done\s*[.!]?\s*$",
    r"^done\b\s*[:\-–—]?",
    r"\b(?:already|was|were|is|are|has been|have been|got)\s+done\b"
    r"(?!\s+(?:by|before|until|till|on|in|for|when|after|at|this|next|soon)\b)",
    r"\b(?:was|were|has been|have been|is)\s+(?:completed|finished|fixed|merged)\b",
    r"\(\s*(?:completed|finished)\s*\)",
]
DONE_RE = re.compile("|".join(DONE_PATTERNS), re.I)
# markers removed from the task title
DONE_STRIP_RE = re.compile(
    r"\s*(?:\(\s*done\s*\)|\[\s*done\s*\]|✅|✔️?|☑️?|\(\s*(?:completed|finished)\s*\))\s*", re.I
)
TRAILING_DONE_RE = re.compile(r"\s*[\-–—:,]\s*done\s*[.!]?\s*$", re.I)
LEADING_DONE_RE = re.compile(r"^done\b\s*[:\-–—]?\s*", re.I)
EMAIL_RE = re.compile(r"^[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+$")

NOT_OWNERS = {
    "note",
    "notes",
    "decision",
    "todo",
    "to do",
    "action",
    "task",
    "done",
    "update",
    "fyi",
    "idea",
    "question",
    "next",
    "data",
    "code",
}

MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}


# --------------------------------------------------------------------------- parsing


@dataclass
class Action:
    title: str
    owner: str
    done: bool
    line: str


@dataclass
class MeetingBlock:
    title: str = ""
    date_text: str = ""
    date: date | None = None
    attendees: list[str] = field(default_factory=list)
    notes: str = ""
    actions: list[Action] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    raw: str = ""
    start_line: int = 0


def _plain(line: str) -> str:
    """Strip Markdown heading marks, bold/italic marks and a trailing colon."""
    s = line.strip()
    s = re.sub(r"^#{1,6}\s*", "", s)
    s = re.sub(r"^(\*\*|__|\*|_)(.*?)(\1)$", r"\2", s).strip()
    s = s.rstrip(":").strip()
    s = re.sub(r"^(\*\*|__)(.*?)(\1)$", r"\2", s).strip()
    return s


def _section_of(line: str) -> str | None:
    return SECTION_ALIASES.get(_plain(line).lower())


def _is_heading(line: str) -> bool:
    return bool(re.match(r"^\s*#{1,6}\s+\S", line))


def is_placeholder(text: str) -> bool:
    t = text.strip()
    return not t or t in {"...", "…"} or bool(PLACEHOLDER_RE.match(t)) and "[" in t


def parse_date(text: str) -> date | None:
    """Read dates like 'Nov 3, 2026', 'Monday, 3 November 2026', '2026-11-03', '03.11.2026'."""
    s = text.strip().strip("*_#").strip()
    s = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", s)
    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", s)
    if m:
        return _mk(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4})\b", s)
    if m and m.group(1)[:3].lower() in MONTHS:
        return _mk(int(m.group(3)), MONTHS[m.group(1)[:3].lower()], int(m.group(2)))
    m = re.search(r"\b(\d{1,2})\.?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\b", s)
    if m and m.group(2)[:3].lower() in MONTHS:
        return _mk(int(m.group(3)), MONTHS[m.group(2)[:3].lower()], int(m.group(1)))
    m = re.search(r"\b(\d{1,2})([./])(\d{1,2})\2(\d{4})\b", s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(3)), int(m.group(4))
        if m.group(2) == "/" and a <= 12 and b > 12:  # clearly month/day
            return _mk(y, a, b)
        return _mk(y, b, a)  # day first (European)
    return None


def _mk(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _split_names(text: str) -> list[str]:
    names: list[str] = []
    for part in re.split(r"[,;]|\s+and\s+|\s+&\s+|\n", text):
        name = BULLET_RE.sub("", part).strip().strip("*_").strip()
        if not name or is_placeholder(name) or name.startswith("["):
            continue
        if name not in names:
            names.append(name[:200])
    return names


def _looks_like_names(text: str) -> bool:
    t = text.strip().strip("()").strip()
    if not t or len(t) > 60 or is_placeholder(t):
        return False
    if t.startswith("@"):
        return True
    parts = [p for p in re.split(r"\s*(?:,|/|&|\band\b)\s*", t) if p]
    if not parts:
        return False
    for p in parts:
        words = p.lstrip("@").split()
        if not 1 <= len(words) <= 3:
            return False
        if not all(w[:1].isupper() and re.match(r"^[\w.'\-]+$", w) for w in words):
            return False
        if p.lower() in NOT_OWNERS:
            return False
    return True


def parse_action(text: str, known_names: set[str] | None = None) -> Action | None:
    """One action item line -> Action(title, owner, done), or None for placeholders."""
    line = BULLET_RE.sub("", text.strip()).strip()
    done = False
    m = CHECKBOX_RE.match(line)
    if m:
        done = m.group(1).lower() == "x"
        line = line[m.end() :].strip()
    if is_placeholder(line):
        return None
    if DONE_RE.search(line):
        done = True
    title = DONE_STRIP_RE.sub(" ", line).strip()
    title = LEADING_DONE_RE.sub("", title).strip()
    if done:
        title = TRAILING_DONE_RE.sub("", title).strip()
    # "Task -> progress note": the note is not part of the title (the task body keeps the line)
    title = re.split(r"\s+(?:->|→)", title, maxsplit=1)[0].strip() or title
    owner = ""
    # "@sara" or "@Full Name" (a known name) anywhere; the mention is removed from the title
    m = re.search(r"(?<![\w.])@([A-Za-z][\w.\-]{0,40})", title)
    if m:
        owner, end = m.group(1), m.end()
        after = title[m.start() + 1 :].lower()
        for name in sorted(known_names or (), key=len, reverse=True):
            if len(name.split()) >= 2 and after.startswith(name):
                nxt = after[len(name) : len(name) + 1]
                if not nxt or not (nxt.isalnum() or nxt == "_"):
                    owner, end = (
                        title[m.start() + 1 : m.start() + 1 + len(name)],
                        m.start() + 1 + len(name),
                    )
                    break
        title = f"{title[: m.start()].rstrip()} {title[end:].lstrip(' :,')}".strip()
    # "Task - Owner" / "Task – Owner"
    if not owner:
        parts = re.split(r"\s+[-–—]\s+", title)
        if len(parts) >= 2:
            cand = TRAILING_DONE_RE.sub("", parts[-1]).strip()
            if _looks_like_names(cand) or EMAIL_RE.match(cand):
                owner = cand.lstrip("@")
                title = " - ".join(parts[:-1]).strip()
    # "Task (Owner)"
    if not owner:
        m = re.search(r"\(([^()]{1,60})\)\s*$", title)
        if m and _looks_like_names(m.group(1)):
            owner = m.group(1).strip()
            title = title[: m.start()].strip()
    # "Owner: task" (only for names we know, to avoid "Note: ...") or "owner@mail: task"
    if not owner:
        m = re.match(r"^([^:]{1,60}):\s+(.+)$", title)
        if m:
            cand = m.group(1).strip()
            if EMAIL_RE.match(cand) or (known_names and cand.lower() in known_names):
                owner, title = cand, m.group(2).strip()
    # "owner@mail task" or "Full Name task" (a known name of two or more words, no separator)
    if not owner:
        first, _, rest = title.partition(" ")
        if EMAIL_RE.match(first) and rest.strip():
            owner, title = first, rest.strip()
        elif known_names:
            low = title.lower()
            for name in sorted(known_names, key=len, reverse=True):
                if len(name.split()) >= 2 and low.startswith(name + " "):
                    owner, title = title[: len(name)], title[len(name) :].strip()
                    break
    title = title.strip(" -–—:").strip()
    # skip placeholders and stray fragments such as a single letter
    if not title or is_placeholder(title) or len(re.sub(r"\W", "", title)) < 2:
        return None
    return Action(title=title[:500], owner=owner, done=done, line=text.strip())


def _line_section(line: str) -> tuple[str | None, re.Match[str] | None]:
    stripped = line.strip()
    if not stripped:
        return None, None
    sec = _section_of(line)
    if sec is not None:
        return sec, None
    inline = INLINE_RE.match(re.sub(r"\*\*|__", "", _plain(stripped)).strip())
    if inline:
        return SECTION_ALIASES[inline.group(1).lower()], inline
    return None, None


def _starts_meeting(lines: list[str], i: int) -> bool:
    """True if lines[i] is a heading and the next non-empty line opens a "Date" section."""
    if not _is_heading(lines[i]) or _line_section(lines[i])[0] is not None:
        return False
    for nxt in lines[i + 1 : i + 6]:
        if nxt.strip():
            return _line_section(nxt)[0] == "date"
    return False


def parse_minutes(
    text: str, known_names: set[str] | None = None
) -> tuple[list[MeetingBlock], list[str]]:
    """Split the text into meeting blocks. Returns (blocks, warnings)."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[MeetingBlock] = []
    warnings: list[str] = []
    cur: MeetingBlock | None = None
    section: str | None = None
    raw_lines: list[str] = []
    title, title_line = "", ""
    buf: dict[str, list[str]] = {}

    def finish() -> None:
        nonlocal cur, buf, raw_lines
        if cur is None:
            return
        _fill(cur, buf, known_names, warnings)
        cur.raw = "\n".join(raw_lines).strip()
        blocks.append(cur)
        cur, buf, raw_lines = None, {}, []

    for n, line in enumerate(lines, start=1):
        if _starts_meeting(lines, n - 1):
            # "# Weekly sync" right before a Date section: the next meeting's title
            finish()
            title, title_line = _plain(line)[:300], line
            continue
        sec, inline = _line_section(line)
        if sec == "date":
            finish()
            cur = MeetingBlock(title=title, start_line=n)
            raw_lines = [title_line, line] if title_line else [line]
            title, title_line = "", ""
            section = "date"
            buf = {"date": [inline.group(2)] if inline else []}
            continue
        if cur is None:
            continue  # text before the first meeting
        raw_lines.append(line)
        if sec is not None:
            section = sec
            buf.setdefault(sec, [])
            if inline:
                buf[sec].append(inline.group(2))
            continue
        if section is not None and not SEPARATOR_RE.match(line):
            buf.setdefault(section, []).append(line)
    finish()
    return blocks, warnings


def _fill(
    b: MeetingBlock, buf: dict[str, list[str]], known: set[str] | None, warnings: list[str]
) -> None:
    date_lines = [x.strip() for x in buf.get("date", []) if x.strip()]
    b.date_text = date_lines[0] if date_lines else ""
    b.date = parse_date(b.date_text) if b.date_text else None
    if b.date is None:
        for extra in date_lines[1:3]:  # e.g. a placeholder line first
            b.date = parse_date(extra)
            if b.date:
                b.date_text = extra
                break
    b.attendees = _split_names("\n".join(buf.get("attendees", [])))
    known = set(known or set()) | {a.lower() for a in b.attendees}
    known |= {a.split()[0].lower() for a in b.attendees if a.split()}
    note_lines: list[str] = []
    for line in buf.get("notes", []):
        if is_placeholder(BULLET_RE.sub("", line.strip())) and line.strip():
            continue
        note_lines.append(line.rstrip())
        m = DECISION_RE.match(line)
        if m:
            b.decisions.append(m.group(1).strip().strip("*").strip())
    b.notes = "\n".join(note_lines).strip("\n")
    for line in buf.get("decisions", []):
        t = BULLET_RE.sub("", line.strip()).strip()
        m = DECISION_RE.match(t)
        t = m.group(1).strip() if m else t
        if t and not is_placeholder(t):
            b.decisions.append(t)
    for line in buf.get("actions", []):
        if not line.strip():
            continue
        a = parse_action(line, known)
        if a is not None:
            b.actions.append(a)
    b.decisions = list(dict.fromkeys(d[:500] for d in b.decisions if d))


# --------------------------------------------------------------------------- import


def _members(db: Session, project: Project) -> list[User]:
    return list(
        db.scalars(
            select(User)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.project_id == project.id)
        )
    )


def match_member(owner: str, members: list[User]) -> User | None:
    """Find the member for an owner text like 'Sara', 'Sara K.', '@sara' or 'Sara & Tom'."""
    if not owner:
        return None
    first = re.split(r"\s*(?:,|/|&|\band\b)\s*", owner.strip())[0].lstrip("@").strip().lower()
    if not first:
        return None
    if EMAIL_RE.match(first):
        # an email: the same email, else the same local part ("ada.lovelace" -> "Ada Lovelace")
        local = first.split("@")[0]
        for u in members:
            if u.email.lower() == first:
                return u
        same = [
            u
            for u in members
            if u.email.lower().split("@")[0] == local
            or u.name.lower() == local.replace(".", " ").replace("_", " ")
        ]
        return same[0] if len(same) == 1 else None
    for u in members:
        if u.name.lower() == first or u.email.lower().split("@")[0] == first:
            return u
    by_first = [u for u in members if u.name.split() and u.name.split()[0].lower() == first]
    if len(by_first) == 1:
        return by_first[0]
    head = first.split()[0]
    by_head = [u for u in members if u.name.split() and u.name.split()[0].lower() == head]
    return by_head[0] if len(by_head) == 1 else None


def _find_meeting(db: Session, project: Project, d: date, title: str) -> Meeting | None:
    return db.scalar(
        select(Meeting)
        .where(Meeting.project_id == project.id, Meeting.date == d, Meeting.title == title)
        .order_by(Meeting.created_at)
        .limit(1)
    )


def _task_body(meeting: Meeting, action: Action) -> str:
    parts = [f"From the meeting on {meeting.date.isoformat()}."]
    if action.owner:
        parts.append(f"Owner: {action.owner}")
    parts.append(f"Original line: {action.line}")
    return "\n\n".join(parts)


def import_minutes(
    db: Session,
    project: Project,
    actor: Actor | None,
    text: str,
    options: dict[str, Any] | None = None,
) -> ImportResult:
    """Import meeting minutes text. Does not commit."""
    if isinstance(text, bytes):
        text = text.decode("utf-8")
    members = _members(db, project)
    known = {u.name.lower() for u in members} | {
        u.name.split()[0].lower() for u in members if u.name.split()
    }
    blocks, warnings = parse_minutes(text, known)
    result = ImportResult(kind=NAME)
    for w in warnings:
        result.warn(w)
    if not blocks:
        raise ImportFormatError(
            'No meetings found. Each meeting needs a "Date" line followed by a date, '
            'for example "Nov 3, 2026".'
        )
    for b in blocks:
        if b.date is None:
            if b.date_text and is_placeholder(b.date_text):
                continue  # the empty template block
            shown = short(b.date_text, 40) or "(empty)"
            result.warn(
                f"Line {b.start_line}: could not read the date {shown!r}; this meeting was skipped."
            )
            continue
        _import_block(db, project, actor, b, members, result)
    return result


def _import_block(
    db: Session,
    project: Project,
    actor: Actor | None,
    b: MeetingBlock,
    members: list[User],
    result: ImportResult,
) -> None:
    assert b.date is not None
    m = _find_meeting(db, project, b.date, b.title)
    if m is None:
        m = Meeting(
            project_id=project.id,
            date=b.date,
            title=b.title,
            attendees=b.attendees,
            notes=b.notes,
            raw=b.raw,
            **(actor.creator_fields() if actor else {}),
        )
        db.add(m)
        db.flush()
        record(
            db,
            project,
            actor,
            NAME,
            "meeting.created",
            "meeting",
            m.id,
            f'Imported meeting "{entity_title("meeting", m)}"',
            {
                "date": b.date.isoformat(),
                "attendees": b.attendees,
                "action_items": len(b.actions),
                "decisions": len(b.decisions),
            },
        )
        result.add(db, project, "meeting", m, "created")
    elif (m.raw or "") == b.raw:
        result.add(db, project, "meeting", m, "skipped")
    elif not m.raw and m.notes:
        result.warn(
            f"A meeting on {b.date.isoformat()} already exists and was written by hand; "
            "its notes were kept. New action items were still added."
        )
        result.add(db, project, "meeting", m, "skipped")
    else:
        m.attendees, m.notes, m.raw = b.attendees, b.notes, b.raw
        db.flush()
        record(
            db,
            project,
            actor,
            NAME,
            "meeting.edited",
            "meeting",
            m.id,
            f'Updated meeting "{entity_title("meeting", m)}" from imported minutes',
            {"date": b.date.isoformat(), "fields": ["attendees", "notes", "raw"]},
        )
        result.add(db, project, "meeting", m, "updated")
    index(
        db,
        "meeting",
        m,
        entity_title("meeting", m),
        ", ".join(m.attendees or []),
        m.notes,
        m.raw,
    )

    for a in b.actions:
        _import_action(db, project, actor, m, a, members, result)
    for d in b.decisions:
        _import_decision(db, project, actor, m, d, result)


def _import_action(
    db: Session,
    project: Project,
    actor: Actor | None,
    m: Meeting,
    a: Action,
    members: list[User],
    result: ImportResult,
) -> None:
    existing = db.scalar(
        select(Task)
        .where(
            Task.project_id == project.id,
            Task.source_meeting_id == m.id,
            or_(
                func.lower(Task.title) == a.title.lower(),
                # same source line: the title rules may have changed since the first import
                Task.body.contains(f"Original line: {a.line}"),
            ),
        )
        .order_by(Task.number)
        .limit(1)
    )
    status = "done" if a.done else "todo"
    if existing is not None:
        if a.done and existing.status != "done":
            old = existing.status
            existing.status = "done"
            db.flush()
            record(
                db,
                project,
                actor,
                NAME,
                "task.moved",
                "task",
                existing.id,
                f'Moved task #{existing.number} "{existing.title}" from {status_word(old)} to Done',
                {"from": old, "to": "done", "number": existing.number},
            )
            index(db, "task", existing, f"#{existing.number} {existing.title}", existing.body)
            result.add(db, project, "task", existing, "updated")
        else:
            result.add(db, project, "task", existing, "skipped")
        return
    assignee = match_member(a.owner, members)
    if a.owner and assignee is None:
        result.warn(f'No project member matches the owner "{a.owner}" of "{short(a.title, 60)}".')
    top = db.scalar(
        select(func.max(Task.position)).where(Task.project_id == project.id, Task.status == status)
    )
    t = Task(
        project_id=project.id,
        number=next_number(db, Task, project.id),
        title=a.title,
        body=_task_body(m, a),
        status=status,
        priority="normal",
        assignee_user_id=assignee.id if assignee else None,
        position=(top or 0.0) + 1.0,
        labels=[],
        source_meeting_id=m.id,
        **(actor.creator_fields() if actor else {}),
    )
    db.add(t)
    db.flush()
    record(
        db,
        project,
        actor,
        NAME,
        "task.created",
        "task",
        t.id,
        f'Created task #{t.number} "{t.title}" from meeting {m.date.isoformat()}',
        {
            "number": t.number,
            "status": t.status,
            "owner": a.owner,
            "assignee_user_id": t.assignee_user_id,
            "source_meeting_id": m.id,
        },
    )
    index(db, "task", t, f"#{t.number} {t.title}", t.body)
    result.add(db, project, "task", t, "created")


def _import_decision(
    db: Session, project: Project, actor: Actor | None, m: Meeting, text: str, result: ImportResult
) -> None:
    title = short(text, 200)
    existing = db.scalar(
        select(Decision).where(
            Decision.project_id == project.id,
            Decision.source_meeting_id == m.id,
            func.lower(Decision.title) == title.lower(),
        )
    )
    if existing is not None:
        result.add(db, project, "decision", existing, "skipped")
        return
    d = Decision(
        project_id=project.id,
        number=next_number(db, Decision, project.id),
        title=title,
        context=f"From the meeting on {m.date.isoformat()}.",
        decision=text,
        alternatives="",
        status="accepted",
        decided_on=m.date,
        source_meeting_id=m.id,
        **(actor.creator_fields() if actor else {}),
    )
    db.add(d)
    db.flush()
    record(
        db,
        project,
        actor,
        NAME,
        "decision.created",
        "decision",
        d.id,
        f'Recorded decision D{d.number} "{d.title}" from meeting {m.date.isoformat()}',
        {"number": d.number, "status": d.status, "source_meeting_id": m.id},
    )
    index(db, "decision", d, f"D{d.number} {d.title}", d.context, d.decision)
    result.add(db, project, "decision", d, "created")
