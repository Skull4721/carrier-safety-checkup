"""LiveFmcsaProvider behavior with a fake transport: no real network is used."""

from __future__ import annotations

import httpx
import pytest

from carrier_checkup.cache import SqliteCache
from carrier_checkup.providers import (
    CarrierNotFoundError,
    LiveFmcsaProvider,
    ProviderConfigError,
    ProviderUnavailableError,
)
from carrier_checkup.resilience import BreakerState, CircuitBreaker, RetryPolicy

KEY = "secret-test-key"
CARRIER = {"content": {"carrier": {"dotNumber": 1234567, "legalName": "ACME"}}}
AUTHORITY = {"content": [{"carrierAuthority": {"commonAuthorityStatus": "A"}}]}
CENSUS = [{"dot_number": "1234567", "add_date": "20150101"}]


class Router:
    """Fake FMCSA. Each route has a queue of responses; the last one repeats."""

    def __init__(self) -> None:
        self.routes: dict[str, list] = {
            "carrier": [httpx.Response(200, json=CARRIER)],
            "authority": [httpx.Response(200, json=AUTHORITY)],
            "census": [httpx.Response(200, json=CENSUS)],
        }
        self.calls: list[httpx.Request] = []

    def kind(self, request: httpx.Request) -> str:
        if "data.transportation.gov" in request.url.host:
            return "census"
        return "authority" if request.url.path.endswith("/authority") else "carrier"

    def count(self, kind: str) -> int:
        return sum(1 for r in self.calls if self.kind(r) == kind)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        queue = self.routes[self.kind(request)]
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item


_open: list[LiveFmcsaProvider] = []


@pytest.fixture(autouse=True)
def _close_providers():
    yield
    while _open:
        _open.pop().close()


def make(router: Router, clock, **kwargs) -> LiveFmcsaProvider:
    defaults = {
        "cache": SqliteCache(":memory:", clock=clock),
        "transport": httpx.MockTransport(router),
        "retry": RetryPolicy(max_attempts=3, base_delay=1.0, max_delay=4.0),
        "qc_breaker": CircuitBreaker(failure_threshold=2, reset_timeout=60, clock=clock),
        "census_breaker": CircuitBreaker(failure_threshold=2, reset_timeout=60, clock=clock),
        "ttl_seconds": 3600,
        "max_stale_seconds": 86400,
        "min_interval_seconds": 0,
        "clock": clock,
        "sleep": clock.sleep,
        "rand": lambda: 1.0,
    }
    defaults.update(kwargs)
    provider = LiveFmcsaProvider(KEY, **defaults)
    _open.append(provider)
    return provider


def test_happy_path_fetches_all_three_sources(clock):
    router = Router()
    result = make(router, clock).fetch("1234567")
    assert result.bundle["carrier"] == CARRIER
    assert result.bundle["authority"] == AUTHORITY
    assert result.bundle["census"] == CENSUS
    assert not result.is_stale
    assert not result.is_demo
    assert result.notices == ()
    carrier_req = router.calls[0]
    assert carrier_req.url.path == "/qc/services/carriers/1234567"
    assert carrier_req.url.params["webKey"] == KEY
    census_req = router.calls[2]
    assert census_req.url.params["dot_number"] == "1234567"
    assert "X-App-Token" not in census_req.headers


def test_socrata_app_token_sent_as_header(clock):
    router = Router()
    make(router, clock, app_token="tok").fetch("1234567")
    assert router.calls[2].headers["X-App-Token"] == "tok"


def test_fresh_cache_hit_skips_network(clock):
    router = Router()
    provider = make(router, clock)
    provider.fetch("1234567")
    clock.advance(3599)
    result = provider.fetch("1234567")
    assert len(router.calls) == 3
    assert "(cached)" in result.source
    assert not result.is_stale


def test_expired_cache_triggers_refetch(clock):
    router = Router()
    provider = make(router, clock)
    provider.fetch("1234567")
    clock.advance(3600)
    provider.fetch("1234567")
    assert router.count("carrier") == 2


def test_retries_5xx_with_exponential_backoff_then_succeeds(clock):
    router = Router()
    router.routes["carrier"] = [
        httpx.Response(503),
        httpx.Response(502),
        httpx.Response(200, json=CARRIER),
    ]
    result = make(router, clock).fetch("1234567")
    assert result.bundle["carrier"] == CARRIER
    assert clock.sleeps == [1.0, 2.0]  # base * 2**attempt with rand = 1.0


def test_timeouts_and_network_errors_are_retried(clock):
    router = Router()
    router.routes["carrier"] = [
        httpx.ReadTimeout("slow"),
        httpx.ConnectError("refused"),
        httpx.Response(200, json=CARRIER),
    ]
    assert make(router, clock).fetch("1234567").bundle["carrier"] == CARRIER


def test_non_json_200_is_retried(clock):
    router = Router()
    router.routes["carrier"] = [
        httpx.Response(200, text="<html>Down for maintenance</html>"),
        httpx.Response(200, json=CARRIER),
    ]
    assert make(router, clock).fetch("1234567").bundle["carrier"] == CARRIER


def test_429_honours_retry_after_header(clock):
    router = Router()
    router.routes["carrier"] = [
        httpx.Response(429, headers={"Retry-After": "7"}),
        httpx.Response(200, json=CARRIER),
    ]
    make(router, clock).fetch("1234567")
    assert clock.sleeps == [7.0]


def test_429_without_header_falls_back_to_backoff(clock):
    router = Router()
    router.routes["carrier"] = [httpx.Response(429), httpx.Response(200, json=CARRIER)]
    make(router, clock).fetch("1234567")
    assert clock.sleeps == [1.0]


def test_client_side_throttle_spaces_requests(clock):
    router = Router()
    make(router, clock, min_interval_seconds=0.5).fetch("1234567")
    assert clock.sleeps == [0.5, 0.5]  # three requests, two waits


def test_gives_up_after_max_attempts_without_cache(clock):
    router = Router()
    router.routes["carrier"] = [httpx.Response(500)]
    with pytest.raises(ProviderUnavailableError, match="no saved copy"):
        make(router, clock).fetch("1234567")
    assert router.count("carrier") == 3
    assert len(clock.sleeps) == 2  # no sleep after the final attempt


def test_outage_serves_stale_cache_with_age(clock):
    router = Router()
    provider = make(router, clock)
    provider.fetch("1234567")
    clock.advance(5 * 3600)
    router.routes["carrier"] = [httpx.Response(503)]
    result = provider.fetch("1234567")
    assert result.is_stale
    assert "saved copy from 5 hours ago" in result.stale_reason
    assert "HTTP 503" in result.stale_reason
    assert result.bundle["carrier"] == CARRIER
    assert "(saved copy)" in result.source


def test_stale_cache_too_old_is_not_served(clock):
    router = Router()
    provider = make(router, clock)
    provider.fetch("1234567")
    clock.advance(86401)
    router.routes["carrier"] = [httpx.Response(503)]
    with pytest.raises(ProviderUnavailableError):
        provider.fetch("1234567")


def test_circuit_opens_and_stops_calling_fmcsa(clock):
    router = Router()
    router.routes["carrier"] = [httpx.Response(500)]
    provider = make(router, clock)
    for _ in range(2):
        with pytest.raises(ProviderUnavailableError):
            provider.fetch("1234567")
    assert provider.qc_breaker.state is BreakerState.OPEN
    calls_before = len(router.calls)

    with pytest.raises(ProviderUnavailableError, match="circuit breaker open"):
        provider.fetch("7654321")
    assert len(router.calls) == calls_before  # no request was made


def test_open_circuit_still_serves_cached_copy(clock):
    router = Router()
    provider = make(router, clock)
    provider.fetch("1234567")
    clock.advance(7200)
    router.routes["carrier"] = [httpx.Response(500)]
    provider.fetch("1234567")  # stale #1, breaker failure 1
    provider.fetch("1234567")  # stale #2, breaker opens
    calls = len(router.calls)
    result = provider.fetch("1234567")
    assert result.is_stale
    assert "circuit breaker open" in result.stale_reason
    assert len(router.calls) == calls


def test_circuit_recovers_after_timeout(clock):
    router = Router()
    router.routes["carrier"] = [httpx.Response(500)]
    provider = make(router, clock)
    for _ in range(2):
        with pytest.raises(ProviderUnavailableError):
            provider.fetch("1234567")
    clock.advance(61)
    router.routes["carrier"] = [httpx.Response(200, json=CARRIER)]
    assert provider.fetch("1234567").bundle["carrier"] == CARRIER
    assert provider.qc_breaker.state is BreakerState.CLOSED


@pytest.mark.parametrize("payload", [{"content": None}, {"content": []}, []])
def test_empty_content_means_not_found(clock, payload):
    router = Router()
    router.routes["carrier"] = [httpx.Response(200, json=payload)]
    with pytest.raises(CarrierNotFoundError):
        make(router, clock).fetch("1234567")


def test_404_means_not_found_and_does_not_trip_breaker(clock):
    router = Router()
    router.routes["carrier"] = [httpx.Response(404)]
    provider = make(router, clock)
    for _ in range(3):
        with pytest.raises(CarrierNotFoundError):
            provider.fetch("1234567")
    assert provider.qc_breaker.state is BreakerState.CLOSED
    assert router.count("carrier") == 3  # not retried


@pytest.mark.parametrize("status", [401, 403])
def test_rejected_key_is_config_error_and_key_never_leaks(clock, status):
    router = Router()
    router.routes["carrier"] = [httpx.Response(status)]
    with pytest.raises(ProviderConfigError) as exc:
        make(router, clock).fetch("1234567")
    assert KEY not in str(exc.value)
    assert router.count("carrier") == 1


def test_unexpected_4xx_is_not_retried(clock):
    router = Router()
    router.routes["carrier"] = [httpx.Response(418)]
    with pytest.raises(ProviderUnavailableError, match="418"):
        make(router, clock).fetch("1234567")
    assert router.count("carrier") == 1


def test_key_not_in_error_messages_on_network_failure(clock):
    router = Router()
    router.routes["carrier"] = [httpx.ConnectError(f"failed for webKey={KEY}")]
    with pytest.raises(ProviderUnavailableError) as exc:
        make(router, clock).fetch("1234567")
    assert KEY not in str(exc.value)


def test_optional_sources_degrade_with_notices(clock):
    router = Router()
    router.routes["authority"] = [httpx.Response(500)]
    router.routes["census"] = [httpx.ConnectError("down")]
    result = make(router, clock).fetch("1234567")
    assert result.bundle["authority"] is None
    assert result.bundle["census"] is None
    assert any("Authority details" in n for n in result.notices)
    assert any("Census data" in n for n in result.notices)


def test_authority_404_means_no_authority(clock):
    router = Router()
    router.routes["authority"] = [httpx.Response(404)]
    result = make(router, clock).fetch("1234567")
    assert result.bundle["authority"] == {"content": []}
    assert result.notices == ()


def test_notices_survive_cache_round_trip(clock):
    router = Router()
    router.routes["census"] = [httpx.Response(500)]
    provider = make(router, clock)
    provider.fetch("1234567")
    cached = provider.fetch("1234567")
    assert any("Census" in n for n in cached.notices)
    assert "_notices" not in cached.bundle


def test_missing_key_is_rejected_up_front(clock):
    cache = SqliteCache(":memory:")
    with pytest.raises(ProviderConfigError, match="webKey"):
        LiveFmcsaProvider("  ", cache)
    cache.close()


def test_close_closes_client(clock):
    provider = LiveFmcsaProvider(
        KEY, SqliteCache(":memory:"), transport=httpx.MockTransport(Router())
    )
    provider.close()
    assert provider._client.is_closed
