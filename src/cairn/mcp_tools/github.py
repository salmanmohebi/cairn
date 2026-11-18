"""MCP tools of module K: list_repos, list_github_issues, get_github_issue, create_github_issue, import_github_issue, list_commits, sync_repo (SPEC-V2 K).

Add tools with the @tool decorator from cairn.mcp_tools (see its docstring for an example).
"""

from __future__ import annotations

from typing import Any


def register(mcp: Any) -> None:
    """Extra MCP resources or prompts of this module (tools need nothing here)."""
    return None
