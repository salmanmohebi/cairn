"""Module N: presence: who views or edits a document now (heartbeat, 20 s TTL, in memory) (SPEC-V2 N).

Foundation stub. Registered in cairn/app.py ROUTERS with prefix "/api/projects/{slug}/presence"; module N adds
the routes here. Follow the write-path rule (docs/ARCHITECTURE.md) and pass section= to every
permission check (cairn.permissions).
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["docs"])
