"""Everything that knows LibreChat's Mongo schema lives in this one module.

Verified against LibreChat v0.8.9 (packages/data-schemas/src/schema/):

- `users`          — `_id` (ObjectId), `email`
- `conversations`  — `conversationId` (str), `user` (str: the user's ObjectId hex),
                     `title` (default "New Chat" until the title model names it),
                     `isTemporary`, `createdAt`/`updatedAt` (timestamps)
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
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import tiktoken
from bson import ObjectId
from pymongo.database import Database

logger = logging.getLogger(__name__)

# Per-message cap: a pasted log or a long tool dump shouldn't crowd out the day.
_MAX_MESSAGE_CHARS = 4000

# LibreChat's placeholder title until the title model has named the chat
# (convo.ts default and SAFE_CONVERSATION_TITLE, v0.8.9).
UNTITLED = "New Chat"
# A title that already starts with a date (ours, or one the owner typed) is left alone.
_DATED_TITLE = re.compile(r"^\d{4}-\d{2}-\d{2}")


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


class UserNotFoundError(LookupError):
    """This email has no LibreChat account (yet). Normal for a freshly configured
    user before they register; callers treat it as "not ready", not as a failure."""


class LibreChatDB:
    def __init__(self, db: Database[dict[str, Any]]) -> None:
        self._db = db

    def user_id(self, email: str) -> ObjectId:
        user = self._db["users"].find_one({"email": email.lower()}, {"_id": 1})
        if user is None:
            raise UserNotFoundError(
                f"no LibreChat account for {email!r} yet. Register with that email "
                "(or fix it in .env/persona/<email>.md); this retries automatically"
            )
        user_id: ObjectId = user["_id"]
        return user_id

    def all_user_emails(self) -> list[str]:
        """Every registered user's email, lowercased, de-duplicated, sorted.

        This is how ALASKA discovers who has an account: multi-user support has no
        separate allow-list — closed registration (ALLOW_REGISTRATION=false) is the
        actual gate on who gets a full digest/notes/space footprint.
        """
        emails = {
            str(doc["email"]).lower()
            for doc in self._db["users"].find(
                {"email": {"$exists": True, "$ne": None}}, {"email": 1}
            )
            if doc.get("email")
        }
        return sorted(emails)

    def conversations_between(
        self, user: ObjectId, start: datetime, end: datetime
    ) -> list[Conversation]:
        """Messages with `start <= createdAt < end`, grouped by conversation.

        Temporary chats are excluded: the user opted out of keeping them, so they
        don't belong in long-lived notes either.
        """
        cursor = (
            self._db["messages"]
            .find(
                {
                    "user": str(user),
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
                {"conversationId": {"$in": list(by_id)}, "user": str(user)},
                {"conversationId": 1, "title": 1, "isTemporary": 1},
            )
            for doc in titles:
                if doc.get("isTemporary"):
                    by_id.pop(doc["conversationId"], None)
                elif doc["conversationId"] in by_id:
                    by_id[doc["conversationId"]].title = str(doc.get("title") or "")
        return list(by_id.values())

    def memory_token_totals(self, user: ObjectId) -> int:
        """Total tokenCount of the user's shared-pool memory (what tokenLimit caps)."""
        total = 0
        for doc in self._db["memoryentries"].find(
            {"userId": user, "agentId": None}, {"tokenCount": 1}
        ):
            total += int(doc.get("tokenCount") or 0)
        return total

    # ---------------------------------------------------------------------------
    # MEMORY WRITE — the one place this project writes to LibreChat's database.
    #
    # LibreChat has a REST API for memories (api/server/routes/memories.js), but it
    # sits behind `requireJwtAuth`, i.e. a logged-in session; a headless job would
    # have to store the owner's password and replay the login. So the job writes the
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
    # If an upgrade changes the schema, fix it HERE. The only other write is
    # `prefix_titles_with_date` below.
    # ---------------------------------------------------------------------------
    def set_memory(self, user: ObjectId, key: str, value: str) -> int:
        token_count = count_tokens(value)
        self._db["memoryentries"].update_one(
            {"userId": user, "key": key, "agentId": None},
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

    # ---------------------------------------------------------------------------
    # TITLE WRITE — the second (and last) place this project writes LibreChat's DB.
    #
    # The owner wants chat titles to start with the chat's date, "2026-11-27: …".
    # LibreChat v0.8.9 can't do it: the title prompt only gets `{convo}` (no date
    # variable), and nothing rewrites a title after it's generated. So the scheduler
    # renames titled chats here, using the same update LibreChat's own rename does
    # (`title` on the `conversations` document). `updatedAt` is left alone so the
    # chat doesn't jump to the top of the sidebar. The Mongo user can update
    # `conversations` but not insert or delete (mongo/init/01-create-users.js).
    # ---------------------------------------------------------------------------
    def prefix_titles_with_date(self, user: ObjectId, tz_name: str) -> int:
        """Prefix every titled, undated chat of the user's with its creation date.

        Skips temporary chats and chats still called "New Chat" (the title model
        hasn't named them yet). Each update matches the title it read, so a rename
        that lands in between wins and is picked up on the next run. Returns how
        many titles changed.
        """
        tz = ZoneInfo(tz_name)
        changed = 0
        cursor = self._db["conversations"].find(
            {
                "user": str(user),
                "isTemporary": {"$ne": True},
                "title": {"$nin": [None, "", UNTITLED], "$not": _DATED_TITLE},
            },
            {"_id": 1, "title": 1, "createdAt": 1},
        )
        for doc in cursor:
            created = doc.get("createdAt")
            if not isinstance(created, datetime):
                continue
            # PyMongo returns naive UTC.
            day = created.replace(tzinfo=UTC).astimezone(tz).date()
            title = str(doc["title"])
            result = self._db["conversations"].update_one(
                {"_id": doc["_id"], "title": title},
                {"$set": {"title": f"{day.isoformat()}: {title}"}},
            )
            changed += result.modified_count
        return changed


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
