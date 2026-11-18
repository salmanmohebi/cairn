"""MCP tools of module M: get_story, create_chapter, update_chapter, assign_to_chapter (SPEC-V2 M).

Add tools with the @tool decorator from cairn.mcp_tools (see its docstring for an example).
"""

from __future__ import annotations

from typing import Any


def register(mcp: Any) -> None:
    """Extra MCP resources or prompts of this module (tools need nothing here)."""
    return None
