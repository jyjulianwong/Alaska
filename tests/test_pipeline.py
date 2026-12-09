from datetime import date, datetime
from pathlib import Path

from bson import ObjectId

from alaska.common.markdown import split_front_matter
from alaska.common.notes_paths import IsoWeek
from alaska.digest.pipeline import Digester
from alaska.librechat.db import Conversation, Message
from tests.conftest import TEST_USER_EMAIL

OWNER = ObjectId()

DIGEST_BODY = """## Summary
The owner booked a pottery class for Sam.

## Events and topics
- Sam's birthday.

## Decisions
- Pottery class voucher.

## Open loops / to-dos
- None

## New facts about the owner
- Sam is the owner's sister. (unconfirmed)
"""


class FakeStore:
    def __init__(self, conversations: list[Conversation]) -> None:
        self.conversations = conversations
        self.memory: dict[str, str] = {}
        self.queries: list[tuple[datetime, datetime]] = []

    def user_id(self, email: str) -> ObjectId:
        assert email == TEST_USER_EMAIL
        return OWNER

    def conversations_between(
        self, user: ObjectId, start: datetime, end: datetime
    ) -> list[Conversation]:
        self.queries.append((start, end))
        return self.conversations

    def set_memory(self, user: ObjectId, key: str, value: str) -> int:
        self.memory[key] = value
        return len(value.split())

    def memory_token_totals(self, user: ObjectId) -> int:
        return 3000  # over the limit, to exercise the warning path


class FakeLLM:
    def __init__(self, reply: str = DIGEST_BODY) -> None:
        self.reply = reply
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str, *, max_tokens: int = 2000) -> str:
        self.calls.append((system, user))
        return self.reply


def _convo() -> Conversation:
    return Conversation(
        "c1",
        "Birthday",
        [
            Message(datetime(2026, 11, 26, 18, 5), True, "User", "Pottery for Sam?"),
            Message(datetime(2026, 11, 26, 18, 6), False, "ALASKA", "Fine. Book it."),
        ],
    )


def _digester(notes_root: Path, store: FakeStore, llm: FakeLLM) -> Digester:
    return Digester(store, llm, notes_root=notes_root, tz_name="Europe/London")


def test_render_transcript_uses_fixed_role_labels_not_in_dialogue_names(
    notes_root: Path, notes_dir: Path
) -> None:
    # Regression for the digest conflating the owner's own name with a name the
    # persona gave the assistant: the speaker label must never come from LibreChat's
    # agent display name (here "Chloe"), only from who actually sent the message.
    convo = Conversation(
        "c1",
        "Intro",
        [
            Message(datetime(2026, 11, 26, 18, 5), True, "User", "Hi, I'm Miyuki."),
            Message(datetime(2026, 11, 26, 18, 6), False, "Chloe", "Hi Miyuki, I'm Chloe."),
        ],
    )
    store, llm = FakeStore([convo]), FakeLLM()
    _digester(notes_root, store, llm).daily(TEST_USER_EMAIL, date(2026, 11, 26))

    transcript = llm.calls[0][1]
    assert "[18:05] Owner: Hi, I'm Miyuki." in transcript
    assert "[18:06] Assistant: Hi Miyuki, I'm Chloe." in transcript
    assert "Chloe:" not in transcript  # "Chloe" only ever appears inside the dialogue


def test_daily_writes_note_with_front_matter_and_inbox(notes_root: Path, notes_dir: Path) -> None:
    store, llm = FakeStore([_convo()]), FakeLLM()
    path = _digester(notes_root, store, llm).daily(TEST_USER_EMAIL, date(2026, 11, 26))

    assert path == notes_dir / "daily" / "2026-11-26.md"
    fields, body = split_front_matter(path.read_text())
    assert fields == {"date": "2026-11-26", "type": "daily", "conversations": "1"}
    assert body.startswith("## Summary\nThe owner booked")

    transcript = llm.calls[0][1]
    assert "## Conversation 1: Birthday (18:05–18:06)" in transcript
    assert "[18:05] Owner: Pottery for Sam?" in transcript
    assert "[18:06] Assistant: Fine. Book it." in transcript

    inbox = (notes_dir / "inbox.md").read_text()
    assert "## 2026-11-26\n- Sam is the owner's sister. (unconfirmed)" in inbox
    assert "## 2026-11-23" in inbox  # existing entries kept


def test_daily_is_idempotent(notes_root: Path, notes_dir: Path) -> None:
    digester = _digester(notes_root, FakeStore([_convo()]), FakeLLM())
    digester.daily(TEST_USER_EMAIL, date(2026, 11, 26))
    first = (notes_dir / "daily" / "2026-11-26.md").read_text()
    digester.daily(TEST_USER_EMAIL, date(2026, 11, 26))
    assert (notes_dir / "daily" / "2026-11-26.md").read_text() == first
    assert (notes_dir / "inbox.md").read_text().count("## 2026-11-26") == 1


def test_daily_skips_empty_day(notes_root: Path, notes_dir: Path) -> None:
    llm = FakeLLM()
    digester = _digester(notes_root, FakeStore([]), llm)
    assert digester.daily(TEST_USER_EMAIL, date(2026, 11, 24)) is None
    assert not (notes_dir / "daily" / "2026-11-24.md").exists()
    assert llm.calls == []


def test_daily_strips_model_added_front_matter(notes_root: Path, notes_dir: Path) -> None:
    llm = FakeLLM("---\ndate: wrong\n---\n" + DIGEST_BODY)
    path = _digester(notes_root, FakeStore([_convo()]), llm).daily(
        TEST_USER_EMAIL, date(2026, 11, 26)
    )
    assert path is not None
    assert path.read_text().count("---\n") == 2
    assert "date: wrong" not in path.read_text()


def test_inbox_ignores_none(notes_root: Path, notes_dir: Path) -> None:
    llm = FakeLLM(DIGEST_BODY.replace("- Sam is the owner's sister. (unconfirmed)", "- None"))
    _digester(notes_root, FakeStore([_convo()]), llm).daily(TEST_USER_EMAIL, date(2026, 11, 26))
    assert "2026-11-26" not in (notes_dir / "inbox.md").read_text()


def test_weekly_reads_that_weeks_dailies(notes_root: Path, notes_dir: Path) -> None:
    llm = FakeLLM("## Summary\nA week.\n\n## Themes\n- Trips.")
    digester = _digester(notes_root, FakeStore([]), llm)
    path = digester.weekly(TEST_USER_EMAIL, IsoWeek(2026, 48))
    assert path == notes_dir / "weekly" / "2026-W48.md"
    fields, _ = split_front_matter(path.read_text())
    assert fields == {"week": "2026-W48", "type": "weekly", "days": "2"}
    user = llm.calls[0][1]
    assert "# 2026-11-23 (Monday)" in user and "# 2026-11-25 (Wednesday)" in user
    assert digester.weekly(TEST_USER_EMAIL, IsoWeek(2026, 10)) is None


def test_refresh_memory_sets_job_keys_with_dates(notes_root: Path, notes_dir: Path) -> None:
    store, llm = FakeStore([]), FakeLLM("Short summary.")
    _digester(notes_root, store, llm).refresh_memory(TEST_USER_EMAIL, date(2026, 11, 25))
    assert store.memory["yesterday"] == "Wed 25 Nov 2026: Short summary."
    assert store.memory["this_week"] == (
        "Week 2026-W48 (Mon 23 Nov–Wed 25 Nov 2026): Short summary."
    )
    assert "150" in llm.calls[0][0] and "200" in llm.calls[1][0]


def test_refresh_memory_without_notes(notes_root: Path, notes_dir: Path) -> None:
    store, llm = FakeStore([]), FakeLLM()
    _digester(notes_root, store, llm).refresh_memory(TEST_USER_EMAIL, date(2026, 3, 4))
    assert store.memory["yesterday"] == "Wed 04 Mar 2026: no chats that day."
    assert store.memory["this_week"].endswith("no chats so far.")
    assert llm.calls == []


def test_run_rolls_up_on_sunday(notes_root: Path, notes_dir: Path) -> None:
    store, llm = FakeStore([_convo()]), FakeLLM()
    _digester(notes_root, store, llm).run(TEST_USER_EMAIL, date(2026, 11, 29))  # a Sunday
    assert (notes_dir / "daily" / "2026-11-29.md").exists()
    assert (notes_dir / "weekly" / "2026-W48.md").exists()
    assert set(store.memory) == {"yesterday", "this_week"}
    # Query window is local midnight to midnight.
    start, end = store.queries[0]
    assert (start.isoformat(), end.isoformat()) == (
        "2026-11-29T00:00:00+00:00",
        "2026-11-30T00:00:00+00:00",
    )


def test_two_users_digests_are_isolated(notes_root: Path, notes_dir: Path) -> None:
    """The regression that actually matters: digesting one user never writes into,
    or reads from, another user's notes directory."""
    other_email = "other@example.com"

    class OtherStore(FakeStore):
        def user_id(self, email: str) -> ObjectId:
            assert email == other_email
            return ObjectId()

    digester = _digester(notes_root, FakeStore([_convo()]), FakeLLM())
    digester.daily(TEST_USER_EMAIL, date(2026, 11, 26))

    other_llm = FakeLLM("## Summary\nSomeone else's day.\n")
    other_digester = _digester(notes_root, OtherStore([_convo()]), other_llm)
    other_path = other_digester.daily(other_email, date(2026, 11, 26))

    assert other_path == notes_root / other_email / "daily" / "2026-11-26.md"
    # The first user's own digest, from the first LLM reply, is untouched.
    assert "Someone else's day" not in (notes_dir / "daily" / "2026-11-26.md").read_text()
    assert "The owner booked" in (notes_dir / "daily" / "2026-11-26.md").read_text()
    assert "The owner booked" not in other_path.read_text()
