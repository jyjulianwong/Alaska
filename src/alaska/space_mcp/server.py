"""MCP server for the assistant's space: the environment it lives in.

Registered in librechat.yaml as `http://space-mcp:8002/mcp`. Each user's default
space is the YAML block under "# Your space" in their own persona/<email>.md
(git-ignored, created from persona/persona-template.md; mounted read-only); their
live state is /data/space/<email>/state.json (common/user_paths.py:user_space_dir).
Every change is mirrored at once into that user's own `space` memory entry, which
LibreChat injects into every request, so the model always knows its current
surroundings — in this chat's next message and in new chats — without calling
anything. Which user a call is for comes from the `X-Alaska-User-Email` header LibreChat
forwards (common/mcp_app.py:caller_email) — there is no default space or user.

On the internal Docker network only: no internet, just Mongo (memory writes, as the
least-privilege `alaska_space` user) and LibreChat.
"""

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from typing import Any, Protocol

from bson import ObjectId
from mcp.server.fastmcp import Context, FastMCP
from pydantic import Field
from pymongo import MongoClient

from alaska.common.logging import configure_logging
from alaska.common.mcp_app import caller_email, new_server
from alaska.common.settings import Settings, get_settings
from alaska.common.user_paths import user_persona_path, user_space_dir
from alaska.librechat.db import LibreChatDB, UserNotFoundError
from alaska.space.default import parse_default_space
from alaska.space.state import Space, SpaceError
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
    def write(self, value: str, user_email: str) -> None: ...


class LibreChatMemorySink:
    """Writes a user's `space` memory entry (via LibreChatDB.set_memory)."""

    def __init__(self, mongo_uri: str, db_name: str) -> None:
        if not mongo_uri:
            raise ValueError("ALASKA_MONGO_URI is required")
        self._client: MongoClient[dict[str, object]] = MongoClient(
            mongo_uri, serverSelectionTimeoutMS=5_000
        )
        self._db = LibreChatDB(self._client[db_name])
        self._user_ids: dict[str, ObjectId] = {}

    def write(self, value: str, user_email: str) -> None:
        user_id = self._user_ids.get(user_email)
        if user_id is None:
            user_id = self._db.user_id(user_email)
            self._user_ids[user_email] = user_id
        self._db.set_memory(user_id, KEY_SPACE, value)


def _load_default(settings: Settings, user_email: str) -> Space:
    persona_path = user_persona_path(settings.persona_dir, user_email)
    return parse_default_space(persona_path.read_text(encoding="utf-8"))


def _persona_load_error(user_email: str, exc: Exception) -> str:
    # No persona (yet) for this user is normal right after their LibreChat account
    # is created, not a reason to fail the whole container — only this call.
    logger.warning(f"no usable persona for {user_email}: {exc}")
    return (
        f"error: can't load your space (no usable persona at persona/{user_email}.md: "
        f"{exc}). On the host: `cp persona/persona-template.md persona/{user_email}.md`, "
        "edit it, no restart needed."
    )


def build_server(
    settings: Settings,
    memory: MemorySink | None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> tuple[FastMCP, Callable[[str], SpaceStore], Callable[..., str]]:
    """Returns (server, store_for, sync). `store_for(email)` lazily builds and caches
    one SpaceStore per user. `sync()` pushes a user's current state to memory."""
    stores: dict[str, SpaceStore] = {}
    lock = threading.Lock()

    def store_for(user_email: str) -> SpaceStore:
        store = stores.get(user_email)
        if store is None:
            with lock:
                store = stores.get(user_email)
                if store is None:
                    store = SpaceStore(
                        user_space_dir(settings.space_dir, user_email),
                        partial(_load_default, settings, user_email),
                        tz_name=settings.timezone,
                        max_chars=settings.space_max_chars,
                        now=now,
                    )
                    stores[user_email] = store
        return store

    mcp = new_server("alaska-space", INSTRUCTIONS, settings.space_mcp_host, settings.space_mcp_port)

    def sync(store: SpaceStore, user_email: str, snapshot: Snapshot | None = None) -> str:
        """Mirror state into memory. Returns "" or a warning for the model."""
        if memory is None:
            return ""
        try:
            memory.write(store.memory_value(snapshot or store.current()), user_email)
            return ""
        except UserNotFoundError as exc:
            logger.warning(f"`space` memory not written yet: {exc}")
            return "\n\n(note: saved; it reaches memory once your account exists)"
        except Exception:
            logger.exception("couldn't write `space` memory")
            return (
                "\n\n(warning: saved, but the memory entry couldn't be updated, so new "
                "chats may still show the old space until the next change)"
            )

    @mcp.tool()
    def get_space(ctx: Context[Any, Any, Any]) -> str:
        """Your current space in full, plus the last few changes. The same state is
        already in your memory; call this if that looks missing or out of date."""
        try:
            email = caller_email(ctx)
        except ValueError as exc:
            return f"error: {exc}"
        store = store_for(email)
        try:
            snapshot = store.current()
        except (OSError, SpaceError) as exc:
            return _persona_load_error(email, exc)
        warning = sync(store, email, snapshot)
        recent = store.history(5)
        lines = [f"- {h['at'][:16]} {h['by']}: {h['reason']}" for h in recent]
        return (
            store.memory_value(snapshot)
            + ("\n\nRecent changes:\n" + "\n".join(lines) if lines else "")
            + warning
        )

    @mcp.tool()
    def update_space(
        ctx: Context[Any, Any, Any],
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
            email = caller_email(ctx)
        except ValueError as exc:
            return f"error: {exc}"
        store = store_for(email)
        try:
            snapshot = store.update(set, remove, reason, by)
        except OSError as exc:
            return _persona_load_error(email, exc)
        except SpaceError as exc:
            return f"error: {exc}"
        return "Updated.\n\n" + store.memory_value(snapshot) + sync(store, email, snapshot)

    @mcp.tool()
    def reset_space(ctx: Context[Any, Any, Any], reason: str) -> str:
        """Put your space back to the persona's default. Only when the owner asks.

        Args:
            reason: Why, briefly, e.g. "owner asked for a fresh start".
        """
        try:
            email = caller_email(ctx)
        except ValueError as exc:
            return f"error: {exc}"
        store = store_for(email)
        try:
            snapshot = store.reset(reason)
        except (OSError, SpaceError) as exc:
            return _persona_load_error(email, exc)
        return "Reset to default.\n\n" + store.memory_value(snapshot) + sync(store, email, snapshot)

    @mcp.tool()
    def space_history(ctx: Context[Any, Any, Any], n: int = 10) -> str:
        """The most recent changes to your space, oldest first.

        Args:
            n: How many changes (1-50, default 10).
        """
        try:
            email = caller_email(ctx)
        except ValueError as exc:
            return f"error: {exc}"
        entries = store_for(email).history(n)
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

    return mcp, store_for, sync


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    memory: MemorySink | None = None
    if settings.mongo_uri:
        memory = LibreChatMemorySink(settings.mongo_uri, settings.mongo_db)
    else:
        # Don't crash-loop (LibreChat waits for this container to be healthy): the
        # tools still work, the space just isn't mirrored into memory yet.
        logger.warning("ALASKA_MONGO_URI not set: `space` memory sync disabled")
    mcp, _store_for, _sync = build_server(settings, memory)
    logger.info("starting space-mcp", extra={"data": {"port": settings.space_mcp_port}})
    mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
