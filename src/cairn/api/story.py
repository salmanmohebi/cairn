"""Module M: story: chapters, levels, suggest chapters, assign items (SPEC-V2 M).

Foundation stub. Registered in cairn/app.py ROUTERS with prefix "/api/projects/{slug}/story"; module M adds
the routes here. Follow the write-path rule (docs/ARCHITECTURE.md) and pass section= to every
permission check (cairn.permissions).
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["story"])
