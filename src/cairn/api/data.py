"""Module A (data): data router.

Registered in cairn/app.py with prefix "/api/projects/{slug}" (do not change the prefix here or in app.py).

TODO(module A): build the endpoints, e.g.
- GET/POST /locations, GET/PATCH/DELETE /locations/{id}
- GET/POST /datasets, GET/PATCH/DELETE /datasets/{key}  (key = id or slug)
- GET/POST /pointers (owner_type, owner_id filters; POST /pointers/bulk), PATCH/DELETE /pointers/{id}
- GET/POST /issues, GET/PATCH /issues/{number}  (+ affects links; impact via core /impact)
- GET/POST /annotations, PATCH/DELETE /annotations/{id}

Rules (docs/SPEC.md section 5): every write does permission check -> change ->
events.record_event -> search.index_entity -> commit. Use cairn.permissions.require_project_role.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["data"])
