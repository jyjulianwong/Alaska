"""In-container scheduler, built for a host that sleeps (a laptop).

Host cron can't help on a laptop: if the Mac is asleep at 03:00 the job simply
doesn't happen. This loop runs inside Docker instead, so it's up whenever the stack
is, and it *catches up*, independently for every registered user
(`list_users`, refreshed on every tick so a newly registered user is picked up
without a restart):

- `now` is refreshed every `now_interval` (10 min) per user. After the Mac wakes,
  the first tick sees the interval has passed and refreshes straight away.
- The nightly digest runs for every day since the last one it completed for that
  user (up to `max_catchup_days` back), once local time is past `digest_after_hour`,
  then refreshes their `yesterday` / `this_week`. Progress is saved per user per
  day, so a crash or a sleep mid-way resumes where it stopped.
- Chat titles get their date prefix every `titles_interval` (1 min) per user, if a
  `date_titles` job is given.
- One user's failure is retried after `retry_after`, not every tick, and never
  blocks another user's job in the same tick.

All side effects are injected; tests drive `tick()` with a fake clock.
"""

import json
import logging
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)


class NotReadyError(Exception):
    """A job can't run *yet* for this user (e.g. they haven't registered, or have
    no persona file yet). Logged as one warning line, retried soon, and never
    reported as a failure."""


class Scheduler:
    def __init__(
        self,
        state_path: Path,
        *,
        tz_name: str,
        clock: Callable[[], datetime],
        list_users: Callable[[], list[str]],
        refresh_now: Callable[[str], None],
        digest_day: Callable[[str, date], None],
        refresh_memory: Callable[[str, date], None],
        date_titles: Callable[[str], None] | None = None,
        digest_after_hour: int = 3,
        now_interval: timedelta = timedelta(minutes=10),
        retry_after: timedelta = timedelta(minutes=30),
        not_ready_retry_after: timedelta = timedelta(minutes=5),
        max_catchup_days: int = 7,
        titles_interval: timedelta = timedelta(minutes=1),
    ) -> None:
        self._state_path = state_path
        self._tz = ZoneInfo(tz_name)
        self._clock = clock
        self._list_users = list_users
        self._refresh_now = refresh_now
        self._digest_day = digest_day
        self._refresh_memory = refresh_memory
        self._digest_after_hour = digest_after_hour
        self._now_interval = now_interval
        self._retry_after = retry_after
        self._not_ready_retry_after = not_ready_retry_after
        self._max_catchup = max_catchup_days
        self._date_titles = date_titles
        self._titles_interval = titles_interval
        self._next_now: dict[str, datetime] = {}  # missing → due immediately
        self._next_titles: dict[str, datetime] = {}
        self._digest_retry_at: dict[str, datetime] = {}

    # ------------------------------------------------------------------ loop

    def run_forever(
        self, tick_seconds: float = 60, sleep: Callable[[float], None] = time.sleep
    ) -> None:
        logger.info("scheduler started", extra={"data": {"state": str(self._state_path)}})
        while True:
            self.tick()
            sleep(tick_seconds)

    def tick(self) -> None:
        now = self._clock().astimezone(self._tz)
        users = self._list_users()
        self._maybe_refresh_now(now, users)
        self._maybe_date_titles(now, users)
        self._maybe_digest(now, users)

    # ------------------------------------------------------------------- now

    def _maybe_refresh_now(self, now: datetime, users: list[str]) -> None:
        for email in users:
            due = self._next_now.get(email)
            if due is not None and now < due:
                continue
            try:
                self._refresh_now(email)
            except NotReadyError as exc:
                logger.warning(f"`now` not refreshed for {email}: {exc}")
            except Exception:
                logger.exception(f"scheduled `now` refresh failed for {email}")
            # Success or failure, try again next interval (`now` is cheap and has no
            # retry storm risk: one geocode + one forecast).
            self._next_now[email] = now + self._now_interval

    # ---------------------------------------------------------------- titles

    def _maybe_date_titles(self, now: datetime, users: list[str]) -> None:
        if self._date_titles is None:
            return
        for email in users:
            due = self._next_titles.get(email)
            if due is not None and now < due:
                continue
            try:
                self._date_titles(email)
                self._next_titles[email] = now + self._titles_interval
            except NotReadyError as exc:
                logger.warning(f"chat titles not dated for {email}: {exc}")
                self._next_titles[email] = now + self._not_ready_retry_after
            except Exception:
                logger.exception(f"dating chat titles failed for {email}; will retry")
                self._next_titles[email] = now + self._retry_after

    # ---------------------------------------------------------------- digest

    def _maybe_digest(self, now: datetime, users: list[str]) -> None:
        if now.hour < self._digest_after_hour:
            return
        for email in users:
            retry_at = self._digest_retry_at.get(email)
            if retry_at is not None and now < retry_at:
                continue
            self._digest_one_user(now, email)

    def _digest_one_user(self, now: datetime, email: str) -> None:
        target = now.date() - timedelta(days=1)
        last = self._last_digested(email)
        if last is not None and last >= target:
            return

        earliest = target - timedelta(days=self._max_catchup - 1)
        start = max(last + timedelta(days=1), earliest) if last else target
        day = start
        try:
            while day <= target:
                logger.info("scheduled digest", extra={"data": {"user": email, "date": str(day)}})
                self._digest_day(email, day)
                self._save_last_digested(email, day)
                day += timedelta(days=1)
            self._refresh_memory(email, target)
            self._digest_retry_at.pop(email, None)
        except NotReadyError as exc:
            logger.warning(f"digest waiting for {email}: {exc}")
            self._digest_retry_at[email] = now + self._not_ready_retry_after
        except Exception:
            logger.exception(
                "scheduled digest failed; will retry",
                extra={
                    "data": {"user": email, "date": str(day), "retry_in": str(self._retry_after)}
                },
            )
            self._digest_retry_at[email] = now + self._retry_after

    # --------------------------------------------------------------- state file

    def _read_state(self) -> dict[str, dict[str, str]]:
        try:
            data = json.loads(self._state_path.read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        # Older, single-user state files have no per-email nesting — ignore them;
        # a fresh catch-up (bounded by max_catchup_days) is harmless.
        return {k: v for k, v in data.items() if isinstance(v, dict)}

    def _last_digested(self, email: str) -> date | None:
        try:
            return date.fromisoformat(self._read_state()[email]["last_digest_day"])
        except (KeyError, ValueError):
            return None

    def _save_last_digested(self, email: str, day: date) -> None:
        state = self._read_state()
        state[email] = {"last_digest_day": day.isoformat()}
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._state_path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(state), "utf-8")
        tmp_path.replace(self._state_path)
