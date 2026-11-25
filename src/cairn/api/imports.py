"""Module H: import endpoints. Prefix (set in app.py): /api/projects/{slug}/import

  GET  ""        the importer kinds and their options (viewer)
  POST "/{kind}" run an importer (editor). kind = minutes | papers | manifest | git | hydra

The input is text only, sent in one of three ways:
- JSON body:      {"text": "...", "options": {"fetch": true}}
- file upload:    multipart/form-data with a text file in "file" (and optional "options" as JSON)
- plain body:     Content-Type text/plain (or text/markdown, application/yaml ...)

Options can also be given as query parameters: ?dry_run=true&fetch=true&group=day&location=NAME.
dry_run=true runs the importer and rolls everything back, so you can see what would happen.

git and hydra take the JSON bundle that `cairn import git|hydra` makes on your machine (the server
never reads your disk). Every write records events with source "import" and one summary event.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from starlette.datastructures import UploadFile

from cairn.auth import (
    ANONYMOUS_SCOPES,
    FULL_SCOPES,
    Actor,
    actor_for_token,
    bearer_from_header,
    session_cookie_value,
    user_for_session,
)
from cairn.db import SessionLocal, released_write_lock
from cairn.importers import IMPORTERS, ImportFormatError, record_summary, run_import
from cairn.importers import papers as papers_importer
from cairn.importers.common import MAX_TEXT_BYTES, ImportResult, is_text
from cairn.permissions import (
    ProjectContext,
    project_dep,
    require_project_role,
)

router = APIRouter(tags=["imports"])

OPTION_KEYS = ("fetch", "group", "location", "since", "stage", "no_merges")
TRUE = {"1", "true", "yes", "on"}


class ImporterOut(BaseModel):
    kind: str
    title: str
    description: str
    options: list[str]


class ImportItemOut(BaseModel):
    type: str
    id: str
    title: str
    action: str  # created | updated | skipped
    url: str


class ImportOut(BaseModel):
    kind: str
    dry_run: bool
    created: int
    updated: int
    skipped: int
    warnings: list[str]
    items: list[ImportItemOut]


@router.get("", response_model=list[ImporterOut])
def list_importers(
    ctx: ProjectContext = Depends(project_dep("viewer", "project")),
) -> list[ImporterOut]:
    return [
        ImporterOut(kind=i.kind, title=i.title, description=i.description, options=list(i.options))
        for i in IMPORTERS.values()
    ]


def _too_big() -> HTTPException:
    return HTTPException(
        413, f"The text is too large (at most {MAX_TEXT_BYTES // (1024 * 1024)} MB)"
    )


def _decode(data: bytes) -> str:
    if len(data) > MAX_TEXT_BYTES:
        raise _too_big()
    if not is_text(data):
        raise HTTPException(415, "Only text files can be imported (UTF-8, no binary files)")
    return data.decode("utf-8").lstrip("﻿")


def _parse_options(raw: Any) -> dict[str, Any]:
    if raw in (None, ""):
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as e:
            raise HTTPException(422, "options must be a JSON object") from e
    if not isinstance(raw, dict):
        raise HTTPException(422, "options must be a JSON object")
    return raw


# The largest body read for one import: the text plus room for JSON quoting or form fields.
MAX_BODY_BYTES = MAX_TEXT_BYTES + 64 * 1024


async def _read_capped(request: Request, limit: int = MAX_BODY_BYTES) -> bytes:
    """Read the body as it streams in and stop as soon as it passes `limit` (also when the
    client sends no Content-Length), so a huge body is never held in memory."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise _too_big()
        chunks.append(chunk)
    return b"".join(chunks)


async def _read_input(request: Request) -> tuple[str, dict[str, Any]]:
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > MAX_BODY_BYTES:
        raise _too_big()
    ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if ctype == "application/json":
        try:
            body = json.loads(await _read_capped(request) or b"null")
        except json.JSONDecodeError as e:
            raise HTTPException(422, "The body is not valid JSON") from e
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            raise HTTPException(422, 'Send {"text": "...", "options": {...}}')
        text = body["text"]
        if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
            raise _too_big()
        return text, _parse_options(body.get("options"))
    if ctype == "multipart/form-data":
        # The body limit middleware (cairn.body_limit) stops the multipart stream at the same
        # limit, so a file part cannot grow without end either.
        form = await request.form(max_files=1, max_fields=20)
        upload = form.get("file")
        options = _parse_options(form.get("options"))
        if isinstance(upload, UploadFile):
            data = await upload.read(MAX_TEXT_BYTES + 1)
            return _decode(data), options
        text = form.get("text")
        if isinstance(text, str):
            return _decode(text.encode("utf-8")), options
        raise HTTPException(422, 'Upload a text file in the "file" field')
    return _decode(await _read_capped(request)), {}


def _options(request: Request, body_options: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    opts = dict(body_options)
    q = request.query_params
    for key in OPTION_KEYS:
        if key in q:
            opts[key] = q[key]
    if isinstance(opts.get("fetch"), str):
        opts["fetch"] = opts["fetch"].lower() in TRUE
    dry = opts.pop("dry_run", None)
    if "dry_run" in q:
        dry = q["dry_run"]
    dry_run = dry is True or (isinstance(dry, str) and dry.lower() in TRUE)
    return opts, dry_run


def _do_import(
    ctx: ProjectContext, kind: str, text: str, options: dict[str, Any], dry_run: bool
) -> ImportResult:
    db = ctx.db
    try:
        if kind == "papers" and options.get("fetch"):
            # The metadata lookup uses the network: do it without holding the write lock or the
            # write gate, so other writers are not blocked. Check the role again afterwards.
            slug = ctx.project.slug
            with released_write_lock(db):
                entries, warnings = papers_importer.prepare(text, fetch=True)
            ctx.project = require_project_role(db, slug, ctx.actor, "editor", section="project")
            result = papers_importer.import_entries(db, ctx.project, ctx.actor, entries, warnings)
            result = record_summary(db, ctx.project, ctx.actor, kind, result)
        else:
            if dry_run:  # a dry run of a runs table also lists its first rows (runs_table.py)
                options = {**options, "preview": True}
            result = run_import(db, ctx.project, ctx.actor, kind, text, options)
    except ImportFormatError as e:
        db.rollback()
        raise HTTPException(422, str(e)) from e
    if dry_run:
        db.rollback()
    else:
        db.commit()
    return result


def import_access(slug: str, request: Request) -> None:
    """Dependency, run before the body is read: the caller must be able to write to the project.

    It uses its own short read-only session (no write gate, no token touch), so anonymous
    callers, unknown projects and viewers get their 401/403/404 without sending a body.
    `project_editor` checks again after the body is read."""
    with SessionLocal() as db:
        raw = bearer_from_header(request.headers.get("authorization"))
        if raw is not None:
            actor = actor_for_token(db, raw, touch=None)
            if actor is None:
                raise HTTPException(401, "Invalid or revoked API token")
        else:
            user = None
            cookie = session_cookie_value(request)
            if cookie:
                user = user_for_session(db, cookie)
            actor = (
                Actor(user=user, agent=None, scopes=FULL_SCOPES)
                if user is not None
                else Actor(user=None, agent=None, scopes=ANONYMOUS_SCOPES)
            )
        require_project_role(db, slug, actor, "editor", section="project")


async def import_input(request: Request) -> tuple[str, dict[str, Any]]:
    """Dependency: read and check the request body. It is declared before `project_editor`, so
    the body is read before the request takes the write gate: a client that sends its body slowly
    must not block the writes of everyone else (see cairn.db.request_write_gate). It comes after
    `import_access`, so only people who may import can send a body."""
    return await _read_input(request)


@router.post("/{kind}", response_model=ImportOut)
async def import_kind(
    kind: str,
    request: Request,
    _access: None = Depends(import_access),
    payload: tuple[str, dict[str, Any]] = Depends(import_input),
    ctx: ProjectContext = Depends(project_dep("editor", "project")),
) -> ImportOut:
    if kind not in IMPORTERS:
        raise HTTPException(
            404, f"Unknown import kind {kind!r}. Use one of: {', '.join(IMPORTERS)}"
        )
    text, body_options = payload
    if not text.strip():
        raise HTTPException(422, "The text is empty")
    options, dry_run = _options(request, body_options)
    result = await run_in_threadpool(_do_import, ctx, kind, text, options, dry_run)
    return ImportOut(
        kind=kind,
        dry_run=dry_run,
        created=result.created,
        updated=result.updated,
        skipped=result.skipped,
        warnings=result.warnings,
        items=[ImportItemOut(**vars(i)) for i in result.items],
    )
