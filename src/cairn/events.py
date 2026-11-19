"""The project log. `record_event` is the ONLY way to append to it.

Each project has its own hash chain: hash = sha256(prev_hash + canonical_json(event fields)).
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn.auth import Actor
from cairn.db import lock_project, utcnow
from cairn.models.core import Event
from cairn.secrets import scrub

log = logging.getLogger(__name__)


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _iso(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _event_body(e: Event) -> dict[str, Any]:
    return {
        "project_id": e.project_id,
        "seq": e.seq,
        "ts": _iso(e.ts),
        "actor_user_id": e.actor_user_id,
        "actor_agent_id": e.actor_agent_id,
        "kind": e.kind,
        "entity_type": e.entity_type,
        "entity_id": e.entity_id,
        "stage": e.stage,
        "summary": e.summary,
        "payload": e.payload or {},
    }


def compute_hash(prev_hash: str, e: Event) -> str:
    return hashlib.sha256((prev_hash + canonical_json(_event_body(e))).encode()).hexdigest()


def record_event(
    db: Session,
    project_id: str,
    actor: Actor | None,
    kind: str,
    entity_type: str,
    entity_id: str,
    summary: str,
    payload: dict[str, Any] | None = None,
    *,
    stage: str | None = None,
) -> Event:
    """Append an event to the project's log (flushes, does not commit).

    kind is "<entity>.<verb>", e.g. "dataset.created", "issue.resolved", "task.moved".
    summary is one short human sentence, e.g. 'Created dataset "ERA5 hourly"'.
    stage defaults to payload["stage"] when present.
    """
    # the event log goes to .cairn/events.jsonl and git: never a token someone pasted
    payload = scrub(dict(payload or {}))
    summary = scrub(summary)
    if stage is None and isinstance(payload.get("stage"), str):
        stage = payload["stage"]
    lock_project(db, project_id)  # no two writers compute the same seq (Postgres)
    last = db.scalar(
        select(Event).where(Event.project_id == project_id).order_by(Event.seq.desc()).limit(1)
    )
    prev_hash = last.hash if last else ""
    ev = Event(
        project_id=project_id,
        seq=(last.seq + 1) if last else 1,
        ts=utcnow(),
        actor_user_id=actor.user_id if actor else None,
        actor_agent_id=actor.agent_id if actor else None,
        kind=kind,
        entity_type=entity_type,
        entity_id=entity_id,
        stage=stage,
        summary=summary,
        payload=json.loads(canonical_json(payload)),
        prev_hash=prev_hash,
    )
    ev.hash = compute_hash(prev_hash, ev)
    db.add(ev)
    db.flush()
    _notify(db, ev)
    return ev


def _notify(db: Session, ev: Event) -> None:
    """Fan out notifications (module J, cairn.notify). A failure there never breaks the write."""
    from cairn import notify

    try:
        with db.begin_nested():
            notify.on_event(db, ev)
    except Exception:  # noqa: BLE001
        log.exception("notify.on_event failed for event %s (%s)", ev.id, ev.kind)


def verify_chain(db: Session, project_id: str) -> dict[str, Any]:
    """Check a project's hash chain. Returns {"ok": bool, "count": n, "broken_at": seq | None}."""
    prev = ""
    count = 0
    for ev in db.scalars(select(Event).where(Event.project_id == project_id).order_by(Event.seq)):
        count += 1
        if ev.prev_hash != prev or compute_hash(prev, ev) != ev.hash:
            return {"ok": False, "count": count, "broken_at": ev.seq}
        prev = ev.hash
    return {"ok": True, "count": count, "broken_at": None}
