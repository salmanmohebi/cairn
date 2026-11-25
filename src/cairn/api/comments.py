"""Module C (docs) + module N (document view, SPEC-V2 N): comments on any entity.

Prefix: /api/projects/{slug}/comments

Routes:
  GET    ""?target_type=&target_id=&resolved=&anchored=   threads (roots + their replies)
  GET    "/counts"?target_type=&ids=a,b,c                  comment counts per target
  GET    "/context"?target_type=&target_id=&field=          what the document view needs to know:
                                     real id, title, the Markdown field, its sha256, the file path
                                     in the project folder, and what the viewer may do
  POST   ""     {target_type, target_id, body, parent_id?, anchor?, suggestion?}
  GET    "/{id}"
  PATCH  "/{id}"          {body}           (the author only)
  POST   "/{id}/resolve"                   (the author of the thread, or an editor)
  POST   "/{id}/reopen"
  POST   "/{id}/accept"   {base_sha256?, applied?}  accept a suggested edit (editors)
  POST   "/{id}/reject"                    reject a suggested edit (editors or its author)
  POST   "/{id}/answer"   {record_decision?, title?, status?}   P9: this reply is the answer to
                                   the thread's question (the person who asked, or an editor);
                                   resolves the thread; optionally records a decision
  DELETE "/{id}/answer"                    not the answer any more
  DELETE "/{id}"                           (the author, or an editor; deletes the replies too)

Who may comment: every project member (commenter, viewer, editor, owner; see
permissions.COMMENT_ROLE) with a write-capable session or token, like reactions. Anonymous
visitors of public projects can read comments. Share-link visitors comment through module L's
share router, which calls `add_guest_comment` and `thread_payload` here.

A thread is a root comment (parent_id = null) and its replies. Replies to a reply are attached to
the root. An anchored comment has anchor = {quote, prefix, suffix} (v1) and optionally
`heading_path` (the headings above the quote, v2) and `field` (which Markdown field of the
entity, e.g. "motivation"; default = the main field, see BODY_FIELDS). The UI finds the quote
again with prefix/suffix, and with a fuzzy match after edits.

Suggestions (v2): an anchored root comment with `suggestion` = the proposed replacement for
anchor.quote and `suggestion_status` open | accepted | rejected. Accepting applies the edit to
the Markdown source through the entity's normal write path (a doc gets a new version; the
project folder gets a git commit through module S) and records `doc.suggestion_accepted`.
Free project-folder files (target type "file") are written by the client through module S
(PUT files/raw with base_sha) and then marked accepted here with `applied: true`.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from cairn import entities, search
from cairn.auth import Actor, current_actor
from cairn.db import existing_by_client_key, get_db, utcnow
from cairn.enums import ENTITY_TYPES, ROLE_RANK, EntityType
from cairn.events import record_event
from cairn.links import Ref, remove_links_of
from cairn.models.core import Agent, Project, Reaction, User, actor_dict
from cairn.models.docs import Comment
from cairn.permissions import (
    COMMENT_ROLE,
    PROJECT_WIDE,
    project_role,
    refuse_if_archived,
    require_comment_access,
    require_project_role,
    section_for_entity,
)
from cairn.schemas.core import ActorOut, ClientKey, Page, ReactionCount
from cairn.schemas.docs import CommentCountsOut, CommentOut, CommentPatch
from cairn.wikilinks import sync_mentions

router = APIRouter(tags=["docs"])

SUGGESTION_STATES = ("open", "accepted", "rejected")


# --------------------------------------------------------------------------- v2 schemas


class AnchorV2(BaseModel):
    """{quote, prefix, suffix} (v1) + heading_path and field (v2, module N)."""

    quote: str = Field(min_length=1, max_length=2000)
    prefix: str = Field("", max_length=200)
    suffix: str = Field("", max_length=200)
    heading_path: list[str] | None = Field(None, max_length=8)
    field: str | None = Field(None, max_length=40, pattern=r"^[a-z_]+$")

    @field_validator("heading_path")
    @classmethod
    def _heads(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        out = [" ".join(h.split())[:200] for h in v if h and h.strip()]
        return out or None

    def as_dict(self) -> dict[str, Any]:
        # v1 anchors stay exactly {quote, prefix, suffix}
        return self.model_dump(exclude_none=True)


class CommentInV2(BaseModel):
    target_type: EntityType
    target_id: str = Field(min_length=1, max_length=1000)
    body: str = Field("", max_length=20000)
    parent_id: str | None = None
    anchor: AnchorV2 | None = None
    # "Suggest edit": the proposed replacement for anchor.quote (may be empty = delete the text)
    suggestion: str | None = Field(None, max_length=20000)
    client_key: ClientKey = None

    @model_validator(mode="after")
    def _check(self) -> CommentInV2:
        if self.suggestion is None:
            if not self.body.strip():
                raise ValueError("A comment cannot be empty")
        else:
            if self.anchor is None:
                raise ValueError("A suggested edit needs selected text (anchor)")
            if self.parent_id:
                raise ValueError("A reply cannot suggest an edit")
            if self.suggestion == self.anchor.quote:
                raise ValueError("The suggestion is the same as the text")
        return self


class CommentOutV2(CommentOut):
    """CommentOut + v2 fields (module N)."""

    guest_name: str | None = None
    share_id: str | None = None
    external: bool = False  # written by a share-link visitor (no account)
    suggestion: str | None = None
    suggestion_status: str | None = None
    reactions: list[ReactionCount] = []
    is_answer: bool = False  # P9: this reply answers the question of its thread


class AnswerIn(BaseModel):
    """P9: mark a reply as the answer; optionally record the answer as a decision."""

    record_decision: bool = False
    title: str | None = Field(None, max_length=500)  # default: the question, shortened
    status: str = Field("accepted", pattern="^(accepted|proposed)$")  # agents: always proposed


class AnswerOut(BaseModel):
    comment: CommentOutV2
    root: CommentOutV2
    decision: dict[str, Any] | None = None  # {id, number, title, status, url}


class AcceptIn(BaseModel):
    # sha256 of the Markdown text the client saw; 409 when the text changed since
    base_sha256: str | None = Field(None, max_length=64)
    # the client already wrote the edit itself (free project-folder files, module S)
    applied: bool = False


class DocContextOut(BaseModel):
    target_type: str
    target_id: str
    title: str
    url: str
    field: str | None  # the Markdown field shown (None for files)
    sha256: str | None  # of that field's text
    path: str | None  # the file in the project folder, when known
    role: str | None
    can_comment: bool
    can_edit: bool
    can_accept: bool  # accept suggestions (applies the edit)


# --------------------------------------------------------------------------- helpers


def _short(text: str, n: int = 80) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def sha256_text(text: str | None) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def require_commenter(
    db: Session,
    slug: str,
    actor: Actor,
    target_type: str | None = None,
    target_id: str | None = None,
) -> tuple[Project, str]:
    """Project + role of an actor who may write comments (any member with a write scope;
    see permissions.COMMENT_ROLE). `target_type` gives the section (permissions); with
    `target_id` too, guests are checked per item (module L)."""
    ref = (target_type, target_id) if target_type and target_id else None
    return require_comment_access(db, slug, actor, section=section_for_entity(target_type), ref=ref)


def _is_author(actor: Actor, c: Comment) -> bool:
    return actor.user_id is not None and actor.user_id == c.created_by_user_id


def target_or_404(db: Session, project: Project, target_type: str, target_id: str) -> Any:
    if target_type not in ENTITY_TYPES:
        raise HTTPException(422, f"Unknown entity type {target_type!r}")
    row = entities.get_entity(db, project.id, target_type, target_id)
    if row is None:
        raise HTTPException(404, "The thing you comment on was not found in this project")
    return row


_target_or_404 = target_or_404  # v1 name


def comment_or_404(db: Session, project: Project, comment_id: str) -> Comment:
    c = db.get(Comment, comment_id)
    if c is None or c.project_id != project.id:
        raise HTTPException(404, "Comment not found")
    return c


def _reactions_for(
    db: Session, project_id: str, ids: list[str], actor: Actor | None
) -> dict[str, list[ReactionCount]]:
    """{comment_id: [ReactionCount]} for many comments with three queries."""
    if not ids:
        return {}
    rows = list(
        db.scalars(
            select(Reaction)
            .where(
                Reaction.project_id == project_id,
                Reaction.target_type == "comment",
                Reaction.target_id.in_(ids),
            )
            .order_by(Reaction.created_at)
        )
    )
    if not rows:
        return {}
    uids = {r.user_id for r in rows if r.user_id}
    aids = {r.agent_id for r in rows if r.agent_id}
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(uids)))} if uids else {}
    agents = {a.id: a for a in db.scalars(select(Agent).where(Agent.id.in_(aids)))} if aids else {}
    out: dict[str, dict[str, ReactionCount]] = {}
    for r in rows:
        by_kind = out.setdefault(r.target_id, {})
        c = by_kind.setdefault(r.kind, ReactionCount(kind=r.kind, count=0, mine=False, actors=[]))
        c.count += 1
        c.actors.append(
            ActorOut.model_validate(
                actor_dict(users.get(r.user_id), agents.get(r.agent_id) if r.agent_id else None)
            )
        )
        if actor and actor.user_id and r.user_id == actor.user_id and r.agent_id == actor.agent_id:
            c.mine = True
    return {cid: list(kinds.values()) for cid, kinds in out.items()}


def comments_out(
    db: Session, rows: list[Comment], actor: Actor | None = None
) -> list[CommentOutV2]:
    root_ids = [c.id for c in rows if c.parent_id is None]
    counts: dict[str, int] = {}
    if root_ids:
        counts = dict(
            db.execute(
                select(Comment.parent_id, func.count())
                .where(Comment.parent_id.in_(root_ids))
                .group_by(Comment.parent_id)
            ).all()
        )
    reactions = _reactions_for(db, rows[0].project_id, [c.id for c in rows], actor) if rows else {}
    out = []
    for c in rows:
        o = CommentOutV2.model_validate(c)
        o.reply_count = counts.get(c.id, 0)
        o.external = c.guest_name is not None and c.created_by_user_id is None
        o.reactions = reactions.get(c.id, [])
        out.append(o)
    return out


def comment_counts(
    db: Session, project_id: str, target_type: str, ids: list[str]
) -> tuple[dict[str, int], dict[str, int]]:
    """({target_id: all comments}, {target_id: open threads}) for many targets of one type."""
    if not ids:
        return {}, {}
    base = select(Comment.target_id, func.count()).where(
        Comment.project_id == project_id,
        Comment.target_type == target_type,
        Comment.target_id.in_(ids),
    )
    allc = dict(db.execute(base.group_by(Comment.target_id)).all())
    openc = dict(
        db.execute(
            base.where(Comment.parent_id.is_(None), Comment.resolved.is_(False)).group_by(
                Comment.target_id
            )
        ).all()
    )
    return allc, openc


# --------------------------------------------------------------------------- Markdown anchors
#
# The UI anchors comments on the *rendered* text, while edits change the Markdown *source*.
# `locate_quote` finds a rendered quote in the source: between the characters of the quote it
# allows inline markup (`**`, `_`, `` ` ``, `~~`, `[`, `](url)`, backslash escapes), and a run of
# white space in the quote matches white space plus block markup (list markers, `>`, `#`).

_SKIP = r"(?:[*_~`]|\\(?=[!-/:-@\[-`{-~])|\[|\]\([^)\n]*\)|\]\[[^\]\n]*\]|\])*"
_GAP = (
    r"(?:\s|[*_~`>#|\[\]]|\]\([^)\n]*\)|\[[ xX]\]"
    r"|(?<=\n)[ \t]*(?:[-+*]|\d{1,9}[.)])(?=[ \t])|\\)+"
)
_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.*?)[ \t#]*$")
_FENCE = re.compile(r"^ {0,3}(```|~~~)")
_INLINE_MARK = re.compile(r"\]\([^)\n]*\)|\]\[[^\]\n]*\]|[*_~`\[\]]|\\(?=[!-/:-@\[-`{-~])")
_BLOCK_MARK = re.compile(
    r"(?m)^[ \t]*(?:#{1,6}[ \t]+|>[ \t]?|[-+*][ \t]+(?:\[[ xX]\][ \t]+)?|\d+[.)][ \t]+)"
)


def plain_text(md: str) -> str:
    """Rough rendered text of Markdown: inline and block markup removed, white space kept."""
    return _INLINE_MARK.sub("", _BLOCK_MARK.sub("", md or ""))


def _norm(text: str) -> str:
    return " ".join(text.split())


def _quote_pattern(quote: str) -> re.Pattern[str] | None:
    words = quote.split()
    if not words:
        return None
    parts: list[str] = []
    for w_i, word in enumerate(words):
        if w_i:
            parts.append(_GAP)
        parts.append(_SKIP.join(re.escape(ch) for ch in word))
    try:
        return re.compile("".join(parts))
    except re.error:  # pragma: no cover - escaped input
        return None


def heading_path_at(md: str, pos: int) -> list[str]:
    """The headings above position `pos` of the Markdown source (outermost first)."""
    stack: list[tuple[int, str]] = []
    in_fence = False
    offset = 0
    for line in (md or "").splitlines(keepends=True):
        if offset >= pos:
            break
        offset += len(line)
        text = line.rstrip("\n")
        if _FENCE.match(text):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = _HEADING.match(text)
        if m:
            level = len(m.group(1))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, _norm(plain_text(m.group(2)))))
    return [t for _l, t in stack]


def _common_suffix(a: str, b: str) -> int:
    n = 0
    while n < len(a) and n < len(b) and a[-1 - n] == b[-1 - n]:
        n += 1
    return n


def _common_prefix(a: str, b: str) -> int:
    n = 0
    while n < len(a) and n < len(b) and a[n] == b[n]:
        n += 1
    return n


def _balance(md: str, start: int, end: int) -> tuple[int, int]:
    """Grow [start, end) so a replacement does not break inline markup: take in emphasis
    markers that open or close outside the span, and whole links whose text is cut."""
    for _ in range(4):
        span = md[start:end]
        changed = False
        for mark in ("**", "__", "~~", "`", "*", "_"):
            inner = span
            if len(mark) == 1:
                inner = inner.replace(mark * 2, "")
            if inner.count(mark) % 2 == 1:
                if md[max(0, start - len(mark)) : start] == mark:
                    start -= len(mark)
                    changed = True
                elif md[end : end + len(mark)] == mark:
                    end += len(mark)
                    changed = True
                break
        span = md[start:end]
        close = span.find("](")
        if close != -1 and "[" not in span[:close]:
            line_start = md.rfind("\n", 0, start) + 1
            open_at = md.rfind("[", line_start, start)
            if open_at != -1:
                start = open_at
                changed = True
        span = md[start:end]
        last_open = span.rfind("[")
        if last_open != -1 and "](" not in span[last_open:] and "]" not in span[last_open:]:
            m = re.compile(r"[^\]\n]*\]\([^)\n]*\)").match(md, end)
            if m:
                end = m.end()
                changed = True
        if not changed:
            break
    return start, end


def locate_quote(md: str, anchor: dict[str, Any]) -> tuple[int, int] | None:
    """Where the anchor's quote is in the Markdown source ([start, end)), or None.

    Several matches: the one whose surroundings best match prefix/suffix (and heading_path).
    """
    quote = (anchor or {}).get("quote") or ""
    pat = _quote_pattern(quote)
    if pat is None or not md:
        return None
    prefix = _norm(anchor.get("prefix") or "")
    suffix = _norm(anchor.get("suffix") or "")
    heads = anchor.get("heading_path") or None
    best: tuple[int, int] | None = None
    best_score = -1
    for m in pat.finditer(md):
        start, end = m.span()
        before = _norm(plain_text(md[max(0, start - 400) : start]))
        after = _norm(plain_text(md[end : end + 400]))
        score = _common_suffix(before, prefix) + _common_prefix(after, suffix)
        if heads and heading_path_at(md, start) == heads:
            score += 100
        if score > best_score:
            best, best_score = (start, end), score
    return _balance(md, *best) if best else None


def anchor_for_quote(md: str, quote: str, occurrence: int = 1) -> dict[str, Any] | None:
    """An anchor {quote, prefix, suffix, heading_path} for the `occurrence`-th match of a quote
    (as an agent sees it, Markdown or plain) in the source. None if it is not there."""
    pat = _quote_pattern(quote)
    if pat is None:
        return None
    matches = list(pat.finditer(md or ""))
    if not matches or occurrence < 1 or occurrence > len(matches):
        return None
    start, end = matches[occurrence - 1].span()
    rendered = plain_text(md[start:end]).strip() or quote.strip()
    prefix = plain_text(md[max(0, start - 200) : start])
    suffix = plain_text(md[end : end + 200])
    out: dict[str, Any] = {
        "quote": rendered[:2000],
        "prefix": prefix[-32:],
        "suffix": suffix[:32],
    }
    heads = heading_path_at(md, start)
    if heads:
        out["heading_path"] = heads[:8]
    return out


def count_matches(md: str, quote: str) -> int:
    pat = _quote_pattern(quote)
    return len(pat.findall(md or "")) if pat else 0


# --------------------------------------------------------------------------- Markdown fields

# The main Markdown field of each entity type the document view shows (SPEC-V2 S.1 "main field").
BODY_FIELDS: dict[str, str] = {
    "doc": "body",
    "meeting": "notes",
    "project": "start_here",
    "idea": "body",
    "decision": "decision",
    "issue": "body",
    "finding": "body",
    "task": "body",
    "thread": "resolution",
    "post": "body",
    "run": "intent",
    "dataset": "description",
    "paper": "notes",
    "step": "why",
    "board": "prompt",
    "chapter": "summary",
    "submission": "notes",
}
# Other Markdown fields a comment may anchor in (anchor.field).
EXTRA_FIELDS: dict[str, tuple[str, ...]] = {
    "idea": ("motivation", "hypothesis", "expected_outcome"),
    "decision": ("context", "alternatives"),
    "issue": ("workaround",),
    "step": ("how",),
    "paper": ("why",),
}
# Types whose text an accepted suggestion can change through their normal write path.
ACCEPT_TYPES = frozenset({"doc", "meeting", "project", "idea", "decision", "issue", "finding"})


def field_for(target_type: str, field: str | None) -> str | None:
    """The Markdown field to use (anchor.field when it is valid, else the main field)."""
    main = BODY_FIELDS.get(target_type)
    if field and (field == main or field in EXTRA_FIELDS.get(target_type, ())):
        return field
    return main


def source_text(row: Any, target_type: str, field: str | None) -> str | None:
    f = field_for(target_type, field)
    if f is None:
        return None
    value = getattr(row, f, None)
    return value if isinstance(value, str) else None


def vault_path(db: Session, project: Project, target_type: str, row: Any) -> str | None:
    """The file of this entity in the project folder (module S), when known."""
    if target_type == "file":
        return getattr(row, "path", None)
    try:
        from cairn.models.vault import VaultFile

        path = db.scalar(
            select(VaultFile.path).where(
                VaultFile.project_id == project.id,
                VaultFile.entity_type == target_type,
                VaultFile.entity_id == row.id,
            )
        )
        if path:
            return path
        from cairn.vault.registry import get_serializer

        ser = get_serializer(target_type)
        if ser is not None:
            return str(ser.path_for(row)) or None
    except Exception:  # noqa: BLE001 - module S may not know this type yet
        return None
    return None


def _apply_text(
    db: Session,
    project: Project,
    actor: Actor,
    target_type: str,
    row: Any,
    field: str,
    new_text: str,
) -> None:
    """Write a new value of a Markdown field through the entity's normal write path
    (event + search index + mentions; a doc gets a new version). Does not commit."""
    if target_type == "doc":
        from cairn.api.docs import update_doc

        update_doc(
            db,
            project,
            actor,
            row,
            base_version=row.version,
            body=new_text,
            message="Accepted a suggested edit",
        )
    elif target_type == "idea":
        from cairn.api.ideas import update_idea
        from cairn.schemas.ideas import IdeaPatch

        update_idea(db, project, actor, row, IdeaPatch(**{field: new_text}))
    elif target_type == "decision":
        from cairn.api.decisions import update_decision
        from cairn.schemas.tasks import DecisionPatch

        update_decision(db, project, actor, row, DecisionPatch(**{field: new_text}))
    elif target_type == "issue":
        from cairn.api.data import update_issue
        from cairn.schemas.data import IssuePatch

        update_issue(db, project, actor, row, IssuePatch(**{field: new_text}))
    elif target_type == "finding":
        from cairn.api import findings
        from cairn.wikilinks import sync_mentions_safe

        row.body = new_text
        row.updated_at = utcnow()
        db.flush()
        payload: dict[str, Any] = {"stage": row.stage, "changed": ["body"], "body": row.body}
        payload.update(sync_mentions_safe(db, project.id, actor, ("finding", row.id), row.body))
        record_event(
            db,
            project.id,
            actor,
            "finding.updated",
            "finding",
            row.id,
            f'Updated result "{row.title}"',
            payload,
        )
        findings._index(db, row)
    elif target_type == "meeting":
        from cairn.api import meetings

        row.notes = new_text
        db.flush()
        synced = sync_mentions(db, project.id, actor, Ref("meeting", row.id), row.notes)
        record_event(
            db,
            project.id,
            actor,
            "meeting.edited",
            "meeting",
            row.id,
            f'Edited meeting notes "{meetings._meeting_title(row)}"',
            {"fields": ["notes"], **synced.as_payload()},
        )
        meetings._index(db, row)
    elif target_type == "project":
        row.start_here = new_text
        db.flush()
        record_event(
            db,
            project.id,
            actor,
            "project.updated",
            "project",
            project.id,
            "Changed project start_here",
            {"fields": ["start_here"]},
        )
        search.index_entity(
            db,
            project.id,
            "project",
            project.id,
            project.name,
            f"{project.description}\n{project.start_here}",
        )
    else:  # pragma: no cover - guarded by ACCEPT_TYPES
        raise HTTPException(422, "Suggestions cannot be accepted here. Edit the text by hand.")


# --------------------------------------------------------------------------- services


def _thread_participants(db: Session, root: Comment) -> set[str]:
    ids = {root.created_by_user_id} if root.created_by_user_id else set()
    ids |= {
        u
        for u in db.scalars(select(Comment.created_by_user_id).where(Comment.parent_id == root.id))
        if u
    }
    return ids


def add_comment(
    db: Session,
    project: Project,
    actor: Actor | None,
    *,
    target_type: str,
    target_id: str,
    body: str,
    parent_id: str | None = None,
    anchor: dict[str, Any] | None = None,
    suggestion: str | None = None,
    guest_name: str | None = None,
    share_id: str | None = None,
    client_key: str | None = None,
) -> Comment:
    """Add a comment, a reply, or a suggested edit. Checks the target; does not check
    permissions or commit. A guest comment (share link) has actor=None and a guest_name."""
    target = target_or_404(db, project, target_type, target_id)
    parent: Comment | None = None
    if parent_id:
        parent = comment_or_404(db, project, parent_id)
        if parent.target_type != target_type or parent.target_id != target.id:
            raise HTTPException(422, "The reply must be on the same thing as its comment")
        if parent.parent_id:  # replies are always attached to the thread root
            parent = comment_or_404(db, project, parent.parent_id)
        anchor = None
        suggestion = None
    if anchor is not None:
        anchor = AnchorV2.model_validate(anchor).as_dict()
    if suggestion is not None and anchor is None:
        raise HTTPException(422, "A suggested edit needs selected text")
    if not (body or "").strip() and suggestion is None:
        raise HTTPException(422, "A comment cannot be empty")
    c = Comment(
        project_id=project.id,
        target_type=target_type,
        target_id=target.id,
        parent_id=parent.id if parent else None,
        anchor=anchor,
        body=body or "",
        resolved=False,
        suggestion=suggestion,
        suggestion_status="open" if suggestion is not None else None,
        guest_name=guest_name,
        share_id=share_id,
        client_key=client_key if actor else None,
        **(actor.creator_fields() if actor else {}),
    )
    db.add(c)
    db.flush()
    if parent is not None and parent.resolved:
        # A new reply re-opens a resolved thread (not a decided suggestion).
        if parent.suggestion_status in (None, "open"):
            parent.resolved, parent.resolved_at, parent.resolved_by_user_id = False, None, None
    title = entities.entity_title(target_type, target)
    synced = sync_mentions(db, project.id, actor, Ref("comment", c.id), c.body)
    payload: dict[str, Any] = {
        "target_type": target_type,
        "target_id": target.id,
        "target_title": title,
        "parent_id": c.parent_id,
        "anchored": anchor is not None,
        "body": c.body[:2000],
        **synced.as_payload(),
    }
    if anchor:
        payload["quote"] = _short(anchor["quote"], 200)
    if suggestion is not None:
        payload["suggestion"] = suggestion[:2000]
    if guest_name:
        payload["guest_name"] = guest_name
        payload["external"] = True
    if share_id:
        payload["share_id"] = share_id
    if parent is not None:
        payload["reply_to_user_id"] = parent.created_by_user_id
        # everyone in the thread hears about a reply (notify drops the actor)
        payload["reply_to_user_ids"] = sorted(_thread_participants(db, parent))
    who = guest_name + " (external)" if guest_name and actor is None else None
    verb = (
        "Replied on"
        if parent
        else "Suggested an edit on"
        if suggestion is not None
        else "Commented on"
    )
    summary = f'{verb} {entities.type_word(target_type)} "{_short(title, 60)}"'
    if who:
        summary = f"{who}: {summary[0].lower()}{summary[1:]}"
    record_event(db, project.id, actor, "comment.added", "comment", c.id, summary, payload)
    search.index_entity(
        db,
        project.id,
        "comment",
        c.id,
        f"Comment on {title}",
        "\n".join(x for x in (c.body, suggestion or "") if x),
    )
    return c


def add_guest_comment(
    db: Session,
    project: Project,
    *,
    share_id: str | None,
    guest_name: str,
    target_type: str,
    target_id: str,
    body: str,
    parent_id: str | None = None,
    anchor: dict[str, Any] | None = None,
) -> Comment:
    """A comment from a share-link visitor (module L calls this after its own checks: the share
    allows comments, the target is shared, rate limit). No account; marked "external".
    Guests cannot suggest edits. Does not commit."""
    name = " ".join((guest_name or "").split())[:80]
    if not name:
        raise HTTPException(422, "Please type your name")
    if not (body or "").strip():
        raise HTTPException(422, "A comment cannot be empty")
    if len(body) > 5000:
        raise HTTPException(422, "A comment can have at most 5000 characters")
    refuse_if_archived(project)
    return add_comment(
        db,
        project,
        None,
        target_type=target_type,
        target_id=target_id,
        body=body,
        parent_id=parent_id,
        anchor=anchor,
        guest_name=name,
        share_id=share_id,
    )


def thread_rows(
    db: Session,
    project: Project,
    target_type: str,
    target_id: str,
    *,
    resolved: bool | None = None,
    anchored: bool | None = None,
) -> list[Comment]:
    """Roots (oldest first) followed by their replies, for one target (the target must exist)."""
    target = target_or_404(db, project, target_type, target_id)
    roots_q = (
        select(Comment)
        .where(
            Comment.project_id == project.id,
            Comment.parent_id.is_(None),
            Comment.target_type == target_type,
            Comment.target_id == target.id,
        )
        .order_by(Comment.created_at, Comment.id)
    )
    if resolved is not None:
        roots_q = roots_q.where(Comment.resolved.is_(resolved))
    if anchored is not None:
        roots_q = roots_q.where(
            Comment.anchor.is_not(None) if anchored else Comment.anchor.is_(None)
        )
    roots = list(db.scalars(roots_q))
    if not roots:
        return []
    replies = list(
        db.scalars(
            select(Comment)
            .where(Comment.parent_id.in_([r.id for r in roots]))
            .order_by(Comment.created_at, Comment.id)
        )
    )
    return roots + replies


def thread_payload(
    db: Session, project: Project, target_type: str, target_id: str, *, external_view: bool = False
) -> list[dict[str, Any]]:
    """Comments of one target as JSON-ready dicts (module L's shared view uses this).

    external_view=True hides what visitors must not see: authors' ids become null (names stay)
    and nothing else changes; reactions are left out.
    """
    rows = thread_rows(db, project, target_type, target_id)
    out = []
    for o in comments_out(db, rows):
        d = o.model_dump(mode="json")
        if external_view:
            d["reactions"] = []
            for key in ("user", "agent"):
                if d["created_by"].get(key):
                    d["created_by"][key]["id"] = None
        out.append(d)
    return out


def set_resolved(
    db: Session, project: Project, actor: Actor | None, c: Comment, resolved: bool
) -> Comment:
    root = comment_or_404(db, project, c.parent_id) if c.parent_id else c
    if root.resolved == resolved:
        return root
    root.resolved = resolved
    root.resolved_at = utcnow() if resolved else None
    root.resolved_by_user_id = actor.user_id if (actor and resolved) else None
    target = entities.get_entity(db, project.id, root.target_type, root.target_id)
    title = entities.entity_title(root.target_type, target) if target else root.target_type
    record_event(
        db,
        project.id,
        actor,
        "comment.resolved" if resolved else "comment.reopened",
        "comment",
        root.id,
        f'{"Resolved" if resolved else "Reopened"} a comment on "{_short(title, 60)}"',
        {"target_type": root.target_type, "target_id": root.target_id},
    )
    if resolved:
        _clear_thread_bell(db, project, root)
    db.flush()
    return root


def _clear_thread_bell(db: Session, project: Project, root: Comment) -> None:
    """A resolved thread needs nobody any more: its @mentions and replies leave the Inbox
    (marked done and read). Reopening does not bring them back; a new reply notifies again."""
    from cairn.models.core import Event, Notification

    ids = [root.id, *db.scalars(select(Comment.id).where(Comment.parent_id == root.id))]
    ev_ids = select(Event.id).where(
        Event.project_id == project.id,
        Event.entity_type == "comment",
        Event.entity_id.in_(ids),
    )
    now = utcnow()
    for n in db.scalars(
        select(Notification).where(
            Notification.project_id == project.id,
            Notification.event_id.in_(ev_ids),
            Notification.done_at.is_(None),
        )
    ):
        n.done_at = now
        if n.read_at is None:
            n.read_at = now


def _question_title(text: str, n: int = 120) -> str:
    """A decision title from the text of a question comment (first line, no Markdown marks)."""
    from cairn.wikilinks import to_plain_text

    first = next(
        (ln for ln in plain_text(to_plain_text(text or "")).splitlines() if ln.strip()), ""
    )
    first = " ".join(first.split()).rstrip("?").strip() or "Answer to a comment"
    return first if len(first) <= n else first[: n - 1].rstrip() + "…"


def mark_answer(
    db: Session,
    project: Project,
    actor: Actor | None,
    c: Comment,
    *,
    record_decision: bool = False,
    title: str | None = None,
    status: str = "accepted",
) -> tuple[Comment, Comment, Any]:
    """P9: `c` (a reply) answers the question its thread asks. Other answers in the thread are
    unmarked, the thread is resolved, and with `record_decision` the answer becomes a decision
    (proposed when an agent records it) linked to the commented item and the comment.
    No permission check, no commit. Returns (reply, root, decision or None)."""
    if not c.parent_id:
        raise HTTPException(422, "Only a reply can be the answer. Reply to the question first.")
    root = comment_or_404(db, project, c.parent_id)
    for other in db.scalars(
        select(Comment).where(Comment.parent_id == root.id, Comment.is_answer.is_(True))
    ):
        other.is_answer = False
    c.is_answer = True
    target = entities.get_entity(db, project.id, root.target_type, root.target_id)
    ttitle = entities.entity_title(root.target_type, target) if target else root.target_type
    record_event(
        db,
        project.id,
        actor,
        "comment.answered",
        "comment",
        root.id,
        f'Marked an answer to a question on "{_short(ttitle, 60)}"',
        {
            "target_type": root.target_type,
            "target_id": root.target_id,
            "answer_id": c.id,
            "reply_to_user_ids": [c.created_by_user_id] if c.created_by_user_id else [],
        },
    )
    if not root.resolved:
        set_resolved(db, project, actor, root, True)
    decision = None
    if record_decision:
        from cairn.api.decisions import create_decision
        from cairn.links import add_link
        from cairn.schemas.tasks import DecisionIn
        from cairn.vault import engine as vault_engine

        if actor is not None and actor.agent_id:
            status = "proposed"  # agents propose; a person accepts (Principle 5)
        about = (
            vault_engine.body_link(db, project, root.target_type, target, _short(ttitle, 80))
            if target is not None and root.target_type != "file"
            else f"`{root.target_id}`"
        )
        question = (root.body or "").strip()
        context = f"Question asked in a comment on {about}:\n\n> " + "\n> ".join(
            question.splitlines() or [""]
        )
        decision = create_decision(
            db,
            project,
            actor,  # type: ignore[arg-type]
            DecisionIn(
                title=(title or "").strip() or _question_title(question),
                context=context,
                decision=c.body or "",
                status=status,  # type: ignore[arg-type]
            ),
            extra_payload={"source": "comment", "comment_id": root.id, "answer_id": c.id},
        )
        if target is not None and root.target_type in ENTITY_TYPES:
            add_link(
                db,
                project.id,
                actor,
                ("decision", decision.id),
                "relates",
                (root.target_type, root.target_id),
                "decided in a comment",
                record=False,
            )
    db.flush()
    return c, root, decision


def unmark_answer(db: Session, project: Project, actor: Actor | None, c: Comment) -> Comment:
    if not c.is_answer:
        return c
    c.is_answer = False
    record_event(
        db,
        project.id,
        actor,
        "comment.unanswered",
        "comment",
        c.parent_id or c.id,
        "Removed the answer mark from a reply",
        {"target_type": c.target_type, "target_id": c.target_id, "answer_id": c.id},
    )
    db.flush()
    return c


def _decide(db: Session, actor: Actor | None, c: Comment, status: str) -> None:
    c.suggestion_status = status
    if not c.resolved:
        c.resolved = True
        c.resolved_at = utcnow()
        c.resolved_by_user_id = actor.user_id if actor else None
    db.flush()


def accept_suggestion(
    db: Session,
    project: Project,
    actor: Actor,
    c: Comment,
    *,
    base_sha256: str | None = None,
    applied: bool = False,
) -> Comment:
    """Apply a suggested edit (no permission check, no commit). 409 when the text changed so the
    quote is gone or base_sha256 is old; 422 for targets that cannot be changed here."""
    if c.suggestion is None or c.parent_id is not None:
        raise HTTPException(422, "This comment is not a suggested edit")
    if c.suggestion_status != "open":
        raise HTTPException(409, f"This suggestion was already {c.suggestion_status}")
    target = entities.get_entity(db, project.id, c.target_type, c.target_id)
    if target is None:
        raise HTTPException(404, "The thing this suggestion is on was not found")
    title = entities.entity_title(c.target_type, target)
    anchor = c.anchor or {}
    field = field_for(c.target_type, anchor.get("field"))
    if not applied:
        if c.target_type not in ACCEPT_TYPES or field is None:
            raise HTTPException(
                422,
                "Suggestions on this page cannot be applied here. Apply the edit in the file, "
                "then accept it again.",
            )
        text = source_text(target, c.target_type, field) or ""
        if base_sha256 and base_sha256 != sha256_text(text):
            raise HTTPException(409, "The text changed since you loaded it. Reload and try again.")
        pos = locate_quote(text, anchor)
        if pos is None:
            raise HTTPException(
                409,
                "The suggested text is no longer in the document (it was changed, or it spans "
                "formatting). Edit the text by hand.",
            )
        start, end = pos
        new_text = text[:start] + (c.suggestion or "") + text[end:]
        _apply_text(db, project, actor, c.target_type, target, field, new_text)
    _decide(db, actor, c, "accepted")
    record_event(
        db,
        project.id,
        actor,
        "doc.suggestion_accepted",
        c.target_type,
        target.id,
        f'Accepted a suggested edit on "{_short(title, 60)}"',
        {
            "comment_id": c.id,
            "target_type": c.target_type,
            "target_id": target.id,
            "field": field,
            "quote": _short(anchor.get("quote", ""), 200),
            "suggestion": (c.suggestion or "")[:2000],
            "applied_by_client": applied,
            "reply_to_user_id": c.created_by_user_id,
        },
    )
    return c


def reject_suggestion(db: Session, project: Project, actor: Actor, c: Comment) -> Comment:
    if c.suggestion is None or c.parent_id is not None:
        raise HTTPException(422, "This comment is not a suggested edit")
    if c.suggestion_status != "open":
        raise HTTPException(409, f"This suggestion was already {c.suggestion_status}")
    target = entities.get_entity(db, project.id, c.target_type, c.target_id)
    title = entities.entity_title(c.target_type, target) if target else c.target_type
    _decide(db, actor, c, "rejected")
    record_event(
        db,
        project.id,
        actor,
        "doc.suggestion_rejected",
        c.target_type,
        c.target_id,
        f'Rejected a suggested edit on "{_short(title, 60)}"',
        {
            "comment_id": c.id,
            "target_type": c.target_type,
            "target_id": c.target_id,
            "quote": _short((c.anchor or {}).get("quote", ""), 200),
            "reply_to_user_id": c.created_by_user_id,
        },
    )
    return c


# --------------------------------------------------------------------------- routes


@router.get("", response_model=Page[CommentOutV2])
def list_comments(
    slug: str,
    target_type: str | None = None,
    target_id: str | None = None,
    resolved: bool | None = None,
    anchored: bool | None = None,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Threads, oldest first for one target (newest first for the whole project).

    `total` counts threads; `items` holds the threads on this page followed by their replies.
    """
    project = require_project_role(
        db, slug, actor, "viewer", section=section_for_entity(target_type)
    )
    if (target_type is None) != (target_id is None):
        raise HTTPException(422, "Give both target_type and target_id, or neither")
    roots = select(Comment).where(Comment.project_id == project.id, Comment.parent_id.is_(None))
    if target_type and target_id:
        target = target_or_404(db, project, target_type, target_id)
        roots = roots.where(Comment.target_type == target_type, Comment.target_id == target.id)
        roots = roots.order_by(Comment.created_at, Comment.id)
    else:
        roots = roots.order_by(Comment.created_at.desc(), Comment.id.desc())
    if resolved is not None:
        roots = roots.where(Comment.resolved.is_(resolved))
    if anchored is not None:
        roots = roots.where(Comment.anchor.is_not(None) if anchored else Comment.anchor.is_(None))
    from cairn.permissions import visibility_for

    vis = visibility_for(db, project, actor)
    if vis.full:
        total = db.scalar(select(func.count()).select_from(roots.order_by(None).subquery())) or 0
        root_rows = list(db.scalars(roots.limit(limit).offset(offset)))
    else:  # a guest: only threads on items they can see (also for the whole-project list)
        allowed = [c for c in db.scalars(roots) if vis.allows(c.target_type, c.target_id)]
        total = len(allowed)
        root_rows = allowed[offset : offset + limit]
    replies = (
        list(
            db.scalars(
                select(Comment)
                .where(Comment.parent_id.in_([r.id for r in root_rows]))
                .order_by(Comment.created_at, Comment.id)
            )
        )
        if root_rows
        else []
    )
    return {"items": comments_out(db, root_rows + replies, actor), "total": total}


@router.get("/counts", response_model=CommentCountsOut)
def counts(
    slug: str,
    target_type: str,
    ids: str = Query(..., description="Comma-separated target ids"),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> CommentCountsOut:
    project = require_project_role(
        db, slug, actor, "viewer", section=section_for_entity(target_type)
    )
    id_list = [i for i in ids.split(",") if i][:500]
    allc, openc = comment_counts(db, project.id, target_type, id_list)
    return CommentCountsOut(target_type=target_type, counts=allc, open=openc)


def _can(db: Session, project: Project, actor: Actor, role: str) -> bool:
    if actor.is_anonymous or "write" not in actor.scopes or project.archived_at is not None:
        return False
    actual = project_role(db, project, actor)
    return actual is not None and ROLE_RANK.get(actual, 0) >= ROLE_RANK[role]


def _may_comment(db: Session, project: Project, actor: Actor, etype: str, eid: str) -> bool:
    from cairn.permissions import can

    try:
        return can(actor, project, "comment", (etype, eid), db=db)
    except (ValueError, KeyError):  # a type the rule does not know: the role rule decides
        return True


@router.get("/context", response_model=DocContextOut)
def doc_context(
    slug: str,
    target_type: str,
    target_id: str,
    field: str | None = None,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> DocContextOut:
    """What the document view needs: the real id, the Markdown field and its sha256, the file
    path in the project folder (for History), and what the viewer may do."""
    project = require_project_role(
        db, slug, actor, "viewer", section=section_for_entity(target_type)
    )
    row = target_or_404(db, project, target_type, target_id)
    f = field_for(target_type, field) if target_type != "file" else None
    text = source_text(row, target_type, f) if f else None
    can_edit = _can(db, project, actor, "editor")
    return DocContextOut(
        target_type=target_type,
        target_id=row.id,
        title=entities.entity_title(target_type, row),
        url=entities.entity_url(db, project.slug, target_type, row),
        field=f,
        sha256=sha256_text(text) if text is not None else None,
        path=vault_path(db, project, target_type, row),
        role=project_role(db, project, actor),
        # the same rule as posting (a guest needs the "comment" scope), so the page does not
        # offer a comment box that then fails
        can_comment=_can(db, project, actor, COMMENT_ROLE)
        and _may_comment(db, project, actor, target_type, row.id),
        can_edit=can_edit,
        can_accept=can_edit and (target_type in ACCEPT_TYPES or target_type == "file"),
    )


@router.post("", response_model=CommentOutV2, status_code=201)
def create_comment(
    slug: str,
    body: CommentInV2,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> CommentOutV2:
    project, _role = require_commenter(db, slug, actor, body.target_type, body.target_id)
    old = existing_by_client_key(db, Comment, project, actor, body.client_key)
    if old is not None:  # a retry with the same client_key: no second comment
        return comments_out(db, [old], actor)[0]
    c = add_comment(
        db,
        project,
        actor,
        target_type=body.target_type,
        target_id=body.target_id,
        body=body.body,
        parent_id=body.parent_id,
        anchor=body.anchor.as_dict() if body.anchor else None,
        suggestion=body.suggestion,
        client_key=body.client_key,
    )
    db.commit()
    return comments_out(db, [c], actor)[0]


@router.get("/{comment_id}", response_model=CommentOutV2)
def get_comment(
    slug: str,
    comment_id: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> CommentOutV2:
    project = require_project_role(db, slug, actor, "viewer", section=PROJECT_WIDE)
    return comments_out(db, [comment_or_404(db, project, comment_id)], actor)[0]


@router.patch("/{comment_id}", response_model=CommentOutV2)
def edit_comment(
    slug: str,
    comment_id: str,
    body: CommentPatch,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> CommentOutV2:
    project, _role = require_commenter(db, slug, actor)
    c = comment_or_404(db, project, comment_id)
    if not _is_author(actor, c):
        raise HTTPException(403, "Only the author can edit a comment")
    if not body.body.strip():
        raise HTTPException(422, "A comment cannot be empty")
    if body.body != c.body:
        c.body = body.body
        c.edited_at = utcnow()
        synced = sync_mentions(db, project.id, actor, Ref("comment", c.id), c.body)
        target = entities.get_entity(db, project.id, c.target_type, c.target_id)
        title = entities.entity_title(c.target_type, target) if target else c.target_type
        record_event(
            db,
            project.id,
            actor,
            "comment.edited",
            "comment",
            c.id,
            f'Edited a comment on "{_short(title, 60)}"',
            {
                "target_type": c.target_type,
                "target_id": c.target_id,
                "body": c.body[:2000],
                **synced.as_payload(),
            },
        )
        search.index_entity(db, project.id, "comment", c.id, f"Comment on {title}", c.body)
        db.commit()
    return comments_out(db, [c], actor)[0]


def _may_moderate(role: str, actor: Actor, c: Comment) -> bool:
    return _is_author(actor, c) or ROLE_RANK.get(role, 0) >= ROLE_RANK["editor"]


@router.post("/{comment_id}/resolve", response_model=CommentOutV2)
def resolve_comment(
    slug: str,
    comment_id: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> CommentOutV2:
    return _resolve(slug, comment_id, True, actor, db)


@router.post("/{comment_id}/reopen", response_model=CommentOutV2)
def reopen_comment(
    slug: str,
    comment_id: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> CommentOutV2:
    return _resolve(slug, comment_id, False, actor, db)


def _resolve(slug: str, comment_id: str, value: bool, actor: Actor, db: Session) -> CommentOutV2:
    project, role = require_commenter(db, slug, actor)
    c = comment_or_404(db, project, comment_id)
    root = comment_or_404(db, project, c.parent_id) if c.parent_id else c
    if not _may_moderate(role, actor, root):
        raise HTTPException(403, "Only the author of the comment or an editor can do this")
    root = set_resolved(db, project, actor, root, value)
    db.commit()
    return comments_out(db, [root], actor)[0]


@router.post("/{comment_id}/answer", response_model=AnswerOut)
def answer_comment(
    slug: str,
    comment_id: str,
    body: AnswerIn | None = None,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> AnswerOut:
    """P9: mark a reply as the answer (the person who asked, or an editor). With
    `record_decision`, the answer also becomes a decision (needs edit access to decisions)."""
    body = body or AnswerIn()
    project, role = require_commenter(db, slug, actor)
    c = comment_or_404(db, project, comment_id)
    root = comment_or_404(db, project, c.parent_id) if c.parent_id else c
    if not _may_moderate(role, actor, root):
        raise HTTPException(403, "Only the person who asked or an editor can mark the answer")
    if body.record_decision:
        require_project_role(db, slug, actor, "editor", section="decisions")
    c, root, d = mark_answer(
        db,
        project,
        actor,
        c,
        record_decision=body.record_decision,
        title=body.title,
        status=body.status,
    )
    db.commit()
    rows = comments_out(db, [c, root], actor)
    dec = None
    if d is not None:
        dec = {
            "id": d.id,
            "number": d.number,
            "title": d.title,
            "status": d.status,
            "url": entities.entity_url(db, project.slug, "decision", d),
        }
    return AnswerOut(comment=rows[0], root=rows[1], decision=dec)


@router.delete("/{comment_id}/answer", response_model=CommentOutV2)
def unanswer_comment(
    slug: str,
    comment_id: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> CommentOutV2:
    project, role = require_commenter(db, slug, actor)
    c = comment_or_404(db, project, comment_id)
    root = comment_or_404(db, project, c.parent_id) if c.parent_id else c
    if not _may_moderate(role, actor, root):
        raise HTTPException(403, "Only the person who asked or an editor can change the answer")
    unmark_answer(db, project, actor, c)
    db.commit()
    return comments_out(db, [c], actor)[0]


@router.post("/{comment_id}/accept", response_model=CommentOutV2)
def accept_comment_suggestion(
    slug: str,
    comment_id: str,
    body: AcceptIn | None = None,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> CommentOutV2:
    """Accept a suggested edit: editors of the section of the commented thing."""
    project = require_project_role(db, slug, actor, "viewer", section=PROJECT_WIDE)
    c = comment_or_404(db, project, comment_id)
    project = require_project_role(
        db, slug, actor, "editor", section=section_for_entity(c.target_type)
    )
    body = body or AcceptIn()
    accept_suggestion(db, project, actor, c, base_sha256=body.base_sha256, applied=body.applied)
    db.commit()
    return comments_out(db, [c], actor)[0]


@router.post("/{comment_id}/reject", response_model=CommentOutV2)
def reject_comment_suggestion(
    slug: str,
    comment_id: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> CommentOutV2:
    """Reject a suggested edit: editors, or the person who suggested it."""
    project, role = require_commenter(db, slug, actor)
    c = comment_or_404(db, project, comment_id)
    if not _may_moderate(role, actor, c):
        raise HTTPException(403, "Only an editor or the person who suggested it can reject it")
    reject_suggestion(db, project, actor, c)
    db.commit()
    return comments_out(db, [c], actor)[0]


@router.delete("/{comment_id}", status_code=204)
def delete_comment(
    slug: str,
    comment_id: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> None:
    project, role = require_commenter(db, slug, actor)
    c = comment_or_404(db, project, comment_id)
    if not _may_moderate(role, actor, c):
        raise HTTPException(403, "Only the author of the comment or an editor can delete it")
    ids = [c.id] + list(db.scalars(select(Comment.id).where(Comment.parent_id == c.id)))
    for cid in ids:
        search.remove_entity(db, "comment", cid)
        remove_links_of(db, ("comment", cid))
    record_event(
        db,
        project.id,
        actor,
        "comment.deleted",
        "comment",
        c.id,
        "Deleted a comment" + (f" and {len(ids) - 1} replies" if len(ids) > 1 else ""),
        {"target_type": c.target_type, "target_id": c.target_id, "parent_id": c.parent_id},
    )
    db.execute(
        delete(Comment).where(Comment.id.in_(ids)).execution_options(synchronize_session=False)
    )
    db.commit()
