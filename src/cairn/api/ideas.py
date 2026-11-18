"""Module I (ideas & brainstorm): ideas router.

Registered in cairn/app.py with prefix "/api/projects/{slug}/ideas" (do not change the prefix here or in app.py).

TODO(module I): build the endpoints, e.g.
- GET/POST "", GET/PATCH "/{number}", POST "/{number}/vote" {value: 1|-1|0},
  POST "/{number}/test" (creates a linked task or planned run)

Rules (docs/SPEC.md section 5): every write does permission check -> change ->
events.record_event -> search.index_entity -> commit. Use cairn.permissions.require_project_role.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["ideas"])
