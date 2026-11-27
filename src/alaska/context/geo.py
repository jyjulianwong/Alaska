"""Turning a place name the model sends ("Manchester, UK") into coordinates + timezone.

Uses Open-Meteo's free geocoding API (no key). Results are cached for the life of
the process: places don't move, and the persona's home location is asked about
constantly.
"""

import re
from dataclasses import dataclass
from typing import Any

import httpx

_LAT_LON_RE = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)\s*$")

# Common ways people write a country that Open-Meteo's `country` field won't match.
_COUNTRY_ALIASES = {
    "uk": "gb",
    "great britain": "gb",
    "britain": "gb",
    "england": "gb",
    "scotland": "gb",
    "wales": "gb",
    "northern ireland": "gb",
    "usa": "us",
    "america": "us",
}


class LocationError(ValueError):
    """The location couldn't be resolved; the message is shown to the model."""


@dataclass(frozen=True)
class Place:
    name: str
    latitude: float
    longitude: float
    # IANA timezone, e.g. "Europe/London". Empty only for raw coordinates, which
    # the forecast API then resolves (timezone=auto).
    timezone: str


class Geocoder:
    def __init__(self, http: httpx.AsyncClient, base_url: str) -> None:
        self._http = http
        self._base = base_url.rstrip("/")
        self._cache: dict[str, Place] = {}

    async def resolve(self, location: str) -> Place:
        query = " ".join(location.split())
        if not query:
            raise LocationError("no location given")
        key = query.lower()
        if key in self._cache:
            return self._cache[key]

        if match := _LAT_LON_RE.match(query):
            lat, lon = float(match.group(1)), float(match.group(2))
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise LocationError(f"coordinates out of range: {query}")
            place = Place(f"{lat:.4f}, {lon:.4f}", lat, lon, "")
        else:
            place = await self._search(query)
        self._cache[key] = place
        return place

    async def _search(self, query: str) -> Place:
        # Open-Meteo matches on the place name alone, so "Manchester, UK" is
        # searched as "Manchester" and the remaining parts pick between results.
        name, *qualifiers = [part.strip() for part in query.split(",") if part.strip()]
        response = await self._http.get(
            f"{self._base}/search",
            params={"name": name, "count": 10, "language": "en", "format": "json"},
        )
        response.raise_for_status()
        results: list[dict[str, Any]] = response.json().get("results") or []
        if not results:
            raise LocationError(f"couldn't find a place called {name!r}")

        best = _pick(results, qualifiers)
        if best is None:
            raise LocationError(
                f"no {name!r} matching {', '.join(qualifiers)!r}; try 'City, Country'"
            )
        parts = [best["name"], best.get("admin1"), best.get("country")]
        label = ", ".join(dict.fromkeys(p for p in parts if p))  # dedupe, keep order
        return Place(
            label, float(best["latitude"]), float(best["longitude"]), str(best["timezone"])
        )


def _pick(results: list[dict[str, Any]], qualifiers: list[str]) -> dict[str, Any] | None:
    """First result (Open-Meteo ranks by relevance/population) matching every qualifier."""
    for result in results:
        haystack = {
            str(result.get(field) or "").lower()
            for field in ("country", "country_code", "admin1", "admin2", "admin3")
        }
        if all(_qualifier_matches(q, haystack) for q in qualifiers):
            return result
    return None


def _qualifier_matches(qualifier: str, haystack: set[str]) -> bool:
    q = qualifier.lower()
    return q in haystack or _COUNTRY_ALIASES.get(q, "\0") in haystack
