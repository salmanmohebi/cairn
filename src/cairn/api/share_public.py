"""Module L: the public side of a share link (no account; never accepts session cookies for writes except guest comments) (SPEC-V2 L).

Foundation stub. Registered in cairn/app.py ROUTERS with prefix "/api/share/{token}"; module L adds
the routes here. Follow the write-path rule (docs/ARCHITECTURE.md) and pass section= to every
permission check (cairn.permissions).
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["sharing"])
