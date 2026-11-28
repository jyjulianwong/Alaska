from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration shared by the notes MCP server and the digest job.

    Values are read from `ALASKA_`-prefixed environment variables, falling back to a
    git-ignored `.env` file for local development. In Docker Compose both containers
    get the same `.env` through `env_file:`, so LibreChat's own variables (no prefix)
    sit alongside these and are ignored here (`extra="ignore"`).

    Each deployable only validates the fields it actually uses — the notes server
    never needs an OpenRouter key, so nothing here is required at construction time.
    """

    model_config = SettingsConfigDict(env_prefix="ALASKA_", env_file=".env", extra="ignore")

    log_level: str = "INFO"
    # Every day/week boundary (digest windows, "yesterday", ISO weeks) is computed in
    # this zone, never UTC — a chat at 00:30 BST belongs to the new day.
    timezone: str = "Europe/London"
    notes_dir: Path = Path("/data/notes")

    # notes-mcp only. Bound to 0.0.0.0 *inside* its container; the container itself
    # is only attached to the internal Docker network (docker-compose.override.yml).
    notes_mcp_host: str = "0.0.0.0"
    notes_mcp_port: int = 8000
    # ~2,000 tokens at ~4 chars/token (spec section 8: cap output per tool call).
    notes_mcp_max_chars: int = 8000

    # context-mcp only (local time + weather). Port 8001 so both MCP servers can
    # run side by side outside Docker too.
    context_mcp_host: str = "0.0.0.0"
    context_mcp_port: int = 8001
    # The assistant's home is the `Home:` line in the persona (context/home.py), read
    # from this file — mounted read-only into context-mcp and digest by Compose.
    persona_path: Path = Path("persona/persona.md")
    # Optional override of the persona's Home line (e.g. while travelling).
    home_location: str = ""
    # Units for weather: celsius | fahrenheit, and kmh | ms | mph | kn.
    temperature_unit: str = "celsius"
    wind_speed_unit: str = "mph"
    open_meteo_geocoding_url: str = "https://geocoding-api.open-meteo.com/v1"
    open_meteo_forecast_url: str = "https://api.open-meteo.com/v1"
    # Forecasts are re-fetched at most this often per place.
    weather_cache_seconds: int = 600

    # space-mcp only (the assistant's surroundings). Internal network only.
    space_mcp_host: str = "0.0.0.0"
    space_mcp_port: int = 8002
    # Live state + history; the default comes from the persona (persona_path).
    space_dir: Path = Path("/data/space")
    # Cap on the rendered `space` memory entry, which rides on every request.
    space_max_chars: int = 2000

    # digest only.
    # A separate OpenRouter key from LibreChat's OPENROUTER_KEY, so the nightly job
    # has its own spend limit and its own line in OpenRouter's activity view.
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    digest_model: str = "x-ai/grok-4.20"
    # Read-mostly Mongo user (mongo/init/01-create-users.js): `find` on the whole
    # LibreChat database, `insert`/`update` on memoryentries, `update` on
    # conversations (chat-title dates).
    mongo_uri: str = ""
    mongo_db: str = "LibreChat"
    # The LibreChat account whose chats are digested and whose memory is refreshed.
    owner_email: str = ""
    # Healthchecks.io check for the nightly digest (`/start`, success, `/fail`).
    # Empty disables pinging (local dev).
    hc_ping_url: str = ""
    # The scheduler digests "yesterday" once local time passes this hour (and catches
    # up missed days whenever the host is awake after it).
    digest_after_hour: int = 3
    # Hard cap on the transcript sent to the digest model, in characters.
    digest_max_transcript_chars: int = 400_000
    # Healthchecks.io check for the `now` refresher (every 10 minutes). Optional.
    hc_now_ping_url: str = ""
    # Mirror of librechat.yaml `memory.tokenLimit`. The job warns when the owner's
    # total memory exceeds it (LibreChat then refuses new memories).
    memory_token_limit: int = 2500


def get_settings() -> Settings:
    return Settings()
