"""Module I (ideas & brainstorm): ideas router. Prefix: /api/projects/{slug}/ideas

Routes:
  GET    ""                 list; filters: status (comma list), tag, owner (user id | me | none),
                            parent (number | id | none = only top-level), source, q,
                            sort (score | new | old | status | updated | title), limit, offset
  POST   ""                 create (IdeaIn); `parent` makes it a sub-idea
  GET    "/stats"           counts by status and the tags in use
  GET    "/{key}"           one idea with sub-ideas, evidence and source notes (key = number or id)
  PATCH  "/{key}"           change fields (IdeaPatch); status moves along the workflow
                            raw -> discussing -> planned -> testing -> validated / rejected / parked
  DELETE "/{key}"           delete (sub-ideas become top-level ideas)
  POST   "/{key}/vote"      {value: 1 | -1 | 0}; one vote per person (an agent votes for its user)
  POST   "/{key}/test"      "Test this idea": create a linked task or a planned run
  POST   "/{key}/evidence"  link evidence {ref: "run:<id>", rel: evidence | relates, note}

Service functions (create_idea, update_idea, vote_idea, ideas_out, idea_detail) do the
permission-free part of each write (change -> record_event -> index_entity) and do not commit.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import String, and_, case, cast, func, or_, select
from sqlalchemy.orm import Session

from cairn import search
from cairn.auth import Actor
from cairn.db import (
    PageParams,
    apply_text_filter,
    existing_by_client_key,
    next_number,
    page_params,
)
from cairn.entities import get_entity, info_for, resolve_many
from cairn.enums import ENTITY_TYPES
from cairn.events import record_event
from cairn.links import LinkError, add_link, remove_links_of
from cairn.models.core import Link, Membership, Project, User
from cairn.models.docs import Comment, Meeting
from cairn.models.ideas import Board, BoardNote, Idea, IdeaVote
from cairn.models.log import Run
from cairn.permissions import ProjectContext, project_dep
from cairn.schemas.core import EntityInfoOut, Page, UserRef
from cairn.schemas.ideas import (
    EvidenceIn,
    EvidenceItem,
    IdeaDetailOut,
    IdeaIn,
    IdeaOut,
    IdeaPatch,
    IdeaRef,
    IdeaStatsOut,
    IdeaTestIn,
    IdeaTestOut,
    IdeaVoteIn,
    SourceNote,
    TagCount,
)

router = APIRouter(tags=["ideas"])

STATUSES = ("raw", "discussing", "planned", "testing", "validated", "rejected", "parked")
STATUS_RANK = {s: i for i, s in enumerate(STATUSES)}
BEFORE_TESTING = ("raw", "discussing", "planned")
EVIDENCE_RELS = ("evidence", "relates")
NOT_EVIDENCE_TYPES = ("board", "note", "comment", "attachment", "post")


# --------------------------------------------------------------------------- helpers


def _split(value: str | None) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


def _label(idea: Idea) -> str:
    return f'#{idea.number} "{idea.title}"'


def index_idea(db: Session, idea: Idea) -> None:
    parts = [idea.body, idea.motivation, idea.hypothesis, idea.expected_outcome]
    if idea.tags:
        parts.append("Tags: " + ", ".join(idea.tags))
    body = "\n\n".join(p for p in parts if p)
    search.index_entity(db, idea.project_id, "idea", idea.id, f"#{idea.number} {idea.title}", body)


def _sync_mentions(db: Session, project: Project, actor: Actor, idea: Idea) -> dict[str, Any]:
    """Turn [[wikilinks]] in the text fields into `mentions` links (cairn.wikilinks)."""
    try:
        from cairn.wikilinks import sync_mentions
    except ImportError:  # pragma: no cover - module C not present
        return {}
    try:
        with db.begin_nested():
            res = sync_mentions(
                db,
                project.id,
                actor,
                ("idea", idea.id),
                idea.body,
                idea.motivation,
                idea.hypothesis,
                idea.expected_outcome,
            )
        return res.as_payload() if res.added or res.removed else {}
    except Exception:  # noqa: BLE001 - mentions are a convenience; never block the write
        return {}


def _mention_ids(db: Session, project: Project, *texts: str | None) -> dict[str, Any]:
    """@mentions in the idea text, for notify.py (the text itself is not copied into the log)."""
    from cairn.notify import mentioned_user_ids

    ids = mentioned_user_ids(db, project.id, *texts)
    return {"mention_user_ids": sorted(ids)} if ids else {}


def _is_member(db: Session, project_id: str, user_id: str) -> bool:
    return (
        db.scalar(
            select(Membership.id).where(
                Membership.project_id == project_id, Membership.user_id == user_id
            )
        )
        is not None
    )


def _check_owner(db: Session, project: Project, user_id: str | None) -> str | None:
    if not user_id:
        return None
    if not _is_member(db, project.id, user_id):
        raise HTTPException(422, "The owner must be a member of this project")
    return user_id


def find_idea(db: Session, project_id: str, key: str) -> Idea | None:
    key = key.strip()
    if key.startswith("idea:"):
        key = key[5:]
    key = key.lstrip("#")
    stmt = select(Idea).where(Idea.project_id == project_id)
    if key.isdigit():
        return db.scalar(stmt.where(Idea.number == int(key)))
    return db.scalar(stmt.where(Idea.id == key))


def get_idea(db: Session, project: Project, key: str) -> Idea:
    idea = find_idea(db, project.id, key)
    if idea is None:
        raise HTTPException(404, "Idea not found")
    return idea


def _check_parent(db: Session, project: Project, idea: Idea | None, key: str | None) -> str | None:
    """Resolve a parent key; refuse a parent that is the idea itself or one of its sub-ideas."""
    if not key:
        return None
    parent = find_idea(db, project.id, key)
    if parent is None:
        raise HTTPException(422, "Parent idea not found in this project")
    if idea is not None:
        seen: set[str] = set()
        cur: Idea | None = parent
        while cur is not None and cur.id not in seen:
            if cur.id == idea.id:
                raise HTTPException(422, "An idea cannot be its own parent or a sub-idea of itself")
            seen.add(cur.id)
            cur = db.get(Idea, cur.parent_idea_id) if cur.parent_idea_id else None
    return parent.id


def _check_meeting(db: Session, project: Project, meeting_id: str | None) -> str | None:
    if not meeting_id:
        return None
    m = db.get(Meeting, meeting_id)
    if m is None or m.project_id != project.id:
        raise HTTPException(422, "Source meeting not found in this project")
    return m.id


def idea_ref(idea: Idea) -> IdeaRef:
    return IdeaRef(
        id=idea.id, number=idea.number, title=idea.title, status=idea.status, score=idea.score
    )


def _evidence_filter(ids: list[str]) -> Any:
    return or_(
        and_(
            Link.src_type == "idea",
            Link.src_id.in_(ids),
            Link.dst_type.not_in(NOT_EVIDENCE_TYPES),
        ),
        and_(
            Link.dst_type == "idea",
            Link.dst_id.in_(ids),
            Link.src_type.not_in(NOT_EVIDENCE_TYPES),
        ),
    )


def ideas_out(db: Session, rows: list[Idea], actor: Actor | None = None) -> list[IdeaOut]:
    """Response models for many ideas with counts, votes and owners in a few queries."""
    if not rows:
        return []
    ids = [r.id for r in rows]
    comments = dict(
        db.execute(
            select(Comment.target_id, func.count())
            .where(Comment.target_type == "idea", Comment.target_id.in_(ids))
            .group_by(Comment.target_id)
        ).all()
    )
    subs = dict(
        db.execute(
            select(Idea.parent_idea_id, func.count())
            .where(Idea.parent_idea_id.in_(ids))
            .group_by(Idea.parent_idea_id)
        ).all()
    )
    votes: dict[str, dict[str, int]] = {i: {"up": 0, "down": 0} for i in ids}
    for idea_id, up, down in db.execute(
        select(
            IdeaVote.idea_id,
            func.sum(case((IdeaVote.value > 0, 1), else_=0)),
            func.sum(case((IdeaVote.value < 0, 1), else_=0)),
        )
        .where(IdeaVote.idea_id.in_(ids))
        .group_by(IdeaVote.idea_id)
    ).all():
        votes[idea_id] = {"up": int(up or 0), "down": int(down or 0)}
    mine: dict[str, int] = {}
    if actor is not None and actor.user_id:
        mine = dict(
            db.execute(
                select(IdeaVote.idea_id, IdeaVote.value).where(
                    IdeaVote.idea_id.in_(ids), IdeaVote.user_id == actor.user_id
                )
            ).all()
        )
    evidence: dict[str, int] = {}
    links = (
        db.execute(
            select(Link.src_type, Link.src_id, Link.dst_type, Link.dst_id).where(
                Link.rel.in_(EVIDENCE_RELS), _evidence_filter(ids)
            )
        ).all()
        if ids
        else []
    )
    idset = set(ids)
    for st, si, dt, di in links:
        if st == "idea" and si in idset:
            evidence[si] = evidence.get(si, 0) + 1
        if dt == "idea" and di in idset:
            evidence[di] = evidence.get(di, 0) + 1
    owner_ids = {r.owner_user_id for r in rows if r.owner_user_id}
    owners = (
        {u.id: u for u in db.scalars(select(User).where(User.id.in_(owner_ids)))}
        if owner_ids
        else {}
    )
    parent_ids = {r.parent_idea_id for r in rows if r.parent_idea_id}
    parents = (
        {p.id: p for p in db.scalars(select(Idea).where(Idea.id.in_(parent_ids)))}
        if parent_ids
        else {}
    )
    out: list[IdeaOut] = []
    for r in rows:
        item = IdeaOut.model_validate(r)
        item.tags = list(r.tags or [])
        item.comment_count = int(comments.get(r.id, 0))
        item.sub_idea_count = int(subs.get(r.id, 0))
        item.evidence_count = evidence.get(r.id, 0)
        item.up = votes[r.id]["up"]
        item.down = votes[r.id]["down"]
        item.my_vote = int(mine.get(r.id, 0))
        owner = owners.get(r.owner_user_id or "")
        item.owner = UserRef(id=owner.id, name=owner.name) if owner else None
        parent = parents.get(r.parent_idea_id or "")
        item.parent = idea_ref(parent) if parent else None
        out.append(item)
    return out


def idea_out(db: Session, idea: Idea, actor: Actor | None = None) -> IdeaOut:
    return ideas_out(db, [idea], actor)[0]


def idea_detail(db: Session, project: Project, idea: Idea, actor: Actor | None) -> IdeaDetailOut:
    base = idea_out(db, idea, actor)
    out = IdeaDetailOut(**base.model_dump())
    subs = db.scalars(
        select(Idea).where(Idea.parent_idea_id == idea.id).order_by(Idea.number)
    ).all()
    out.sub_ideas = [idea_ref(s) for s in subs]
    links = list(
        db.scalars(
            select(Link)
            .where(Link.rel.in_(EVIDENCE_RELS), _evidence_filter([idea.id]))
            .order_by(Link.created_at)
        )
    )
    refs = [
        (lk.dst_type, lk.dst_id) if lk.src_id == idea.id else (lk.src_type, lk.src_id)
        for lk in links
    ]
    infos = resolve_many(db, project, refs)
    # the stance of each evidence link: the same rule as Connections and the list badges
    from cairn.connections import effective_stance, outcomes_of
    from cairn.links import confirmed_ids

    outcomes = outcomes_of(db, [i for t, i in refs if t == "finding"])
    confirmed = confirmed_ids(db, links)
    for lk, ref in zip(links, refs, strict=True):
        info = infos.get(ref)
        if info is None:
            continue
        stance, explicit = effective_stance(lk, outcomes)
        out.evidence.append(
            EvidenceItem(
                link_id=lk.id,
                rel=lk.rel,
                direction="out" if lk.src_id == idea.id else "in",
                note=lk.note,
                entity=EntityInfoOut(**asdict(info)),
                stance=stance,
                stance_explicit=explicit,
                unconfirmed=lk.id not in confirmed,
            )
        )
    notes = db.execute(
        select(BoardNote, Board.title)
        .join(Board, Board.id == BoardNote.board_id)
        .where(BoardNote.promoted_idea_id == idea.id)
        .order_by(BoardNote.created_at)
    ).all()
    out.source_notes = [
        SourceNote(
            board_id=n.board_id,
            board_title=title,
            note_id=n.id,
            text=n.text,
            votes=sum(int(v) for v in (n.votes or {}).values() if isinstance(v, int | float)),
        )
        for n, title in notes
    ]
    return out


# --------------------------------------------------------------------------- services


def create_idea(db: Session, project: Project, actor: Actor, data: IdeaIn) -> Idea:
    """Create an idea (no permission check, no commit)."""
    source = data.source or ("agent" if actor.agent_id else "web")
    idea = Idea(
        project_id=project.id,
        number=next_number(db, Idea, project.id),
        title=data.title,
        body=data.body,
        motivation=data.motivation,
        hypothesis=data.hypothesis,
        expected_outcome=data.expected_outcome,
        effort=data.effort,
        risk=data.risk,
        status=data.status,
        owner_user_id=_check_owner(db, project, data.owner_user_id or actor.user_id),
        tags=list(data.tags),
        score=0,
        parent_idea_id=_check_parent(db, project, None, data.parent),
        source=source,
        source_meeting_id=_check_meeting(db, project, data.source_meeting_id),
        client_key=data.client_key,
        **actor.creator_fields(),
    )
    db.add(idea)
    db.flush()
    mentions = _sync_mentions(db, project, actor, idea)
    record_event(
        db,
        project.id,
        actor,
        "idea.created",
        "idea",
        idea.id,
        f"Proposed idea {_label(idea)}",
        {
            "number": idea.number,
            "title": idea.title,
            "status": idea.status,
            "tags": idea.tags,
            "source": idea.source,
            "parent_idea_id": idea.parent_idea_id,
            **mentions,
            **_mention_ids(db, project, *(getattr(idea, f) for f in TEXT_FIELDS[1:])),
        },
    )
    index_idea(db, idea)
    return idea


TEXT_FIELDS = ("title", "body", "motivation", "hypothesis", "expected_outcome")


def update_idea(db: Session, project: Project, actor: Actor, idea: Idea, data: IdeaPatch) -> Idea:
    """Apply a patch (no permission check, no commit). Records one `idea.updated` event."""
    sent = data.model_fields_set
    changes: dict[str, Any] = {}

    def setv(field: str, value: Any) -> None:
        old = getattr(idea, field)
        if old != value:
            changes[field] = {"from": old, "to": value}
            setattr(idea, field, value)

    for f in (*TEXT_FIELDS, "status"):
        if f in sent and getattr(data, f) is not None:
            setv(f, getattr(data, f))
    for f in ("effort", "risk"):
        if f in sent:
            setv(f, getattr(data, f))
    if "tags" in sent:
        setv("tags", list(data.tags or []))
    if "owner_user_id" in sent:
        setv("owner_user_id", _check_owner(db, project, data.owner_user_id))
    if "parent" in sent:
        setv("parent_idea_id", _check_parent(db, project, idea, data.parent))
    if not changes:
        return idea
    # Long text is not copied into the log; we only say that it changed.
    payload_changes = {
        k: (v if k not in TEXT_FIELDS[1:] else "changed") for k, v in changes.items()
    }
    mentions = (
        _sync_mentions(db, project, actor, idea)
        if any(f in changes for f in TEXT_FIELDS[1:])
        else {}
    )
    if set(changes) == {"status"}:
        summary = f"Moved idea {_label(idea)} to {idea.status}"
    else:
        summary = f"Edited idea {_label(idea)}"
    db.flush()
    record_event(
        db,
        project.id,
        actor,
        "idea.updated",
        "idea",
        idea.id,
        summary,
        {
            "number": idea.number,
            "changes": payload_changes,
            **mentions,
            **_mention_ids(db, project, *(getattr(idea, f) for f in TEXT_FIELDS if f in changes)),
        },
    )
    index_idea(db, idea)
    return idea


def recompute_score(db: Session, idea: Idea) -> int:
    db.flush()
    idea.score = int(
        db.scalar(
            select(func.coalesce(func.sum(IdeaVote.value), 0)).where(IdeaVote.idea_id == idea.id)
        )
        or 0
    )
    return idea.score


def vote_idea(db: Session, project: Project, actor: Actor, idea: Idea, value: int) -> Idea:
    """Set the actor's user's vote (+1, -1, or 0 to remove). No permission check, no commit."""
    if actor.user_id is None:
        raise HTTPException(401, "Please log in to vote")
    vote = db.scalar(
        select(IdeaVote).where(IdeaVote.idea_id == idea.id, IdeaVote.user_id == actor.user_id)
    )
    old = vote.value if vote else 0
    if old == value:
        return idea
    if value == 0:
        assert vote is not None
        db.delete(vote)
    elif vote is None:
        db.add(IdeaVote(idea_id=idea.id, user_id=actor.user_id, value=value))
    else:
        vote.value = value
    recompute_score(db, idea)
    verb = {1: "Voted for", -1: "Voted against", 0: "Removed a vote on"}[value]
    record_event(
        db,
        project.id,
        actor,
        "idea.voted",
        "idea",
        idea.id,
        f"{verb} idea {_label(idea)}",
        {"number": idea.number, "value": value, "previous": old, "score": idea.score},
    )
    return idea


def link_idea(
    db: Session,
    project: Project,
    actor: Actor,
    idea: Idea,
    ref: tuple[str, str],
    rel: str,
    note: str = "",
) -> Link:
    """Link an entity to an idea as evidence (idea -rel-> ref). Records `link.added`."""
    try:
        return add_link(db, project.id, actor, ("idea", idea.id), rel, ref, note)
    except LinkError as e:
        raise HTTPException(422, str(e)) from e


# --------------------------------------------------------------------------- routes


def _sorted(stmt: Any, sort: str) -> Any:
    if sort == "new":
        return stmt.order_by(Idea.created_at.desc(), Idea.number.desc())
    if sort == "old":
        return stmt.order_by(Idea.number)
    if sort == "updated":
        return stmt.order_by(Idea.updated_at.desc(), Idea.number.desc())
    if sort == "title":
        return stmt.order_by(func.lower(Idea.title), Idea.number)
    if sort == "status":
        rank = case(STATUS_RANK, value=Idea.status, else_=99)
        return stmt.order_by(rank, Idea.score.desc(), Idea.number.desc())
    return stmt.order_by(Idea.score.desc(), Idea.number.desc())


@router.get("", response_model=Page[IdeaOut])
def list_ideas(
    ctx: ProjectContext = Depends(project_dep("viewer", "ideas")),
    page: PageParams = Depends(page_params),
    status: str | None = Query(None, description="Comma list, e.g. raw,discussing"),
    tag: str | None = None,
    owner: str | None = Query(None, description="User id, 'me' or 'none'"),
    parent: str | None = Query(None, description="Idea number or id; 'none' = top-level only"),
    source: str | None = None,
    sort: str = Query("score", pattern="^(score|new|old|status|updated|title)$"),
) -> Page[IdeaOut]:
    db, project = ctx.db, ctx.project
    stmt = select(Idea).where(Idea.project_id == project.id)
    statuses = _split(status)
    if statuses:
        stmt = stmt.where(Idea.status.in_(statuses))
    for t in _split(tag):
        stmt = stmt.where(cast(Idea.tags, String).like(f'%"{t.lower()}"%'))
    if owner == "me":
        stmt = stmt.where(Idea.owner_user_id == (ctx.actor.user_id or "-"))
    elif owner == "none":
        stmt = stmt.where(Idea.owner_user_id.is_(None))
    elif owner:
        stmt = stmt.where(Idea.owner_user_id == owner)
    if parent == "none":
        stmt = stmt.where(Idea.parent_idea_id.is_(None))
    elif parent:
        p = find_idea(db, project.id, parent)
        stmt = stmt.where(Idea.parent_idea_id == (p.id if p else "-"))
    if source:
        stmt = stmt.where(Idea.source.in_(_split(source)))
    if page.q:
        q = page.q.strip().lstrip("#")
        stmt = apply_text_filter(
            stmt,
            q,
            Idea.title,
            Idea.body,
            Idea.motivation,
            Idea.hypothesis,
            cast(Idea.tags, String),
        )
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = list(db.scalars(_sorted(stmt, sort).limit(page.limit).offset(page.offset)))
    return Page[IdeaOut](items=ideas_out(db, rows, ctx.actor), total=total)


@router.post("", response_model=IdeaOut, status_code=201)
def create_idea_route(
    data: IdeaIn, ctx: ProjectContext = Depends(project_dep("editor", "ideas"))
) -> IdeaOut:
    old = existing_by_client_key(ctx.db, Idea, ctx.project, ctx.actor, data.client_key)
    if old is not None:  # a retry with the same client_key: no second idea
        return idea_out(ctx.db, old, ctx.actor)
    idea = create_idea(ctx.db, ctx.project, ctx.actor, data)
    ctx.db.commit()
    return idea_out(ctx.db, idea, ctx.actor)


@router.get("/stats", response_model=IdeaStatsOut)
def idea_stats(ctx: ProjectContext = Depends(project_dep("viewer", "ideas"))) -> IdeaStatsOut:
    db, project = ctx.db, ctx.project
    by_status = {s: 0 for s in STATUSES}
    for st, n in db.execute(
        select(Idea.status, func.count()).where(Idea.project_id == project.id).group_by(Idea.status)
    ).all():
        by_status[st] = int(n)
    tags: dict[str, int] = {}
    for (tag_list,) in db.execute(select(Idea.tags).where(Idea.project_id == project.id)).all():
        for t in tag_list or []:
            tags[t] = tags.get(t, 0) + 1
    return IdeaStatsOut(
        by_status=by_status,
        total=sum(by_status.values()),
        tags=[
            TagCount(tag=t, count=n) for t, n in sorted(tags.items(), key=lambda x: (-x[1], x[0]))
        ],
    )


@router.get("/{key}", response_model=IdeaDetailOut)
def get_idea_route(
    key: str, ctx: ProjectContext = Depends(project_dep("viewer", "ideas"))
) -> IdeaDetailOut:
    idea = get_idea(ctx.db, ctx.project, key)
    return idea_detail(ctx.db, ctx.project, idea, ctx.actor)


@router.patch("/{key}", response_model=IdeaDetailOut)
def update_idea_route(
    key: str, data: IdeaPatch, ctx: ProjectContext = Depends(project_dep("editor", "ideas"))
) -> IdeaDetailOut:
    idea = get_idea(ctx.db, ctx.project, key)
    update_idea(ctx.db, ctx.project, ctx.actor, idea, data)
    ctx.db.commit()
    return idea_detail(ctx.db, ctx.project, idea, ctx.actor)


@router.delete("/{key}", status_code=204)
def delete_idea(key: str, ctx: ProjectContext = Depends(project_dep("editor", "ideas"))) -> None:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    idea = get_idea(db, project, key)
    # Sub-ideas become top-level; notes promoted to it keep their text but lose the link.
    for sub in db.scalars(select(Idea).where(Idea.parent_idea_id == idea.id)):
        sub.parent_idea_id = None
    for note in db.scalars(select(BoardNote).where(BoardNote.promoted_idea_id == idea.id)):
        note.promoted_idea_id = None
    for vote in db.scalars(select(IdeaVote).where(IdeaVote.idea_id == idea.id)):
        db.delete(vote)
    record_event(
        db,
        project.id,
        actor,
        "idea.deleted",
        "idea",
        idea.id,
        f"Deleted idea {_label(idea)}",
        {"number": idea.number, "title": idea.title},
    )
    remove_links_of(db, ("idea", idea.id))
    search.remove_entity(db, "idea", idea.id)
    db.delete(idea)
    db.commit()


@router.post("/{key}/vote", response_model=IdeaOut)
def vote_route(
    key: str, data: IdeaVoteIn, ctx: ProjectContext = Depends(project_dep("commenter", "ideas"))
) -> IdeaOut:
    idea = get_idea(ctx.db, ctx.project, key)
    vote_idea(ctx.db, ctx.project, ctx.actor, idea, data.value)
    ctx.db.commit()
    return idea_out(ctx.db, idea, ctx.actor)


def _test_body(idea: Idea, link: str | None = None) -> str:
    parts = [f"Test idea {link or f'[[idea:{idea.number}]]'}: {idea.title}"]
    if idea.hypothesis:
        parts.append(f"**Hypothesis**\n\n{idea.hypothesis}")
    if idea.expected_outcome:
        parts.append(f"**Expected outcome**\n\n{idea.expected_outcome}")
    return "\n\n".join(parts)


@router.post("/{key}/test", response_model=IdeaTestOut, status_code=201)
def test_idea(
    key: str, data: IdeaTestIn, ctx: ProjectContext = Depends(project_dep("editor", "ideas"))
) -> IdeaTestOut:
    """Create a task or a planned run that tests the idea, linked to it with `relates`."""
    db, project, actor = ctx.db, ctx.project, ctx.actor
    idea = get_idea(db, project, key)
    title = " ".join((data.title or "").split()) or f"Test idea #{idea.number}: {idea.title}"
    title = title[:500] if data.kind == "task" else title[:300]
    if data.body is not None:
        body = data.body
    else:
        from cairn.vault import engine as vault_engine

        body = _test_body(idea, vault_engine.body_link(db, project, "idea", idea))
    ref: tuple[str, str]
    if data.kind == "task":
        from cairn.api.tasks import create_task
        from cairn.schemas.tasks import TaskIn

        task = create_task(
            db,
            project,
            actor,
            TaskIn(
                title=title,
                body=body,
                status="todo",
                priority=data.priority,
                stage=data.stage,
                assignee_user_id=data.assignee_user_id,
            ),
        )
        ref = ("task", task.id)
        row: Any = task
    else:
        run = Run(
            project_id=project.id,
            name=title,
            group=data.group,
            intent=body,
            status="planned",
            config={},
            metrics={},
            compare_to=[],
            **actor.creator_fields(),
        )
        db.add(run)
        db.flush()
        record_event(
            db,
            project.id,
            actor,
            "run.registered",
            "run",
            run.id,
            f'Registered run "{run.name}"',
            {
                "stage": "train",
                "name": run.name,
                "group": run.group,
                "status": run.status,
                "intent": run.intent,
                "idea": f"idea:{idea.id}",
            },
        )
        search.index_entity(
            db,
            project.id,
            "run",
            run.id,
            run.name,
            "\n".join(x for x in (run.group, run.intent) if x),
        )
        ref = ("run", run.id)
        row = run
    try:
        add_link(
            db,
            project.id,
            actor,
            ref,
            "relates",
            ("idea", idea.id),
            "tests this idea",
            record=False,
        )
    except LinkError as e:  # pragma: no cover - refs are always valid here
        raise HTTPException(422, str(e)) from e
    old_status = idea.status
    if data.move_to_testing and idea.status in BEFORE_TESTING:
        idea.status = "testing"
    db.flush()
    record_event(
        db,
        project.id,
        actor,
        "idea.test_created",
        "idea",
        idea.id,
        f"Created a {data.kind} to test idea {_label(idea)}",
        {
            "number": idea.number,
            "kind": data.kind,
            "ref": f"{ref[0]}:{ref[1]}",
            "status": {"from": old_status, "to": idea.status},
        },
    )
    index_idea(db, idea)
    db.commit()
    info = info_for(db, project.slug, ref[0], row)
    return IdeaTestOut(idea=idea_out(db, idea, actor), created=EntityInfoOut(**asdict(info)))


@router.post("/{key}/evidence", response_model=IdeaDetailOut, status_code=201)
def add_evidence(
    key: str, data: EvidenceIn, ctx: ProjectContext = Depends(project_dep("editor", "ideas"))
) -> IdeaDetailOut:
    db, project, actor = ctx.db, ctx.project, ctx.actor
    idea = get_idea(db, project, key)
    if ":" not in data.ref:
        raise HTTPException(422, 'Give the ref as "type:key", e.g. "run:01H..." or "paper:..."')
    etype, ekey = data.ref.split(":", 1)
    etype = etype.strip().lower()
    if etype == "result":
        etype = "finding"
    if etype not in ENTITY_TYPES or etype in ("project", *NOT_EVIDENCE_TYPES):
        raise HTTPException(422, f"Cannot use a {etype} as evidence")
    row = get_entity(db, project.id, etype, ekey.strip())
    if row is None:
        raise HTTPException(422, f"{data.ref} not found in this project")
    if etype == "idea" and row.id == idea.id:
        raise HTTPException(422, "An idea cannot be evidence for itself")
    link_idea(db, project, actor, idea, (etype, row.id), data.rel, data.note)
    db.commit()
    return idea_detail(db, project, idea, actor)
