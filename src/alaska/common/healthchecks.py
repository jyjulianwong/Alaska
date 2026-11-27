import logging
import urllib.request

logger = logging.getLogger(__name__)


def ping(base_url: str, suffix: str = "", body: str = "") -> None:
    """Best-effort Healthchecks.io ping: `suffix` is "", "/start" or "/fail".

    Never raises — a monitoring outage must not fail the job it monitors. Uses the
    standard library so both containers can call it without an HTTP dependency.
    """
    if not base_url:
        return
    url = base_url.rstrip("/") + suffix
    try:
        request = urllib.request.Request(url, data=body.encode()[:10_000], method="POST")
        with urllib.request.urlopen(request, timeout=10):
            pass
    except Exception:
        logger.warning("healthchecks ping failed", extra={"data": {"suffix": suffix}})
