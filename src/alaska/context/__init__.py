"""Situational context library: geocoding, local time, weather, and the home location.

Shared by the context MCP server (on-demand tools) and the `now` memory refresher
(always-in-context summary). Depends on httpx only, never on mcp or pymongo.
"""
