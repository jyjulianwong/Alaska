"""CLI for the digest job.

    alaska-digest run [--user EMAIL] [--date YYYY-MM-DD]     # one day by hand: daily + Sunday rollup + memory
    alaska-digest daily [--user EMAIL] --date YYYY-MM-DD      # (re)build one day's digest
    alaska-digest weekly [--user EMAIL] --week YYYY-Www|last  # (re)build one weekly rollup
    alaska-digest refresh-memory [--user EMAIL] [--date ...]  # only rewrite `yesterday` / `this_week`
    alaska-digest backfill [--user EMAIL] --from D --to D     # dailies (and Sunday rollups) for a range
    alaska-digest now [--user EMAIL]                          # refresh the `now` memory entry once
    alaska-digest date-titles [--user EMAIL]                  # prefix chat titles with their date, once
    alaska-digest schedule                                    # long-running: every registered user's
                                                               # `now` every 10 min, chat-title dates
                                                               # every minute, nightly digest with
                                                               # catch-up (the `scheduler` service)

`--date` defaults to yesterday in ALASKA_TIMEZONE. `--user` defaults to
ALASKA_AGENT_OWNER_EMAIL — every other command is for one person at a time; only
`schedule` discovers and runs every registered user itself
(LibreChatDB.all_user_emails). Every command is idempotent: re-running overwrites
that day's/week's file. `run` and `now` ping Healthchecks (each its own check).
Exits non-zero on any failure.
"""

import argparse
import asyncio
import logging
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

import httpx
from pymongo import MongoClient
from pymongo.errors import OperationFailure

from alaska.common import healthchecks
from alaska.common.logging import configure_logging
from alaska.common.notes_paths import IsoWeek, parse_date, parse_week, today_in
from alaska.common.settings import Settings, get_settings
from alaska.common.user_paths import user_persona_path
from alaska.context.home import home_location
from alaska.context.now import KEY_NOW, refresh_now
from alaska.digest.openrouter import OpenRouterClient
from alaska.digest.pipeline import Digester
from alaska.digest.scheduler import NotReadyError, Scheduler
from alaska.librechat.db import LibreChatDB, UserNotFoundError

logger = logging.getLogger("alaska.digest")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="alaska-digest", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("run", "daily", "refresh-memory", "weekly", "backfill", "now", "date-titles"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--user", help="email (default: ALASKA_AGENT_OWNER_EMAIL)")
        if name in ("run", "daily", "refresh-memory"):
            cmd.add_argument("--date", type=parse_date, help="YYYY-MM-DD (default: yesterday)")
        if name == "weekly":
            cmd.add_argument("--week", default="last", help='YYYY-Www, "this" or "last"')
        if name == "backfill":
            cmd.add_argument("--from", dest="start", type=parse_date, required=True)
            cmd.add_argument("--to", dest="end", type=parse_date, required=True)

    sub.add_parser(
        "schedule",
        help="run forever for every registered user: `now` every 10 min, nightly digest + catch-up",
    )
    return parser


def _mongo(settings: Settings) -> MongoClient[dict[str, object]]:
    if not settings.mongo_uri:
        raise ValueError("ALASKA_MONGO_URI is not set")
    return MongoClient(settings.mongo_uri, serverSelectionTimeoutMS=10_000)


def _user_email(settings: Settings, args: argparse.Namespace) -> str:
    email = getattr(args, "user", None) or settings.agent_owner_email
    if not email:
        raise ValueError("pass --user EMAIL, or set ALASKA_AGENT_OWNER_EMAIL")
    return email


def _all_user_emails(settings: Settings) -> list[str]:
    """Every registered LibreChat user, via a short-lived connection."""
    with _mongo(settings) as mongo:
        return LibreChatDB(mongo[settings.mongo_db]).all_user_emails()


def _build(settings: Settings) -> tuple[Digester, OpenRouterClient, MongoClient[dict[str, object]]]:
    mongo = _mongo(settings)
    llm = OpenRouterClient(
        settings.openrouter_api_key, settings.digest_model, settings.openrouter_base_url
    )
    digester = Digester(
        LibreChatDB(mongo[settings.mongo_db]),
        llm,
        notes_root=settings.notes_dir,
        tz_name=settings.timezone,
        max_transcript_chars=settings.digest_max_transcript_chars,
        memory_token_limit=settings.memory_token_limit,
    )
    return digester, llm, mongo


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_level)
    if args.command == "schedule":
        _schedule(settings)
        return 0
    try:
        user_email = _user_email(settings, args)
    except ValueError as exc:
        logger.error(str(exc))
        return 1
    if args.command == "now":
        return _now(settings, user_email)
    if args.command == "date-titles":
        return _date_titles(settings, user_email)
    today = today_in(settings.timezone)
    yesterday = today - timedelta(days=1)
    ping = settings.hc_ping_url if args.command == "run" else ""

    healthchecks.ping(ping, "/start")
    try:
        digester, llm, mongo = _build(settings)
        with mongo:
            match args.command:
                case "run":
                    digester.run(user_email, args.date or yesterday)
                case "daily":
                    digester.daily(user_email, args.date or yesterday)
                case "refresh-memory":
                    digester.refresh_memory(user_email, args.date or yesterday)
                case "weekly":
                    digester.weekly(user_email, parse_week(args.week, today))
                case "backfill":
                    _backfill(digester, user_email, args.start, args.end)
        summary = {
            "user": user_email,
            "model": llm.model,
            "calls": llm.usage.calls,
            "prompt_tokens": llm.usage.prompt_tokens,
            "completion_tokens": llm.usage.completion_tokens,
            "cost_usd": round(llm.usage.cost_usd, 6),
            "key_spend_usd": llm.key_spend(),
        }
        logger.info("digest finished", extra={"data": summary})
        healthchecks.ping(ping, "", body=str(summary))
        return 0
    except Exception as exc:
        logger.exception("digest failed")
        healthchecks.ping(ping, "/fail", body=f"{type(exc).__name__}: {exc}")
        return 1


EXIT_NOT_READY = 2


def _now(settings: Settings, user_email: str) -> int:
    """Refresh one user's `now` memory entry. No LLM involved: geocode + forecast +
    format.

    Returns 0 on success, EXIT_NOT_READY if they haven't registered yet, 1 on error.
    """
    ping = settings.hc_now_ping_url
    healthchecks.ping(ping, "/start")
    try:
        persona_path = user_persona_path(settings.persona_dir, user_email)
        location = home_location(settings.home_location, persona_path)
        value = asyncio.run(_now_value(settings, location))
        with _mongo(settings) as mongo:
            db = LibreChatDB(mongo[settings.mongo_db])
            tokens = db.set_memory(db.user_id(user_email), KEY_NOW, value)
        logger.info(
            "refreshed `now` memory",
            extra={"data": {"user": user_email, "tokens": tokens, "value": value}},
        )
        healthchecks.ping(ping, "")
        return 0
    except UserNotFoundError as exc:
        logger.warning(f"`now` not written for {user_email}: {exc}")
        return EXIT_NOT_READY
    except Exception as exc:
        logger.exception(f"`now` refresh failed for {user_email}")
        healthchecks.ping(ping, "/fail", body=f"{type(exc).__name__}: {exc}")
        return 1


# Mongo's "not authorized" code: the role lacks `update` on conversations.
_UNAUTHORIZED = 13
_TITLES_GRANT_HINT = (
    "the alaska_digest Mongo user can't update chat titles. Databases created before "
    "2026-11-28 need a one-off grant: README → Operations → 'Chat titles start with "
    "the date'"
)


def _date_titles(settings: Settings, user_email: str) -> int:
    """Prefix one user's titled chats with their date. Returns 0, EXIT_NOT_READY or 1."""
    try:
        with _mongo(settings) as mongo:
            db = LibreChatDB(mongo[settings.mongo_db])
            changed = db.prefix_titles_with_date(db.user_id(user_email), settings.timezone)
        if changed:
            logger.info(
                "dated chat titles", extra={"data": {"user": user_email, "changed": changed}}
            )
        return 0
    except UserNotFoundError as exc:
        logger.warning(f"chat titles not dated for {user_email}: {exc}")
        return EXIT_NOT_READY
    except OperationFailure as exc:
        if exc.code == _UNAUTHORIZED:
            logger.warning(f"chat titles not dated for {user_email}: {_TITLES_GRANT_HINT}")
            return EXIT_NOT_READY
        logger.exception(f"dating chat titles failed for {user_email}")
        return 1
    except Exception:
        logger.exception(f"dating chat titles failed for {user_email}")
        return 1


def _http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(10.0, connect=5.0), headers={"User-Agent": "alaska-now"}
    )


async def _now_value(settings: Settings, location: str) -> str:
    async with _http_client() as http:
        return await refresh_now(
            location,
            http,
            settings.open_meteo_geocoding_url,
            settings.open_meteo_forecast_url,
            temperature_unit=settings.temperature_unit,
            wind_speed_unit=settings.wind_speed_unit,
            now=lambda: datetime.now(UTC),
        )


def _schedule(settings: Settings) -> None:
    """The `scheduler` service: replaces host cron, which a sleeping laptop would
    skip, and runs every registered user's jobs independently."""

    def refresh_now_job(email: str) -> None:
        rc = _now(settings, email)
        if rc == EXIT_NOT_READY:
            raise NotReadyError(f"{email} not ready yet (logged above)")
        if rc != 0:
            raise RuntimeError(f"`now` refresh failed for {email} (logged above)")

    def date_titles_job(email: str) -> None:
        rc = _date_titles(settings, email)
        if rc == EXIT_NOT_READY:
            raise NotReadyError(f"see the warning above for {email}")
        if rc != 0:
            raise RuntimeError(f"dating chat titles failed for {email} (logged above)")

    def with_digester(job_name: str, work: Callable[[Digester], None]) -> None:
        healthchecks.ping(settings.hc_ping_url, "/start")
        try:
            digester, llm, mongo = _build(settings)
            with mongo:
                work(digester)
            logger.info(
                f"scheduled {job_name} finished",
                extra={
                    "data": {
                        "calls": llm.usage.calls,
                        "cost_usd": round(llm.usage.cost_usd, 6),
                        "key_spend_usd": llm.key_spend(),
                    }
                },
            )
            healthchecks.ping(settings.hc_ping_url, "")
        except UserNotFoundError as exc:
            raise NotReadyError(str(exc)) from exc  # not a failure: no /fail ping
        except Exception as exc:
            healthchecks.ping(settings.hc_ping_url, "/fail", body=f"{type(exc).__name__}: {exc}")
            raise

    def digest_day(email: str, day: date) -> None:
        def work(d: Digester) -> None:
            d.daily(email, day)
            if day.isoweekday() == 7:
                d.weekly(email, IsoWeek.of(day))

        with_digester(f"digest {email} {day}", work)

    def refresh_memory(email: str, day: date) -> None:
        with_digester(f"memory refresh {email} {day}", lambda d: d.refresh_memory(email, day))

    Scheduler(
        settings.notes_dir / ".schedule-state.json",
        tz_name=settings.timezone,
        clock=lambda: datetime.now(UTC),
        list_users=lambda: _all_user_emails(settings),
        refresh_now=refresh_now_job,
        digest_day=digest_day,
        refresh_memory=refresh_memory,
        date_titles=date_titles_job,
        digest_after_hour=settings.digest_after_hour,
    ).run_forever()


def _backfill(digester: Digester, user_email: str, start: date, end: date) -> None:
    if end < start:
        raise ValueError("--to is before --from")
    day = start
    while day <= end:
        digester.daily(user_email, day)
        if day.isoweekday() == 7:
            digester.weekly(user_email, IsoWeek.of(day))
        day += timedelta(days=1)


if __name__ == "__main__":
    sys.exit(main())
