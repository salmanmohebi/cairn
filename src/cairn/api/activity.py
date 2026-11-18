"""Module B (log): activity router.

Registered in cairn/app.py with prefix "/api/projects/{slug}" (do not change the prefix here or in app.py).

TODO(module B): build the endpoints, e.g.
- GET /timeline (events + steps, grouped by day, filters stage/actor/kind)
- GET /activity/stream  (SSE of new events, sse-starlette)

Rules (docs/SPEC.md section 5): every write does permission check -> change ->
events.record_event -> search.index_entity -> commit. Use cairn.permissions.require_project_role.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["log"])
