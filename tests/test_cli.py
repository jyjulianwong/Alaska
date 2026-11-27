from datetime import date
from typing import Any

import pytest

from alaska.common import healthchecks
from alaska.digest import __main__ as cli


class FakeDigester:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[tuple[str, Any]] = []

    def run(self, day: date) -> None:
        if self.fail:
            raise RuntimeError("boom")
        self.calls.append(("run", day))

    def daily(self, day: date) -> None:
        self.calls.append(("daily", day))

    def weekly(self, week: Any) -> None:
        self.calls.append(("weekly", str(week)))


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
    assert cli.main(["run", "--date", "2026-11-26"]) == 0
    assert digester.calls == [("run", date(2026, 11, 26))]
    assert pings == ["/start", ""]


def test_run_failure_exits_non_zero_and_pings_fail(
    monkeypatch: pytest.MonkeyPatch, pings: list[str]
) -> None:
    _install(monkeypatch, FakeDigester(fail=True))
    assert cli.main(["run"]) == 1
    assert pings == ["/start", "/fail"]


def test_manual_commands_do_not_ping(monkeypatch: pytest.MonkeyPatch, pings: list[str]) -> None:
    digester = FakeDigester()
    _install(monkeypatch, digester)
    assert cli.main(["backfill", "--from", "2026-11-28", "--to", "2026-11-30"]) == 0
    assert digester.calls == [
        ("daily", date(2026, 11, 28)),
        ("daily", date(2026, 11, 29)),
        ("weekly", "2026-W48"),  # 29 Nov is a Sunday
        ("daily", date(2026, 11, 30)),
    ]
    assert pings == []


def test_bad_date_is_rejected() -> None:
    with pytest.raises(SystemExit):
        cli.main(["daily", "--date", "26/11/2026"])
