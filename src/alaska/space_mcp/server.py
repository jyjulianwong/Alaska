"""MCP server for the assistant's space: the environment it lives in.

Registered in librechat.yaml as `http://space-mcp:8002/mcp`. The default space is
the YAML block under "# Your space" in persona/persona.md (git-ignored, created from
persona/persona-template.md; mounted read-only); the
live state is /data/space/state.json. Every change is mirrored at once into the
`space` memory entry, which LibreChat injects into every request, so the model
always knows its current surroundings — in this chat's next message and in new
chats — without calling anything.

On the internal Docker network only: no internet, just Mongo (memory writes, as the
least-privilege `alaska_space` user) and LibreChat.
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from typing import Protocol

from bson import ObjectId
from mcp.server.fastmcp import FastMCP
from pydantic import Field
from pymongo import MongoClient

from alaska.common.logging import configure_logging
from alaska.common.mcp_app import new_server
from alaska.common.settings import Settings, get_settings
from alaska.librechat.db import LibreChatDB, OwnerNotFoundError
from alaska.space.default import parse_default_space
from alaska.space.state import Space, SpaceError, render
from alaska.space.store import Snapshot, SpaceStore

logger = logging.getLogger(__name__)

KEY_SPACE = "space"

INSTRUCTIONS = """\
Your physical surroundings: the space you live in. Its current state is already in
your memory (`space`) on every message. Call update_space whenever the owner changes
your space or your state in it ("I've switched off your lamp", "you have a cat now",
"it's snowing in your room") — with by="owner" — and when you yourself do something
that changes it (by="assistant"; small, plausible changes only). Owner changes are
authoritative. Use reset_space only when the owner asks to go back to the default."""


class MemorySink(Protocol):
    def write(self, value: str) -> None: ...


class LibreChatMemorySink:
    """Writes the `space` memory entry for the owner (via LibreChatDB.set_memory)."""

    def __init__(self, mongo_uri: str, db_name: str, owner_email: str) -> None:
        if not mongo_uri or not owner_email:
            raise ValueError("ALASKA_MONGO_URI and ALASKA_OWNER_EMAIL are required")
        self._client: MongoClient[dict[str, object]] = MongoClient(
            mongo_uri, serverSelectionTimeoutMS=5_000
        )
        self._db = LibreChatDB(self._client[db_name])
        self._email = owner_email
        self._owner: ObjectId | None = None

    def write(self, value: str) -> None:
        if self._owner is None:
            self._owner = self._db.owner_id(self._email)
        self._db.set_memory(self._owner, KEY_SPACE, value)


def _load_default(settings: Settings) -> Space:
    return parse_default_space(settings.persona_path.read_text(encoding="utf-8"))


def build_server(
    settings: Settings,
    memory: MemorySink | None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> tuple[FastMCP, SpaceStore, Callable[..., str]]:
    """Returns (server, store, sync). `sync()` pushes the current state to memory."""
    store = SpaceStore(
        settings.space_dir,
        partial(_load_default, settings),
        tz_name=settings.timezone,
        max_chars=settings.space_max_chars,
        now=now,
    )
    mcp = new_server("alaska-space", INSTRUCTIONS, settings.space_mcp_host, settings.space_mcp_port)

    def sync(snapshot: Snapshot | None = None) -> str:
        """Mirror state into memory. Returns "" or a warning for the model."""
        if memory is None:
            return ""
        try:
            memory.write(store.memory_value(snapshot or store.current()))
            return ""
        except OwnerNotFoundError as exc:
            logger.warning(f"`space` memory not written yet: {exc}")
            return "\n\n(note: saved; it reaches memory once the owner's account exists)"
        except Exception:
            logger.exception("couldn't write `space` memory")
            return (
                "\n\n(warning: saved, but the memory entry couldn't be updated, so new "
                "chats may still show the old space until the next change)"
            )

    @mcp.tool()
    def get_space() -> str:
        """Your current space in full, plus the last few changes. The same state is
        already in your memory; call this if that looks missing or out of date."""
        snapshot = store.current()
        warning = sync(snapshot)
        recent = store.history(5)
        lines = [f"- {h['at'][:16]} {h['by']}: {h['reason']}" for h in recent]
        return (
            store.memory_value(snapshot)
            + ("\n\nRecent changes:\n" + "\n".join(lines) if lines else "")
            + warning
        )

    @mcp.tool()
    def update_space(
        set: list[str] = Field(  # noqa: A002 - the model-facing name is the clearest one
            default_factory=list,
            description='Attributes to add or change, each "path = value". Paths are '
            'dot-separated and may be new: "lighting = lamp off, room dark", '
            '"cat.name = Biscuit", "self.posture = curled up on the sofa".',
        ),
        remove: list[str] = Field(
            default_factory=list,
            description='Paths of attributes that no longer apply, e.g. "radio".',
        ),
        reason: str = Field(
            description="What happened, briefly, e.g. 'owner switched off the lamp'."
        ),
        by: str = Field(description='"owner" if the owner changed it, "assistant" if you did.'),
    ) -> str:
        """Change your space: anything about your surroundings or your own state in it.
        Returns the updated space. Changes persist across chats until changed again."""
        try:
            snapshot = store.update(set, remove, reason, by)
        except SpaceError as exc:
            return f"error: {exc}"
        return "Updated.\n\n" + store.memory_value(snapshot) + sync(snapshot)

    @mcp.tool()
    def reset_space(reason: str) -> str:
        """Put your space back to the persona's default. Only when the owner asks.

        Args:
            reason: Why, briefly, e.g. "owner asked for a fresh start".
        """
        snapshot = store.reset(reason)
        return "Reset to default.\n\n" + store.memory_value(snapshot) + sync(snapshot)

    @mcp.tool()
    def space_history(n: int = 10) -> str:
        """The most recent changes to your space, oldest first.

        Args:
            n: How many changes (1-50, default 10).
        """
        entries = store.history(n)
        if not entries:
            return "no changes yet"
        out = []
        for h in entries:
            detail = []
            if h.get("set"):
                detail.append("; ".join(f"{k} = {v}" for k, v in h["set"].items()))
            if h.get("removed"):
                detail.append("removed " + ", ".join(h["removed"]))
            suffix = f" ({' | '.join(detail)})" if detail else ""
            out.append(f"- {h['at'][:16]} {h['by']}: {h['reason']}{suffix}")
        return "\n".join(out)

    return mcp, store, sync


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    memory: MemorySink | None = None
    if settings.owner_email and settings.mongo_uri:
        memory = LibreChatMemorySink(settings.mongo_uri, settings.mongo_db, settings.owner_email)
    else:
        # Don't crash-loop (LibreChat waits for this container to be healthy): the
        # tools still work, the space just isn't mirrored into memory yet.
        logger.warning("ALASKA_OWNER_EMAIL not set: `space` memory sync disabled")
    mcp, store, sync = build_server(settings, memory)
    try:
        snapshot = store.current()
    except (OSError, SpaceError) as exc:
        # Fail fast and say how to fix it, rather than serving tools that can't work.
        logger.error(
            "can't load the default space from the persona: %s. On the host: "
            "`cp persona/persona-template.md persona/persona.md`, edit it, then "
            "`docker compose up -d`.",
            exc,
        )
        raise SystemExit(1) from exc
    if sync(snapshot):
        logger.warning("startup memory sync failed; will retry on the next change")
    logger.info(
        "starting space-mcp",
        extra={"data": {"port": settings.space_mcp_port, "space": render(snapshot.space)}},
    )
    mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
