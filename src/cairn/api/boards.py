"""Module I (ideas & brainstorm): boards router.

Registered in cairn/app.py with prefix "/api/projects/{slug}/boards" (do not change the prefix here or in app.py).

TODO(module I): build the endpoints, e.g.
- GET/POST "", GET/PATCH "/{id}", GET/POST "/{id}/notes", PATCH/DELETE "/{id}/notes/{note_id}",
  POST "/{id}/notes/{note_id}/vote", POST "/{id}/promote" (note or cluster -> idea)

Rules (docs/SPEC.md section 5): every write does permission check -> change ->
events.record_event -> search.index_entity -> commit. Use cairn.permissions.require_project_role.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["ideas"])
