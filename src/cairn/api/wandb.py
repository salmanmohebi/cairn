"""Module O4: Weights & Biases link (SPEC-V2 O). Prefix: /api

Routes:
  GET    /me/wandb                                  {connected, login, entity, last4, checked_at}
                                                    (connected is false when the saved key
                                                    cannot be decrypted; error says why)
  PUT    /me/wandb                                  {api_key}: test with W&B, then store encrypted
  POST   /me/wandb/test                             check the stored key again
  DELETE /me/wandb                                  forget the key
  GET    /projects/{slug}/runs/{run_id}/wandb       is the run linked to W&B (tracker_url)? last fetch
  POST   /projects/{slug}/runs/{run_id}/wandb/fetch pull summary metrics + config into the run
  POST   /projects/{slug}/wandb/import              create/update runs from a W&B project
                                                    {target: "<entity>/<project>", group?, dry_run?}

The key is never returned by any API (only the last 4 characters). Cairn only reads from W&B.
W&B calls are made with the acting user's key (an agent uses the key of its person), outside the
write lock (db.released_write_lock). Imports are idempotent: a W&B run is matched to a Cairn run
by its W&B URL (tracker_url).
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn import entities, search
from cairn.auth import Actor, current_actor
from cairn.db import get_db, released_write_lock, utcnow
from cairn.events import record_event
from cairn.models.core import Event, Project, User
from cairn.models.github import UserSecret
from cairn.models.log import Run
from cairn.permissions import require_project_role
from cairn.secrets import SecretError, decrypt, encrypt, last4
from cairn.wandb_client import (
    WandbClient,
    WandbError,
    WandbRun,
    parse_run_url,
    parse_target,
    run_url,
)

router = APIRouter(tags=["wandb"])

KIND = "wandb"
FINAL_STATUSES = ("done", "failed", "discarded")


# --------------------------------------------------------------------------- schemas


class KeyIn(BaseModel):
    api_key: str = Field(min_length=8, max_length=200)


class KeyOut(BaseModel):
    connected: bool
    login: str = ""
    entity: str = ""
    last4: str = ""
    checked_at: str | None = None
    error: str = ""


class RunLinkOut(BaseModel):
    linked: bool
    entity: str = ""
    project: str = ""
    run_id: str = ""
    url: str = ""
    has_key: bool = False
    last_fetched_at: datetime | None = None
    last_fetched_by: str = ""
    metrics_count: int = 0
    config_count: int = 0


class FetchOut(RunLinkOut):
    metrics_changed: list[str] = []
    config_changed: list[str] = []


class ImportIn(BaseModel):
    target: str = Field(min_length=3, max_length=300)  # "<entity>/<project>" or its URL
    group: str | None = Field(None, max_length=200)
    dry_run: bool = False
    # used once and never stored (the CLI may send WANDB_API_KEY); else the stored key is used
    api_key: str | None = Field(None, max_length=200)


class ImportItem(BaseModel):
    action: str  # created | updated | skipped
    type: str = "run"
    title: str
    id: str | None = None
    url: str | None = None
    wandb_url: str = ""


class ImportOut(BaseModel):
    dry_run: bool
    created: int
    updated: int
    skipped: int
    items: list[ImportItem]
    warnings: list[str]


# --------------------------------------------------------------------------- keys


def _secret(db: Session, user_id: str) -> UserSecret | None:
    return db.scalar(
        select(UserSecret).where(UserSecret.user_id == user_id, UserSecret.kind == KIND)
    )


def stored_key(db: Session, user: User | None) -> str | None:
    """The user's W&B API key (decrypted), or None."""
    if user is None:
        return None
    row = _secret(db, user.id)
    if row is None:
        return None
    try:
        return decrypt(row.ciphertext)
    except SecretError:
        return None


UNREADABLE = (
    "The saved key cannot be read any more (the server's secret key changed, for example "
    "after a restore). Please enter it again."
)


def readable(row: UserSecret) -> bool:
    """The stored secret can be decrypted with the server's key (cheap, local)."""
    try:
        decrypt(row.ciphertext)
    except SecretError:
        return False
    return True


def _key_out(row: UserSecret | None, error: str = "") -> KeyOut:
    if row is None:
        return KeyOut(connected=False, error=error)
    meta = row.meta or {}
    # a key the server cannot decrypt (new CAIRN_SECRET_KEY after a restore) is not a connection:
    # nothing can use it (run fetch, import), so `connected` is false and the error says why
    ok = readable(row)
    if not ok:
        error = UNREADABLE
    return KeyOut(
        connected=ok,
        login=str(meta.get("login") or ""),
        entity=str(meta.get("entity") or ""),
        last4=str(meta.get("last4") or ""),
        checked_at=meta.get("checked_at"),
        error=error or str(meta.get("error") or ""),
    )


def _account_actor(actor: Actor) -> User:
    if actor.user is None:
        raise HTTPException(401, "Please log in first")
    if actor.agent is not None:
        raise HTTPException(403, "Agents cannot change the account")
    if not actor.can_write:
        raise HTTPException(403, "This token is read-only")
    return actor.user


@router.get("/me/wandb", response_model=KeyOut)
def get_key(actor: Actor = Depends(current_actor), db: Session = Depends(get_db)) -> KeyOut:
    if actor.user is None:
        raise HTTPException(401, "Please log in first")
    return _key_out(_secret(db, actor.user.id))


def _check_key(db: Session, api_key: str) -> dict[str, str]:
    with released_write_lock(db):
        try:
            with WandbClient(api_key) as client:
                return client.viewer()
        except WandbError as e:
            # 422: W&B said the key is wrong; 502: W&B cannot be reached (not the user's fault)
            raise HTTPException(_error_status(e), e.message) from None


@router.put("/me/wandb", response_model=KeyOut)
def put_key(
    data: KeyIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> KeyOut:
    user_id = _account_actor(actor).id
    key = data.api_key.strip()
    who = _check_key(db, key)
    row = _secret(db, user_id)
    meta = {
        "login": who["username"],
        "entity": who["entity"],
        "last4": last4(key),
        "checked_at": utcnow().isoformat(timespec="seconds"),
    }
    if row is None:
        row = UserSecret(user_id=user_id, kind=KIND, ciphertext=encrypt(key), meta=meta)
        db.add(row)
    else:
        row.ciphertext = encrypt(key)
        row.meta = meta
    db.commit()
    return _key_out(row)


@router.post("/me/wandb/test", response_model=KeyOut)
def test_key(actor: Actor = Depends(current_actor), db: Session = Depends(get_db)) -> KeyOut:
    user = _account_actor(actor)
    user_id = user.id
    row = _secret(db, user_id)
    if row is None:
        raise HTTPException(404, "No W&B key is saved")
    try:
        key = decrypt(row.ciphertext)
    except SecretError as e:
        raise HTTPException(422, str(e)) from None
    error = ""
    try:
        who = _check_key(db, key)
    except HTTPException as e:
        who, error = None, str(e.detail)
    row = _secret(db, user_id)
    if row is None:
        raise HTTPException(404, "No W&B key is saved")
    meta = dict(row.meta or {})
    meta["checked_at"] = utcnow().isoformat(timespec="seconds")
    meta["error"] = error
    if who:
        meta["login"], meta["entity"] = who["username"], who["entity"]
    row.meta = meta
    db.commit()
    return _key_out(row, error)


@router.delete("/me/wandb", status_code=204)
def delete_key(actor: Actor = Depends(current_actor), db: Session = Depends(get_db)) -> None:
    user = _account_actor(actor)
    row = _secret(db, user.id)
    if row is not None:
        db.delete(row)
        db.commit()


# --------------------------------------------------------------------------- run fetch


def _run(db: Session, project: Project, run_id: str) -> Run:
    run = db.scalar(select(Run).where(Run.project_id == project.id, Run.id == run_id))
    if run is None:
        raise HTTPException(404, "Run not found")
    return run


def _link_out(db: Session, actor: Actor, run: Run) -> RunLinkOut:
    parsed = parse_run_url(run.tracker_url)
    if parsed is None:
        return RunLinkOut(linked=False)
    entity, wproject, rid = parsed
    last = db.scalar(
        select(Event)
        .where(Event.entity_type == "run", Event.entity_id == run.id)
        .where(Event.kind == "run.wandb_fetched")
        .order_by(Event.seq.desc())
        .limit(1)
    )
    by = ""
    if last is not None:
        if last.actor_agent is not None:
            name = last.actor_user.name if last.actor_user else "someone"
            by = f"{last.actor_agent.name} (for {name})"
        elif last.actor_user is not None:
            by = last.actor_user.name
    return RunLinkOut(
        linked=True,
        entity=entity,
        project=wproject,
        run_id=rid,
        url=run_url(entity, wproject, rid),
        has_key=stored_key(db, actor.user) is not None,
        last_fetched_at=last.ts if last else None,
        last_fetched_by=by,
        metrics_count=len(run.metrics or {}),
        config_count=len(run.config or {}),
    )


@router.get("/projects/{slug}/runs/{run_id}/wandb", response_model=RunLinkOut)
def run_link(
    slug: str, run_id: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> RunLinkOut:
    project = require_project_role(db, slug, actor, "viewer", section="runs")
    out = _link_out(db, actor, _run(db, project, run_id))
    if actor.user is None:
        out.has_key = False
    return out


def _error_status(e: WandbError) -> int:
    """502 when W&B is down or slow (not the user's fault), 422 for a bad key or a missing run."""
    return 502 if e.status in (0, 429) or e.status >= 500 else 422


def _merge(old: dict[str, Any] | None, new: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    merged = dict(old or {})
    changed = [k for k, v in new.items() if merged.get(k, object()) != v]
    merged.update(new)
    return merged, sorted(changed)


def apply_wandb_run(
    db: Session, project: Project, actor: Actor, run: Run, wr: WandbRun, *, kind: str
) -> tuple[list[str], list[str]]:
    """Merge W&B summary metrics and config into `run` and record `kind` if anything changed.
    Returns (changed metric keys, changed config keys). No commit."""
    run.metrics, m_changed = _merge(run.metrics, wr.summary)
    run.config, c_changed = _merge(run.config, wr.config)
    if run.started_at is None and wr.created_at is not None:
        run.started_at = wr.created_at
    db.flush()
    if kind == "run.wandb_fetched" or m_changed or c_changed:
        parts = []
        if m_changed:
            parts.append(f"{len(m_changed)} metrics")
        if c_changed:
            parts.append(f"{len(c_changed)} config values")
        what = " and ".join(parts) if parts else "no changes"
        record_event(
            db,
            project.id,
            actor,
            kind,
            "run",
            run.id,
            f'Fetched run "{run.name}" from W&B ({what})',
            {
                "stage": "train",
                "source": "wandb",
                "wandb_url": wr.url,
                "metrics_changed": m_changed[:50],
                "config_changed": c_changed[:50],
                "metrics": {k: run.metrics[k] for k in m_changed[:50]},
            },
        )
        _index_run(db, run)
    return m_changed, c_changed


def _index_run(db: Session, run: Run) -> None:
    body = "\n".join(x for x in (run.group, run.intent, run.model_summary) if x)
    search.index_entity(db, run.project_id, "run", run.id, run.name, body)


@router.post("/projects/{slug}/runs/{run_id}/wandb/fetch", response_model=FetchOut)
def fetch_run(
    slug: str, run_id: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> FetchOut:
    project = require_project_role(db, slug, actor, "editor", section="runs")
    run = _run(db, project, run_id)
    parsed = parse_run_url(run.tracker_url)
    if parsed is None:
        raise HTTPException(
            422, "This run has no W&B link. Set the tracker link to the W&B run page first."
        )
    key = stored_key(db, actor.user)
    if key is None:
        if actor.user is not None and _secret(db, actor.user.id) is not None:
            raise HTTPException(400, f"{UNREADABLE} (Account settings), then fetch again.")
        raise HTTPException(
            400, "Add your W&B API key in Account settings first, then fetch again."
        )
    with released_write_lock(db):
        try:
            with WandbClient(key) as client:
                wr = client.get_run(*parsed)
        except WandbError as e:
            raise HTTPException(_error_status(e), e.message) from None
    # rows were expired: check again
    project = require_project_role(db, slug, actor, "editor", section="runs")
    run = _run(db, project, run_id)
    m_changed, c_changed = apply_wandb_run(db, project, actor, run, wr, kind="run.wandb_fetched")
    db.commit()
    out = _link_out(db, actor, run)
    return FetchOut(**out.model_dump(), metrics_changed=m_changed, config_changed=c_changed)


# --------------------------------------------------------------------------- import


def _status_dates(run: Run, wr: WandbRun) -> bool:
    changed = False
    if wr.state and run.status != wr.status:
        run.status = wr.status
        changed = True
    if run.started_at is None and wr.created_at is not None:
        run.started_at = wr.created_at
        changed = True
    if run.status in FINAL_STATUSES and run.ended_at is None and wr.heartbeat_at is not None:
        run.ended_at = wr.heartbeat_at
        changed = True
    return changed


def import_wandb_runs(
    db: Session,
    project: Project,
    actor: Actor,
    runs: list[WandbRun],
    *,
    dry_run: bool = False,
) -> ImportOut:
    """Create or update Cairn runs from W&B runs (no permission check, no commit).

    Idempotent: a W&B run is matched by its URL (tracker_url) to an existing run. A new run gets
    the W&B name, group, notes (as its intent), config, summary metrics, status and times.
    """
    by_url: dict[tuple[str, str, str], Run] = {}
    for r in db.scalars(select(Run).where(Run.project_id == project.id, Run.tracker_url != "")):
        parsed = parse_run_url(r.tracker_url)
        if parsed is not None:
            by_url.setdefault(parsed, r)
    items: list[ImportItem] = []
    warnings: list[str] = []
    created = updated = skipped = 0
    seen: set[str] = set()
    for wr in runs:
        if not wr.id or wr.id in seen:
            continue
        seen.add(wr.id)
        title = wr.display_name or wr.id
        existing = by_url.get((wr.entity, wr.project, wr.id))
        if existing is None:
            created += 1
            if dry_run:
                items.append(ImportItem(action="created", title=title, wandb_url=wr.url))
                continue
            intent = wr.notes.strip() or f"Imported from W&B ({wr.entity}/{wr.project})."
            run = Run(
                project_id=project.id,
                name=title[:300],
                group=wr.group or "",
                intent=intent,
                config=wr.config,
                metrics=wr.summary,
                status=wr.status,
                started_at=wr.created_at,
                ended_at=wr.heartbeat_at if wr.status in FINAL_STATUSES else None,
                compare_to=[],
                tracker_url=wr.url,
                model_summary="",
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
                f'Imported run "{run.name}" from W&B ({run.status})',
                {
                    "stage": "train",
                    "source": "import",
                    "importer": "wandb",
                    "status": run.status,
                    "group": run.group,
                    "wandb_url": wr.url,
                    "metrics": run.metrics,
                },
            )
            _index_run(db, run)
            items.append(
                ImportItem(
                    action="created",
                    title=run.name,
                    id=run.id,
                    url=entities.entity_url(db, project.slug, "run", run),
                    wandb_url=wr.url,
                )
            )
            continue
        # update: merge metrics and config, follow the W&B state
        merged_m, m_changed = _merge(existing.metrics, wr.summary)
        merged_c, c_changed = _merge(existing.config, wr.config)
        status_before = (existing.status, existing.started_at, existing.ended_at)
        if dry_run:
            would = bool(m_changed or c_changed) or (wr.state and existing.status != wr.status)
            action = "updated" if would else "skipped"
            updated += action == "updated"
            skipped += action == "skipped"
            items.append(
                ImportItem(action=action, title=existing.name, id=existing.id, wandb_url=wr.url)
            )
            continue
        existing.metrics, existing.config = merged_m, merged_c
        dates_changed = _status_dates(existing, wr)
        if not (m_changed or c_changed or dates_changed):
            skipped += 1
            items.append(
                ImportItem(action="skipped", title=existing.name, id=existing.id, wandb_url=wr.url)
            )
            continue
        db.flush()
        updated += 1
        record_event(
            db,
            project.id,
            actor,
            "run.updated",
            "run",
            existing.id,
            f'Updated run "{existing.name}" from W&B ({existing.status})',
            {
                "stage": "train",
                "source": "import",
                "importer": "wandb",
                "status": existing.status,
                "status_before": status_before[0],
                "wandb_url": wr.url,
                "metrics_changed": m_changed[:50],
                "config_changed": c_changed[:50],
            },
        )
        _index_run(db, existing)
        items.append(
            ImportItem(
                action="updated",
                title=existing.name,
                id=existing.id,
                url=entities.entity_url(db, project.slug, "run", existing),
                wandb_url=wr.url,
            )
        )
    if not runs:
        warnings.append("No runs were found in this W&B project (or group).")
    return ImportOut(
        dry_run=dry_run,
        created=created,
        updated=updated,
        skipped=skipped,
        items=items,
        warnings=warnings,
    )


@router.post("/projects/{slug}/wandb/import", response_model=ImportOut)
def import_route(
    slug: str, data: ImportIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> ImportOut:
    require_project_role(db, slug, actor, "editor", section="runs")
    try:
        entity, wproject = parse_target(data.target)
    except WandbError as e:
        raise HTTPException(422, e.message) from None
    key = (data.api_key or "").strip() or stored_key(db, actor.user)
    if not key:
        raise HTTPException(
            400,
            "No W&B API key. Add it in Account settings, or set WANDB_API_KEY for the CLI.",
        )
    group = (data.group or "").strip() or None
    with released_write_lock(db):
        try:
            with WandbClient(key) as client:
                runs = list(client.list_runs(entity, wproject, group=group))
        except WandbError as e:
            raise HTTPException(_error_status(e), e.message) from None
    project = require_project_role(db, slug, actor, "editor", section="runs")
    out = import_wandb_runs(db, project, actor, runs, dry_run=data.dry_run)
    if data.dry_run:
        db.rollback()
    else:
        db.commit()
    return out


def env_api_key() -> str | None:
    """WANDB_API_KEY from the environment (the CLI sends it once; it is never stored)."""
    value = os.environ.get("WANDB_API_KEY", "").strip()
    return value or None
