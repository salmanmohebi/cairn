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

from cairn.db import released_write_lock
from cairn.importers import IMPORTERS, ImportFormatError, record_summary, run_import
from cairn.importers import papers as papers_importer
from cairn.importers.common import MAX_TEXT_BYTES, ImportResult, is_text
from cairn.permissions import (
    ProjectContext,
    project_editor,
    project_viewer,
    require_project_role,
)

router = APIRouter(tags=["imports"])

OPTION_KEYS = ("fetch", "group", "location", "since")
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
def list_importers(ctx: ProjectContext = Depends(project_viewer)) -> list[ImporterOut]:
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


async def _read_input(request: Request) -> tuple[str, dict[str, Any]]:
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > MAX_TEXT_BYTES + 64 * 1024:
        raise _too_big()
    ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if ctype == "application/json":
        try:
            body = json.loads(await request.body() or b"null")
        except json.JSONDecodeError as e:
            raise HTTPException(422, "The body is not valid JSON") from e
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            raise HTTPException(422, 'Send {"text": "...", "options": {...}}')
        text = body["text"]
        if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
            raise _too_big()
        return text, _parse_options(body.get("options"))
    if ctype == "multipart/form-data":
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
    return _decode(await request.body()), {}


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
            ctx.project = require_project_role(db, slug, ctx.actor, "editor")
            result = papers_importer.import_entries(db, ctx.project, ctx.actor, entries, warnings)
            result = record_summary(db, ctx.project, ctx.actor, kind, result)
        else:
            result = run_import(db, ctx.project, ctx.actor, kind, text, options)
    except ImportFormatError as e:
        db.rollback()
        raise HTTPException(422, str(e)) from e
    if dry_run:
        db.rollback()
    else:
        db.commit()
    return result


async def import_input(request: Request) -> tuple[str, dict[str, Any]]:
    """Dependency: read and check the request body. It is declared before `project_editor`, so
    the body is read before the request takes the write gate: a client that sends its body slowly
    must not block the writes of everyone else (see cairn.db.request_write_gate)."""
    return await _read_input(request)


@router.post("/{kind}", response_model=ImportOut)
async def import_kind(
    kind: str,
    request: Request,
    payload: tuple[str, dict[str, Any]] = Depends(import_input),
    ctx: ProjectContext = Depends(project_editor),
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
