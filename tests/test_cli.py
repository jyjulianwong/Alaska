from datetime import date
from typing import Any

import pytest

from alaska.common import healthchecks
from alaska.digest import __main__ as cli

USER = "owner@example.com"


class FakeDigester:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[tuple[str, str, Any]] = []

    def run(self, user_email: str, day: date) -> None:
        if self.fail:
            raise RuntimeError("boom")
        self.calls.append(("run", user_email, day))

    def daily(self, user_email: str, day: date) -> None:
        self.calls.append(("daily", user_email, day))

    def weekly(self, user_email: str, week: Any) -> None:
        self.calls.append(("weekly", user_email, str(week)))


class FakeLLM:
    model = "m"

    class usage:  # noqa: N801 - mimics the Usage attribute shape
        calls = prompt_tokens = completion_tokens = 0
        cost_usd = 0.0

    def key_spend(self) -> dict[str, Any]:
        return {}


class FakeMongo:
    def __enter__(self) -> "FakeMongo":
        return self

    def __exit__(self, *_: object) -> None:
        pass


@pytest.fixture
def pings(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    sent: list[str] = []
    monkeypatch.setattr(
        healthchecks,
        "ping",
        lambda url, suffix="", body="": sent.append(suffix) if url else None,
    )
    monkeypatch.setenv("ALASKA_HC_PING_URL", "https://hc.example/abc")
    return sent


def _install(monkeypatch: pytest.MonkeyPatch, digester: FakeDigester) -> None:
    monkeypatch.setattr(cli, "_build", lambda settings: (digester, FakeLLM(), FakeMongo()))


def test_run_success_pings_start_and_success(
    monkeypatch: pytest.MonkeyPatch, pings: list[str]
) -> None:
    digester = FakeDigester()
    _install(monkeypatch, digester)
    assert cli.main(["run", "--user", USER, "--date", "2026-11-26"]) == 0
    assert digester.calls == [("run", USER, date(2026, 11, 26))]
    assert pings == ["/start", ""]


def test_run_failure_exits_non_zero_and_pings_fail(
    monkeypatch: pytest.MonkeyPatch, pings: list[str]
) -> None:
    _install(monkeypatch, FakeDigester(fail=True))
    assert cli.main(["run", "--user", USER]) == 1
    assert pings == ["/start", "/fail"]


def test_manual_commands_do_not_ping(monkeypatch: pytest.MonkeyPatch, pings: list[str]) -> None:
    digester = FakeDigester()
    _install(monkeypatch, digester)
    assert cli.main(["backfill", "--user", USER, "--from", "2026-11-28", "--to", "2026-11-30"]) == 0
    assert digester.calls == [
        ("daily", USER, date(2026, 11, 28)),
        ("daily", USER, date(2026, 11, 29)),
        ("weekly", USER, "2026-W48"),  # 29 Nov is a Sunday
        ("daily", USER, date(2026, 11, 30)),
    ]
    assert pings == []


def test_user_defaults_to_agent_owner_email(monkeypatch: pytest.MonkeyPatch) -> None:
    digester = FakeDigester()
    _install(monkeypatch, digester)
    monkeypatch.setenv("ALASKA_AGENT_OWNER_EMAIL", USER)
    assert cli.main(["daily", "--date", "2026-11-26"]) == 0
    assert digester.calls == [("daily", USER, date(2026, 11, 26))]


def test_no_user_and_no_owner_email_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, FakeDigester())
    # An env var set to "" overrides a real .env's value (env vars outrank the
    # dotenv file in pydantic-settings); `delenv` alone would not — a developer's
    # real ALASKA_AGENT_OWNER_EMAIL in .env would leak in and this test would pass
    # for the wrong reason.
    monkeypatch.setenv("ALASKA_AGENT_OWNER_EMAIL", "")
    assert cli.main(["daily", "--date", "2026-11-26"]) == 1


def test_bad_date_is_rejected() -> None:
    with pytest.raises(SystemExit):
        cli.main(["daily", "--user", USER, "--date", "26/11/2026"])
