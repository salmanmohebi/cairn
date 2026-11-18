"""Module S: project folder files: tree, raw read/edit, history, diff, restore (SPEC-V2 S).

Foundation stub. Registered in cairn/app.py ROUTERS with prefix "/api/projects/{slug}/files"; module S adds
the routes here. Follow the write-path rule (docs/ARCHITECTURE.md) and pass section= to every
permission check (cairn.permissions).
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["vault"])
