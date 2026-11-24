"""Lane 4 (pro round): MCP twins of the meeting, doc, comment and form features.

Tools:
- similar_items(project, title, kind): "Has this been tried?" Up to 3 past items close to a
  title: rejected ideas, results that did not work, decisions, open data issues, duplicates.
  Call it before propose_idea, create_task, report_issue or share_result.
- meeting_follow_up(project, of, title): what a follow-up meeting starts with: the earlier
  meeting, its open tasks ("Open from last time") and what each attendee recorded since
  ("Since last time"), as Markdown with plain wikilinks. Use the text as `notes` of
  create_meeting_notes (with follow_up_of= when your server has it).
- mark_answer(project, reply, record_decision): a reply (comment or discussion post) is the
  answer to the question of its thread; optionally record the answer as a decision (proposed
  when an agent records it; a person accepts it).
- check_doc_numbers(project, doc): numbers in a doc's text that no run or result backs.
- freeze_doc_numbers(project, doc): replace a doc's live numbers (![[run:x]], ![[result:3]],
  [[run:x#metric]], ```cairn-runs``` blocks) with plain Markdown tables and the date.
"""

from __future__ import annotations

from typing import Any, Literal

from sqlalchemy import select

from cairn import entities
from cairn.mcp_tools import Actor, Session, ToolFailed, absolute_url, info, project_for, tool
from cairn.models.docs import Comment, Doc
from cairn.models.talk import Post, Thread

# Idempotent: the same call again changes nothing.
IDEMPOTENT_TOOLS = frozenset({"mark_answer", "freeze_doc_numbers"})
# freeze_doc_numbers writes a new version of a doc (History keeps the live one).
DESTRUCTIVE_TOOLS = frozenset({"freeze_doc_numbers"})

Kind = Literal["idea", "task", "issue", "result", "decision"]


@tool(write=False, title="Has this been tried?")
def similar_items(
    db: Session, actor: Actor, project: str, title: str, kind: Kind = "idea"
) -> dict[str, Any]:
    """Before you propose an idea, create a task, report an issue or share a result: find up to
    3 past items with a close title. Rejected ideas, results that did not work, decisions and
    open data issues come first ("warn": true). An empty list means nothing close was found.

    Args:
        project: the project slug.
        title: the title you are about to use.
        kind: what you are about to make: idea, task, issue, result or decision.
    """
    from cairn.api.similar_items import similar_items as find
    from cairn.permissions import visibility_for

    p = project_for(db, actor, project)
    vis = visibility_for(db, p, actor)
    hits = find(db, p, title, kind=kind, allows=None if vis.full else vis.allows)
    items = []
    for h in hits:
        d = h.as_dict()
        d["ref"] = f"{'result' if h.type == 'finding' else h.type}:{h.id}"
        d["url"] = absolute_url(h.url)
        items.append(d)
    return {
        "items": items,
        "hint": (
            "Read these first: a past 'no' (warn: true) may save a repeat."
            if any(h.warn for h in hits)
            else ("Nothing close was found." if not hits else "Similar items exist.")
        ),
    }


@tool(write=False, title="Notes for a follow-up meeting")
def meeting_follow_up(
    db: Session,
    actor: Actor,
    project: str,
    of: str = "last",
    title: str = "",
    attendees: list[str] | None = None,
) -> dict[str, Any]:
    """What the notes of a follow-up meeting start with: "Open from last time" (tasks from the
    earlier meeting that are not done) and "Since last time" (per attendee: results, decisions,
    data issues and finished steps since then, as wikilinks).

    Args:
        project: the project slug.
        of: the earlier meeting: its id, "meeting:<id>", or "last" = the newest meeting with
            `title`.
        title: the title of the new meeting (used with of="last").
        attendees: names; default: the earlier meeting's attendees.
    """
    from cairn.api import meetings as svc

    p = project_for(db, actor, project, section="meetings")
    key = of.split(":", 1)[1] if of.startswith("meeting:") else of
    try:
        prev = svc.resolve_follow_up(db, p, key, title=title)
    except Exception as exc:  # HTTPException 404
        raise ToolFailed(f"No meeting {of!r} to follow up in project {p.slug}.") from exc
    if prev is None:
        return {
            "previous": None,
            "notes": "",
            "hint": f"No earlier meeting titled {title!r}. Start new notes instead.",
        }
    out = svc.follow_up_preview(db, p, prev, attendees)
    return {
        "previous": info(db, p, "meeting", prev),
        "attendees": out.attendees,
        "open_tasks": [f"task:{t.number}" for t in out.open_tasks],
        "notes": out.notes,
        "hint": "Put `notes` at the top of the new meeting notes (create_meeting_notes).",
    }


@tool(write=True, title="Mark the answer")
def mark_answer(
    db: Session,
    actor: Actor,
    project: str,
    reply: str,
    record_decision: bool = False,
    decision_title: str = "",
) -> dict[str, Any]:
    """Mark a reply as the answer to the question of its thread (a margin comment thread or a
    discussion). The thread is resolved. With record_decision=true the answer is also recorded
    as a decision, linked to the item; from an agent it stays "proposed" until a person accepts.

    Args:
        project: the project slug.
        reply: "comment:<id>" or "post:<id>" (a bare id works too): the reply that answers.
        record_decision: also record the answer as a decision.
        decision_title: the decision title (default: the question, shortened).
    """
    from fastapi import HTTPException

    from cairn.api import comments as csvc

    p = project_for(db, actor, project)
    kind, _, key = reply.partition(":") if ":" in reply else ("", "", reply)
    key = key.strip()
    c = db.get(Comment, key) if kind in ("", "comment") else None
    if c is not None and c.project_id == p.id:
        _p, role = csvc.require_commenter(db, p.slug, actor)
        root = db.get(Comment, c.parent_id) if c.parent_id else c
        if root is None or not csvc._may_moderate(role, actor, root):
            raise ToolFailed("Only the person who asked or an editor can mark the answer.")
        if record_decision:
            project_for(db, actor, project, "editor", section="decisions")
        try:
            c, root, d = csvc.mark_answer(
                db,
                p,
                actor,
                c,
                record_decision=record_decision,
                title=decision_title or None,
            )
        except HTTPException as exc:
            raise ToolFailed(str(exc.detail)) from exc
        return {
            "answer": f"comment:{c.id}",
            "thread_resolved": root.resolved,
            "decision": info(db, p, "decision", d) if d is not None else None,
        }
    post = db.get(Post, key) if kind in ("", "post") else None
    if post is None or post.project_id != p.id:
        raise ToolFailed(f"No comment or post {reply!r} in project {p.slug}.")
    return _answer_post(db, actor, p, post, record_decision, decision_title)


def _answer_post(
    db: Session, actor: Actor, p: Any, post: Post, record_decision: bool, title: str
) -> dict[str, Any]:
    from cairn.api import threads as tsvc
    from cairn.db import utcnow
    from cairn.events import record_event
    from cairn.schemas.talk import ToDecisionIn

    t = db.get(Thread, post.thread_id)
    _p, role = tsvc.require_participant(db, p.slug, actor)
    try:
        tsvc._may_manage(role, actor, t)
    except Exception as exc:
        raise ToolFailed(
            "Only the author of the question or an editor can mark the answer."
        ) from exc
    first = tsvc._first_post(db, t)
    if first is not None and first.id == post.id:
        raise ToolFailed("The question itself cannot be the answer.")
    if not post.is_answer:
        for other in db.scalars(
            select(Post).where(Post.thread_id == t.id, Post.is_answer.is_(True))
        ):
            other.is_answer = False
        post.is_answer = True
        if t.status == "open":
            t.status = "answered"
        t.last_activity_at = utcnow()
        record_event(
            db,
            p.id,
            actor,
            "thread.answered",
            "thread",
            t.id,
            f"Marked an answer in question {tsvc._label(t)}",
            {"number": t.number, "post_id": post.id},
        )
    d = None
    if record_decision and not t.resolved_decision_id:
        project_for(db, actor, p.slug, "editor", section="decisions")
        d = tsvc.thread_to_decision(
            db,
            p,
            actor,
            t,
            ToDecisionIn(
                title=title or None,
                status="proposed" if actor.agent_id else "accepted",
            ),
        )
    return {
        "answer": f"post:{post.id}",
        "thread": info(db, p, "thread", t),
        "decision": info(db, p, "decision", d) if d is not None else None,
    }


def _doc(db: Session, p: Any, key: str) -> Doc:
    k = key.split(":", 1)[1] if key.startswith("doc:") else key
    row = entities.get_entity(db, p.id, "doc", k.strip())
    if row is None:
        raise ToolFailed(f"No doc {key!r} in project {p.slug}.")
    return row


@tool(write=False, title="Check the numbers of a doc")
def check_doc_numbers(db: Session, actor: Actor, project: str, doc: str) -> dict[str, Any]:
    """List numbers in a doc's text that are not linked to a run or result (on the same line).
    Link each one: write [[run:<name>#<metric>]] for a live value, or name the run or result.

    Args:
        project: the project slug.
        doc: doc id, slug, exact title, or "doc:<key>".
    """
    from cairn.api.live_numbers import has_live_parts, unlinked_numbers

    p = project_for(db, actor, project, section="docs")
    row = _doc(db, p, doc)
    nums = unlinked_numbers(row.body or "")
    return {
        "doc": info(db, p, "doc", row),
        "live": has_live_parts(row.body or ""),
        "numbers": nums,
        "hint": "All numbers are linked." if not nums else "Link these numbers to their runs.",
    }


@tool(write=True, title="Freeze the numbers of a doc")
def freeze_doc_numbers(
    db: Session, actor: Actor, project: str, doc: str, base_version: int | None = None
) -> dict[str, Any]:
    """Replace the live numbers of a doc (![[run:x]], ![[result:3]], [[run:x#metric]] and
    ```cairn-runs``` tables) with plain Markdown tables and today's date, for a paper or a
    report that must not change. A new version is saved; History keeps the live one.

    Args:
        project: the project slug.
        doc: doc id, slug, exact title, or "doc:<key>".
        base_version: the version you read; if the doc changed since, nothing is written.
    """
    from cairn.api.docs import DocConflictError, freeze_doc

    p = project_for(db, actor, project, "editor", section="docs")
    row = _doc(db, p, doc)
    try:
        n = freeze_doc(db, p, actor, row, base_version or row.version)
    except DocConflictError as exc:
        raise ToolFailed(
            f"The doc changed since version {base_version} (now {row.version}). Read it again."
        ) from exc
    return {"doc": info(db, p, "doc", row, version=row.version), "frozen": n}


def register(mcp: Any) -> None:  # noqa: ARG001 - no resources or prompts
    return None
