"""Module H (CLI & importers): imports router.

Registered in cairn/app.py with prefix "/api/projects/{slug}/import" (do not change the prefix here or in app.py).

TODO(module H): build the endpoints, e.g.
- POST "/{kind}"  (kind = git | hydra | minutes | papers | manifest; text upload only; idempotent)

Rules (docs/SPEC.md section 5): every write does permission check -> change ->
events.record_event -> search.index_entity -> commit. Use cairn.permissions.require_project_role.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["imports"])
