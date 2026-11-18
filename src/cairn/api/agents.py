"""Module F (agents & MCP): agents router.

Registered in cairn/app.py with prefix "/api" (do not change the prefix here or in app.py).

TODO(module F): build the endpoints, e.g.
- GET/POST /agents, PATCH/DELETE /agents/{id}  (agents owned by the current user)
- GET/POST /tokens (show the raw token once; use cairn.auth.create_api_token), POST /tokens/{id}/revoke

Rules (docs/SPEC.md section 5): every write does permission check -> change ->
events.record_event -> search.index_entity -> commit. Use cairn.permissions.require_project_role.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["agents"])
