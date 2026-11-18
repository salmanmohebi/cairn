"""Module G (overview & settings): overview router.

Registered in cairn/app.py with prefix "/api/projects/{slug}/overview" (do not change the prefix here or in app.py).

TODO(module G): build the endpoints, e.g.
- GET "" -> start here, stage progress, open issues, active tasks, latest steps,
  recent decisions, pending suggestions, who is active now (people and agents)

Rules (docs/SPEC.md section 5): every write does permission check -> change ->
events.record_event -> search.index_entity -> commit. Use cairn.permissions.require_project_role.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["overview"])
