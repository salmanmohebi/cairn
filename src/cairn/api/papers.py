"""Module E (literature): papers router.

Registered in cairn/app.py with prefix "/api/projects/{slug}" (do not change the prefix here or in app.py).

TODO(module E): build the endpoints, e.g.
- GET/POST /papers (add by URL / arXiv id / DOI), GET/PATCH/DELETE /papers/{id}
- GET/POST /suggestions, POST /suggestions/{id}/accept, POST /suggestions/{id}/reject
- GET/POST /radar, PATCH/DELETE /radar/{id}, POST /radar/{id}/run

Rules (docs/SPEC.md section 5): every write does permission check -> change ->
events.record_event -> search.index_entity -> commit. Use cairn.permissions.require_project_role.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["lit"])
