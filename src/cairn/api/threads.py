"""Module J (discussions): threads and posts.

Registered in cairn/app.py with prefix "/api/projects/{slug}/threads".

Routes:
  GET    ""                              list (?q, category, status, pinned, target_type+target_id)
  POST   ""                              start a discussion {title, body, category, target?}
  GET    "/{key}"                        thread with all posts (key = number or id)
  PATCH  "/{key}"                        {title, category, status, pinned}
  DELETE "/{key}"
  POST   "/{key}/posts"                  reply {body, parent_post_id?}
  PATCH  "/{key}/posts/{post_id}"        edit your post
  DELETE "/{key}/posts/{post_id}"
  POST   "/{key}/answer/{post_id}"       mark the answer       DELETE "/{key}/answer"  unmark
  POST   "/{key}/resolve"                {resolution, status: resolved|closed}
  POST   "/{key}/reopen"
  POST   "/{key}/to-decision"            create a decision linked to the thread

Who may do what: any project member with a write token may start discussions and post (like
comments). The author of a thread, or an editor, may edit it, mark the answer, resolve and reopen.
Only editors pin and turn a thread into a decision. You edit only your own posts; the author or an
editor may delete a post. The thread author or an owner may delete a thread.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cairn import entities, search
from cairn.auth import Actor, current_actor
from cairn.db import (
    PageParams,
    existing_by_client_key,
    get_db,
    get_in_project,
    next_number,
    page_params,
    utcnow,
)
from cairn.enums import ENTITY_TYPES, ROLE_RANK
from cairn.events import record_event
from cairn.links import Ref, add_link, remove_links_of
from cairn.models.core import Agent, Follow, Project, User, actor_dict
from cairn.models.talk import Post, Thread
from cairn.models.tasks import Decision
from cairn.permissions import (
    require_comment_access,
    require_project_role,
)
from cairn.schemas.core import ActorOut, EntityInfoOut
from cairn.schemas.talk import (
    PostIn,
    PostOut,
    PostPatch,
    ResolveIn,
    ThreadDetailOut,
    ThreadIn,
    ThreadListOut,
    ThreadOut,
    ThreadPatch,
    ToDecisionIn,
    ToDecisionOut,
)

router = APIRouter(tags=["talk"])


# --------------------------------------------------------------------------- helpers


def plain(
    text: str | None,
    n: int = 240,
    db: Session | None = None,
    project_id: str | None = None,
    cache: dict | None = None,
) -> str:
    """Short plain-text excerpt of Markdown for cards (PLAN B4: wikilinks become labels or the
    titles of the items they point to when `db` is given)."""
    from cairn.wikilinks import to_plain_text

    return to_plain_text(text, db, project_id, limit=n, cache=cache)


def require_participant(db: Session, slug: str, actor: Actor) -> tuple[Project, str]:
    """Project + role for an actor who may talk here (any member with a write-capable token;
    see permissions.COMMENT_ROLE)."""
    return require_comment_access(
        db,
        slug,
        actor,
        section="discussions",
        login_message="Please log in to take part in discussions",
        member_message="Only project members can take part in discussions",
    )


def _is_author(actor: Actor, row: Any) -> bool:
    return actor.user_id is not None and row.created_by_user_id == actor.user_id


def _is_editor(role: str | None) -> bool:
    return ROLE_RANK.get(role or "", 0) >= ROLE_RANK["editor"]


def _may_manage(role: str, actor: Actor, thread: Thread) -> None:
    if not (_is_author(actor, thread) or _is_editor(role)):
        raise HTTPException(403, "Only the author of the discussion or an editor can do this")


def thread_or_404(db: Session, project: Project, key: str) -> Thread:
    t = get_in_project(db, Thread, project.id, key)
    if t is None:
        raise HTTPException(404, "Discussion not found")
    return t


def _post_or_404(db: Session, thread: Thread, post_id: str) -> Post:
    p = db.scalar(select(Post).where(Post.id == post_id, Post.thread_id == thread.id))
    if p is None:
        raise HTTPException(404, "Post not found")
    return p


def _first_post(db: Session, thread: Thread) -> Post | None:
    return db.scalar(
        select(Post).where(Post.thread_id == thread.id).order_by(Post.created_at, Post.id).limit(1)
    )


def _label(t: Thread) -> str:
    return f'#{t.number} "{t.title}"'


def auto_follow(db: Session, project_id: str, user_id: str | None, ttype: str, tid: str) -> None:
    """Follow what you start or reply to, so you hear about answers (like 'participating')."""
    if not user_id:
        return
    exists = db.scalar(
        select(Follow.id).where(
            Follow.user_id == user_id,
            Follow.project_id == project_id,
            Follow.target_type == ttype,
            Follow.target_id == tid,
        )
    )
    if exists is None:
        db.add(Follow(user_id=user_id, project_id=project_id, target_type=ttype, target_id=tid))
        db.flush()


def _sync_mentions(db: Session, project: Project, actor: Actor, post: Post) -> dict[str, Any]:
    """[[wikilinks]] in a post become `mentions` links (cairn.wikilinks, module C)."""
    try:
        from cairn.wikilinks import sync_mentions

        with db.begin_nested():
            res = sync_mentions(db, project.id, actor, ("post", post.id), post.body)
        return {"mentions_added": [str(r) for r in res.added]}
    except Exception:  # noqa: BLE001  (wikilinks are a nice-to-have; never block a post)
        return {}


def _index_thread(db: Session, t: Thread, first_body: str | None = None) -> None:
    if first_body is None:
        fp = _first_post(db, t)
        first_body = fp.body if fp else ""
    body = "\n\n".join(x for x in (first_body, t.resolution) if x)
    search.index_entity(db, t.project_id, "thread", t.id, f"#{t.number} {t.title}", body)


def _index_post(db: Session, t: Thread, p: Post) -> None:
    search.index_entity(db, t.project_id, "post", p.id, f"#{t.number} {t.title}", p.body)


def _actors(db: Session, pairs: set[tuple[str | None, str | None]]) -> dict[Any, ActorOut]:
    uids = {u for u, _ in pairs if u}
    aids = {a for _, a in pairs if a}
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(uids)))} if uids else {}
    agents = {a.id: a for a in db.scalars(select(Agent).where(Agent.id.in_(aids)))} if aids else {}
    return {
        (u, a): ActorOut.model_validate(
            actor_dict(users.get(u) if u else None, agents.get(a) if a else None)
        )
        for u, a in pairs
    }


def threads_out(db: Session, project: Project, rows: list[Thread]) -> list[ThreadOut]:
    """Thread responses with counts, excerpt, participants, target and decision (batched)."""
    if not rows:
        return []
    ids = [t.id for t in rows]
    stats = {
        r[0]: (r[1], r[2], r[3])
        for r in db.execute(
            select(Post.thread_id, func.count(), func.min(Post.id), func.max(Post.id))
            .where(Post.thread_id.in_(ids))
            .group_by(Post.thread_id)
        )
    }
    edge_ids = {i for s in stats.values() for i in s[1:]}
    edge_posts = (
        {p.id: p for p in db.scalars(select(Post).where(Post.id.in_(edge_ids)))} if edge_ids else {}
    )
    part_rows = db.execute(
        select(Post.thread_id, Post.created_by_user_id, Post.created_by_agent_id)
        .where(Post.thread_id.in_(ids))
        .distinct()
    ).all()
    answers = dict(
        db.execute(
            select(Post.thread_id, Post.id).where(Post.thread_id.in_(ids), Post.is_answer.is_(True))
        ).all()
    )
    pairs = {(r[1], r[2]) for r in part_rows} | {
        (p.created_by_user_id, p.created_by_agent_id) for p in edge_posts.values()
    }
    actors = _actors(db, pairs)
    parts: dict[str, list[ActorOut]] = {}
    for tid, u, a in part_rows:
        parts.setdefault(tid, []).append(actors[(u, a)])
    refs = [(t.target_type, t.target_id) for t in rows if t.target_type and t.target_id]
    refs += [("decision", t.resolved_decision_id) for t in rows if t.resolved_decision_id]
    infos = entities.resolve_many(db, project, refs)  # type: ignore[arg-type]
    out: list[ThreadOut] = []
    titles: dict = {}  # wikilink titles, looked up once per request
    for t in rows:
        count, first_id, last_id = stats.get(t.id, (0, None, None))
        first = edge_posts.get(first_id or "")
        last = edge_posts.get(last_id or "")
        o = ThreadOut.model_validate(t)
        o.url = entities.entity_url(db, project.slug, "thread", t)
        o.excerpt = plain(first.body, db=db, project_id=project.id, cache=titles) if first else ""
        o.reply_count = max(0, count - 1)
        o.participants = parts.get(t.id, [])[:12]
        o.last_post_by = (
            actors.get((last.created_by_user_id, last.created_by_agent_id)) if last else None
        )
        o.answer_post_id = answers.get(t.id)
        if t.target_type and t.target_id:
            info = infos.get((t.target_type, t.target_id))
            o.target = EntityInfoOut(**info.as_dict()) if info else None
        if t.resolved_decision_id:
            info = infos.get(("decision", t.resolved_decision_id))
            o.resolved_decision = EntityInfoOut(**info.as_dict()) if info else None
        out.append(o)
    return out


def thread_out(db: Session, project: Project, t: Thread) -> ThreadOut:
    return threads_out(db, project, [t])[0]


def thread_detail(db: Session, project: Project, t: Thread) -> ThreadDetailOut:
    base = thread_out(db, project, t)
    posts = list(
        db.scalars(select(Post).where(Post.thread_id == t.id).order_by(Post.created_at, Post.id))
    )
    out = ThreadDetailOut(**base.model_dump())
    out.posts = [PostOut.model_validate(p) for p in posts]
    if out.posts:
        out.posts[0].is_first = True
    return out


def _target_row(db: Session, project: Project, ttype: str | None, tid: str | None) -> Any:
    if not ttype or not tid:
        return None
    if ttype not in ENTITY_TYPES:
        raise HTTPException(422, f"Unknown entity type {ttype!r}")
    row = entities.get_entity(db, project.id, ttype, tid)
    if row is None:
        raise HTTPException(404, "The thing this discussion is about was not found")
    return row


# --------------------------------------------------------------------------- service functions
# (also usable from MCP tools: no permission checks, no commit)


def start_thread(db: Session, project: Project, actor: Actor, data: ThreadIn) -> Thread:
    target = _target_row(db, project, data.target_type, data.target_id)
    if data.target_type == "thread":
        raise HTTPException(422, "A discussion cannot be about another discussion")
    t = Thread(
        project_id=project.id,
        number=next_number(db, Thread, project.id),
        title=data.title.strip(),
        category=data.category,
        status="open",
        pinned=data.pinned,
        target_type=data.target_type if target is not None else None,
        target_id=target.id if target is not None else None,
        last_activity_at=utcnow(),
        client_key=data.client_key,
        **actor.creator_fields(),
    )
    db.add(t)
    db.flush()
    post = Post(project_id=project.id, thread_id=t.id, body=data.body, **actor.creator_fields())
    db.add(post)
    db.flush()
    if target is not None:
        add_link(
            db,
            project.id,
            actor,
            ("thread", t.id),
            "relates",
            (data.target_type or "", target.id),
            "discussion about",
            record=False,
        )
    synced = _sync_mentions(db, project, actor, post)
    auto_follow(db, project.id, actor.user_id, "thread", t.id)
    record_event(
        db,
        project.id,
        actor,
        "thread.created",
        "thread",
        t.id,
        f"Started discussion {_label(t)}",
        {
            "number": t.number,
            "title": t.title,
            "category": t.category,
            "body": data.body[:4000],
            "post_id": post.id,
            "target_type": t.target_type,
            "target_id": t.target_id,
            **synced,
        },
    )
    _index_thread(db, t, data.body)
    _index_post(db, t, post)
    return t


def add_post(db: Session, project: Project, actor: Actor, t: Thread, data: PostIn) -> Post:
    if t.status == "closed":
        raise HTTPException(409, "This discussion is closed. Reopen it to reply.")
    parent = _post_or_404(db, t, data.parent_post_id) if data.parent_post_id else None
    post = Post(
        project_id=project.id,
        thread_id=t.id,
        parent_post_id=parent.id if parent else None,
        body=data.body,
        **actor.creator_fields(),
    )
    db.add(post)
    t.last_activity_at = utcnow()
    db.flush()
    synced = _sync_mentions(db, project, actor, post)
    auto_follow(db, project.id, actor.user_id, "thread", t.id)
    reply_to = {t.created_by_user_id}
    if parent is not None:
        reply_to.add(parent.created_by_user_id)
    record_event(
        db,
        project.id,
        actor,
        "post.added",
        "post",
        post.id,
        f"Replied in discussion {_label(t)}",
        {
            "thread_id": t.id,
            "thread_number": t.number,
            "thread_title": t.title,
            "parent_post_id": post.parent_post_id,
            "body": data.body[:4000],
            "reply_to_user_ids": sorted(u for u in reply_to if u),
            **synced,
        },
    )
    _index_post(db, t, post)
    return post


def resolve_thread(
    db: Session, project: Project, actor: Actor, t: Thread, resolution: str, status: str
) -> Thread:
    t.status = status
    if resolution.strip():
        t.resolution = resolution
    t.last_activity_at = utcnow()
    record_event(
        db,
        project.id,
        actor,
        f"thread.{status}",
        "thread",
        t.id,
        f"{'Resolved' if status == 'resolved' else 'Closed'} discussion {_label(t)}",
        {"number": t.number, "status": status, "resolution": t.resolution[:4000]},
    )
    _index_thread(db, t)
    return t


def thread_to_decision(
    db: Session, project: Project, actor: Actor, t: Thread, data: ToDecisionIn
) -> Decision:
    if t.resolved_decision_id and db.get(Decision, t.resolved_decision_id) is not None:
        raise HTTPException(409, "This discussion already has a decision")
    first = _first_post(db, t)
    answer = db.scalar(select(Post).where(Post.thread_id == t.id, Post.is_answer.is_(True)))
    context = data.context
    if context is None:
        from cairn.vault import engine as vault_engine

        link = vault_engine.body_link(db, project, "thread", t)
        context = f"From discussion {link}.\n\n{first.body if first else ''}".strip()
    decision_text = data.decision
    if decision_text is None:
        decision_text = t.resolution or (answer.body if answer else "")
    # Module D's service: numbering, decided_on, events, search and [[wikilink]] mentions.
    from cairn.api.decisions import create_decision
    from cairn.schemas.tasks import DecisionIn

    d = create_decision(
        db,
        project,
        actor,
        DecisionIn(
            title=(data.title or t.title).strip(),
            context=context,
            decision=decision_text,
            alternatives=data.alternatives,
            status=data.status,
            decided_on=data.decided_on,
        ),
        extra_payload={"thread_id": t.id, "thread_number": t.number, "source": "thread"},
    )
    add_link(
        db,
        project.id,
        actor,
        ("decision", d.id),
        "relates",
        ("thread", t.id),
        "decided in discussion",
        record=False,
    )
    t.resolved_decision_id = d.id
    t.status = "resolved"
    if not t.resolution.strip():
        from cairn.vault import engine as vault_engine

        t.resolution = (
            decision_text or f"Decided: {vault_engine.body_link(db, project, 'decision', d)}"
        )
    t.last_activity_at = utcnow()
    record_event(
        db,
        project.id,
        actor,
        "thread.resolved",
        "thread",
        t.id,
        f"Turned discussion {_label(t)} into decision D{d.number}",
        {"number": t.number, "status": "resolved", "decision_id": d.id},
    )
    _index_thread(db, t)
    return d


# --------------------------------------------------------------------------- read


def _split(v: str | None) -> list[str]:
    return [x.strip() for x in (v or "").split(",") if x.strip()]


@router.get("", response_model=ThreadListOut)
def list_threads(
    slug: str,
    category: str | None = Query(None, description="comma-separated categories"),
    status: str | None = Query(None, description="comma-separated statuses"),
    pinned: bool | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    author: str | None = Query(None, description="user id, or 'me'"),
    page: PageParams = Depends(page_params),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> ThreadListOut:
    try:
        project = require_project_role(db, slug, actor, "viewer", section="discussions")
    except HTTPException as exc:
        # A guest who sees an item but not the discussions: the item page asks for its
        # discussions; answer with the ones they may see (usually none), not "not shared".
        if exc.status_code != 404 or not (target_type and target_id):
            raise
        return _guest_item_threads(db, slug, actor, target_type, target_id, exc)
    base = select(Thread).where(Thread.project_id == project.id)
    if target_type:
        base = base.where(Thread.target_type == target_type)
        if target_id:
            row = entities.get_entity(db, project.id, target_type, target_id)
            base = base.where(Thread.target_id == (row.id if row is not None else target_id))
    if pinned is not None:
        base = base.where(Thread.pinned.is_(pinned))
    if author:
        uid = actor.user_id if author == "me" else author
        base = base.where(Thread.created_by_user_id == uid)
    if page.q:
        like = f"%{page.q.strip()}%"
        base = base.where(
            Thread.title.ilike(like)
            | Thread.resolution.ilike(like)
            | Thread.id.in_(select(Post.thread_id).where(Post.body.ilike(like)))
        )
    cats, stats = _split(category), _split(status)

    def counts(stmt: Any, col: Any) -> dict[str, int]:
        sub = stmt.subquery()
        return {k: n for k, n in db.execute(select(sub.c[col], func.count()).group_by(sub.c[col]))}

    by_cat = counts(base.where(Thread.status.in_(stats)) if stats else base, "category")
    by_status = counts(base.where(Thread.category.in_(cats)) if cats else base, "status")
    stmt = base
    if cats:
        stmt = stmt.where(Thread.category.in_(cats))
    if stats:
        stmt = stmt.where(Thread.status.in_(stats))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(
        db.scalars(
            stmt.order_by(Thread.pinned.desc(), Thread.last_activity_at.desc(), Thread.id.desc())
            .limit(page.limit)
            .offset(page.offset)
        )
    )
    return ThreadListOut(
        items=threads_out(db, project, rows), total=total, categories=by_cat, statuses=by_status
    )


def _guest_item_threads(
    db: Session, slug: str, actor: Actor, target_type: str, target_id: str, exc: HTTPException
) -> ThreadListOut:
    from cairn.permissions import project_role, section_for_entity, visibility_for

    try:
        section = section_for_entity(target_type)
    except (KeyError, ValueError):
        raise exc from None
    project = require_project_role(db, slug, actor, "viewer", section=section)
    if project_role(db, project, actor) != "guest":
        raise exc
    row = entities.get_entity(db, project.id, target_type, target_id)
    vis = visibility_for(db, project, actor)
    if row is None or not vis.allows(target_type, row.id):
        raise exc
    rows = [
        t
        for t in db.scalars(
            select(Thread)
            .where(
                Thread.project_id == project.id,
                Thread.target_type == target_type,
                Thread.target_id == row.id,
            )
            .order_by(Thread.pinned.desc(), Thread.last_activity_at.desc(), Thread.id.desc())
        )
        if vis.allows("thread", t.id)
    ]
    return ThreadListOut(items=threads_out(db, project, rows), total=len(rows))


@router.get("/{key}", response_model=ThreadDetailOut)
def get_thread(
    slug: str, key: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> ThreadDetailOut:
    project = require_project_role(db, slug, actor, "viewer", section="discussions")
    return thread_detail(db, project, thread_or_404(db, project, key))


# --------------------------------------------------------------------------- write


@router.post("", response_model=ThreadDetailOut, status_code=201)
def create_thread(
    slug: str, body: ThreadIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> ThreadDetailOut:
    project, role = require_participant(db, slug, actor)
    if body.pinned and not _is_editor(role):
        raise HTTPException(403, "Only editors can pin discussions")
    old = existing_by_client_key(db, Thread, project, actor, body.client_key)
    if old is not None:  # a retry with the same client_key: no second discussion
        return thread_detail(db, project, old)
    t = start_thread(db, project, actor, body)
    db.commit()
    return thread_detail(db, project, t)


@router.patch("/{key}", response_model=ThreadDetailOut)
def update_thread(
    slug: str,
    key: str,
    body: ThreadPatch,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> ThreadDetailOut:
    project, role = require_participant(db, slug, actor)
    t = thread_or_404(db, project, key)
    sent = body.model_dump(exclude_unset=True)
    if "pinned" in sent and sent["pinned"] is not None and sent["pinned"] != t.pinned:
        if not _is_editor(role):
            raise HTTPException(403, "Only editors can pin discussions")
    if {"title", "category", "status"} & {k for k, v in sent.items() if v is not None}:
        _may_manage(role, actor, t)
    changes: dict[str, list[Any]] = {}
    for field in ("title", "category", "status", "pinned"):
        value = sent.get(field)
        if value is None:
            continue
        if field == "title":
            value = value.strip()
        if getattr(t, field) != value:
            changes[field] = [getattr(t, field), value]
            setattr(t, field, value)
    if not changes:
        return thread_detail(db, project, t)
    if set(changes) == {"pinned"}:
        kind = "thread.pinned" if t.pinned else "thread.unpinned"
        summary = f"{'Pinned' if t.pinned else 'Unpinned'} discussion {_label(t)}"
    elif set(changes) == {"status"}:
        kind = {"open": "thread.reopened", "closed": "thread.closed"}.get(
            t.status, f"thread.{t.status}"
        )
        summary = f"Marked discussion {_label(t)} as {t.status}"
    else:
        kind, summary = "thread.updated", f"Updated discussion {_label(t)}"
    record_event(
        db,
        project.id,
        actor,
        kind,
        "thread",
        t.id,
        summary,
        {"number": t.number, "changes": {k: v for k, v in changes.items()}},
    )
    _index_thread(db, t)
    db.commit()
    return thread_detail(db, project, t)


@router.delete("/{key}", status_code=204)
def delete_thread(
    slug: str, key: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> None:
    project, role = require_participant(db, slug, actor)
    t = thread_or_404(db, project, key)
    if not (_is_author(actor, t) or role == "owner"):
        raise HTTPException(403, "Only the author or a project owner can delete a discussion")
    post_ids = list(db.scalars(select(Post.id).where(Post.thread_id == t.id)))
    record_event(
        db,
        project.id,
        actor,
        "thread.deleted",
        "thread",
        t.id,
        f"Deleted discussion {_label(t)}",
        {"number": t.number, "title": t.title, "posts": len(post_ids)},
    )
    for pid in post_ids:
        search.remove_entity(db, "post", pid)
        remove_links_of(db, Ref("post", pid))
    search.remove_entity(db, "thread", t.id)
    remove_links_of(db, Ref("thread", t.id))
    db.delete(t)
    db.commit()


@router.post("/{key}/posts", response_model=PostOut, status_code=201)
def create_post(
    slug: str,
    key: str,
    body: PostIn,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> PostOut:
    project, _role = require_participant(db, slug, actor)
    t = thread_or_404(db, project, key)
    post = add_post(db, project, actor, t, body)
    db.commit()
    return PostOut.model_validate(post)


@router.patch("/{key}/posts/{post_id}", response_model=PostOut)
def edit_post(
    slug: str,
    key: str,
    post_id: str,
    body: PostPatch,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> PostOut:
    project, _role = require_participant(db, slug, actor)
    t = thread_or_404(db, project, key)
    p = _post_or_404(db, t, post_id)
    if not _is_author(actor, p):
        raise HTTPException(403, "You can only edit your own posts")
    first = _first_post(db, t)
    is_first = first is not None and first.id == p.id
    if p.body != body.body:
        p.body = body.body
        p.edited_at = utcnow()
        synced = _sync_mentions(db, project, actor, p)
        record_event(
            db,
            project.id,
            actor,
            "post.edited",
            "post",
            p.id,
            f"Edited a post in discussion {_label(t)}",
            {
                "thread_id": t.id,
                "thread_number": t.number,
                "is_first_post": is_first,
                "body": p.body[:4000],
                **synced,
            },
        )
        _index_post(db, t, p)
        if is_first:
            _index_thread(db, t, p.body)
        db.commit()
    out = PostOut.model_validate(p)
    out.is_first = is_first
    return out


@router.delete("/{key}/posts/{post_id}", status_code=204)
def delete_post(
    slug: str,
    key: str,
    post_id: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> None:
    project, role = require_participant(db, slug, actor)
    t = thread_or_404(db, project, key)
    p = _post_or_404(db, t, post_id)
    if not (_is_author(actor, p) or _is_editor(role)):
        raise HTTPException(403, "Only the author or an editor can delete this post")
    first = _first_post(db, t)
    if first is not None and first.id == p.id:
        raise HTTPException(409, "This is the first post. Delete the whole discussion instead.")
    # replies to this post go too (FK cascade); clean their index entries and links
    doomed, frontier = {p.id}, [p.id]
    while frontier:
        kids = list(db.scalars(select(Post.id).where(Post.parent_post_id.in_(frontier))))
        frontier = [k for k in kids if k not in doomed]
        doomed.update(frontier)
    had_answer = bool(
        db.scalar(select(func.count()).where(Post.id.in_(doomed), Post.is_answer.is_(True)))
    )
    record_event(
        db,
        project.id,
        actor,
        "post.deleted",
        "post",
        p.id,
        f"Deleted a post in discussion {_label(t)}",
        {"thread_id": t.id, "thread_number": t.number, "deleted": len(doomed)},
    )
    for pid in doomed:
        search.remove_entity(db, "post", pid)
        remove_links_of(db, Ref("post", pid))
    db.delete(p)  # the database removes the replies (ON DELETE CASCADE)
    if had_answer and t.status == "answered":
        t.status = "open"
    db.commit()


@router.post("/{key}/answer/{post_id}", response_model=ThreadDetailOut)
def mark_answer(
    slug: str,
    key: str,
    post_id: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> ThreadDetailOut:
    project, role = require_participant(db, slug, actor)
    t = thread_or_404(db, project, key)
    _may_manage(role, actor, t)
    p = _post_or_404(db, t, post_id)
    first = _first_post(db, t)
    if first is not None and first.id == p.id:
        raise HTTPException(422, "The question itself cannot be the answer")
    for other in db.scalars(select(Post).where(Post.thread_id == t.id, Post.is_answer.is_(True))):
        other.is_answer = False
    p.is_answer = True
    if t.status == "open":
        t.status = "answered"
    t.last_activity_at = utcnow()
    record_event(
        db,
        project.id,
        actor,
        "thread.answered",
        "thread",
        t.id,
        f"Marked an answer in discussion {_label(t)}",
        {
            "number": t.number,
            "post_id": p.id,
            "reply_to_user_ids": [p.created_by_user_id] if p.created_by_user_id else [],
        },
    )
    db.commit()
    return thread_detail(db, project, t)


@router.delete("/{key}/answer", response_model=ThreadDetailOut)
def unmark_answer(
    slug: str, key: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> ThreadDetailOut:
    project, role = require_participant(db, slug, actor)
    t = thread_or_404(db, project, key)
    _may_manage(role, actor, t)
    changed = False
    for other in db.scalars(select(Post).where(Post.thread_id == t.id, Post.is_answer.is_(True))):
        other.is_answer = False
        changed = True
    if changed:
        if t.status == "answered":
            t.status = "open"
        record_event(
            db,
            project.id,
            actor,
            "thread.unanswered",
            "thread",
            t.id,
            f"Removed the answer mark in discussion {_label(t)}",
            {"number": t.number},
        )
        db.commit()
    return thread_detail(db, project, t)


@router.post("/{key}/resolve", response_model=ThreadDetailOut)
def resolve(
    slug: str,
    key: str,
    body: ResolveIn,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> ThreadDetailOut:
    project, role = require_participant(db, slug, actor)
    t = thread_or_404(db, project, key)
    _may_manage(role, actor, t)
    resolve_thread(db, project, actor, t, body.resolution, body.status)
    db.commit()
    return thread_detail(db, project, t)


@router.post("/{key}/reopen", response_model=ThreadDetailOut)
def reopen(
    slug: str, key: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> ThreadDetailOut:
    project, role = require_participant(db, slug, actor)
    t = thread_or_404(db, project, key)
    _may_manage(role, actor, t)
    if t.status != "open":
        has_answer = db.scalar(
            select(Post.id).where(Post.thread_id == t.id, Post.is_answer.is_(True))
        )
        t.status = "answered" if has_answer else "open"
        t.last_activity_at = utcnow()
        record_event(
            db,
            project.id,
            actor,
            "thread.reopened",
            "thread",
            t.id,
            f"Reopened discussion {_label(t)}",
            {"number": t.number},
        )
        db.commit()
    return thread_detail(db, project, t)


@router.post("/{key}/to-decision", response_model=ToDecisionOut, status_code=201)
def to_decision(
    slug: str,
    key: str,
    body: ToDecisionIn,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> ToDecisionOut:
    project = require_project_role(db, slug, actor, "editor", section="discussions")
    t = thread_or_404(db, project, key)
    d = thread_to_decision(db, project, actor, t, body)
    db.commit()
    info = entities.info_for(db, project.slug, "decision", d)
    return ToDecisionOut(
        thread=thread_out(db, project, t), decision=EntityInfoOut(**info.as_dict())
    )
