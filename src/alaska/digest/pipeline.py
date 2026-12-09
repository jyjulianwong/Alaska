"""Daily digest, weekly rollup and memory refresh — the orchestration, minus I/O details.

One Digester serves every registered user: every public method takes a leading
`user_email`, resolves that user's own notes subdirectory
(common/user_paths.py:user_notes_dir) and their own LibreChat user id, and touches
nothing outside either. There is no method that runs without an email, and no
"the" owner cached on the instance.

Database and model access come in through the two Protocols below, so tests drive
the whole pipeline with fakes (tests/test_pipeline.py).
"""

import logging
import re
from datetime import UTC, date, datetime
from importlib import resources
from pathlib import Path
from typing import Protocol
from zoneinfo import ZoneInfo

from bson import ObjectId

from alaska.common.markdown import get_section, render_front_matter, split_front_matter
from alaska.common.notes_paths import (
    IsoWeek,
    daily_path,
    day_bounds,
    inbox_path,
    weekly_path,
)
from alaska.common.user_paths import user_notes_dir
from alaska.librechat.db import Conversation

logger = logging.getLogger(__name__)

# LibreChat memory keys owned by this job (librechat.yaml `memory.validKeys`). The
# memory agent is instructed never to write them; the job never writes any other key.
KEY_YESTERDAY = "yesterday"
KEY_THIS_WEEK = "this_week"

_INBOX_HEADER = """\
# Memory inbox

Candidate long-term facts spotted by the nightly digest. Nothing here is in memory
yet. To keep one, tell ALASKA "remember that …" (or add it under Settings →
Personalisation → Memories); then delete it from this file. ALASKA can read this
file through the `get_inbox` tool.
"""
_NONE_RE = re.compile(r"^[-*\s]*(none|nothing|n/?a)\.?\s*$", re.IGNORECASE)


class TranscriptStore(Protocol):
    def user_id(self, email: str) -> ObjectId: ...

    def conversations_between(
        self, user: ObjectId, start: datetime, end: datetime
    ) -> list[Conversation]: ...

    def set_memory(self, user: ObjectId, key: str, value: str) -> int: ...

    def memory_token_totals(self, user: ObjectId) -> int: ...


class LLM(Protocol):
    def complete(self, system: str, user: str, *, max_tokens: int = 2000) -> str: ...


def load_prompt(name: str) -> str:
    return resources.files("alaska.digest").joinpath("prompts", f"{name}.md").read_text("utf-8")


class Digester:
    def __init__(
        self,
        store: TranscriptStore,
        llm: LLM,
        *,
        notes_root: Path,
        tz_name: str,
        max_transcript_chars: int = 400_000,
        memory_token_limit: int = 2000,
    ) -> None:
        self._store = store
        self._llm = llm
        self._notes_root = notes_root
        self._tz_name = tz_name
        self._tz = ZoneInfo(tz_name)
        self._max_chars = max_transcript_chars
        self._memory_token_limit = memory_token_limit
        self._user_ids: dict[str, ObjectId] = {}

    # ------------------------------------------------------------------ entry

    def run(self, user_email: str, day: date) -> None:
        """The nightly job: digest `day` (normally yesterday) for one user, roll up
        the week if `day` was a Sunday, then refresh their two job-owned memory keys."""
        self.daily(user_email, day)
        if day.isoweekday() == 7:
            self.weekly(user_email, IsoWeek.of(day))
        self.refresh_memory(user_email, day)

    # ------------------------------------------------------------------ daily

    def daily(self, user_email: str, day: date) -> Path | None:
        notes_dir = user_notes_dir(self._notes_root, user_email)
        start, end = day_bounds(day, self._tz_name)
        conversations = self._store.conversations_between(self._user_id(user_email), start, end)
        if not conversations:
            logger.info("no messages, skipping daily digest", extra={"data": {"date": str(day)}})
            return None

        transcript = self._render_transcript(day, conversations)
        body = self._llm.complete(load_prompt("daily_digest"), transcript, max_tokens=2000)
        front = render_front_matter(
            {"date": day.isoformat(), "type": "daily", "conversations": len(conversations)}
        )
        path = daily_path(notes_dir, day)
        _write(path, f"{front}{_strip_front_matter(body)}\n")
        self._update_inbox(notes_dir, day, body)
        logger.info(
            "wrote daily digest",
            extra={"data": {"path": str(path), "conversations": len(conversations)}},
        )
        return path

    # ----------------------------------------------------------------- weekly

    def weekly(self, user_email: str, week: IsoWeek) -> Path | None:
        notes_dir = user_notes_dir(self._notes_root, user_email)
        dailies = self._dailies(notes_dir, week)
        if not dailies:
            logger.info("no dailies, skipping weekly rollup", extra={"data": {"week": str(week)}})
            return None
        user = f"ISO week {week} ({_span(week)})\n\n" + "\n\n".join(
            f"# {day.isoformat()} ({day:%A})\n\n{body}" for day, body in dailies
        )
        body = self._llm.complete(load_prompt("weekly_rollup"), user, max_tokens=1600)
        front = render_front_matter({"week": str(week), "type": "weekly", "days": len(dailies)})
        path = weekly_path(notes_dir, week)
        _write(path, f"{front}{_strip_front_matter(body)}\n")
        logger.info("wrote weekly rollup", extra={"data": {"path": str(path)}})
        return path

    # ----------------------------------------------------------------- memory

    def refresh_memory(self, user_email: str, day: date) -> None:
        """Sets `yesterday` from `day`'s digest and `this_week` from `day`'s ISO week,
        for one user.

        Values are prefixed with the dates they cover, so if the job stops running
        the model can see the memory is stale rather than trusting it.
        """
        notes_dir = user_notes_dir(self._notes_root, user_email)
        user_id = self._user_id(user_email)
        prompt = load_prompt("memory_refresh")

        daily = _read_body(daily_path(notes_dir, day))
        if daily:
            summary = self._llm.complete(
                prompt.replace("{word_limit}", "150"), daily, max_tokens=400
            )
            yesterday = f"{day:%a %d %b %Y}: {summary}"
        else:
            yesterday = f"{day:%a %d %b %Y}: no chats that day."

        week = IsoWeek.of(day)
        dailies = self._dailies(notes_dir, week)
        label = f"Week {week} ({_span(week, until=day)})"
        if dailies:
            joined = "\n\n".join(f"# {d:%A %d %b}\n\n{b}" for d, b in dailies)
            summary = self._llm.complete(
                prompt.replace("{word_limit}", "200"), joined, max_tokens=500
            )
            this_week = f"{label}: {summary}"
        else:
            this_week = f"{label}: no chats so far."

        tokens = self._store.set_memory(user_id, KEY_YESTERDAY, yesterday)
        tokens += self._store.set_memory(user_id, KEY_THIS_WEEK, this_week)
        total = self._store.memory_token_totals(user_id)
        logger.info(
            "refreshed memory",
            extra={"data": {"job_tokens": tokens, "total_memory_tokens": total}},
        )
        if total > self._memory_token_limit:
            # LibreChat refuses *new* memories once the total passes tokenLimit, so
            # this user should prune profile/people/etc. in the UI.
            logger.warning(
                "memory over tokenLimit — prune entries in the LibreChat UI",
                extra={"data": {"total": total, "limit": self._memory_token_limit}},
            )

    # ---------------------------------------------------------------- helpers

    def _user_id(self, user_email: str) -> ObjectId:
        user_id = self._user_ids.get(user_email)
        if user_id is None:
            user_id = self._store.user_id(user_email)
            self._user_ids[user_email] = user_id
        return user_id

    def _render_transcript(self, day: date, conversations: list[Conversation]) -> str:
        lines = [f"Date: {day.isoformat()} ({day:%A}), times are {self._tz_name}.", ""]
        for index, convo in enumerate(conversations, start=1):
            first = convo.messages[0].created_at
            last = convo.messages[-1].created_at
            title = convo.title or "untitled"
            lines.append(
                f"## Conversation {index}: {title} ({self._hhmm(first)}–{self._hhmm(last)})"
            )
            for message in convo.messages:
                who = "Owner" if message.from_owner else "Assistant"
                lines.append(f"[{self._hhmm(message.created_at)}] {who}: {message.text}")
            lines.append("")
        text = "\n".join(lines)
        if len(text) > self._max_chars:
            # Keep the end of the day: later turns usually hold the conclusions.
            logger.warning("transcript truncated", extra={"data": {"chars": len(text)}})
            text = "[earlier messages truncated]\n" + text[-self._max_chars :]
        return text

    def _hhmm(self, moment: datetime) -> str:
        # Mongo hands back naive UTC datetimes.
        aware = moment if moment.tzinfo else moment.replace(tzinfo=UTC)
        return aware.astimezone(self._tz).strftime("%H:%M")

    def _dailies(self, notes_dir: Path, week: IsoWeek) -> list[tuple[date, str]]:
        found = []
        for day in week.days():
            body = _read_body(daily_path(notes_dir, day))
            if body:
                found.append((day, body))
        return found

    def _update_inbox(self, notes_dir: Path, day: date, digest_body: str) -> None:
        facts = get_section(digest_body, "New facts")
        lines = [line for line in facts.splitlines() if line.strip()]
        if not lines or all(_NONE_RE.match(line) for line in lines):
            return
        path = inbox_path(notes_dir)
        existing = path.read_text("utf-8") if path.exists() else _INBOX_HEADER
        heading = f"## {day.isoformat()}"
        # Idempotent: replace this day's block if a re-run already wrote one.
        pattern = re.compile(rf"^{re.escape(heading)}\n.*?(?=^## |\Z)", re.MULTILINE | re.DOTALL)
        block = f"{heading}\n" + "\n".join(lines) + "\n\n"
        if pattern.search(existing):
            updated = pattern.sub(lambda _: block, existing)
        else:
            updated = existing.rstrip("\n") + "\n\n" + block
        _write(path, updated.rstrip("\n") + "\n")


def _span(week: IsoWeek, until: date | None = None) -> str:
    days = week.days()
    end = until or days[-1]
    return f"{days[0]:%a %d %b}–{end:%a %d %b %Y}"


def _read_body(path: Path) -> str:
    if not path.is_file():
        return ""
    _, body = split_front_matter(path.read_text("utf-8"))
    return body.strip()


def _strip_front_matter(text: str) -> str:
    # The prompts ask for sections only, but models sometimes add their own header.
    _, body = split_front_matter(text.strip())
    return body.strip()


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(text, encoding="utf-8")
    tmp_path.replace(path)  # atomic: the notes server never sees a half-written file
