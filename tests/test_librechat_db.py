"""Pins this project's assumptions about LibreChat's Mongo schema (v0.8.9).

If a LibreChat upgrade changes the schema, update librechat_db.py *and* the
documents built here to match the new schema files — see README "Upgrading".
"""

from datetime import datetime
from typing import Any

import mongomock
import pytest
from bson import ObjectId

from alaska.common.notes_paths import day_bounds
from alaska.librechat.db import LibreChatDB, UserNotFoundError, count_tokens, message_text
from tests.conftest import TODAY

OWNER = ObjectId()


def _msg(convo: str, hh: int, mm: int, *, owner: bool, **fields: Any) -> dict[str, Any]:
    # 26 Nov is GMT, so local == UTC; stored as naive UTC like PyMongo returns.
    return {
        "messageId": str(ObjectId()),
        "conversationId": convo,
        "user": str(OWNER),
        "isCreatedByUser": owner,
        "sender": "User" if owner else "ALASKA",
        "createdAt": datetime(2026, 11, 26, hh, mm),
        **fields,
    }


@pytest.fixture
def db() -> Any:
    database: Any = mongomock.MongoClient()["LibreChat"]
    database["users"].insert_one({"_id": OWNER, "email": "owner@example.com"})
    database["conversations"].insert_many(
        [
            {"conversationId": "c1", "user": str(OWNER), "title": "Trains"},
            {"conversationId": "tmp", "user": str(OWNER), "title": "Secret", "isTemporary": True},
        ]
    )
    database["messages"].insert_many(
        [
            _msg("c1", 9, 0, owner=True, text="Which train to Edale?"),
            # Agent replies keep text in content parts; tool calls are dropped.
            _msg(
                "c1",
                9,
                1,
                owner=False,
                text="",
                content=[
                    {"type": "tool_call", "tool_call": {"name": "web_search"}},
                    {"type": "text", "text": "The 08:15 from Piccadilly."},
                ],
            ),
            _msg("tmp", 10, 0, owner=True, text="temporary chat", isTemporary=True),
            _msg("c1", 23, 59, owner=True, text="late"),
            # Outside the day / another user — must not appear.
            {**_msg("c1", 0, 0, owner=True, text="tomorrow"), "createdAt": datetime(2026, 11, 27)},
            {**_msg("c2", 12, 0, owner=True, text="someone else"), "user": str(ObjectId())},
        ]
    )
    return database


def test_user_id(db: Any) -> None:
    store = LibreChatDB(db)
    assert store.user_id("Owner@Example.com") == OWNER
    with pytest.raises(UserNotFoundError, match="Register with that email"):
        store.user_id("nobody@example.com")


def test_all_user_emails(db: Any) -> None:
    other = ObjectId()
    db["users"].insert_many(
        [
            {"_id": other, "email": "Other@Example.com"},
            {"_id": ObjectId()},  # no email yet — excluded, never crashes
        ]
    )
    assert LibreChatDB(db).all_user_emails() == ["other@example.com", "owner@example.com"]


def test_conversations_between(db: Any) -> None:
    start, end = day_bounds(TODAY, "Europe/London")
    convos = LibreChatDB(db).conversations_between(OWNER, start, end)
    assert [c.title for c in convos] == ["Trains"]
    texts = [m.text for m in convos[0].messages]
    assert texts == ["Which train to Edale?", "The 08:15 from Piccadilly.", "late"]
    assert [m.from_owner for m in convos[0].messages] == [True, False, True]


def test_set_memory_matches_librechat_schema(db: Any) -> None:
    store = LibreChatDB(db)
    # An owner-curated entry and an agent-scoped one must be left alone.
    db["memoryentries"].insert_one(
        {"userId": OWNER, "key": "profile", "value": "Lives in Manchester", "tokenCount": 5}
    )
    db["memoryentries"].insert_one(
        {"userId": OWNER, "key": "yesterday", "value": "agent-scoped", "agentId": "agent_x"}
    )

    tokens = store.set_memory(OWNER, "yesterday", "Thu 26 Nov 2026: trains.")
    store.set_memory(OWNER, "yesterday", "Thu 26 Nov 2026: trains, boots.")  # idempotent upsert

    docs = list(db["memoryentries"].find({"userId": OWNER, "key": "yesterday", "agentId": None}))
    assert len(docs) == 1
    doc = docs[0]
    assert doc["value"] == "Thu 26 Nov 2026: trains, boots."
    assert doc["tokenCount"] == count_tokens(doc["value"]) and tokens > 0
    assert isinstance(doc["updated_at"], datetime)
    # Shared personal pool. Mongo copies the `agentId: null` equality from the upsert
    # filter into the new document — exactly what LibreChat's own setMemory does.
    assert doc.get("agentId") is None
    assert db["memoryentries"].find_one({"agentId": "agent_x"})["value"] == "agent-scoped"
    assert db["memoryentries"].find_one({"key": "profile"})["value"] == "Lives in Manchester"
    assert store.memory_token_totals(OWNER) == 5 + doc["tokenCount"]


def test_message_text_shapes() -> None:
    assert message_text({"text": " hi "}) == "hi"
    assert message_text({"content": [{"type": "text", "text": {"value": "nested"}}]}) == "nested"
    assert message_text({"content": [{"type": "think", "think": "hmm"}]}) == ""
    assert message_text({"text": "x" * 5000}).endswith(" […]")


def test_count_tokens_is_o200k() -> None:
    assert count_tokens("hello world") == 2


# --- chat-title dates (the second write) -------------------------------------


def _convo(convo_id: str, title: str | None, created: datetime, **fields: Any) -> dict[str, Any]:
    return {
        "conversationId": convo_id,
        "user": str(OWNER),
        "title": title,
        "createdAt": created,
        "updatedAt": created,
        **fields,
    }


def test_prefix_titles_with_date() -> None:
    database: Any = mongomock.MongoClient()["LibreChat"]
    other = ObjectId()
    database["conversations"].insert_many(
        [
            _convo("named", "Trains to Edale", datetime(2026, 11, 26, 9, 0)),
            # 23:30 UTC on 1 July is 00:30 BST on 2 July: the local date wins.
            _convo("summer", "Late swim", datetime(2026, 7, 1, 23, 30)),
            _convo("untitled", "New Chat", datetime(2026, 11, 26, 9, 0)),
            _convo("dated", "2026-11-20: Already", datetime(2026, 11, 26, 9, 0)),
            _convo("own-date", "2026-12-25 Christmas plans", datetime(2026, 11, 26, 9, 0)),
            _convo("temp", "Secret", datetime(2026, 11, 26, 9, 0), isTemporary=True),
            _convo("no-title", None, datetime(2026, 11, 26, 9, 0)),
            {**_convo("someone-else", "Theirs", datetime(2026, 11, 26, 9, 0)), "user": str(other)},
        ]
    )
    db = LibreChatDB(database)

    assert db.prefix_titles_with_date(OWNER, "Europe/London") == 2
    titles = {d["conversationId"]: d["title"] for d in database["conversations"].find()}
    assert titles == {
        "named": "2026-11-26: Trains to Edale",
        "summer": "2026-07-02: Late swim",
        "untitled": "New Chat",
        "dated": "2026-11-20: Already",
        "own-date": "2026-12-25 Christmas plans",
        "temp": "Secret",
        "no-title": None,
        "someone-else": "Theirs",
    }
    # updatedAt untouched, so the sidebar order doesn't change.
    named = database["conversations"].find_one({"conversationId": "named"})
    assert named["updatedAt"] == datetime(2026, 11, 26, 9, 0)
    # Idempotent.
    assert db.prefix_titles_with_date(OWNER, "Europe/London") == 0
