"""Module B (log): steps router.

Registered in cairn/app.py with prefix "/api/projects/{slug}/steps" (do not change the prefix here or in app.py).

TODO(module B): build the endpoints, e.g.
- GET/POST "", GET/PATCH "/{id}", POST "/start", POST "/{id}/finish"
  (inputs -> derived_from links, outputs -> produced_by links)

Rules (docs/SPEC.md section 5): every write does permission check -> change ->
events.record_event -> search.index_entity -> commit. Use cairn.permissions.require_project_role.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["log"])
