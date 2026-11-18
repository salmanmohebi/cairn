"""Module N: presence: who views or edits a document now (SPEC-V2 N).

Prefix: /api/projects/{slug}/presence

Routes:
  POST   ""  {target, editing, client_id}   heartbeat: "I am here" (send every ~10 s);
                                            returns everyone on the same target now
  GET    ""?target=                         who is here now (anyone who may read the target)
  DELETE ""?target=&client_id=              "I left" (closing the page; the TTL also cleans up)

`target` is a ref: "doc:<id>", "meeting:<id>", "idea:<id>", "project:<id>" (Start here) or
"file:<path>" (a Markdown file of the project folder).

Presence is instance state kept **in memory only** (one process): entries expire 20 s after the
last heartbeat. Nothing is written to the database or the project folder, so heartbeats do not
take the write gate: this router uses a read-only session and resolves the actor itself (a
token's last_used_at is not touched). Only logged-in people (and agents) are shown; anonymous
visitors of public projects can read the list but are not listed.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from cairn import db as cairn_db
from cairn import entities
from cairn.auth import (
    ANONYMOUS_SCOPES,
    FULL_SCOPES,
    SESSION_COOKIE,
    Actor,
    actor_for_token,
    bearer_from_header,
    user_for_session,
)
from cairn.enums import ENTITY_TYPES, ROLE_RANK
from cairn.models.core import Project
from cairn.permissions import project_role, require_project_role, section_for_entity
from cairn.schemas.core import ActorOut

router = APIRouter(tags=["docs"])

TTL_SECONDS = 20.0
MAX_PER_TARGET = 50


# --------------------------------------------------------------------------- store


@dataclass
class _Entry:
    client_id: str
    user_id: str
    user_name: str
    agent_id: str | None
    agent_name: str | None
    agent_kind: str | None
    editing: bool
    since: float
    seen: float = field(default_factory=time.time)


class PresenceStore:
    """{(project_id, target): {client_key: _Entry}} with a lock; expired entries are dropped
    whenever the store is read or written."""

    def __init__(self, ttl: float = TTL_SECONDS) -> None:
        self.ttl = ttl
        self._lock = threading.Lock()
        self._data: dict[tuple[str, str], dict[str, _Entry]] = {}

    def _prune(self, now: float) -> None:
        for key in list(self._data):
            room = self._data[key]
            for ck in [k for k, e in room.items() if now - e.seen > self.ttl]:
                del room[ck]
            if not room:
                del self._data[key]

    def beat(self, project_id: str, target: str, entry: _Entry) -> list[_Entry]:
        now = time.time()
        with self._lock:
            self._prune(now)
            room = self._data.setdefault((project_id, target), {})
            key = f"{entry.user_id}:{entry.agent_id or ''}:{entry.client_id}"
            old = room.get(key)
            if old is not None:
                entry.since = old.since
            elif len(room) >= MAX_PER_TARGET:
                oldest = min(room, key=lambda k: room[k].seen)
                del room[oldest]
            entry.seen = now
            room[key] = entry
            return list(room.values())

    def leave(self, project_id: str, target: str, user_id: str, agent_id: str | None, cid: str):
        with self._lock:
            room = self._data.get((project_id, target))
            if room:
                room.pop(f"{user_id}:{agent_id or ''}:{cid}", None)
                if not room:
                    self._data.pop((project_id, target), None)

    def here(self, project_id: str, target: str) -> list[_Entry]:
        with self._lock:
            self._prune(time.time())
            return list(self._data.get((project_id, target), {}).values())

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


STORE = PresenceStore()


# --------------------------------------------------------------------------- schemas


class PresenceIn(BaseModel):
    target: str = Field(min_length=3, max_length=1100)
    editing: bool = False
    # one id per open page (browser tab), so two tabs of one person are two entries
    client_id: str = Field("default", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class PresenceViewer(BaseModel):
    actor: ActorOut
    editing: bool
    since: float  # unix seconds
    last_seen: float
    me: bool = False


class PresenceOut(BaseModel):
    target: str
    viewers: list[PresenceViewer]  # one per person (and agent); editing wins over viewing
    ttl_seconds: float = TTL_SECONDS


# --------------------------------------------------------------------------- dependencies


def read_db() -> Iterator[Session]:
    """A plain read session (no write gate, no BEGIN IMMEDIATE) for heartbeats."""
    session = cairn_db.SessionLocal()
    try:
        yield session
    finally:
        session.close()


def presence_actor(request: Request, db: Session = Depends(read_db)) -> Actor:
    """Like auth.current_actor, but never writes (token last_used_at is not touched)."""
    raw = bearer_from_header(request.headers.get("authorization"))
    if raw is not None:
        actor = actor_for_token(db, raw, touch=None)
        if actor is None:
            raise HTTPException(401, "Invalid or revoked API token")
        return actor
    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie:
        user = user_for_session(db, cookie)
        if user is not None:
            return Actor(user=user, agent=None, scopes=FULL_SCOPES)
    return Actor(user=None, agent=None, scopes=ANONYMOUS_SCOPES)


def _check_target(db: Session, slug: str, actor: Actor, target: str) -> tuple[Project, str]:
    """(project, normalized target "type:<id>") if the actor may read the target."""
    ttype, sep, key = target.partition(":")
    ttype, key = ttype.strip(), key.strip()
    if not sep or not key or ttype not in ENTITY_TYPES:
        raise HTTPException(422, "Give the target as 'type:key', for example 'doc:<id>'")
    project = require_project_role(db, slug, actor, "viewer", section=section_for_entity(ttype))
    row = entities.get_entity(db, project.id, ttype, key)
    if row is None:
        raise HTTPException(404, "Not found in this project")
    # files are kept by path (their row id may change when the folder is re-read)
    norm = f"file:{row.path}" if ttype == "file" else f"{ttype}:{row.id}"
    return project, norm


def _may_edit(db: Session, project: Project, actor: Actor) -> bool:
    role = project_role(db, project, actor)
    return actor.can_write and role is not None and ROLE_RANK.get(role, 0) >= ROLE_RANK["editor"]


def _out(target: str, rows: list[_Entry], actor: Actor) -> PresenceOut:
    people: dict[tuple[str, str | None], PresenceViewer] = {}
    for e in sorted(rows, key=lambda e: e.since):
        k = (e.user_id, e.agent_id)
        me = e.user_id == actor.user_id and e.agent_id == actor.agent_id
        actor_out = ActorOut.model_validate(
            {
                "user": {"id": e.user_id, "name": e.user_name},
                "agent": (
                    {"id": e.agent_id, "name": e.agent_name, "kind": e.agent_kind}
                    if e.agent_id
                    else None
                ),
            }
        )
        cur = people.get(k)
        if cur is None:
            people[k] = PresenceViewer(
                actor=actor_out, editing=e.editing, since=e.since, last_seen=e.seen, me=me
            )
        else:
            cur.editing = cur.editing or e.editing
            cur.last_seen = max(cur.last_seen, e.seen)
    return PresenceOut(target=target, viewers=list(people.values()))


# --------------------------------------------------------------------------- routes


@router.post("", response_model=PresenceOut)
def heartbeat(
    slug: str,
    body: PresenceIn,
    actor: Actor = Depends(presence_actor),
    db: Session = Depends(read_db),
) -> PresenceOut:
    project, target = _check_target(db, slug, actor, body.target)
    if actor.is_anonymous:
        return _out(target, STORE.here(project.id, target), actor)
    user = actor.user
    agent = actor.agent
    assert user is not None
    entry = _Entry(
        client_id=body.client_id,
        user_id=user.id,
        user_name=user.name,
        agent_id=agent.id if agent else None,
        agent_name=agent.name if agent else None,
        agent_kind=agent.kind if agent else None,
        # editing needs the right to write; a viewer's "editing" flag is ignored
        editing=body.editing and _may_edit(db, project, actor),
        since=time.time(),
    )
    return _out(target, STORE.beat(project.id, target, entry), actor)


@router.get("", response_model=PresenceOut)
def who_is_here(
    slug: str,
    target: str = Query(..., min_length=3, max_length=1100),
    actor: Actor = Depends(presence_actor),
    db: Session = Depends(read_db),
) -> PresenceOut:
    project, norm = _check_target(db, slug, actor, target)
    return _out(norm, STORE.here(project.id, norm), actor)


@router.delete("", status_code=204)
def leave(
    slug: str,
    target: str = Query(..., min_length=3, max_length=1100),
    client_id: str = Query("default", max_length=64),
    actor: Actor = Depends(presence_actor),
    db: Session = Depends(read_db),
) -> None:
    project, norm = _check_target(db, slug, actor, target)
    if actor.user_id:
        STORE.leave(project.id, norm, actor.user_id, actor.agent_id, client_id)


def snapshot(project_id: str, target: str) -> list[dict[str, Any]]:
    """For other modules/tests: the raw entries of one target (no permission check)."""
    return [e.__dict__.copy() for e in STORE.here(project_id, target)]
