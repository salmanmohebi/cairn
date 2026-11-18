"""Module K: GitHub repos, issues, PRs, commits and the per-user token (paths: /projects/{slug}/repos..., /me/github) (SPEC-V2 K).

Foundation stub. Registered in cairn/app.py ROUTERS with prefix "/api"; module K adds
the routes here. Follow the write-path rule (docs/ARCHITECTURE.md) and pass section= to every
permission check (cairn.permissions).
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["github"])
