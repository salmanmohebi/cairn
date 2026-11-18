"""Module L: share links of a project (create, list, revoke) (SPEC-V2 L).

Foundation stub. Registered in cairn/app.py ROUTERS with prefix "/api/projects/{slug}/shares"; module L adds
the routes here. Follow the write-path rule (docs/ARCHITECTURE.md) and pass section= to every
permission check (cairn.permissions).
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["sharing"])
