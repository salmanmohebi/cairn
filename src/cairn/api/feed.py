"""Module J (discussions & feed): feed router.

Registered in cairn/app.py with prefix "/api/projects/{slug}/feed" (do not change the prefix here or in app.py).

TODO(module J): build the endpoints, e.g.
- GET "" (mixed, filterable stream: ideas, results, threads, decisions, issues, steps,
  suggestions; each item with author, reactions and comment count), POST "/results" (share a result)

Rules (docs/SPEC.md section 5): every write does permission check -> change ->
events.record_event -> search.index_entity -> commit. Use cairn.permissions.require_project_role.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["talk"])
