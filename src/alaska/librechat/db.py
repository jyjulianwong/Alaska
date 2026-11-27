"""Everything that knows LibreChat's Mongo schema lives in this one module.

Verified against LibreChat v0.8.9 (packages/data-schemas/src/schema/):

- `users`          — `_id` (ObjectId), `email`
- `conversations`  — `conversationId` (str), `user` (str: the user's ObjectId hex),
                     `title`, `isTemporary`, `createdAt`/`updatedAt` (timestamps)
- `messages`       — `messageId`, `conversationId`, `user` (str), `sender`,
                     `isCreatedByUser` (bool), `text` (str), `content` (list of parts:
                     {"type": "text", "text": ...}, {"type": "tool_call", ...},
                     {"type": "think", ...}), `createdAt`
- `memoryentries`  — model `MemoryEntry`: `userId` (ObjectId), `key` (/^[a-z_]+$/),
                     `value` (str), `agentId` (absent = shared personal pool),
                     `tokenCount` (int, o200k_base), `updated_at` (Date)

**After any LibreChat upgrade, re-check this docstring against the new schema files
and re-run tests/test_librechat_db.py** — see README "Upgrading LibreChat".
"""

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import tiktoken
from bson import ObjectId
from pymongo.database import Database

logger = logging.getLogger(__name__)

# Per-message cap: a pasted log or a long tool dump shouldn't crowd out the day.
_MAX_MESSAGE_CHARS = 4000


@dataclass
class Message:
    created_at: datetime
    from_owner: bool
    sender: str
    text: str


@dataclass
class Conversation:
    conversation_id: str
    title: str
    messages: list[Message] = field(default_factory=list)


class OwnerNotFoundError(LookupError):
    """ALASKA_OWNER_EMAIL has no LibreChat account (yet). Normal on a fresh setup
    until the owner registers; callers treat it as "not ready", not as a failure."""


class LibreChatDB:
    def __init__(self, db: Database[dict[str, Any]]) -> None:
        self._db = db

    def owner_id(self, email: str) -> ObjectId:
        user = self._db["users"].find_one({"email": email.lower()}, {"_id": 1})
        if user is None:
            raise OwnerNotFoundError(
                f"no LibreChat account for ALASKA_OWNER_EMAIL={email!r} yet. Register "
                "with that email (or fix it in .env); this retries automatically"
            )
        owner: ObjectId = user["_id"]
        return owner

    def conversations_between(
        self, owner: ObjectId, start: datetime, end: datetime
    ) -> list[Conversation]:
        """Messages with `start <= createdAt < end`, grouped by conversation.

        Temporary chats are excluded: the owner opted out of keeping them, so they
        don't belong in long-lived notes either.
        """
        cursor = (
            self._db["messages"]
            .find(
                {
                    "user": str(owner),
                    "createdAt": {"$gte": _utc_naive(start), "$lt": _utc_naive(end)},
                    "isTemporary": {"$ne": True},
                },
                {
                    "conversationId": 1,
                    "createdAt": 1,
                    "isCreatedByUser": 1,
                    "sender": 1,
                    "text": 1,
                    "content": 1,
                },
            )
            .sort("createdAt", 1)
        )

        by_id: dict[str, Conversation] = {}
        for doc in cursor:
            text = message_text(doc)
            if not text:
                continue
            convo_id = str(doc["conversationId"])
            convo = by_id.setdefault(convo_id, Conversation(convo_id, ""))
            convo.messages.append(
                Message(
                    created_at=doc["createdAt"],
                    from_owner=bool(doc.get("isCreatedByUser")),
                    sender=str(doc.get("sender") or ""),
                    text=text,
                )
            )

        if by_id:
            titles = self._db["conversations"].find(
                {"conversationId": {"$in": list(by_id)}, "user": str(owner)},
                {"conversationId": 1, "title": 1, "isTemporary": 1},
            )
            for doc in titles:
                if doc.get("isTemporary"):
                    by_id.pop(doc["conversationId"], None)
                elif doc["conversationId"] in by_id:
                    by_id[doc["conversationId"]].title = str(doc.get("title") or "")
        return list(by_id.values())

    def memory_token_totals(self, owner: ObjectId) -> int:
        """Total tokenCount of the owner's shared-pool memory (what tokenLimit caps)."""
        total = 0
        for doc in self._db["memoryentries"].find(
            {"userId": owner, "agentId": None}, {"tokenCount": 1}
        ):
            total += int(doc.get("tokenCount") or 0)
        return total

    # ---------------------------------------------------------------------------
    # MEMORY WRITE — the one place this project writes to LibreChat's database.
    #
    # LibreChat has a REST API for memories (api/server/routes/memories.js), but it
    # sits behind `requireJwtAuth`, i.e. an interactive login session — with 2FA on
    # (spec 5.7) there is no clean headless way to obtain one. So the job writes the
    # `memoryentries` collection directly, mirroring exactly what LibreChat's own
    # `setMemory` does (packages/data-schemas/src/methods/memory.ts, v0.8.9):
    #
    #   MemoryEntry.findOneAndUpdate(
    #     { userId, key, agentId: null },
    #     { value, tokenCount, updated_at: new Date() },
    #     { upsert: true })
    #
    # with tokenCount from `countTokens` = tiktoken o200k_base
    # (packages/api/src/utils/tokenizer.ts). The Mongo user this job runs as can
    # only insert/update this one collection (mongo/init/01-create-users.js).
    #
    # If an upgrade changes the schema, fix it HERE — nothing else writes Mongo.
    # ---------------------------------------------------------------------------
    def set_memory(self, owner: ObjectId, key: str, value: str) -> int:
        token_count = count_tokens(value)
        self._db["memoryentries"].update_one(
            {"userId": owner, "key": key, "agentId": None},
            {
                "$set": {
                    "value": value,
                    "tokenCount": token_count,
                    "updated_at": datetime.now(UTC).replace(tzinfo=None),
                }
            },
            upsert=True,
        )
        return token_count


_ENCODING: tiktoken.Encoding | None = None


def count_tokens(text: str) -> int:
    global _ENCODING
    if _ENCODING is None:
        _ENCODING = tiktoken.get_encoding("o200k_base")
    return len(_ENCODING.encode(text))


def message_text(doc: dict[str, Any]) -> str:
    """The human-readable text of a message, minus tool calls and reasoning.

    Agent messages keep their text in `content` parts and often leave `text` empty;
    plain endpoint messages use `text`. Tool calls and "think" parts are dropped —
    that is the "tool noise" the digest prompt is told to ignore anyway.
    """
    text = str(doc.get("text") or "").strip()
    if not text:
        parts = doc.get("content") or []
        chunks = []
        for part in parts:
            if isinstance(part, dict) and part.get("type") == "text":
                value = part.get("text")
                # Older shapes nest the string as {"text": {"value": "..."}}.
                if isinstance(value, dict):
                    value = value.get("value")
                if isinstance(value, str) and value.strip():
                    chunks.append(value.strip())
        text = "\n\n".join(chunks)
    if len(text) > _MAX_MESSAGE_CHARS:
        text = text[:_MAX_MESSAGE_CHARS] + " […]"
    return text


def _utc_naive(moment: datetime) -> datetime:
    # PyMongo stores/compares BSON dates as UTC; naive UTC avoids tz-aware surprises
    # across driver settings.
    return moment.astimezone(UTC).replace(tzinfo=None)
