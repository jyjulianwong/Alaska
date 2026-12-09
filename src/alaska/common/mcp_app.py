"""FastMCP construction shared by ALASKA's MCP servers (notes-mcp, geolocation-mcp,
space-mcp).

Only imported by the MCP servers, whose images install the `mcp` package; the digest
never imports this module.
"""

from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from alaska.common.user_paths import parse_user_email

# LibreChat forwards the caller's email on every tool call (librechat.yaml:
# headers: {X-Alaska-User-Email: '{{LIBRECHAT_USER_EMAIL}}'}), refreshed before each
# call. This is the one and only place identity enters any of these servers —
# there is no fallback user, so a missing or malformed header must fail the call,
# never silently serve someone's data to someone else.
USER_HEADER = "X-Alaska-User-Email"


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


def caller_email(ctx: Context[Any, Any, Any]) -> str:
    """The validated email of whoever is calling this tool.

    Raises ValueError — callers catch this and return a plain "error: ..." string,
    since a missing header is a configuration problem (librechat.yaml), not
    something retrying or defaulting could ever make safe to ignore.
    """
    request = ctx.request_context.request
    header = request.headers.get(USER_HEADER) if request is not None else None
    if not header:
        raise ValueError(
            f"no {USER_HEADER!r} header on this request — check this server's "
            "entry under librechat.yaml's mcpServers"
        )
    return parse_user_email(header)
