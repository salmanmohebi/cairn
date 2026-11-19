"""Module P (SPEC-V2 P.2): presentations. Prefix: /api/projects/{slug}

Final round slot (lane L0 created it empty and registered it in app.py). The deck routes that
exist today (list, make, add slide, refresh) live in cairn/api/status.py and keep working; new
deck routes of the final round (present mode data, PDF/.md export, share in present mode, the
`presentations` index table in cairn/models/presentations.py) go here.

Decks are Marp-compatible Markdown files `presentations/<slug>.md` in the project folder (the
files are the truth). Every write: permission check -> change -> events.record_event ->
search.index_entity -> commit.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["presentations"])
