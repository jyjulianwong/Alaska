import httpx
import pytest
import respx

from alaska.digest.openrouter import OpenRouterClient, OpenRouterError

BASE = "https://openrouter.test/api/v1"


def _client() -> OpenRouterClient:
    return OpenRouterClient("sk-test", "m/model", BASE, backoff_seconds=0)


def _ok(content: str = "hello") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.0012},
        },
    )


@respx.mock
def test_complete_records_usage() -> None:
    route = respx.post(f"{BASE}/chat/completions").mock(return_value=_ok())
    client = _client()
    assert client.complete("sys", "user") == "hello"
    assert client.usage.calls == 1 and client.usage.prompt_tokens == 10
    assert client.usage.cost_usd == pytest.approx(0.0012)
    sent = route.calls[0].request
    assert sent.headers["Authorization"] == "Bearer sk-test"
    assert b'"usage":{"include":true}' in sent.content.replace(b" ", b"")


@respx.mock
def test_retries_then_succeeds() -> None:
    respx.post(f"{BASE}/chat/completions").mock(
        side_effect=[httpx.Response(429), httpx.Response(200, json={"error": "upstream"}), _ok()]
    )
    assert _client().complete("s", "u") == "hello"


@respx.mock
def test_gives_up_after_max_attempts() -> None:
    respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(503))
    with pytest.raises(OpenRouterError, match="gave up"):
        _client().complete("s", "u")


@respx.mock
def test_fails_fast_on_auth_error() -> None:
    route = respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(401))
    with pytest.raises(OpenRouterError, match="401"):
        _client().complete("s", "u")
    assert route.call_count == 1


@respx.mock
def test_key_spend_is_best_effort() -> None:
    respx.get(f"{BASE}/key").mock(
        return_value=httpx.Response(200, json={"data": {"usage_monthly": 1.5, "limit": 10}})
    )
    assert _client().key_spend() == {"usage_monthly": 1.5, "limit": 10}
    respx.get(f"{BASE}/key").mock(return_value=httpx.Response(500))
    assert _client().key_spend() == {}


def test_requires_key() -> None:
    with pytest.raises(ValueError):
        OpenRouterClient("", "m")
