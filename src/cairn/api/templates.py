"""Module O: project and doc templates (O3; files in src/cairn/templates/) (SPEC-V2 O).

Foundation stub. Registered in cairn/app.py ROUTERS with prefix "/api/templates"; module O adds
the routes here. Follow the write-path rule (docs/ARCHITECTURE.md) and pass section= to every
permission check (cairn.permissions).
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["templates"])
