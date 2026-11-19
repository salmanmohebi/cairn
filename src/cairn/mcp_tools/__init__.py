"""v2 MCP tools, one file per module (SPEC-V2). Shared registry: foundation lists every module.

How a module adds tools (example for module M, file cairn/mcp_tools/story.py):

    from cairn.mcp_tools import Actor, Session, project_for, tool, info

    @tool(write=False, title="Get the story")
    def get_story(db: Session, actor: Actor, project: str, level: int = 1) -> dict:
        '''Docstring = the tool description the agent reads (simple English).'''
        p = project_for(db, actor, project, "viewer", section="story")
        ...
        return {...}

    def register(mcp) -> None:   # optional extras: resources, prompts. Tools need nothing here.
        pass

- `tool(write=..., title=...)` is cairn.mcp_server.tool: it adds `fn(db, actor, **params)` to
  mcp_server.TOOLS at import time. build_mcp() imports every module below (register_all) BEFORE
  it turns TOOLS into MCP tools, so the decorator is enough. `write` may be a function of the
  params (like mcp_server's tools) when only some calls write.
- The wrapper gives each call its own session (a write transaction when write=True), resolves
  the Bearer token to `actor`, commits on success, and turns HTTPException / ValueError /
  LinkError into clear tool errors. Tests call tools with mcp_server.run_tool(name, token, ...).
- Tool names must be unique across all modules (v1 names are taken).
- Raise `ToolFailed("Simple sentence.")` (= mcp_server.CairnToolError) for expected failures.
"""

from __future__ import annotations

import importlib
from typing import Any

from sqlalchemy.orm import Session

from cairn.auth import Actor
from cairn.mcp_server import CairnToolError as ToolFailed
from cairn.mcp_server import _abs as absolute_url
from cairn.mcp_server import _info as info
from cairn.mcp_server import _iso as iso
from cairn.mcp_server import _project as project_for
from cairn.mcp_server import _require_member_writer as require_member_writer
from cairn.mcp_server import tool

__all__ = [
    "Actor",
    "Session",
    "ToolFailed",
    "absolute_url",
    "info",
    "iso",
    "project_for",
    "register_all",
    "require_member_writer",
    "tool",
]

# One module per v2 module; each has register(mcp).
MODULES: tuple[str, ...] = (
    "cairn.mcp_tools.vault",  # S
    "cairn.mcp_tools.github",  # K
    "cairn.mcp_tools.sharing",  # L
    "cairn.mcp_tools.story",  # M
    "cairn.mcp_tools.docs_v2",  # N
    "cairn.mcp_tools.extras",  # O
    "cairn.mcp_tools.status",  # P
)


def register_all(mcp: Any) -> None:
    """Import every v2 tool module (their @tool functions join mcp_server.TOOLS) and call each
    module's register(mcp) for extra resources or prompts. Called by mcp_server.build_mcp()."""
    for name in MODULES:
        module = importlib.import_module(name)
        module.register(mcp)
