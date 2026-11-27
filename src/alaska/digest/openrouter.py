"""Thin OpenRouter chat-completions client with retries and usage accounting."""

import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


class OpenRouterError(RuntimeError):
    pass


@dataclass
class Usage:
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0

    def add(self, usage: dict[str, Any]) -> None:
        self.calls += 1
        self.prompt_tokens += int(usage.get("prompt_tokens") or 0)
        self.completion_tokens += int(usage.get("completion_tokens") or 0)
        self.cost_usd += float(usage.get("cost") or 0.0)


class OpenRouterClient:
    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = "https://openrouter.ai/api/v1",
        *,
        max_attempts: int = 5,
        backoff_seconds: float = 2.0,
        http: httpx.Client | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("ALASKA_OPENROUTER_API_KEY is not set")
        self.model = model
        self.usage = Usage()
        self._max_attempts = max_attempts
        self._backoff = backoff_seconds
        self._http = http or httpx.Client(
            base_url=base_url,
            timeout=httpx.Timeout(300.0, connect=10.0),
            headers={
                "Authorization": f"Bearer {api_key}",
                # Shown in OpenRouter's activity view, so digest spend is easy to spot.
                "X-Title": "ALASKA digest",
            },
        )

    def complete(self, system: str, user: str, *, max_tokens: int = 2000) -> str:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.2,
            "max_tokens": max_tokens,
            "usage": {"include": True},
        }
        data = self._post_with_retry("/chat/completions", payload)
        if usage := data.get("usage"):
            self.usage.add(usage)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise OpenRouterError(f"unexpected response shape: {str(data)[:500]}") from exc
        if not isinstance(content, str) or not content.strip():
            raise OpenRouterError("model returned empty content")
        return content.strip()

    def key_spend(self) -> dict[str, Any]:
        """Usage figures for this API key (GET /key). Best effort: {} on failure."""
        try:
            response = self._http.get("/key")
            response.raise_for_status()
            data = response.json().get("data", {})
            return {
                k: data.get(k)
                for k in ("usage", "usage_daily", "usage_weekly", "usage_monthly", "limit")
                if k in data
            }
        except Exception:
            logger.warning("could not read OpenRouter key usage")
            return {}

    def _post_with_retry(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(1, self._max_attempts + 1):
            try:
                response = self._http.post(path, json=payload)
                if response.status_code in _RETRYABLE_STATUS:
                    raise OpenRouterError(f"HTTP {response.status_code}: {response.text[:300]}")
                response.raise_for_status()
                data: dict[str, Any] = response.json()
                # OpenRouter can return 200 with an error body when an upstream
                # provider fails mid-request.
                if "error" in data:
                    raise OpenRouterError(f"upstream error: {data['error']}")
                return data
            except (httpx.TransportError, OpenRouterError) as exc:
                last_error = exc
                if attempt == self._max_attempts:
                    break
                delay = self._backoff * 2 ** (attempt - 1)
                logger.warning(
                    "OpenRouter call failed, retrying",
                    extra={"data": {"attempt": attempt, "delay_s": delay, "error": str(exc)}},
                )
                time.sleep(delay)
            except httpx.HTTPStatusError as exc:
                # 4xx other than the retryable ones (bad key, bad model): fail fast.
                raise OpenRouterError(
                    f"HTTP {exc.response.status_code}: {exc.response.text[:300]}"
                ) from exc
        raise OpenRouterError(f"gave up after {self._max_attempts} attempts: {last_error}")
