"""MCP server for situational context: local time and weather anywhere.

Registered in librechat.yaml under `mcpServers.context` as
`http://context-mcp:8001/mcp`. Unlike notes-mcp it needs outbound internet (Open-Meteo),
so its container is on both the internal and egress networks. It holds no data and
mounts only the persona, read-only.

The assistant's home is the `Home:` line in persona/persona.md (mounted read-only);
a call without `location` means home. ALASKA_HOME_LOCATION overrides it if set. The
always-in-context `now` memory entry (alaska.context.now) covers the common case;
these tools are for the exact minute, other places, and longer forecasts.
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
from mcp.server.fastmcp import FastMCP

from alaska.common.logging import configure_logging
from alaska.common.mcp_app import new_server
from alaska.common.settings import Settings, get_settings
from alaska.context.clock import describe_time
from alaska.context.geo import Geocoder, LocationError, Place
from alaska.context.home import HomeLocationError, home_location
from alaska.context.weather import WeatherClient, format_forecast

logger = logging.getLogger(__name__)

INSTRUCTIONS = """\
Live situational context. Your memory's `now` entry already gives the date, time
(to within 10 minutes) and weather at home on every message. Call get_local_time
when the exact minute matters or for another place, and get_weather for more
detail, other places, or days ahead. Omit `location` to mean home; otherwise pass
"City, Country"."""

MAX_DAYS = 7


def build_server(
    settings: Settings,
    http: httpx.AsyncClient | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> FastMCP:
    client = http or httpx.AsyncClient(
        timeout=httpx.Timeout(10.0, connect=5.0),
        headers={"User-Agent": "alaska-context-mcp"},
    )
    geocoder = Geocoder(client, settings.open_meteo_geocoding_url)
    weather = WeatherClient(
        client,
        settings.open_meteo_forecast_url,
        temperature_unit=settings.temperature_unit,
        wind_speed_unit=settings.wind_speed_unit,
        cache_seconds=settings.weather_cache_seconds,
    )
    mcp = new_server(
        "alaska-context", INSTRUCTIONS, settings.context_mcp_host, settings.context_mcp_port
    )

    async def resolve(location: str) -> Place:
        query = location.strip()
        if not query:
            try:
                query = home_location(settings.home_location, settings.persona_path)
            except HomeLocationError as exc:
                raise LocationError(
                    f"no location given and no home configured ({exc}); pass 'City, Country'"
                ) from exc
        return await geocoder.resolve(query)

    @mcp.tool()
    async def get_local_time(location: str = "") -> str:
        """Current local date, time, timezone and ISO week for a place.

        Args:
            location: "City, Country" (e.g. "Tokyo, Japan") or "lat,lon". Omit for home.
        """
        try:
            place = await resolve(location)
            if not place.timezone:
                # Raw coordinates: the forecast API resolves the timezone for us.
                data = await weather.forecast(place, 1)
                place = Place(place.name, place.latitude, place.longitude, data["timezone"])
            return describe_time(place.name, place.timezone, now())
        except LocationError as exc:
            return f"error: {exc}"
        except httpx.HTTPError as exc:
            logger.warning("time lookup failed", extra={"data": {"error": str(exc)}})
            return "error: location service unavailable, try again shortly"

    @mcp.tool()
    async def get_weather(location: str = "", days: int = 1) -> str:
        """Current weather, the next few hours, and a daily forecast for a place.

        Args:
            location: "City, Country" (e.g. "Tokyo, Japan") or "lat,lon". Omit for home.
            days: Days of daily forecast, 1-7 (1 = today only, 2 = today and tomorrow).
        """
        days = max(1, min(int(days), MAX_DAYS))
        try:
            place = await resolve(location)
            data = await weather.forecast(place, days)
            return format_forecast(place.name, data, days)
        except LocationError as exc:
            return f"error: {exc}"
        except httpx.HTTPError as exc:
            logger.warning("weather lookup failed", extra={"data": {"error": str(exc)}})
            return "error: weather service unavailable, try again shortly"

    return mcp


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    logger.info(
        "starting context-mcp",
        extra={"data": {"port": settings.context_mcp_port, "persona": str(settings.persona_path)}},
    )
    build_server(settings).run(transport="streamable-http")


if __name__ == "__main__":
    main()
