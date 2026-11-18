"""Module F: MCP server (FastMCP, streamable HTTP), mounted at /mcp by cairn/app.py.

Contract with app.py (do not change the names): `build_mcp() -> FastMCP`. app.py calls it once per
app, mounts `mcp.streamable_http_app()` at /mcp and runs `mcp.session_manager.run()` in the app
lifespan. `streamable_http_path` is "/" so the endpoint is exactly /mcp.

TODO(module F): Bearer token auth (cairn.auth.actor_for_token on the request's Authorization
header), the tools listed in SPEC section 6.F, and the `cairn://guide` resource.
"""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

INSTRUCTIONS = (
    "Cairn is a shared space for a research team and their agents. "
    "Log what you do (what / why / how), link inputs and outputs, and report issues you find."
)


def build_mcp() -> FastMCP:
    mcp = FastMCP(
        "cairn",
        instructions=INSTRUCTIONS,
        stateless_http=True,
        json_response=True,
        streamable_http_path="/",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @mcp.tool()
    def ping() -> str:
        """Check that the Cairn MCP server is reachable."""
        return "pong"

    return mcp
