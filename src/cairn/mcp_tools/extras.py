"""MCP tools of module O: list_submissions, add_review_point, draft_response, update_review_point, get_digest (SPEC-V2 O).

Add tools with the @tool decorator from cairn.mcp_tools (see its docstring for an example).
"""

from __future__ import annotations

from typing import Any


def register(mcp: Any) -> None:
    """Extra MCP resources or prompts of this module (tools need nothing here)."""
    return None
