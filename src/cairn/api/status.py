"""Module P.1 (SPEC-V2 P): "Where we stand" on Home. Prefix: /api/projects/{slug}

Routes:
  GET   /status                 data now, models (best run per group vs baseline), results,
                                decisions in force, open questions, next steps
  GET   /status/markdown        the same as plain Markdown (download, or for agents)
  PUT   /status/text            {section, text}: the text of one section (`## Summary` ...)

The service code lives in cairn/status.py (status.md format, automatic picks). Pins, hidden
items and the config in status.md are still read; they have no routes any more (edit the file).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from cairn.auth import Actor, current_actor
from cairn.db import get_db
from cairn.permissions import PROJECT_WIDE, can, require_project_role
from cairn.status import (  # noqa: F401 - re-exported
    STATUS_PATH,
    StatusItem,
    StatusOut,
    StatusSection,
    TextIn,
    build_status,
    set_text,
    status_markdown,
)

router = APIRouter(tags=["status"])


@router.get("/status", response_model=StatusOut)
def get_status(
    slug: str,
    old: bool = Query(False, description="also legacy and deprecated datasets"),
    drafts: bool = Query(False, description="also draft results"),
    failed: bool = Query(False, description="also failed and discarded runs"),
    metric: str | None = Query(None, max_length=200, description="rank runs by this metric"),
    full: bool = Query(False, description="no limits: all automatic picks"),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> StatusOut:
    project = require_project_role(db, slug, actor, "viewer", section=PROJECT_WIDE)
    out = build_status(
        db, project, actor, old=old, drafts=drafts, failed=failed, metric=metric, full=full
    )
    out.can_edit = can(actor, project, "write", "files", db=db)
    return out


@router.get("/status/markdown", response_class=PlainTextResponse)
def get_status_markdown(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> PlainTextResponse:
    project = require_project_role(db, slug, actor, "viewer", section=PROJECT_WIDE)
    text = status_markdown(build_status(db, project, actor), project)
    return PlainTextResponse(text, media_type="text/markdown; charset=utf-8")


@router.put("/status/text", response_model=StatusOut)
def put_text(
    slug: str, body: TextIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> StatusOut:
    project = require_project_role(db, slug, actor, "editor", section="files")
    out = set_text(db, project, actor, body.section, body.text)
    out.can_edit = True  # editors only reach this route
    return out
