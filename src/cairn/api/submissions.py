"""Module O: paper submissions and review points (O1) (SPEC-V2 O).

Foundation stub. Registered in cairn/app.py ROUTERS with prefix "/api/projects/{slug}/submissions"; module O adds
the routes here. Follow the write-path rule (docs/ARCHITECTURE.md) and pass section= to every
permission check (cairn.permissions).
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["submissions"])
