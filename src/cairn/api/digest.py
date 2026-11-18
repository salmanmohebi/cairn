"""Module O: weekly digest (O2) (SPEC-V2 O).

Foundation stub. Registered in cairn/app.py ROUTERS with prefix "/api/projects/{slug}/digest"; module O adds
the routes here. Follow the write-path rule (docs/ARCHITECTURE.md) and pass section= to every
permission check (cairn.permissions).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter

from cairn.config import Settings

router = APIRouter(tags=["digest"])


@asynccontextmanager
async def scheduler(settings: Settings) -> AsyncIterator[None]:
    """Weekly digest e-mails (CAIRN_SMTP_* set, members opted in, CAIRN_BACKGROUND_JOBS true).
    Run in the app lifespan. Foundation: nothing runs."""
    yield
