"""v2 MCP tools, one file per module (SPEC-V2). Shared registry: foundation lists every module.

How a module adds tools (example for module S, file cairn/mcp_tools/vault.py):

    from cairn.mcp_tools import Actor, Session, project_for, tool, info

    @tool(write=False, title="List files")
    def list_files(db: Session, actor: Actor, project: str, folder: str = "") -> dict:
        '''Docstring = the tool description the agent reads (simple English).'''
        p = project_for(db, actor, project, "viewer", section="files")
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
import logging
import pkgutil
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

# One module per v2 module; each has register(mcp). Modules named pro_*.py are found by
# pro_modules() and need no line here (see load_all for the optional constants they may set).
MODULES: tuple[str, ...] = (
    "cairn.mcp_tools.vault",  # S
    "cairn.mcp_tools.github",  # K
    "cairn.mcp_tools.sharing",  # L
    "cairn.mcp_tools.docs_v2",  # N
    "cairn.mcp_tools.extras",  # O
)
# Newer modules with plain names: loaded like the pro_* modules (their LOG_TOOLS, GUIDE,
# BRIEFING ... count). A module that is not there yet is skipped quietly.
OPTIONAL_MODULES: tuple[str, ...] = (
    "cairn.mcp_tools.connections",  # Connections: trace, set_stance
    "cairn.mcp_tools.loose_ends",  # Loose ends: gaps
    "cairn.mcp_tools.paper",  # functional plan item 10: get_numbers (numbers.tex)
    "cairn.mcp_tools.handover",  # release 0.2.0: handover (read only)
)


log = logging.getLogger(__name__)


def pro_modules() -> list[str]:
    """The newer tool modules `cairn/mcp_tools/pro_<lane>.py`, found by name (no list to edit)."""
    return sorted(
        f"{__name__}.{m.name}"
        for m in pkgutil.iter_modules(__path__)
        if m.name.startswith("pro_") and not m.ispkg
    )


def load_all() -> list[Any]:
    """Import every tool module (their @tool functions join mcp_server.TOOLS) and merge the
    optional tool lists of the pro_* modules into mcp_server (LOG_TOOLS, IDEMPOTENT_TOOLS,
    DESTRUCTIVE_TOOLS, OPEN_WORLD_TOOLS, REMOVED_TOOLS). Safe to call more than once."""
    from cairn import mcp_server

    modules = []
    for name in (*MODULES, *OPTIONAL_MODULES, *pro_modules()):
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError as e:
            if name in MODULES:
                raise
            if e.name != name:
                log.exception("MCP tool module %s failed to load", name)
            continue
        except Exception:  # a broken new module must not take the whole MCP server down
            if name in MODULES:
                raise
            log.exception("MCP tool module %s failed to load", name)
            continue
        modules.append(module)
        for attr in ("LOG_TOOLS", "IDEMPOTENT_TOOLS", "DESTRUCTIVE_TOOLS", "OPEN_WORLD_TOOLS"):
            extra = getattr(module, attr, None)
            if extra:
                setattr(mcp_server, attr, frozenset(getattr(mcp_server, attr)) | frozenset(extra))
        removed = getattr(module, "REMOVED_TOOLS", None)
        if isinstance(removed, dict):
            mcp_server.REMOVED_TOOLS.update(removed)
    return modules


def register_all(mcp: Any) -> None:
    """Load every tool module and call its register(mcp) (optional) for extra resources or
    prompts. Called by mcp_server.build_mcp()."""
    for module in load_all():
        register = getattr(module, "register", None)
        if callable(register):
            register(mcp)
