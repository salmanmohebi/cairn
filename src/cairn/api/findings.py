"""Module B (log): findings router.

Registered in cairn/app.py with prefix "/api/projects/{slug}/findings" (do not change the prefix here or in app.py).

TODO(module B): build the endpoints, e.g.
- GET/POST "", GET/PATCH "/{id}"  (findings are shown as Results; evidence via links)

Rules (docs/SPEC.md section 5): every write does permission check -> change ->
events.record_event -> search.index_entity -> commit. Use cairn.permissions.require_project_role.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["log"])
