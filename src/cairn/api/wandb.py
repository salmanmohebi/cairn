"""Module O: Weights & Biases link (O4; paths: /projects/{slug}/runs/{run_id}/wandb, /me/wandb) (SPEC-V2 O).

Foundation stub. Registered in cairn/app.py ROUTERS with prefix "/api"; module O adds
the routes here. Follow the write-path rule (docs/ARCHITECTURE.md) and pass section= to every
permission check (cairn.permissions).
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["wandb"])
