"""Module J (discussions & feed): threads router.

Registered in cairn/app.py with prefix "/api/projects/{slug}/threads" (do not change the prefix here or in app.py).

TODO(module J): build the endpoints, e.g.
- GET/POST "" (?target_type=&target_id= for "Discussions about this"), GET/PATCH "/{number}",
  POST "/{number}/posts", PATCH "/{number}/posts/{post_id}", POST "/{number}/resolve",
  POST "/{number}/answer/{post_id}", POST "/{number}/to-decision"

Rules (docs/SPEC.md section 5): every write does permission check -> change ->
events.record_event -> search.index_entity -> commit. Use cairn.permissions.require_project_role.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["talk"])
