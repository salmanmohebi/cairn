"""Module D (tasks): tasks router.

Registered in cairn/app.py with prefix "/api/projects/{slug}/tasks" (do not change the prefix here or in app.py).

TODO(module D): build the endpoints, e.g.
- GET/POST "", GET/PATCH/DELETE "/{number}", POST "/{number}/move" (status + position)

Rules (docs/SPEC.md section 5): every write does permission check -> change ->
events.record_event -> search.index_entity -> commit. Use cairn.permissions.require_project_role.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["tasks"])
