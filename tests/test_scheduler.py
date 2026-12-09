"""The in-container scheduler, driven with a fake clock (a laptop that sleeps)."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from alaska.digest.scheduler import Scheduler

USER = "owner@example.com"


class Clock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


class Jobs:
    def __init__(self) -> None:
        self.now_calls = 0
        self.days: list[date] = []
        self.refreshed: list[date] = []
        self.fail_day: date | None = None
        self.fail_now = False

    def refresh_now(self, email: str) -> None:
        self.now_calls += 1
        if self.fail_now:
            raise RuntimeError("weather down")

    def digest_day(self, email: str, day: date) -> None:
        if day == self.fail_day:
            raise RuntimeError("openrouter down")
        self.days.append(day)

    def refresh_memory(self, email: str, day: date) -> None:
        self.refreshed.append(day)


def _scheduler(
    tmp_path: Path, clock: Clock, jobs: Jobs, users: list[str] | None = None
) -> Scheduler:
    return Scheduler(
        tmp_path / "notes" / ".schedule-state.json",
        tz_name="Europe/London",
        clock=clock,
        list_users=lambda: users if users is not None else [USER],
        refresh_now=jobs.refresh_now,
        digest_day=jobs.digest_day,
        refresh_memory=jobs.refresh_memory,
    )


def test_now_refreshes_immediately_then_every_10_minutes(tmp_path: Path) -> None:
    clock, jobs = Clock(datetime(2026, 11, 27, 1, 0, tzinfo=UTC)), Jobs()
    s = _scheduler(tmp_path, clock, jobs)
    s.tick()
    assert jobs.now_calls == 1
    clock.advance(minutes=5)
    s.tick()
    assert jobs.now_calls == 1
    clock.advance(minutes=5)
    s.tick()
    assert jobs.now_calls == 2
    # Laptop asleep for 7 hours: one refresh on wake, not a backlog of 42.
    clock.advance(hours=7)
    s.tick()
    assert jobs.now_calls == 3


def test_now_failure_does_not_stop_the_loop(tmp_path: Path) -> None:
    clock, jobs = Clock(datetime(2026, 11, 27, 9, 0, tzinfo=UTC)), Jobs()
    jobs.fail_now = True
    s = _scheduler(tmp_path, clock, jobs)
    s.tick()  # must not raise
    assert jobs.days == [date(2026, 11, 26)]  # digest still ran


def test_digest_waits_for_digest_hour_then_runs_once(tmp_path: Path) -> None:
    clock, jobs = Clock(datetime(2026, 11, 27, 2, 59, tzinfo=UTC)), Jobs()
    s = _scheduler(tmp_path, clock, jobs)
    s.tick()
    assert jobs.days == []
    clock.advance(minutes=1)  # 03:00 London (GMT)
    s.tick()
    assert jobs.days == [date(2026, 11, 26)]
    assert jobs.refreshed == [date(2026, 11, 26)]
    clock.advance(hours=5)
    s.tick()
    assert jobs.days == [date(2026, 11, 26)]  # not again today


def test_first_run_digests_only_yesterday(tmp_path: Path) -> None:
    clock, jobs = Clock(datetime(2026, 11, 27, 12, 0, tzinfo=UTC)), Jobs()
    _scheduler(tmp_path, clock, jobs).tick()
    assert jobs.days == [date(2026, 11, 26)]  # history is `backfill`'s job


def test_catches_up_after_days_asleep_including_sunday(tmp_path: Path) -> None:
    clock, jobs = Clock(datetime(2026, 11, 26, 9, 0, tzinfo=UTC)), Jobs()
    _scheduler(tmp_path, clock, jobs).tick()  # digests Wed 25th
    clock.now = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)  # lid opened Tuesday morning
    jobs2 = Jobs()
    _scheduler(tmp_path, clock, jobs2).tick()  # new process: state comes from the file
    assert jobs2.days == [date(2026, 11, d) for d in (26, 27, 28, 29, 30)]
    assert jobs2.refreshed == [date(2026, 11, 30)]


def test_catch_up_is_capped(tmp_path: Path) -> None:
    clock, jobs = Clock(datetime(2026, 11, 1, 9, 0, tzinfo=UTC)), Jobs()
    _scheduler(tmp_path, clock, jobs).tick()
    clock.now = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)  # a month away
    jobs2 = Jobs()
    _scheduler(tmp_path, clock, jobs2).tick()
    assert len(jobs2.days) == 7 and jobs2.days[-1] == date(2026, 11, 29)


def test_failure_keeps_progress_and_backs_off(tmp_path: Path) -> None:
    clock, jobs = Clock(datetime(2026, 11, 23, 9, 0, tzinfo=UTC)), Jobs()
    s = _scheduler(tmp_path, clock, jobs)
    s.tick()  # digests 22nd
    clock.now = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)
    jobs.fail_day = date(2026, 11, 25)
    s.tick()
    assert jobs.days[-2:] == [date(2026, 11, 23), date(2026, 11, 24)]
    assert jobs.refreshed == [date(2026, 11, 22)]  # not refreshed after a failure
    clock.advance(minutes=10)
    s.tick()
    assert jobs.days[-1] == date(2026, 11, 24)  # backing off, no retry yet
    jobs.fail_day = None
    clock.advance(minutes=25)
    s.tick()
    assert jobs.days[-2:] == [date(2026, 11, 25), date(2026, 11, 26)]  # resumed, no redo
    assert jobs.refreshed[-1] == date(2026, 11, 26)


@pytest.mark.parametrize(
    "contents", ["", "{not json", '{"other": 1}', '{"last_digest_day": "2026-11-20"}']
)
def test_corrupt_or_pre_multi_user_state_is_treated_as_first_run(
    tmp_path: Path, contents: str
) -> None:
    # The last case is a pre-multi-user state file (no per-email nesting) —
    # ignored rather than crashing; a fresh, bounded catch-up is harmless.
    state_path = tmp_path / "notes" / ".schedule-state.json"
    state_path.parent.mkdir(parents=True)
    state_path.write_text(contents)
    clock, jobs = Clock(datetime(2026, 11, 27, 9, 0, tzinfo=UTC)), Jobs()
    _scheduler(tmp_path, clock, jobs).tick()
    assert jobs.days == [date(2026, 11, 26)]


def test_not_ready_is_a_quiet_warning_with_a_short_retry(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from alaska.digest.scheduler import NotReadyError

    clock, jobs = Clock(datetime(2026, 11, 27, 18, 19, tzinfo=UTC)), Jobs()
    calls: list[date] = []

    def not_registered(email: str, day: date) -> None:
        calls.append(day)
        if len(calls) == 1:
            raise NotReadyError("no LibreChat account yet")
        jobs.digest_day(email, day)

    def now_not_registered(email: str) -> None:
        raise NotReadyError("no LibreChat account yet")

    s = Scheduler(
        tmp_path / "notes" / ".schedule-state.json",
        tz_name="Europe/London",
        clock=clock,
        list_users=lambda: [USER],
        refresh_now=now_not_registered,
        digest_day=not_registered,
        refresh_memory=jobs.refresh_memory,
    )
    with caplog.at_level("WARNING"):
        s.tick()
    assert [r.levelname for r in caplog.records] == ["WARNING", "WARNING"]
    assert all(r.exc_info is None for r in caplog.records)  # no tracebacks
    clock.advance(minutes=4)
    s.tick()
    assert len(calls) == 1  # waiting
    clock.advance(minutes=1)  # 5 min, not the 30-min failure back-off
    s.tick()
    assert jobs.days == [date(2026, 11, 26)]


def test_one_users_failure_does_not_block_another(tmp_path: Path) -> None:
    """The regression that matters for multi-user: user B's digest must not wait on
    user A's retry back-off."""
    clock, jobs = Clock(datetime(2026, 11, 27, 9, 0, tzinfo=UTC)), Jobs()
    calls: dict[str, int] = {"a@example.com": 0, "b@example.com": 0}

    def digest_day(email: str, day: date) -> None:
        calls[email] += 1
        if email == "a@example.com":
            raise RuntimeError("a is broken")
        jobs.digest_day(email, day)

    s = Scheduler(
        tmp_path / "notes" / ".schedule-state.json",
        tz_name="Europe/London",
        clock=clock,
        list_users=lambda: ["a@example.com", "b@example.com"],
        refresh_now=jobs.refresh_now,
        digest_day=digest_day,
        refresh_memory=jobs.refresh_memory,
    )
    s.tick()
    assert calls == {"a@example.com": 1, "b@example.com": 1}
    assert jobs.days == [date(2026, 11, 26)]  # only b's digest landed


class TitleJob:
    def __init__(self) -> None:
        self.calls = 0
        self.error: Exception | None = None

    def __call__(self, email: str) -> None:
        self.calls += 1
        if self.error is not None:
            raise self.error


def test_titles_dated_every_minute_and_back_off_on_failure(tmp_path: Path) -> None:
    from alaska.digest.scheduler import NotReadyError

    clock, jobs, titles = Clock(datetime(2026, 11, 27, 1, 0, tzinfo=UTC)), Jobs(), TitleJob()
    s = Scheduler(
        tmp_path / "notes" / ".schedule-state.json",
        tz_name="Europe/London",
        clock=clock,
        list_users=lambda: [USER],
        refresh_now=jobs.refresh_now,
        digest_day=jobs.digest_day,
        refresh_memory=jobs.refresh_memory,
        date_titles=titles,
    )
    s.tick()
    clock.advance(seconds=30)
    s.tick()
    assert titles.calls == 1
    clock.advance(seconds=30)
    s.tick()
    assert titles.calls == 2

    titles.error = NotReadyError("no grant yet")
    clock.advance(minutes=1)
    s.tick()
    assert titles.calls == 3
    clock.advance(minutes=4)
    s.tick()
    assert titles.calls == 3  # not ready: retried after 5 min
    clock.advance(minutes=1)
    s.tick()
    assert titles.calls == 4

    titles.error = RuntimeError("mongo down")
    clock.advance(minutes=5)
    s.tick()
    assert titles.calls == 5
    clock.advance(minutes=29)
    s.tick()
    assert titles.calls == 5  # failure: retried after 30 min
    clock.advance(minutes=1)
    s.tick()
    assert titles.calls == 6
