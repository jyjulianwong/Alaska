"""FastMCP construction shared by ALASKA's MCP servers (notes-mcp, context-mcp).

Only imported by the MCP servers, whose images install the `mcp` package; the digest
never imports this module.
"""

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import PlainTextResponse


def new_server(name: str, instructions: str, host: str, port: int) -> FastMCP:
    """A stateless streamable-HTTP server at `/mcp` with a `/health` route."""
    mcp = FastMCP(
        name,
        instructions=instructions,
        host=host,
        port=port,
        # One request per tool call, no session state to lose when LibreChat or
        # the container restarts.
        stateless_http=True,
        json_response=True,
        # These servers are only reachable on the Docker network, and LibreChat
        # addresses them by service name — DNS-rebinding protection (which only
        # allows localhost Host headers) would reject every legitimate request.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    # FastMCP.custom_route is untyped in the SDK.
    @mcp.custom_route("/health", methods=["GET"])  # type: ignore[untyped-decorator]
    async def health(_: Request) -> PlainTextResponse:
        return PlainTextResponse("ok")

    return mcp
