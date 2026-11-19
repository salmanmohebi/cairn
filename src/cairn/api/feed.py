"""Module J (home feed): the project landing page stream.

Registered in cairn/app.py with prefix "/api/projects/{slug}/feed".

  GET "" ?types=idea,finding,...&actor_kind=person|agent&cursor=&limit=20

A mixed stream, newest first, of ideas, results (findings), discussions (by last activity),
decisions, issues, notable steps (written intent, or failed; not imported), pending paper
suggestions and brainstorm boards. Each item has its author (person or agent for person),
reaction counts, comment count (replies for discussions) and up to 4 figure thumbnails.

The feed is not a log. In the default stream (no `types` filter) only important steps get their
own card: failed steps, steps a person wrote in the web app, and steps that fix an issue. Routine
steps (from agents over MCP, the CLI, scripts) are grouped: one card per actor and day, with
`group` set ("claude-code logged 5 steps"). `group_steps=false` shows every step as its own card;
`group_steps=true` groups also when `types` is given. When `types` is given, steps are not
grouped by default (the person asked for steps).

Pagination is by cursor: pass `next_cursor` from the last page to get the next one.
Sharing a result is done with the results API (POST /api/projects/{slug}/findings) plus
attachments; this router only reads.
"""

from __future__ import annotations

import base64
import binascii
import datetime as dt
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, func, not_, or_, select
from sqlalchemy.orm import Session, lazyload

from cairn import entities
from cairn.api.steps import fixed_issues, known_issues
from cairn.api.threads import plain, threads_out
from cairn.links import Ref
from cairn.models.core import Agent, Attachment, Link, Reaction, User, actor_dict
from cairn.models.data import Issue
from cairn.models.docs import Comment
from cairn.models.ideas import Board, Idea
from cairn.models.lit import Suggestion
from cairn.models.log import Finding, Step
from cairn.models.talk import Thread
from cairn.models.tasks import Decision
from cairn.permissions import ProjectContext, project_dep, section_for_entity, visibility_for
from cairn.schemas.core import ActorOut, ReactionCount
from cairn.schemas.talk import (
    FEED_TYPES,
    FeedFigure,
    FeedItem,
    FeedOut,
    FeedStepGroup,
    FeedStepRef,
)

router = APIRouter(tags=["talk"])


@dataclass
class Source:
    type: str
    model: Any
    ts: Callable[[], Any]  # the sort column
    where: Callable[[], list[Any]]
    fill: Callable[[Any, FeedItem], None]


def _idea(r: Idea, it: FeedItem) -> None:
    it.snippet = plain(r.body or r.motivation or r.hypothesis)
    it.score = r.score
    it.badges = [b for b in (f"effort {r.effort}" if r.effort else "", *(r.tags or [])[:3]) if b]


def _finding(r: Finding, it: FeedItem) -> None:
    it.snippet = plain(r.body)


def _decision(r: Decision, it: FeedItem) -> None:
    it.snippet = plain(r.decision or r.context)


def _issue(r: Issue, it: FeedItem) -> None:
    it.snippet = plain(r.body)
    it.category = r.kind
    it.badges = [r.severity] if r.severity else []


def _step(r: Step, it: FeedItem) -> None:
    it.snippet = plain(r.why or r.how)
    it.category = r.source


def _suggestion(r: Suggestion, it: FeedItem) -> None:
    it.snippet = plain(r.reason or r.abstract)
    it.score = r.score
    it.category = r.source
    authors = ", ".join((r.authors or [])[:3])
    it.badges = [b for b in (str(r.year) if r.year else "", authors) if b]


def _board(r: Board, it: FeedItem) -> None:
    it.snippet = plain(r.prompt)


def _thread(r: Thread, it: FeedItem) -> None:  # filled in bulk by threads_out
    it.category = r.category


SOURCES: dict[str, Source] = {
    "idea": Source("idea", Idea, lambda: Idea.created_at, lambda: [], _idea),
    "finding": Source(
        "finding",
        Finding,
        lambda: Finding.created_at,
        lambda: [Finding.status != "retracted"],
        _finding,
    ),
    "thread": Source("thread", Thread, lambda: Thread.last_activity_at, lambda: [], _thread),
    "decision": Source("decision", Decision, lambda: Decision.created_at, lambda: [], _decision),
    "issue": Source("issue", Issue, lambda: Issue.created_at, lambda: [], _issue),
    "step": Source(
        "step",
        Step,
        lambda: Step.created_at,
        lambda: [Step.source != "import", or_(Step.why != "", Step.status == "failed")],
        _step,
    ),
    "suggestion": Source(
        "suggestion",
        Suggestion,
        lambda: Suggestion.created_at,
        lambda: [Suggestion.status == "pending"],
        _suggestion,
    ),
    "board": Source("board", Board, lambda: Board.created_at, lambda: [], _board),
}
assert set(SOURCES) == set(FEED_TYPES)


# --------------------------------------------------------------------------- cursor


def encode_cursor(ts: dt.datetime, row_id: str) -> str:
    raw = f"{ts.astimezone(dt.UTC).isoformat()}|{row_id}"
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[dt.datetime, str]:
    try:
        pad = "=" * (-len(cursor) % 4)
        ts_s, row_id = base64.urlsafe_b64decode(cursor + pad).decode().split("|", 1)
        ts = dt.datetime.fromisoformat(ts_s)
    except (ValueError, binascii.Error, UnicodeDecodeError) as e:
        raise HTTPException(422, "Bad cursor") from e
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=dt.UTC)
    return ts, row_id


def _aware(ts: dt.datetime) -> dt.datetime:
    return ts if ts.tzinfo else ts.replace(tzinfo=dt.UTC)


# --------------------------------------------------------------------------- enrich (batched)


def _reactions(
    db: Session, project_id: str, refs: list[tuple[str, str]], ctx: ProjectContext
) -> dict[tuple[str, str], list[ReactionCount]]:
    by_type: dict[str, list[str]] = defaultdict(list)
    for t, i in refs:
        by_type[t].append(i)
    conds = [
        and_(Reaction.target_type == t, Reaction.target_id.in_(ids)) for t, ids in by_type.items()
    ]
    if not conds:
        return {}
    rows = list(
        db.scalars(
            select(Reaction)
            .where(Reaction.project_id == project_id, or_(*conds))
            .order_by(Reaction.created_at)
        )
    )
    uids = {r.user_id for r in rows}
    aids = {r.agent_id for r in rows if r.agent_id}
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(uids)))} if uids else {}
    agents = {a.id: a for a in db.scalars(select(Agent).where(Agent.id.in_(aids)))} if aids else {}
    me_u, me_a = ctx.actor.user_id, ctx.actor.agent_id
    out: dict[tuple[str, str], dict[str, ReactionCount]] = defaultdict(dict)
    for r in rows:
        c = out[(r.target_type, r.target_id)].setdefault(
            r.kind, ReactionCount(kind=r.kind, count=0, mine=False, actors=[])
        )
        c.count += 1
        c.actors.append(
            ActorOut.model_validate(
                actor_dict(users.get(r.user_id), agents.get(r.agent_id) if r.agent_id else None)
            )
        )
        if me_u and r.user_id == me_u and r.agent_id == me_a:
            c.mine = True
    return {k: list(v.values()) for k, v in out.items()}


def _comment_counts(
    db: Session, project_id: str, refs: list[tuple[str, str]]
) -> dict[tuple[str, str], int]:
    by_type: dict[str, list[str]] = defaultdict(list)
    for t, i in refs:
        by_type[t].append(i)
    conds = [
        and_(Comment.target_type == t, Comment.target_id.in_(ids)) for t, ids in by_type.items()
    ]
    if not conds:
        return {}
    rows = db.execute(
        select(Comment.target_type, Comment.target_id, func.count())
        .where(Comment.project_id == project_id, or_(*conds))
        .group_by(Comment.target_type, Comment.target_id)
    ).all()
    return {(t, i): n for t, i, n in rows}


def _figures(
    db: Session, slug: str, project_id: str, refs: list[tuple[str, str]]
) -> tuple[dict[tuple[str, str], list[FeedFigure]], dict[tuple[str, str], int]]:
    by_type: dict[str, list[str]] = defaultdict(list)
    for t, i in refs:
        by_type[t].append(i)
    conds = [
        and_(Attachment.target_type == t, Attachment.target_id.in_(ids))
        for t, ids in by_type.items()
    ]
    if not conds:
        return {}, {}
    figs: dict[tuple[str, str], list[FeedFigure]] = defaultdict(list)
    counts: dict[tuple[str, str], int] = defaultdict(int)
    for a in db.scalars(
        select(Attachment)
        .where(Attachment.project_id == project_id, or_(*conds))
        .order_by(Attachment.created_at)
    ):
        key = (a.target_type, a.target_id)
        counts[key] += 1
        if a.content_type.startswith("image/") and len(figs[key]) < 4:
            figs[key].append(
                FeedFigure(
                    id=a.id,
                    filename=a.filename,
                    content_type=a.content_type,
                    caption=a.caption,
                    url=f"/api/projects/{slug}/attachments/{a.id}/download",
                )
            )
    return figs, counts


# --------------------------------------------------------------------------- step groups

GROUP_PREVIEW = 5  # step titles shown in a group card


def important_step() -> Any:
    """SQL condition: a step that gets its own card in the default stream. Failed steps, steps
    a person wrote in the web app, and steps that fix an issue. The rest is routine work of
    agents and scripts (MCP, CLI, API) and is grouped per actor and day."""
    fixes = (
        select(Link.id)
        .where(Link.src_type == "step", Link.src_id == Step.id, Link.rel == "fixes")
        .exists()
    )
    return or_(Step.status == "failed", Step.source == "web", fixes)


@dataclass
class StepGroupRow:
    user_id: str | None
    agent_id: str | None
    day: str
    count: int
    first_ts: dt.datetime
    last_ts: dt.datetime
    sort_id: str
    steps: list[Step]  # the newest few

    @property
    def key(self) -> str:
        return f"step-group:{self.user_id or '-'}:{self.agent_id or '-'}:{self.day}"


def _actor_filter(model: Any, actor_kind: str | None) -> list[Any]:
    if actor_kind == "agent":
        return [model.created_by_agent_id.is_not(None)]
    if actor_kind == "person":
        return [model.created_by_agent_id.is_(None)]
    return []


def _same(col: Any, value: str | None) -> Any:
    return col.is_(None) if value is None else col == value


def _step_groups(
    db: Session,
    project_id: str,
    actor_kind: str | None,
    after: tuple[dt.datetime, str] | None,
    limit: int,
) -> list[tuple[dt.datetime, str, str, Any]]:
    """Routine steps, one row per (actor, UTC day), newest first; a group of one is the step."""
    base = [
        Step.project_id == project_id,
        *SOURCES["step"].where(),
        not_(important_step()),
        *_actor_filter(Step, actor_kind),
    ]
    day = func.date(Step.created_at)
    last_ts = func.max(Step.created_at)
    first_ts = func.min(Step.created_at)
    sort_id = func.max(Step.id)
    stmt = (
        select(
            Step.created_by_user_id,
            Step.created_by_agent_id,
            day,
            func.count(),
            first_ts,
            last_ts,
            sort_id,
        )
        .where(*base)
        .group_by(Step.created_by_user_id, Step.created_by_agent_id, day)
    )
    if after is not None:
        c_ts, c_id = after
        stmt = stmt.having(or_(last_ts < c_ts, and_(last_ts == c_ts, sort_id < c_id)))
    stmt = stmt.order_by(last_ts.desc(), sort_id.desc()).limit(limit + 1)
    out: list[tuple[dt.datetime, str, str, Any]] = []
    for user_id, agent_id, d, n, first, last, sid in db.execute(stmt).all():
        members = list(
            db.scalars(
                select(Step)
                .where(
                    *base,
                    _same(Step.created_by_user_id, user_id),
                    _same(Step.created_by_agent_id, agent_id),
                    day == d,
                )
                .order_by(Step.created_at.desc(), Step.id.desc())
                .limit(1 if n == 1 else GROUP_PREVIEW)
                .options(lazyload("*"))
            )
        )
        if not members:
            continue
        last = _aware(last)
        if n == 1:
            out.append((last, sid, "step", members[0]))
            continue
        group = StepGroupRow(
            user_id=user_id,
            agent_id=agent_id,
            day=str(d)[:10],
            count=int(n),
            first_ts=_aware(first),
            last_ts=last,
            sort_id=sid,
            steps=members,
        )
        out.append((last, sid, "step-group", group))
    return out


def _group_item(db: Session, slug: str, g: StepGroupRow) -> FeedItem:
    newest = g.steps[0]
    refs = [
        FeedStepRef(
            id=s.id,
            title=s.title,
            url=entities.info_for(db, slug, "step", s).url,
            status=s.status,
        )
        for s in g.steps
    ]
    titles = " · ".join(s.title for s in g.steps)
    more = g.count - len(g.steps)
    who = "agent" if g.agent_id else "user"
    stages = {s.stage for s in g.steps if s.stage}
    return FeedItem(
        key=g.key,
        type="step",
        id=newest.id,
        ts=g.last_ts,
        created_at=g.last_ts,
        actor=ActorOut.model_validate(newest.created_by),
        title=f"{g.count} steps",
        snippet=titles + (f" and {more} more" if more > 0 else ""),
        url=f"/p/{slug}/steps?who={who}",
        stage=stages.pop() if len(stages) == 1 else None,
        category="group",
        group=FeedStepGroup(
            count=g.count,
            day=g.day,
            first_ts=g.first_ts,
            last_ts=g.last_ts,
            steps=refs,
            url=f"/p/{slug}/steps?who={who}",
        ),
    )


# --------------------------------------------------------------------------- route


def _preload_people(db: Session, project_id: str) -> None:
    from cairn.models.core import Membership

    members = select(Membership.user_id).where(Membership.project_id == project_id)
    list(db.scalars(select(User).where(User.id.in_(members))))
    list(db.scalars(select(Agent).where(Agent.owner_user_id.in_(members))))


@router.get("", response_model=FeedOut)
def get_feed(
    types: str | None = Query(None, description="comma-separated: " + ",".join(FEED_TYPES)),
    actor_kind: str | None = Query(None, pattern="^(person|agent)$"),
    group_steps: bool | None = Query(
        None,
        description="group routine steps per actor and day (default: yes when no types filter)",
    ),
    cursor: str | None = None,
    limit: int = Query(20, ge=1, le=100),
    ctx: ProjectContext = Depends(project_dep("viewer", "home")),
) -> FeedOut:
    db, project = ctx.db, ctx.project
    wanted = [t.strip() for t in (types or "").split(",") if t.strip()] or list(FEED_TYPES)
    unknown = [t for t in wanted if t not in SOURCES]
    if unknown:
        raise HTTPException(422, f"Unknown feed type(s): {', '.join(unknown)}")
    after = decode_cursor(cursor) if cursor else None
    grouping = (not types) if group_steps is None else group_steps
    # guests (module L): only the types and items they may see
    vis = visibility_for(db, project, ctx.actor)
    if not vis.full:
        wanted = [t for t in wanted if vis.touches(section_for_entity(t))]
        grouping = grouping and vis.section("steps")

    # Load the project's people and their agents once: the `created_by` of every row then comes
    # from the session instead of one query per item type (query budget, PLAN A8).
    _preload_people(db, project.id)
    picked: list[tuple[dt.datetime, str, str, Any]] = []  # (ts, id, type, row)
    for t in wanted:
        src = SOURCES[t]
        col = src.ts()
        stmt = select(src.model).where(src.model.project_id == project.id, *src.where())
        # authors come from the preloaded people (lazy many-to-one reads the session first)
        stmt = stmt.where(*_actor_filter(src.model, actor_kind)).options(lazyload("*"))
        if t == "step" and grouping:
            stmt = stmt.where(important_step())
            picked += _step_groups(db, project.id, actor_kind, after, limit)
        if after is not None:
            c_ts, c_id = after
            stmt = stmt.where(or_(col < c_ts, and_(col == c_ts, src.model.id < c_id)))
        stmt = stmt.order_by(col.desc(), src.model.id.desc()).limit(limit + 1)
        for row in db.scalars(stmt):
            ts = _aware(getattr(row, col.key))
            picked.append((ts, row.id, t, row))
    if not vis.full:
        picked = [p for p in picked if p[2] == "step-group" or vis.allows(p[2], p[1])]
    picked.sort(key=lambda x: (x[0], x[1]), reverse=True)
    more = len(picked) > limit
    picked = picked[:limit]

    refs = [(t, rid) for _ts, rid, t, _row in picked if t != "step-group"]
    reactions = _reactions(db, project.id, refs, ctx)
    comments = _comment_counts(db, project.id, [r for r in refs if r[0] != "thread"])
    figs, fig_counts = _figures(db, project.slug, project.id, refs)
    thread_rows = [row for _ts, _id, t, row in picked if t == "thread"]
    thread_info = {o.id: o for o in threads_out(db, project, thread_rows)}
    issue_refs = [r for r in refs if r[0] in ("finding", "step")]
    open_issues = known_issues(db, project, issue_refs)
    old_issues = fixed_issues(db, project, issue_refs)

    items: list[FeedItem] = []
    for ts, rid, t, row in picked:
        if t == "step-group":
            items.append(_group_item(db, project.slug, row))
            continue
        info = entities.info_for(db, project.slug, t, row)
        it = FeedItem(
            key=f"{t}:{rid}",
            type=t,
            id=rid,
            ts=ts,
            created_at=row.created_at,
            actor=ActorOut.model_validate(row.created_by),
            title=info.title,
            url=info.url,
            status=info.status,
            number=info.number,
            stage=info.stage,
            reactions=reactions.get((t, rid), []),
            comment_count=comments.get((t, rid), 0),
            figures=figs.get((t, rid), []),
            figure_count=fig_counts.get((t, rid), 0),
            open_issues=open_issues.get(Ref(t, rid), []),
            fixed_issues=old_issues.get(Ref(t, rid), []),
        )
        SOURCES[t].fill(row, it)
        if t == "thread" and (th := thread_info.get(rid)) is not None:
            it.snippet = th.excerpt
            it.comment_count = th.reply_count
            if th.pinned:
                it.badges = ["pinned"]
            if th.target is not None:
                it.badges = [*it.badges, f"about {th.target.title}"]
            if th.reply_count and th.last_post_by is not None:
                it.last_post = {"actor": th.last_post_by.model_dump(), "ts": ts.isoformat()}
        items.append(it)
    next_cursor = encode_cursor(picked[-1][0], picked[-1][1]) if more and picked else None
    return FeedOut(items=items, next_cursor=next_cursor)
