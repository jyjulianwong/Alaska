"""In-container scheduler, built for a host that sleeps (a laptop).

Host cron can't help on a laptop: if the Mac is asleep at 03:00 the job simply
doesn't happen. This loop runs inside Docker instead, so it's up whenever the stack
is, and it *catches up*:

- `now` is refreshed every `now_interval` (10 min). After the Mac wakes, the first
  tick sees the interval has passed and refreshes straight away.
- The nightly digest runs for every day since the last one it completed (up to
  `max_catchup_days` back), once local time is past `digest_after_hour`, then
  refreshes `yesterday` / `this_week`. Progress is saved per day, so a crash or a
  sleep mid-way resumes where it stopped.
- Chat titles get their date prefix every `titles_interval` (1 min), if a
  `date_titles` job is given.
- A failure is retried after `retry_after`, not every tick, so a bad API key
  doesn't hammer OpenRouter.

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
    """A job can't run *yet* (e.g. the owner hasn't registered). Logged as one
    warning line, retried soon, and never reported as a failure."""


class Scheduler:
    def __init__(
        self,
        state_path: Path,
        *,
        tz_name: str,
        clock: Callable[[], datetime],
        refresh_now: Callable[[], None],
        digest_day: Callable[[date], None],
        refresh_memory: Callable[[date], None],
        date_titles: Callable[[], None] | None = None,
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
        self._next_now: datetime | None = None  # None → due immediately
        self._next_titles: datetime | None = None
        self._digest_retry_at: datetime | None = None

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
        self._maybe_refresh_now(now)
        self._maybe_date_titles(now)
        self._maybe_digest(now)

    # ------------------------------------------------------------------- now

    def _maybe_refresh_now(self, now: datetime) -> None:
        if self._next_now is not None and now < self._next_now:
            return
        try:
            self._refresh_now()
        except NotReadyError as exc:
            logger.warning(f"`now` not refreshed yet: {exc}")
        except Exception:
            logger.exception("scheduled `now` refresh failed")
        # Success or failure, try again next interval (`now` is cheap and has no
        # retry storm risk: one geocode + one forecast).
        self._next_now = now + self._now_interval

    # ---------------------------------------------------------------- titles

    def _maybe_date_titles(self, now: datetime) -> None:
        if self._date_titles is None:
            return
        if self._next_titles is not None and now < self._next_titles:
            return
        try:
            self._date_titles()
            self._next_titles = now + self._titles_interval
        except NotReadyError as exc:
            logger.warning(f"chat titles not dated yet: {exc}")
            self._next_titles = now + self._not_ready_retry_after
        except Exception:
            logger.exception("dating chat titles failed; will retry")
            self._next_titles = now + self._retry_after

    # ---------------------------------------------------------------- digest

    def _maybe_digest(self, now: datetime) -> None:
        if now.hour < self._digest_after_hour:
            return
        if self._digest_retry_at is not None and now < self._digest_retry_at:
            return
        target = now.date() - timedelta(days=1)
        last = self._last_digested()
        if last is not None and last >= target:
            return

        earliest = target - timedelta(days=self._max_catchup - 1)
        start = max(last + timedelta(days=1), earliest) if last else target
        day = start
        try:
            while day <= target:
                logger.info("scheduled digest", extra={"data": {"date": str(day)}})
                self._digest_day(day)
                self._save_last_digested(day)
                day += timedelta(days=1)
            self._refresh_memory(target)
            self._digest_retry_at = None
        except NotReadyError as exc:
            logger.warning(f"digest waiting: {exc}")
            self._digest_retry_at = now + self._not_ready_retry_after
        except Exception:
            logger.exception(
                "scheduled digest failed; will retry",
                extra={"data": {"date": str(day), "retry_in": str(self._retry_after)}},
            )
            self._digest_retry_at = now + self._retry_after

    def _last_digested(self) -> date | None:
        try:
            data = json.loads(self._state_path.read_text("utf-8"))
            return date.fromisoformat(data["last_digest_day"])
        except (OSError, ValueError, KeyError):
            return None

    def _save_last_digested(self, day: date) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._state_path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps({"last_digest_day": day.isoformat()}), "utf-8")
        tmp_path.replace(self._state_path)
