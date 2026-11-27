"""Run an MCP server over real HTTP in a background thread and call it as LibreChat would."""

import asyncio
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.fastmcp import FastMCP


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


@contextmanager
def serving(mcp: FastMCP, port: int) -> Iterator[str]:
    """Yields the base URL (http://127.0.0.1:<port>) while the server runs."""
    app = mcp.streamable_http_app()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def call_tools(
    base_url: str, calls: list[tuple[str, dict[str, Any]]]
) -> tuple[set[str], list[str]]:
    """Lists the server's tools and makes each call; returns (tool names, text results)."""

    async def run() -> tuple[set[str], list[str]]:
        async with (
            streamable_http_client(f"{base_url}/mcp") as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            tools = {tool.name for tool in (await session.list_tools()).tools}
            texts = []
            for name, arguments in calls:
                result = await session.call_tool(name, arguments)
                texts.append(getattr(result.content[0], "text", ""))
            return tools, texts

    return asyncio.run(run())
