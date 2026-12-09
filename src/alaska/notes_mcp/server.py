"""MCP server exposing the digest notes to LibreChat over streamable HTTP.

Registered in librechat.yaml under `mcpServers.notes` as
`http://notes-mcp:8000/mcp`. The container mounts /data/notes read-only and sits on
the internal Docker network only, so it has no route to the internet.
"""

import logging
from functools import partial
from typing import Any

from mcp.server.fastmcp import Context, FastMCP

from alaska.common.logging import configure_logging
from alaska.common.mcp_app import caller_email, new_server
from alaska.common.notes_paths import today_in
from alaska.common.settings import Settings, get_settings
from alaska.notes_mcp.notes import NotesStore

logger = logging.getLogger(__name__)

INSTRUCTIONS = """\
Episodic memory: one markdown digest per day (written nightly) and one per ISO week.
Call these before answering anything about past conversations ("yesterday",
"last week", "what did we decide about X"). Dates are YYYY-MM-DD and weeks YYYY-Www,
both in Europe/London time. Notes only cover days up to yesterday — today's chat
is not digested until tonight."""


def build_server(settings: Settings) -> FastMCP:
    store = NotesStore(
        settings.notes_dir,
        today=partial(today_in, settings.timezone),
        max_chars=settings.notes_mcp_max_chars,
    )
    mcp = new_server("alaska-notes", INSTRUCTIONS, settings.notes_mcp_host, settings.notes_mcp_port)

    @mcp.tool()
    def get_day(date: str, ctx: Context[Any, Any, Any]) -> str:
        """Return the daily digest for one day.

        Args:
            date: The day as YYYY-MM-DD (Europe/London), e.g. "2026-11-26".
        """
        try:
            email = caller_email(ctx)
        except ValueError as exc:
            return f"error: {exc}"
        return store.get_day(email, date)

    @mcp.tool()
    def get_week(week: str, ctx: Context[Any, Any, Any]) -> str:
        """Return the weekly rollup for an ISO week, or that week's dailies if the
        rollup isn't written yet.

        Args:
            week: "YYYY-Www" (e.g. "2026-W48"), or "this" / "last".
        """
        try:
            email = caller_email(ctx)
        except ValueError as exc:
            return f"error: {exc}"
        return store.get_week(email, week)

    @mcp.tool()
    def list_recent(ctx: Context[Any, Any, Any], n: int = 14) -> str:
        """List the most recent days that have notes, with each day's first summary line.

        Args:
            n: How many days to list (1-90, default 14).
        """
        try:
            email = caller_email(ctx)
        except ValueError as exc:
            return f"error: {exc}"
        return store.list_recent(email, n)

    @mcp.tool()
    def search_notes(query: str, ctx: Context[Any, Any, Any], limit: int = 5) -> str:
        """Case-insensitive keyword search across all daily and weekly notes, newest first.

        Args:
            query: Word or phrase to find (at least 2 characters).
            limit: Maximum number of matches (1-20, default 5).
        """
        try:
            email = caller_email(ctx)
        except ValueError as exc:
            return f"error: {exc}"
        return store.search_notes(email, query, limit)

    @mcp.tool()
    def get_inbox(ctx: Context[Any, Any, Any]) -> str:
        """Return candidate long-term facts the nightly digest spotted but did NOT
        save to memory. Use when the owner asks what's pending review; save a fact
        to memory only after the owner confirms it."""
        try:
            email = caller_email(ctx)
        except ValueError as exc:
            return f"error: {exc}"
        return store.get_inbox(email)

    return mcp


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    logger.info(
        "starting notes-mcp",
        extra={"data": {"notes_dir": str(settings.notes_dir), "port": settings.notes_mcp_port}},
    )
    build_server(settings).run(transport="streamable-http")


if __name__ == "__main__":
    main()
