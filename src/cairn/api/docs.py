"""Module C (docs): docs router.

Registered in cairn/app.py with prefix "/api/projects/{slug}/docs" (do not change the prefix here or in app.py).

TODO(module C): build the endpoints, e.g.
- GET/POST "", GET/PUT(base_version, 409 on conflict)/DELETE "/{key}",
  GET "/{key}/versions", GET "/{key}/backlinks"  (wikilinks -> mentions links)

Rules (docs/SPEC.md section 5): every write does permission check -> change ->
events.record_event -> search.index_entity -> commit. Use cairn.permissions.require_project_role.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["docs"])
