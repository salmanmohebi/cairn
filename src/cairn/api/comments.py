"""Module C (docs): comments router.

Registered in cairn/app.py with prefix "/api/projects/{slug}/comments" (do not change the prefix here or in app.py).

TODO(module C): build the endpoints, e.g.
- GET ""?target_type=&target_id=, POST "", PATCH/DELETE "/{id}", POST "/{id}/resolve"
  (anchored comments: anchor = {quote, prefix, suffix})

Rules (docs/SPEC.md section 5): every write does permission check -> change ->
events.record_event -> search.index_entity -> commit. Use cairn.permissions.require_project_role.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["docs"])
