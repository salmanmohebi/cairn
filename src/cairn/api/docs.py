"""Module C (docs): docs router. Prefix: /api/projects/{slug}/docs

Routes:
  GET    ""                          list (?q=&kind=&sort=updated|title|created&limit=&offset=)
  POST   ""                          create {title, slug?, kind, body, message?}
  GET    "/{key}"                    one doc (key = id, slug or exact title)
  PUT    "/{key}"                    save {base_version, body?, title?, kind?, message?}
                                     409 + {detail, current, base} when base_version is old
  POST   "/{key}/append"             append Markdown at the end {text, heading?} (no conflict check)
  DELETE "/{key}"                    delete (editor)
  GET    "/{key}/versions"           version history, newest first
  GET    "/{key}/versions/{n}"       one version with its body
  GET    "/{key}/backlinks"          who mentions this doc + the wikilinks in it
  POST   "/{key}/freeze"             D5 {base_version}: live numbers -> plain Markdown tables + date
  GET    "/{key}/check-numbers"      D5: numbers in the text that no run or result backs

Every save keeps a full copy in doc_versions and syncs `mentions` links from wikilinks.
Service functions (create_doc, update_doc, append_to_doc, delete_doc) do not commit; the MCP
server can call them inside `session_scope(write=True)`.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from cairn import search
from cairn.auth import Actor, current_actor
from cairn.db import PageParams, get_db, page_params
from cairn.entities import entity_url, get_entity, info_for, resolve_many
from cairn.events import record_event
from cairn.links import Ref, remove_links_of
from cairn.models.core import Agent, Link, Project, User, actor_dict
from cairn.models.docs import Comment, Doc, DocVersion
from cairn.permissions import require_project_role
from cairn.schemas.core import EntityInfoOut, Page
from cairn.schemas.docs import (
    BacklinkOut,
    BacklinksOut,
    DocAppend,
    DocIn,
    DocListItem,
    DocOut,
    DocUpdate,
    DocVersionDetail,
    DocVersionOut,
    WikiTargetOut,
)
from cairn.wikilinks import WIKILINK_NOTE, parse_wikilinks, resolve_wikilink, sync_mentions

router = APIRouter(tags=["docs"])


# --------------------------------------------------------------------------- helpers


class DocConflictError(Exception):
    """Raised by update_doc when base_version is not the current version."""

    def __init__(self, doc: Doc, base_version: int):
        super().__init__(f"Doc changed: you edited version {base_version}, now {doc.version}")
        self.doc = doc
        self.base_version = base_version


def slugify(text: str, max_len: int = 80) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s[:max_len].strip("-")) or "doc"


def _unique_slug(db: Session, project_id: str, wanted: str, exclude_id: str | None = None) -> str:
    base = slugify(wanted)
    slug, n = base, 1
    while True:
        stmt = select(Doc.id).where(Doc.project_id == project_id, Doc.slug == slug)
        if exclude_id:
            stmt = stmt.where(Doc.id != exclude_id)
        if db.scalar(stmt) is None:
            return slug
        n += 1
        slug = f"{base}-{n}"


def _title_taken(db: Session, project_id: str, title: str, exclude_id: str | None = None) -> bool:
    stmt = select(Doc.id).where(
        Doc.project_id == project_id, func.lower(Doc.title) == title.lower()
    )
    if exclude_id:
        stmt = stmt.where(Doc.id != exclude_id)
    return db.scalar(stmt) is not None


def words(text: str | None) -> int:
    return len((text or "").split())


def excerpt(
    text: str | None,
    n: int = 220,
    db: Session | None = None,
    project_id: str | None = None,
    cache: dict | None = None,
    title: str | None = None,
) -> str:
    """Plain-text start of a doc for lists and cards (PLAN B4): wikilinks become their label or
    the title of the item they point to (when `db` is given), Markdown marks are removed. With
    `title`, a first "# heading" that only repeats the title is left out."""
    from cairn.wikilinks import to_plain_text

    if title and text:
        first = _FIRST_HEADING.match(text)
        if first and _norm_title(first.group(1)) == _norm_title(title):
            text = text[first.end() :]
    return to_plain_text(text, db, project_id, limit=n, cache=cache)


_FIRST_HEADING = re.compile(r"\s*#\s+(.+?)[ \t]*(?:\n|$)")


def _norm_title(t: str) -> str:
    return " ".join(re.sub(r"[*_`#]", "", t).split()).lower()


def actors_by_ids(
    db: Session, pairs: list[tuple[str | None, str | None]]
) -> dict[tuple[str | None, str | None], dict[str, Any]]:
    """{(user_id, agent_id): actor dict} with two queries."""
    uids = {u for u, _ in pairs if u}
    aids = {a for _, a in pairs if a}
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(uids)))} if uids else {}
    agents = {a.id: a for a in db.scalars(select(Agent).where(Agent.id.in_(aids)))} if aids else {}
    return {
        (u, a): actor_dict(users.get(u) if u else None, agents.get(a) if a else None)
        for u, a in pairs
    }


def _open_comment_counts(db: Session, target_type: str, ids: list[str]) -> dict[str, int]:
    if not ids:
        return {}
    rows = db.execute(
        select(Comment.target_id, func.count())
        .where(
            Comment.target_type == target_type,
            Comment.target_id.in_(ids),
            Comment.parent_id.is_(None),
            Comment.resolved.is_(False),
        )
        .group_by(Comment.target_id)
    )
    return {tid: n for tid, n in rows}


def _editors(db: Session, docs: list[Doc]) -> dict[str, dict[str, Any]]:
    if not docs:
        return {}
    conds = [(d.id, d.version) for d in docs]
    rows = list(db.scalars(select(DocVersion).where(DocVersion.doc_id.in_([c[0] for c in conds]))))
    current = {d.id: d.version for d in docs}
    latest = {r.doc_id: r for r in rows if current.get(r.doc_id) == r.version}
    actors = actors_by_ids(db, [(r.author_user_id, r.author_agent_id) for r in latest.values()])
    return {doc_id: actors[(r.author_user_id, r.author_agent_id)] for doc_id, r in latest.items()}


def doc_items(db: Session, project: Project, docs: list[Doc], full: bool = False) -> list[Any]:
    counts = _open_comment_counts(db, "doc", [d.id for d in docs])
    editors = _editors(db, docs)
    titles: dict = {}  # wikilink titles, looked up once per request
    out: list[Any] = []
    for d in docs:
        data = {
            "id": d.id,
            "project_id": d.project_id,
            "created_at": d.created_at,
            "updated_at": d.updated_at,
            "created_by": d.created_by,
            "title": d.title,
            "slug": d.slug,
            "kind": d.kind,
            "version": d.version,
            "excerpt": excerpt(d.body, db=db, project_id=project.id, cache=titles, title=d.title),
            "words": words(d.body),
            "open_comments": counts.get(d.id, 0),
            "last_edited_by": editors.get(d.id),
        }
        if full:
            out.append(DocOut(**data, body=d.body, url=entity_url(db, project.slug, "doc", d)))
        else:
            out.append(DocListItem(**data))
    return out


def doc_out(db: Session, project: Project, doc: Doc) -> DocOut:
    return doc_items(db, project, [doc], full=True)[0]


def version_out(db: Session, rows: list[DocVersion], with_body: bool = False) -> list[Any]:
    actors = actors_by_ids(db, [(r.author_user_id, r.author_agent_id) for r in rows])
    cls = DocVersionDetail if with_body else DocVersionOut
    out = []
    for r in rows:
        data = {
            "id": r.id,
            "doc_id": r.doc_id,
            "version": r.version,
            "title": r.title,
            "kind": r.kind,
            "message": r.message,
            "created_at": r.created_at,
            "author": actors[(r.author_user_id, r.author_agent_id)],
            "words": words(r.body),
        }
        if with_body:
            data["body"] = r.body
        out.append(cls(**data))
    return out


def get_doc_or_404(db: Session, project: Project, key: str) -> Doc:
    row = get_entity(db, project.id, "doc", key)
    if row is None:
        raise HTTPException(404, "Doc not found")
    return row


def _add_version(db: Session, doc: Doc, actor: Actor | None, message: str) -> DocVersion:
    v = DocVersion(
        doc_id=doc.id,
        version=doc.version,
        title=doc.title,
        body=doc.body,
        kind=doc.kind,
        message=message or "",
        author_user_id=actor.user_id if actor else None,
        author_agent_id=actor.agent_id if actor else None,
    )
    db.add(v)
    return v


# --------------------------------------------------------------------------- services


def create_doc(
    db: Session,
    project: Project,
    actor: Actor | None,
    *,
    title: str,
    body: str = "",
    kind: str = "note",
    slug: str | None = None,
    message: str = "",
    event_payload: dict | None = None,
) -> Doc:
    """Create a doc with version 1. Raises HTTPException(409) if the title is taken.

    `event_payload` adds keys to the `doc.created` event (the handover passes
    `{"handover": True}`, so followers get only the one `member.handed_over` item)."""
    if _title_taken(db, project.id, title):
        raise HTTPException(409, f'A doc called "{title}" already exists in this project')
    doc = Doc(
        project_id=project.id,
        title=title,
        slug=_unique_slug(db, project.id, slug or title),
        body=body or "",
        kind=kind,
        version=1,
        **(actor.creator_fields() if actor else {}),
    )
    db.add(doc)
    db.flush()
    _add_version(db, doc, actor, message or "Created")
    synced = sync_mentions(db, project.id, actor, Ref("doc", doc.id), doc.body)
    record_event(
        db,
        project.id,
        actor,
        "doc.created",
        "doc",
        doc.id,
        f'Created doc "{doc.title}"',
        {
            "title": doc.title,
            "kind": doc.kind,
            "version": 1,
            **synced.as_payload(),
            **(event_payload or {}),
        },
    )
    search.index_entity(db, project.id, "doc", doc.id, doc.title, doc.body)
    return doc


def update_doc(
    db: Session,
    project: Project,
    actor: Actor | None,
    doc: Doc,
    *,
    base_version: int,
    body: str | None = None,
    title: str | None = None,
    kind: str | None = None,
    message: str = "",
) -> Doc:
    """Save a new version. Raises DocConflictError when base_version is not current.

    A save that changes nothing returns the doc as it is (no new version, no event).
    """
    if base_version != doc.version:
        raise DocConflictError(doc, base_version)
    new_title = title if title is not None else doc.title
    new_body = body if body is not None else doc.body
    new_kind = kind if kind is not None else doc.kind
    if new_title == doc.title and new_body == doc.body and new_kind == doc.kind:
        return doc
    if new_title != doc.title and _title_taken(db, project.id, new_title, doc.id):
        raise HTTPException(409, f'A doc called "{new_title}" already exists in this project')
    old_title = doc.title
    doc.title, doc.body, doc.kind = new_title, new_body, new_kind
    doc.version = doc.version + 1
    db.flush()
    _add_version(db, doc, actor, message)
    synced = sync_mentions(db, project.id, actor, Ref("doc", doc.id), doc.body)
    payload: dict[str, Any] = {
        "title": doc.title,
        "version": doc.version,
        "base_version": base_version,
        "words": words(doc.body),
        **synced.as_payload(),
    }
    if message:
        payload["message"] = message
    if old_title != doc.title:
        payload["old_title"] = old_title
    summary = (
        f'Renamed doc "{old_title}" to "{doc.title}"'
        if old_title != doc.title
        else f'Edited doc "{doc.title}" (v{doc.version})'
    )
    record_event(db, project.id, actor, "doc.edited", "doc", doc.id, summary, payload)
    search.index_entity(db, project.id, "doc", doc.id, doc.title, doc.body)
    return doc


def append_to_doc(
    db: Session,
    project: Project,
    actor: Actor | None,
    doc: Doc,
    text: str,
    *,
    heading: str | None = None,
    message: str = "",
) -> Doc:
    """Add Markdown at the end of a doc as a new version (for agents and quick notes)."""
    parts = [doc.body.rstrip()] if doc.body.strip() else []
    if heading:
        parts.append(f"## {heading.strip()}")
    parts.append(text.strip())
    return update_doc(
        db,
        project,
        actor,
        doc,
        base_version=doc.version,
        body="\n\n".join(parts) + "\n",
        message=message or "Appended text",
    )


def delete_doc(db: Session, project: Project, actor: Actor | None, doc: Doc) -> None:
    """Delete a doc with its versions, its comments and its links."""
    comment_ids = list(
        db.scalars(
            select(Comment.id).where(Comment.target_type == "doc", Comment.target_id == doc.id)
        )
    )
    for cid in comment_ids:
        search.remove_entity(db, "comment", cid)
        remove_links_of(db, ("comment", cid))
    record_event(
        db,
        project.id,
        actor,
        "doc.deleted",
        "doc",
        doc.id,
        f'Deleted doc "{doc.title}"',
        {"title": doc.title, "version": doc.version, "comments_deleted": len(comment_ids)},
    )
    if comment_ids:
        db.execute(
            delete(Comment)
            .where(Comment.id.in_(comment_ids))
            .execution_options(synchronize_session=False)
        )
    remove_links_of(db, ("doc", doc.id))
    search.remove_entity(db, "doc", doc.id)
    db.delete(doc)
    db.flush()


# --------------------------------------------------------------------------- routes


@router.get("", response_model=Page[DocListItem])
def list_docs(
    slug: str,
    kind: str | None = None,
    sort: Literal["updated", "title", "created"] = "updated",
    page: PageParams = Depends(page_params),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    project = require_project_role(db, slug, actor, "viewer", section="docs")
    stmt = select(Doc).where(Doc.project_id == project.id)
    if kind:
        stmt = stmt.where(Doc.kind == kind)
    if page.q:
        like = f"%{page.q.strip()}%"
        stmt = stmt.where(Doc.title.ilike(like) | Doc.body.ilike(like))
    order = {
        "updated": (Doc.updated_at.desc(), Doc.id.desc()),
        "title": (func.lower(Doc.title), Doc.id),
        "created": (Doc.created_at.desc(), Doc.id.desc()),
    }[sort]
    stmt = stmt.order_by(*order)
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = list(db.scalars(stmt.limit(page.limit).offset(page.offset)))
    return {"items": doc_items(db, project, rows), "total": total}


@router.post("", response_model=DocOut, status_code=201)
def create_doc_route(
    slug: str,
    body: DocIn,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> DocOut:
    project = require_project_role(db, slug, actor, "editor", section="docs")
    doc = create_doc(
        db,
        project,
        actor,
        title=body.title,
        body=body.body,
        kind=body.kind,
        slug=body.slug,
        message=body.message,
    )
    db.commit()
    return doc_out(db, project, doc)


@router.get("/{key}", response_model=DocOut)
def get_doc(
    slug: str, key: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> DocOut:
    project = require_project_role(db, slug, actor, "viewer", section="docs")
    return doc_out(db, project, get_doc_or_404(db, project, key))


@router.put(
    "/{key}",
    response_model=DocOut,
    responses={409: {"description": "Conflict: {detail, current, base}"}},
)
def save_doc(
    slug: str,
    key: str,
    body: DocUpdate,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> Any:
    project = require_project_role(db, slug, actor, "editor", section="docs")
    doc = get_doc_or_404(db, project, key)
    try:
        update_doc(
            db,
            project,
            actor,
            doc,
            base_version=body.base_version,
            body=body.body,
            title=body.title,
            kind=body.kind,
            message=body.message,
        )
    except DocConflictError:
        db.rollback()
        doc = get_doc_or_404(db, project, key)
        base = db.scalar(
            select(DocVersion).where(
                DocVersion.doc_id == doc.id, DocVersion.version == body.base_version
            )
        )
        content = {
            "detail": (
                f"Someone else saved this doc while you were editing "
                f"(you started from version {body.base_version}, now it is version "
                f"{doc.version}). Compare the changes and save again."
            ),
            "current": doc_out(db, project, doc).model_dump(mode="json"),
            "base": version_out(db, [base], with_body=True)[0].model_dump(mode="json")
            if base
            else None,
        }
        return JSONResponse(status_code=409, content=content)
    db.commit()
    return doc_out(db, project, doc)


@router.post("/{key}/append", response_model=DocOut)
def append_doc(
    slug: str,
    key: str,
    body: DocAppend,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> DocOut:
    project = require_project_role(db, slug, actor, "editor", section="docs")
    doc = get_doc_or_404(db, project, key)
    append_to_doc(db, project, actor, doc, body.text, heading=body.heading, message=body.message)
    db.commit()
    return doc_out(db, project, doc)


@router.delete("/{key}", status_code=204)
def delete_doc_route(
    slug: str, key: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> None:
    project = require_project_role(db, slug, actor, "editor", section="docs")
    doc = get_doc_or_404(db, project, key)
    delete_doc(db, project, actor, doc)
    db.commit()


class FreezeIn(BaseModel):
    base_version: int = Field(ge=1)


class FreezeOut(BaseModel):
    doc: DocOut
    frozen: int  # live parts replaced with plain Markdown


class NumberOut(BaseModel):
    value: str
    line: int
    text: str


class NumberCheckOut(BaseModel):
    live: bool  # the doc has live numbers (cards, values, run tables)
    numbers: list[NumberOut]  # numbers in the text that no run or result backs


def freeze_doc(
    db: Session, project: Project, actor: Actor | None, doc: Doc, base_version: int
) -> int:
    """D5 "Freeze numbers": live parts -> plain Markdown tables with a date (a new version;
    History has the live one). Returns how many parts were replaced (0: nothing saved)."""
    from cairn.api.live_numbers import freeze_text

    body, n = freeze_text(db, project, doc.body or "")
    if n:
        update_doc(
            db,
            project,
            actor,
            doc,
            base_version=base_version,
            body=body,
            message=f"Froze {n} live number{'s' if n != 1 else ''}",
        )
    return n


@router.post(
    "/{key}/freeze",
    response_model=FreezeOut,
    responses={409: {"description": "The doc changed since base_version"}},
)
def freeze_doc_route(
    slug: str,
    key: str,
    body: FreezeIn,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> FreezeOut:
    """D5: replace the live numbers of a doc with plain Markdown tables and the date."""
    project = require_project_role(db, slug, actor, "editor", section="docs")
    doc = get_doc_or_404(db, project, key)
    try:
        n = freeze_doc(db, project, actor, doc, body.base_version)
    except DocConflictError:
        db.rollback()
        raise HTTPException(
            409, "Someone saved this doc meanwhile. Reload and try again."
        ) from None
    db.commit()
    return FreezeOut(doc=doc_out(db, project, doc), frozen=n)


@router.get("/{key}/check-numbers", response_model=NumberCheckOut)
def check_numbers(
    slug: str, key: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> NumberCheckOut:
    """D5 "Check this doc": numbers in the text that are not linked to a run or result."""
    from cairn.api.live_numbers import has_live_parts, unlinked_numbers

    project = require_project_role(db, slug, actor, "viewer", section="docs")
    doc = get_doc_or_404(db, project, key)
    return NumberCheckOut(
        live=has_live_parts(doc.body or ""),
        numbers=[NumberOut(**n) for n in unlinked_numbers(doc.body or "")],
    )


@router.get("/{key}/versions", response_model=Page[DocVersionOut])
def list_versions(
    slug: str,
    key: str,
    page: PageParams = Depends(page_params),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    project = require_project_role(db, slug, actor, "viewer", section="docs")
    doc = get_doc_or_404(db, project, key)
    stmt = select(DocVersion).where(DocVersion.doc_id == doc.id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(
        db.scalars(stmt.order_by(DocVersion.version.desc()).limit(page.limit).offset(page.offset))
    )
    return {"items": version_out(db, rows), "total": total}


@router.get("/{key}/versions/{version}", response_model=DocVersionDetail)
def get_version(
    slug: str,
    key: str,
    version: int,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> DocVersionDetail:
    project = require_project_role(db, slug, actor, "viewer", section="docs")
    doc = get_doc_or_404(db, project, key)
    row = db.scalar(
        select(DocVersion).where(DocVersion.doc_id == doc.id, DocVersion.version == version)
    )
    if row is None:
        raise HTTPException(404, "Version not found")
    return version_out(db, [row], with_body=True)[0]


@router.get("/{key}/backlinks", response_model=BacklinksOut)
def backlinks(
    slug: str,
    key: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> BacklinksOut:
    project = require_project_role(db, slug, actor, "viewer", section="docs")
    doc = get_doc_or_404(db, project, key)
    incoming = list(
        db.scalars(
            select(Link)
            .where(Link.dst_type == "doc", Link.dst_id == doc.id, Link.rel == "mentions")
            .order_by(Link.created_at.desc())
        )
    )
    infos = resolve_many(db, project, [(link.src_type, link.src_id) for link in incoming])
    back: list[BacklinkOut] = []
    for link in incoming:
        info = infos.get((link.src_type, link.src_id))
        if info is None:
            continue
        back.append(BacklinkOut(**info.as_dict(), link_id=link.id, auto=link.note == WIKILINK_NOTE))
    outgoing: list[WikiTargetOut] = []
    for w in parse_wikilinks(doc.body):
        hit = resolve_wikilink(db, project.id, w)
        resolved = (
            EntityInfoOut(**info_for(db, project.slug, hit[0], hit[1]).as_dict()) if hit else None
        )
        outgoing.append(
            WikiTargetOut(
                raw=w.raw, type=w.target_type, key=w.key, label=w.label, resolved=resolved
            )
        )
    return BacklinksOut(backlinks=back, outgoing=outgoing)


__all__ = [
    "DocConflictError",
    "freeze_doc",
    "append_to_doc",
    "create_doc",
    "delete_doc",
    "doc_out",
    "get_doc_or_404",
    "router",
    "slugify",
    "update_doc",
]
