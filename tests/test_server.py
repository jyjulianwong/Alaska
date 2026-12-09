"""End-to-end over real HTTP: the MCP SDK client talks to each server as LibreChat would."""

from datetime import UTC, datetime
from pathlib import Path

import httpx

from alaska.common.settings import Settings
from alaska.geolocation_mcp.server import build_server as build_geolocation_server
from alaska.notes_mcp.server import build_server as build_notes_server
from tests.conftest import TEST_USER_EMAIL
from tests.mcp_harness import call_tools, free_port, serving
from tests.test_context import FakeOpenMeteo

USER_HEADERS = {"X-Alaska-User-Email": TEST_USER_EMAIL}


def _initialize_as(base_url: str, host: str) -> httpx.Response:
    """A raw MCP initialize with LibreChat's Host header (the Docker service name)."""
    return httpx.post(
        f"{base_url}/mcp",
        headers={
            "Host": host,
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "librechat", "version": "0"},
            },
        },
    )


def test_notes_server(notes_root: Path, notes_dir: Path) -> None:
    port = free_port()
    settings = Settings(notes_dir=notes_root, notes_mcp_host="127.0.0.1", notes_mcp_port=port)
    with serving(build_notes_server(settings), port) as url:
        assert httpx.get(f"{url}/health", headers={"Host": "notes-mcp:8000"}).text == "ok"
        # DNS-rebinding protection would 421 this Host header; it must be off.
        init = _initialize_as(url, "notes-mcp:8000")
        assert init.status_code == 200, init.text

        tools, (day,) = call_tools(url, [("get_day", {"date": "2026-11-23"})], headers=USER_HEADERS)
    assert tools == {"get_day", "get_week", "list_recent", "search_notes", "get_inbox"}
    assert "Peak District" in day


def test_notes_server_fails_closed_without_header(notes_root: Path, notes_dir: Path) -> None:
    port = free_port()
    settings = Settings(notes_dir=notes_root, notes_mcp_host="127.0.0.1", notes_mcp_port=port)
    with serving(build_notes_server(settings), port) as url:
        _, (day,) = call_tools(url, [("get_day", {"date": "2026-11-23"})])  # no headers
    assert day.startswith("error:") and "X-Alaska-User-Email" in day


def test_notes_server_two_users_are_isolated(notes_root: Path, notes_dir: Path) -> None:
    other_dir = notes_root / "other@example.com" / "daily"
    other_dir.mkdir(parents=True)
    (other_dir / "2026-11-23.md").write_text("---\ndate: 2026-11-23\n---\nOther's secret.\n")

    port = free_port()
    settings = Settings(notes_dir=notes_root, notes_mcp_host="127.0.0.1", notes_mcp_port=port)
    with serving(build_notes_server(settings), port) as url:
        _, (mine,) = call_tools(url, [("get_day", {"date": "2026-11-23"})], headers=USER_HEADERS)
        _, (theirs,) = call_tools(
            url,
            [("get_day", {"date": "2026-11-23"})],
            headers={"X-Alaska-User-Email": "other@example.com"},
        )
    assert "Peak District" in mine and "Other's secret" not in mine
    assert "Other's secret" in theirs and "Peak District" not in theirs


def test_geolocation_server() -> None:
    port = free_port()
    settings = Settings(
        geolocation_mcp_host="127.0.0.1",
        geolocation_mcp_port=port,
        open_meteo_geocoding_url="https://geo.test/v1",
        open_meteo_forecast_url="https://fc.test/v1",
        home_location="",
        persona_dir=Path("/nonexistent"),
    )
    fake = FakeOpenMeteo()
    server = build_geolocation_server(
        settings, http=fake.client(), now=lambda: datetime(2026, 11, 27, 14, 5, tzinfo=UTC)
    )
    with serving(server, port) as url:
        assert httpx.get(f"{url}/health", headers={"Host": "geolocation-mcp:8001"}).text == "ok"
        assert _initialize_as(url, "geolocation-mcp:8001").status_code == 200

        tools, (local_time, weather, no_location, unknown) = call_tools(
            url,
            [
                ("get_local_time", {"location": "Manchester, UK"}),
                ("get_weather", {"location": "Manchester, UK", "days": 99}),
                ("get_local_time", {}),
                ("get_weather", {"location": "Atlantis"}),
            ],
            headers=USER_HEADERS,
        )
    assert tools == {"get_local_time", "get_weather"}
    assert local_time.startswith("Friday 27 November 2026, 14:05 GMT (UTC+00:00) in Manchester")
    assert weather.startswith("Weather in Manchester, England, United Kingdom")
    forecasts = [r for r in fake.requests if r.url.host == "fc.test"]
    assert forecasts[0].url.params["forecast_days"] == "7"  # days clamped to 1-7
    assert no_location.startswith("error: no location given")
    assert unknown == "error: couldn't find a place called 'Atlantis'"


def test_geolocation_server_fails_closed_without_header() -> None:
    port = free_port()
    settings = Settings(
        geolocation_mcp_host="127.0.0.1",
        geolocation_mcp_port=port,
        home_location="",
        persona_dir=Path("/nonexistent"),
    )
    server = build_geolocation_server(settings, http=FakeOpenMeteo().client())
    with serving(server, port) as url:
        _, (text,) = call_tools(url, [("get_local_time", {})])  # no headers
    assert text.startswith("error:") and "X-Alaska-User-Email" in text


def test_geolocation_server_defaults_to_persona_home(tmp_path: Path) -> None:
    persona_dir = tmp_path / "persona"
    persona_dir.mkdir()
    (persona_dir / f"{TEST_USER_EMAIL}.md").write_text(
        "# Where you are\n\nHome: **Manchester, United Kingdom**\n"
    )
    port = free_port()
    settings = Settings(
        geolocation_mcp_host="127.0.0.1",
        geolocation_mcp_port=port,
        open_meteo_geocoding_url="https://geo.test/v1",
        home_location="",
        persona_dir=persona_dir,
    )
    server = build_geolocation_server(
        settings, http=FakeOpenMeteo().client(), now=lambda: datetime(2026, 7, 1, 8, 0, tzinfo=UTC)
    )
    with serving(server, port) as url:
        _, (text,) = call_tools(url, [("get_local_time", {})], headers=USER_HEADERS)
    assert text.startswith("Wednesday 1 July 2026, 09:00 BST (UTC+01:00) in Manchester")


def test_geolocation_server_two_users_have_different_homes(tmp_path: Path) -> None:
    persona_dir = tmp_path / "persona"
    persona_dir.mkdir()
    (persona_dir / f"{TEST_USER_EMAIL}.md").write_text("Home: **Manchester, United Kingdom**\n")
    (persona_dir / "other@example.com.md").write_text("Home: **Leeds, United Kingdom**\n")
    port = free_port()
    settings = Settings(
        geolocation_mcp_host="127.0.0.1",
        geolocation_mcp_port=port,
        open_meteo_geocoding_url="https://geo.test/v1",
        home_location="",
        persona_dir=persona_dir,
    )
    server = build_geolocation_server(
        settings, http=FakeOpenMeteo().client(), now=lambda: datetime(2026, 7, 1, 8, 0, tzinfo=UTC)
    )
    with serving(server, port) as url:
        _, (mine,) = call_tools(url, [("get_local_time", {})], headers=USER_HEADERS)
        _, (theirs,) = call_tools(
            url, [("get_local_time", {})], headers={"X-Alaska-User-Email": "other@example.com"}
        )
    assert "Manchester" in mine and "Leeds" not in mine
    assert "Leeds" in theirs and "Manchester" not in theirs
