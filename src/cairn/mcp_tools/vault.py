"""MCP tools of module S: project folders: e.g. read_file, file_history (SPEC-V2 S).

Add tools with the @tool decorator from cairn.mcp_tools (see its docstring for an example).
"""

from __future__ import annotations

from typing import Any


def register(mcp: Any) -> None:
    """Extra MCP resources or prompts of this module (tools need nothing here)."""
    return None
