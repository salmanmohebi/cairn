"""Module I (ideas & brainstorm): brainstorm boards router. Prefix: /api/projects/{slug}/boards

A board has a prompt (the question) and sticky notes on a canvas. Status:
  open    -> people add, edit, move and cluster notes
  voting  -> dot voting: each person has `votes_per_person` dots for the whole board
  closed  -> read-only; results stay visible

Routes:
  GET    ""                           list (?status=&q=)
  POST   ""                           create (BoardIn)
  GET    "/{board_id}"                board + all notes + clusters + my votes + cursor
  PATCH  "/{board_id}"                change title, prompt, status, votes per person, closes_at
  DELETE "/{board_id}"                delete with its notes
  GET    "/{board_id}/changes?after=N" cheap poll: what changed since cursor N (event seq)
  POST   "/{board_id}/notes"          add a note (NoteIn)
  PATCH  "/{board_id}/notes/{note_id}" edit text/color/cluster or move (x, y)
  DELETE "/{board_id}/notes/{note_id}"
  POST   "/{board_id}/notes/{note_id}/vote"  {delta: 1 | -1}; limit enforced here
  POST   "/{board_id}/arrange"        auto-layout: one column per cluster
  POST   "/{board_id}/promote"        {note_id} or {cluster} -> new idea (source "brainstorm")

The poll cursor is the project's last event seq. Every note and board write records an event, so
"events with seq > after about this board" is exactly what changed.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cairn import search
from cairn.api.ideas import create_idea, idea_out, idea_ref
from cairn.auth import Actor
from cairn.db import PageParams, apply_text_filter, page_params, utcnow
from cairn.enums import ROLE_RANK
from cairn.events import record_event
from cairn.links import add_link, remove_links_of
from cairn.models.core import Event, Project
from cairn.models.ideas import Board, BoardNote, Idea
from cairn.permissions import ProjectContext, project_dep
from cairn.schemas.core import Page
from cairn.schemas.ideas import (
    ArrangeOut,
    BoardChangesOut,
    BoardDetailOut,
    BoardIn,
    BoardOut,
    BoardPatch,
    ClusterOut,
    IdeaIn,
    NoteIn,
    NoteOut,
    NotePatch,
    NoteVoteIn,
    PromoteIn,
    PromoteOut,
)

router = APIRouter(tags=["ideas"])

NOTE_W = 200.0  # canvas grid used for new notes and auto-layout
NOTE_H = 140.0
GAP = 24.0
GRID_COLS = 5
CHANGES_LIMIT = 500  # more events than this since the cursor -> ask the client to reload


# --------------------------------------------------------------------------- helpers


def _short(text: str, n: int = 60) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def note_votes(note: BoardNote) -> int:
    return sum(int(v) for v in (note.votes or {}).values() if isinstance(v, int | float))


def _index_note(db: Session, note: BoardNote, board: Board) -> None:
    body = "\n".join(x for x in (note.cluster, f"Board: {board.title}") if x)
    search.index_entity(db, note.project_id, "note", note.id, _short(note.text, 120), body)


def _index_board(db: Session, board: Board) -> None:
    search.index_entity(db, board.project_id, "board", board.id, board.title, board.prompt)


def _cursor(db: Session, project_id: str) -> int:
    return int(db.scalar(select(func.max(Event.seq)).where(Event.project_id == project_id)) or 0)


def get_board(db: Session, project: Project, board_id: str) -> Board:
    board = db.scalar(select(Board).where(Board.project_id == project.id, Board.id == board_id))
    if board is None:
        raise HTTPException(404, "Board not found")
    return board


def _get_note(db: Session, board: Board, note_id: str) -> BoardNote:
    note = db.scalar(
        select(BoardNote).where(BoardNote.board_id == board.id, BoardNote.id == note_id)
    )
    if note is None:
        raise HTTPException(404, "Note not found")
    return note


def _effective_status(board: Board) -> str:
    """A board whose closes_at has passed counts as closed."""
    if board.status != "closed" and board.closes_at is not None and board.closes_at <= utcnow():
        return "closed"
    return board.status


def _require_not_closed(board: Board) -> None:
    if _effective_status(board) == "closed":
        raise HTTPException(409, "This board is closed. Open it again to make changes.")


def _notes(db: Session, board_id: str) -> list[BoardNote]:
    return list(
        db.scalars(
            select(BoardNote).where(BoardNote.board_id == board_id).order_by(BoardNote.created_at)
        )
    )


def _idea_refs(db: Session, ids: set[str]) -> dict[str, Idea]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {i.id: i for i in db.scalars(select(Idea).where(Idea.id.in_(ids)))}


def notes_out(db: Session, notes: list[BoardNote], actor: Actor | None) -> list[NoteOut]:
    ideas = _idea_refs(db, {n.promoted_idea_id or "" for n in notes})
    me = actor.user_id if actor else None
    out: list[NoteOut] = []
    for n in notes:
        votes = n.votes or {}
        idea = ideas.get(n.promoted_idea_id or "")
        out.append(
            NoteOut(
                id=n.id,
                project_id=n.project_id,
                created_at=n.created_at,
                updated_at=n.updated_at,
                created_by=n.created_by,
                board_id=n.board_id,
                text=n.text,
                color=n.color,
                x=n.x,
                y=n.y,
                cluster=n.cluster,
                votes=note_votes(n),
                voters=sum(1 for v in votes.values() if isinstance(v, int | float) and v > 0),
                my_votes=int(votes.get(me, 0)) if me else 0,
                promoted_idea_id=n.promoted_idea_id,
                promoted_idea=idea_ref(idea) if idea else None,
            )
        )
    return out


def _board_stats(db: Session, boards: list[Board]) -> dict[str, dict[str, Any]]:
    ids = [b.id for b in boards]
    stats: dict[str, dict[str, Any]] = {
        i: {"note_count": 0, "clusters": set(), "vote_count": 0, "promoted": 0, "last": None}
        for i in ids
    }
    if not ids:
        return stats
    for n in db.scalars(select(BoardNote).where(BoardNote.board_id.in_(ids))):
        s = stats[n.board_id]
        s["note_count"] += 1
        if n.cluster:
            s["clusters"].add(n.cluster)
        s["vote_count"] += note_votes(n)
        if n.promoted_idea_id:
            s["promoted"] += 1
        if s["last"] is None or n.updated_at > s["last"]:
            s["last"] = n.updated_at
    return stats


def boards_out(db: Session, boards: list[Board]) -> list[BoardOut]:
    stats = _board_stats(db, boards)
    out: list[BoardOut] = []
    for b in boards:
        item = BoardOut.model_validate(b)
        item.status = _effective_status(b)
        s = stats[b.id]
        item.note_count = s["note_count"]
        item.cluster_count = len(s["clusters"])
        item.vote_count = s["vote_count"]
        item.promoted_count = s["promoted"]
        last = s["last"]
        item.last_activity_at = max(last, b.updated_at) if last else b.updated_at
        out.append(item)
    return out


def _my_votes_used(notes: list[BoardNote], user_id: str | None) -> int:
    if not user_id:
        return 0
    return sum(int((n.votes or {}).get(user_id, 0)) for n in notes)


def board_detail(
    db: Session, project: Project, board: Board, actor: Actor | None
) -> BoardDetailOut:
    notes = _notes(db, board.id)
    base = boards_out(db, [board])[0]
    out = BoardDetailOut(**base.model_dump(), notes=notes_out(db, notes, actor), clusters=[])
    by_cluster: dict[str, list[BoardNote]] = defaultdict(list)
    for n in notes:
        by_cluster[n.cluster].append(n)
    # A cluster counts as promoted when all its notes point to the same idea.
    ideas = _idea_refs(db, {n.promoted_idea_id or "" for n in notes})
    clusters: list[ClusterOut] = []
    for name, ns in by_cluster.items():
        promoted = {n.promoted_idea_id for n in ns}
        idea = ideas.get(next(iter(promoted)) or "") if len(promoted) == 1 and name else None
        clusters.append(
            ClusterOut(
                name=name,
                note_count=len(ns),
                votes=sum(note_votes(n) for n in ns),
                promoted_idea=idea_ref(idea) if idea else None,
            )
        )
    clusters.sort(key=lambda c: (c.name == "", -c.votes, c.name.lower()))
    out.clusters = clusters
    used = _my_votes_used(notes, actor.user_id if actor else None)
    out.my_votes_used = used
    out.my_votes_left = max(0, board.votes_per_person - used) if actor and actor.user_id else 0
    out.cursor = _cursor(db, project.id)
    return out


def _free_spot(db: Session, board: Board) -> tuple[float, float]:
    """Next free cell of a simple grid under the existing notes."""
    notes = _notes(db, board.id)
    taken = {(round(n.x / (NOTE_W + GAP)), round(n.y / (NOTE_H + GAP))) for n in notes}
    i = 0
    while True:
        cell = (i % GRID_COLS, i // GRID_COLS)
        if cell not in taken:
            return cell[0] * (NOTE_W + GAP), cell[1] * (NOTE_H + GAP)
        i += 1


def _touch(board: Board) -> None:
    board.updated_at = utcnow()


# --------------------------------------------------------------------------- boards


@router.get("", response_model=Page[BoardOut])
def list_boards(
    ctx: ProjectContext = Depends(project_dep("viewer", "boards")),
    page: PageParams = Depends(page_params),
    status: str | None = Query(None, description="open | voting | closed (comma list)"),
) -> Page[BoardOut]:
    db, project = ctx.db, ctx.project
    stmt = select(Board).where(Board.project_id == project.id)
    stmt = apply_text_filter(stmt, page.q, Board.title, Board.prompt)
    rows = list(db.scalars(stmt.order_by(Board.created_at.desc())))
    items = boards_out(db, rows)
    wanted = {s.strip() for s in (status or "").split(",") if s.strip()}
    if wanted:
        items = [b for b in items if b.status in wanted]
    order = {"open": 0, "voting": 0, "closed": 1}
    items.sort(
        key=lambda b: (order.get(b.status, 2), -(b.last_activity_at or b.updated_at).timestamp())
    )
    return Page[BoardOut](items=items[page.offset : page.offset + page.limit], total=len(items))


@router.post("", response_model=BoardOut, status_code=201)
def create_board(
    data: BoardIn, ctx: ProjectContext = Depends(project_dep("editor", "boards"))
) -> BoardOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    board = Board(
        project_id=project.id,
        title=data.title,
        prompt=data.prompt,
        status=data.status,
        votes_per_person=data.votes_per_person,
        closes_at=data.closes_at,
        **actor.creator_fields(),
    )
    db.add(board)
    db.flush()
    record_event(
        db,
        project.id,
        actor,
        "board.created",
        "board",
        board.id,
        f'Started brainstorm board "{_short(board.title, 80)}"',
        {"title": board.title, "status": board.status, "votes_per_person": board.votes_per_person},
    )
    _index_board(db, board)
    db.commit()
    return boards_out(db, [board])[0]


@router.get("/{board_id}", response_model=BoardDetailOut)
def get_board_route(
    board_id: str, ctx: ProjectContext = Depends(project_dep("viewer", "boards"))
) -> BoardDetailOut:
    board = get_board(ctx.db, ctx.project, board_id)
    return board_detail(ctx.db, ctx.project, board, ctx.actor)


@router.patch("/{board_id}", response_model=BoardDetailOut)
def update_board(
    board_id: str, data: BoardPatch, ctx: ProjectContext = Depends(project_dep("editor", "boards"))
) -> BoardDetailOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    board = get_board(db, project, board_id)
    sent = data.model_fields_set
    changes: dict[str, Any] = {}
    for f in ("title", "prompt", "status", "votes_per_person"):
        value = getattr(data, f)
        if f in sent and value is not None and getattr(board, f) != value:
            changes[f] = {"from": getattr(board, f), "to": value}
            setattr(board, f, value)
    if "closes_at" in sent and board.closes_at != data.closes_at:
        changes["closes_at"] = {"from": board.closes_at, "to": data.closes_at}
        board.closes_at = data.closes_at
    if (
        "status" in changes
        and board.status != "closed"
        and board.closes_at
        and board.closes_at <= utcnow()
    ):
        # Re-opening a board whose deadline passed: drop the old deadline.
        changes["closes_at"] = {"from": board.closes_at, "to": None}
        board.closes_at = None
    if changes:
        if "prompt" in changes:
            changes["prompt"] = "changed"
        _touch(board)
        db.flush()
        if set(changes) == {"status"}:
            summary = {
                "open": f'Opened board "{_short(board.title)}" for notes',
                "voting": f'Started voting on board "{_short(board.title)}"',
                "closed": f'Closed board "{_short(board.title)}"',
            }[board.status]
        else:
            summary = f'Edited board "{_short(board.title)}"'
        record_event(
            db, project.id, actor, "board.updated", "board", board.id, summary, {"changes": changes}
        )
        _index_board(db, board)
        db.commit()
    return board_detail(db, project, board, actor)


@router.delete("/{board_id}", status_code=204)
def delete_board(
    board_id: str, ctx: ProjectContext = Depends(project_dep("editor", "boards"))
) -> None:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    board = get_board(db, project, board_id)
    notes = _notes(db, board.id)
    record_event(
        db,
        project.id,
        actor,
        "board.deleted",
        "board",
        board.id,
        f'Deleted board "{_short(board.title)}" with {len(notes)} notes',
        {"title": board.title, "notes": len(notes)},
    )
    for n in notes:
        search.remove_entity(db, "note", n.id)
        remove_links_of(db, ("note", n.id))
        db.delete(n)
    search.remove_entity(db, "board", board.id)
    remove_links_of(db, ("board", board.id))
    db.delete(board)
    db.commit()


@router.get("/{board_id}/changes", response_model=BoardChangesOut)
def board_changes(
    board_id: str,
    after: int = Query(0, ge=0, description="The cursor from the last board or changes response"),
    ctx: ProjectContext = Depends(project_dep("viewer", "boards")),
) -> BoardChangesOut:
    """Cheap poll for live updates. Clients call it every 2-3 s with the last cursor."""
    db, project = ctx.db, ctx.project
    board = get_board(db, project, board_id)
    cursor = _cursor(db, project.id)
    if cursor <= after:
        return BoardChangesOut(cursor=cursor, changed=False)
    events = list(
        db.execute(
            select(Event.entity_type, Event.entity_id, Event.kind, Event.payload)
            .where(
                Event.project_id == project.id,
                Event.seq > after,
                Event.seq <= cursor,
                Event.entity_type.in_(("board", "note", "idea")),
            )
            .order_by(Event.seq)
            .limit(CHANGES_LIMIT + 1)
        ).all()
    )
    if len(events) > CHANGES_LIMIT:
        return BoardChangesOut(cursor=cursor, changed=True, full=True)
    board_changed = False
    changed_notes: set[str] = set()
    deleted: list[str] = []
    for etype, eid, kind, payload in events:
        payload = payload or {}
        if etype == "board" and eid == board.id:
            board_changed = True
            if kind == "board.arranged":
                changed_notes.update(str(i) for i in payload.get("note_ids", []))
        elif etype == "note" and payload.get("board_id") == board.id:
            if kind == "note.deleted":
                deleted.append(eid)
                changed_notes.discard(eid)
            else:
                changed_notes.add(eid)
        elif etype == "idea" and payload.get("board_id") == board.id:
            board_changed = True  # promoted -> cluster summary changed
            changed_notes.update(str(i) for i in payload.get("note_ids", []))
    if not (board_changed or changed_notes or deleted):
        return BoardChangesOut(cursor=cursor, changed=False)
    notes = (
        list(
            db.scalars(
                select(BoardNote)
                .where(BoardNote.board_id == board.id, BoardNote.id.in_(changed_notes))
                .order_by(BoardNote.created_at)
            )
        )
        if changed_notes
        else []
    )
    return BoardChangesOut(
        cursor=cursor,
        changed=True,
        board=boards_out(db, [board])[0] if board_changed or changed_notes or deleted else None,
        notes=notes_out(db, notes, ctx.actor),
        deleted=[d for d in dict.fromkeys(deleted)],
    )


# --------------------------------------------------------------------------- notes


def add_note(db: Session, project: Project, actor: Actor, board: Board, data: NoteIn) -> BoardNote:
    """Add a note (no permission check, no commit)."""
    _require_not_closed(board)
    if data.x is not None and data.y is not None:
        x, y = data.x, data.y
    else:
        x, y = _free_spot(db, board)
    note = BoardNote(
        project_id=project.id,
        board_id=board.id,
        text=data.text,
        color=data.color,
        x=float(x),
        y=float(y),
        cluster=data.cluster,
        votes={},
        **actor.creator_fields(),
    )
    db.add(note)
    _touch(board)
    db.flush()
    record_event(
        db,
        project.id,
        actor,
        "note.added",
        "note",
        note.id,
        f'Added a note to board "{_short(board.title)}"',
        {"board_id": board.id, "cluster": note.cluster, "text": _short(note.text, 200)},
    )
    _index_note(db, note, board)
    return note


def _require_own_note_or_editor(ctx: ProjectContext, note: BoardNote) -> None:
    """Commenters may change only their own notes; editors and owners may change any note."""
    if ROLE_RANK.get(ctx.role or "", 0) >= ROLE_RANK["editor"]:
        return
    if ctx.actor.user_id is None or note.created_by_user_id != ctx.actor.user_id:
        raise HTTPException(403, "You can only change your own notes")


@router.post("/{board_id}/notes", response_model=NoteOut, status_code=201)
def add_note_route(
    board_id: str, data: NoteIn, ctx: ProjectContext = Depends(project_dep("commenter", "boards"))
) -> NoteOut:
    board = get_board(ctx.db, ctx.project, board_id)
    note = add_note(ctx.db, ctx.project, ctx.actor, board, data)
    ctx.db.commit()
    return notes_out(ctx.db, [note], ctx.actor)[0]


@router.patch("/{board_id}/notes/{note_id}", response_model=NoteOut)
def update_note(
    board_id: str,
    note_id: str,
    data: NotePatch,
    ctx: ProjectContext = Depends(project_dep("commenter", "boards")),
) -> NoteOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    board = get_board(db, project, board_id)
    note = _get_note(db, board, note_id)
    _require_own_note_or_editor(ctx, note)
    _require_not_closed(board)
    sent = data.model_fields_set
    changes: dict[str, Any] = {}
    for f in ("text", "color", "cluster", "x", "y"):
        value = getattr(data, f)
        if f in sent and value is not None:
            if f in ("x", "y"):
                if not math.isfinite(value):
                    raise HTTPException(422, "Position must be a finite number")
                value = float(round(value, 1))
            if getattr(note, f) != value:
                changes[f] = {"from": getattr(note, f), "to": value}
                setattr(note, f, value)
    if not changes:
        return notes_out(db, [note], actor)[0]
    _touch(board)
    db.flush()
    moved_only = set(changes) <= {"x", "y"}
    if moved_only:
        kind, summary = "note.moved", f'Moved a note on board "{_short(board.title)}"'
    else:
        kind, summary = "note.edited", f'Edited a note on board "{_short(board.title)}"'
        if "text" in changes:
            changes["text"] = {"to": _short(note.text, 200)}
    record_event(
        db,
        project.id,
        actor,
        kind,
        "note",
        note.id,
        summary,
        {"board_id": board.id, "changes": changes},
    )
    if not moved_only:
        _index_note(db, note, board)
    db.commit()
    return notes_out(db, [note], actor)[0]


@router.delete("/{board_id}/notes/{note_id}", status_code=204)
def delete_note(
    board_id: str, note_id: str, ctx: ProjectContext = Depends(project_dep("commenter", "boards"))
) -> None:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    board = get_board(db, project, board_id)
    note = _get_note(db, board, note_id)
    _require_own_note_or_editor(ctx, note)
    _require_not_closed(board)
    _touch(board)
    record_event(
        db,
        project.id,
        actor,
        "note.deleted",
        "note",
        note.id,
        f'Deleted a note on board "{_short(board.title)}"',
        {"board_id": board.id, "text": _short(note.text, 200)},
    )
    search.remove_entity(db, "note", note.id)
    remove_links_of(db, ("note", note.id))
    db.delete(note)
    db.commit()


@router.post("/{board_id}/notes/{note_id}/vote", response_model=BoardDetailOut)
def vote_note(
    board_id: str,
    note_id: str,
    data: NoteVoteIn,
    ctx: ProjectContext = Depends(project_dep("commenter", "boards")),
) -> BoardDetailOut:
    """Dot voting: add (+1) or take back (-1) one of my dots. Only while the board is `voting`.
    Each person has `votes_per_person` dots for the whole board; several on one note are fine."""
    db, project, actor = ctx.db, ctx.project, ctx.actor
    board = get_board(db, project, board_id)
    note = _get_note(db, board, note_id)
    if _effective_status(board) != "voting":
        raise HTTPException(409, "Voting is not open on this board")
    uid = actor.user_id
    if uid is None:  # pragma: no cover - project_editor already requires a user
        raise HTTPException(401, "Please log in to vote")
    votes = dict(note.votes or {})
    mine = int(votes.get(uid, 0))
    if data.delta > 0:
        used = _my_votes_used(_notes(db, board.id), uid)
        if used >= board.votes_per_person:
            raise HTTPException(
                409, f"You have used all your {board.votes_per_person} votes on this board"
            )
        votes[uid] = mine + 1
    else:
        if mine <= 0:
            raise HTTPException(409, "You have no vote on this note to take back")
        if mine == 1:
            votes.pop(uid, None)
        else:
            votes[uid] = mine - 1
    note.votes = votes  # new dict so the JSON column is saved
    _touch(board)
    db.flush()
    record_event(
        db,
        project.id,
        actor,
        "note.voted",
        "note",
        note.id,
        f"{'Voted for' if data.delta > 0 else 'Took back a vote from'} a note on board "
        f'"{_short(board.title)}"',
        {"board_id": board.id, "delta": data.delta, "votes": note_votes(note)},
    )
    db.commit()
    return board_detail(db, project, board, actor)


@router.post("/{board_id}/arrange", response_model=ArrangeOut)
def arrange_board(
    board_id: str, ctx: ProjectContext = Depends(project_dep("editor", "boards"))
) -> ArrangeOut:
    """Auto-layout: one column per cluster (most voted cluster first), notes stacked inside."""
    db, project, actor = ctx.db, ctx.project, ctx.actor
    board = get_board(db, project, board_id)
    _require_not_closed(board)
    notes = _notes(db, board.id)
    groups: dict[str, list[BoardNote]] = defaultdict(list)
    for n in notes:
        groups[n.cluster].append(n)
    order = sorted(
        groups,
        key=lambda c: (c == "", -sum(note_votes(n) for n in groups[c]), c.lower()),
    )
    moved: list[str] = []
    col_w = NOTE_W + GAP * 2
    for col, name in enumerate(order):
        members = sorted(groups[name], key=lambda n: (-note_votes(n), n.created_at))
        for row, n in enumerate(members):
            x, y = col * col_w, 48.0 + row * (NOTE_H + GAP)
            if (n.x, n.y) != (x, y):
                n.x, n.y = x, y
                moved.append(n.id)
    if moved:
        _touch(board)
        db.flush()
        record_event(
            db,
            project.id,
            actor,
            "board.arranged",
            "board",
            board.id,
            f'Arranged the notes of board "{_short(board.title)}" by cluster',
            {"note_ids": moved, "clusters": [c for c in order if c]},
        )
        db.commit()
    return ArrangeOut(moved=len(moved), cursor=_cursor(db, project.id))


def _promote_body(
    notes: list[BoardNote], board: Board, cluster: str | None, link: str | None = None
) -> str:
    link = link or f"[[board:{board.id}]]"
    lines = []
    if cluster:
        lines.append(f'From the "{cluster}" cluster of brainstorm board {link}:')
    else:
        lines.append(f"From brainstorm board {link}.")
    if board.prompt:
        lines.append(f"\n> {_short(board.prompt, 300)}\n")
    if cluster or len(notes) > 1:
        for n in sorted(notes, key=lambda n: -note_votes(n)):
            votes = note_votes(n)
            suffix = f" ({votes} vote{'s' if votes != 1 else ''})" if votes else ""
            lines.append(f"- {' '.join(n.text.split())}{suffix}")
    elif notes and len(notes[0].text) > 120:
        lines.append(f"\n{notes[0].text}")
    return "\n".join(lines)


@router.post("/{board_id}/promote", response_model=PromoteOut, status_code=201)
def promote(
    board_id: str, data: PromoteIn, ctx: ProjectContext = Depends(project_dep("editor", "boards"))
) -> PromoteOut:
    """Turn one note, or all notes of a cluster, into an idea (source "brainstorm")."""
    db, project, actor = ctx.db, ctx.project, ctx.actor
    board = get_board(db, project, board_id)
    if bool(data.note_id) == bool(data.cluster):
        raise HTTPException(422, "Give either note_id or cluster")
    if data.note_id:
        notes = [_get_note(db, board, data.note_id)]
        default_title = " ".join(notes[0].text.split())
        cluster = None
    else:
        cluster = " ".join((data.cluster or "").split())
        notes = [n for n in _notes(db, board.id) if n.cluster == cluster]
        if not notes:
            raise HTTPException(404, "No notes in this cluster")
        # "model: Bigger U-Net, Physics-based loss" (top-voted notes first), not just "model"
        top = sorted(notes, key=lambda n: (-note_votes(n), n.created_at))
        texts = [" ".join(n.text.split()) for n in top if n.text.strip()]
        default_title = f"{cluster}: {', '.join(texts)}" if texts else cluster
    title = " ".join((data.title or "").split()) or default_title
    if len(title) > 120 and not data.title:
        title = _short(title, 120)
    if data.body is not None:
        body = data.body
    else:
        from cairn.vault import engine as vault_engine

        link = vault_engine.body_link(db, project, "board", board, board.title)
        body = _promote_body(notes, board, cluster, link)
    idea = create_idea(
        db,
        project,
        actor,
        IdeaIn(title=title, body=body, source="brainstorm", tags=[cluster] if cluster else []),
    )
    for n in notes:
        n.promoted_idea_id = idea.id
    _touch(board)
    db.flush()
    add_link(
        db,
        project.id,
        actor,
        ("idea", idea.id),
        "relates",
        ("board", board.id),
        "promoted from brainstorm",
        record=False,
    )
    record_event(
        db,
        project.id,
        actor,
        "idea.promoted",
        "idea",
        idea.id,
        f"Promoted {'cluster ' + repr(cluster) if cluster else 'a note'} of board "
        f'"{_short(board.title)}" to idea #{idea.number}',
        {"board_id": board.id, "note_ids": [n.id for n in notes], "cluster": cluster},
    )
    db.commit()
    return PromoteOut(idea=idea_out(db, idea, actor), note_ids=[n.id for n in notes])


__all__ = ["router", "add_note", "board_detail", "get_board", "notes_out", "note_votes"]
