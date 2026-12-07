"""Live FMCSA provider: QCMobile API plus the Company Census File on data.transportation.gov.

Request flow for one USDOT number:

1. Fresh cache hit (younger than the TTL)  -> return it, no network.
2. Otherwise call FMCSA, through a circuit breaker per host, with retries and backoff.
   * QCMobile /carriers/{dot}            required
   * QCMobile /carriers/{dot}/authority  optional (report notes if missing)
   * Socrata Company Census File row     optional (gives the registration date)
3. If the required call fails, or the breaker is open, fall back to a stale cache entry
   up to `max_stale` old and mark the result as stale with the reason.
4. Only if there is no usable cache entry does the caller get ProviderUnavailableError.

The webKey is sent as a query parameter (that is how QCMobile works) and is never
included in exceptions, notices or logs.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx

from ..cache import CacheEntry, SqliteCache
from ..resilience import CircuitBreaker, CircuitOpenError, RetryPolicy
from .base import (
    CarrierNotFoundError,
    ProviderConfigError,
    ProviderResult,
    ProviderUnavailableError,
)

log = logging.getLogger(__name__)

QC_BASE_URL = "https://mobile.fmcsa.dot.gov/qc/services"
CENSUS_URL = "https://data.transportation.gov/resource/az4n-8mr2.json"
CACHE_VERSION = "v1"
USER_AGENT = "carrier-safety-checkup/1.0 (+https://github.com/Skull4721/carrier-safety-checkup)"


def _describe_age(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 1:
        return "less than a minute"
    if minutes < 60:
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    hours = minutes // 60
    if hours < 48:
        return f"{hours} hour{'s' if hours != 1 else ''}"
    days = hours // 24
    return f"{days} days"


class LiveFmcsaProvider:
    name = "fmcsa-live"

    def __init__(
        self,
        web_key: str,
        cache: SqliteCache,
        *,
        app_token: str | None = None,
        transport: httpx.BaseTransport | None = None,
        retry: RetryPolicy | None = None,
        qc_breaker: CircuitBreaker | None = None,
        census_breaker: CircuitBreaker | None = None,
        ttl_seconds: float = 12 * 3600,
        max_stale_seconds: float = 7 * 24 * 3600,
        timeout_seconds: float = 10.0,
        min_interval_seconds: float = 0.25,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
        rand: Callable[[], float] = random.random,
        is_demo: bool = False,
        source_label: str = "FMCSA QCMobile API + data.transportation.gov",
        qc_base_url: str = QC_BASE_URL,
        census_url: str = CENSUS_URL,
    ) -> None:
        if not web_key or not web_key.strip():
            raise ProviderConfigError(
                "Live mode needs an FMCSA webKey. Set FMCSA_WEBKEY or use demo mode."
            )
        self._web_key = web_key.strip()
        self._app_token = app_token
        self.cache = cache
        self.retry = retry or RetryPolicy()
        self.qc_breaker = qc_breaker or CircuitBreaker(clock=clock)
        self.census_breaker = census_breaker or CircuitBreaker(clock=clock)
        self.ttl = ttl_seconds
        self.max_stale = max_stale_seconds
        self.min_interval = min_interval_seconds
        self._clock = clock
        self._sleep = sleep
        self._rand = rand
        self._last_request_at: float | None = None
        self.is_demo = is_demo
        self.source_label = source_label
        self.qc_base_url = qc_base_url.rstrip("/")
        self.census_url = census_url
        self._client = httpx.Client(
            transport=transport,
            timeout=httpx.Timeout(timeout_seconds, connect=min(5.0, timeout_seconds)),
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            follow_redirects=False,
        )

    # --- public ----------------------------------------------------------------------

    def fetch(self, dot_number: str) -> ProviderResult:
        key = f"bundle:{CACHE_VERSION}:{dot_number}"
        cached = self.cache.get(key)
        now = self._clock()
        if cached is not None and cached.age(now) < self.ttl:
            return self._result(cached, source=f"{self.source_label} (cached)")

        try:
            bundle = self._fetch_bundle(dot_number)
        except (ProviderUnavailableError, CircuitOpenError) as exc:
            reason = (
                "FMCSA has been failing, so requests are paused for "
                f"{exc.retry_in:.0f}s (circuit breaker open)"
                if isinstance(exc, CircuitOpenError)
                else f"FMCSA could not be reached ({exc})"
            )
            if cached is not None and cached.age(now) <= self.max_stale:
                age = _describe_age(cached.age(now))
                return self._result(
                    cached,
                    source=f"{self.source_label} (saved copy)",
                    stale_reason=f"{reason}. Showing a saved copy from {age} ago.",
                )
            raise ProviderUnavailableError(
                f"{reason}, and there is no saved copy of this carrier. Try again later."
            ) from exc

        entry = self.cache.set(key, bundle)
        return self._result(entry, source=self.source_label)

    def close(self) -> None:
        self._client.close()
        self.cache.close()

    # --- internals -------------------------------------------------------------------

    def _result(
        self, entry: CacheEntry, *, source: str, stale_reason: str | None = None
    ) -> ProviderResult:
        bundle = dict(entry.payload)
        notices = tuple(bundle.pop("_notices", []) or [])
        return ProviderResult(
            bundle=bundle,
            fetched_at=datetime.fromtimestamp(entry.stored_at, tz=UTC),
            source=source,
            is_demo=self.is_demo,
            is_stale=stale_reason is not None,
            stale_reason=stale_reason,
            notices=notices,
        )

    def _fetch_bundle(self, dot_number: str) -> dict[str, Any]:
        qc_params = {"webKey": self._web_key}
        carrier = self._get_json(
            f"{self.qc_base_url}/carriers/{dot_number}", qc_params, self.qc_breaker
        )
        if not isinstance(carrier, dict) or carrier.get("content") in (None, [], {}):
            raise CarrierNotFoundError(f"FMCSA has no carrier with USDOT number {dot_number}.")

        notices: list[str] = []
        authority: Any = None
        try:
            authority = self._get_json(
                f"{self.qc_base_url}/carriers/{dot_number}/authority",
                qc_params,
                self.qc_breaker,
            )
        except CarrierNotFoundError:
            authority = {"content": []}
        except (ProviderUnavailableError, CircuitOpenError):
            notices.append("Authority details were unavailable; status comes from the summary.")

        census: Any = None
        headers = {"X-App-Token": self._app_token} if self._app_token else None
        try:
            census = self._get_json(
                self.census_url,
                {"dot_number": dot_number, "$limit": "1"},
                self.census_breaker,
                headers=headers,
            )
        except (CarrierNotFoundError, ProviderUnavailableError, CircuitOpenError):
            notices.append("Census data was unavailable, so company age was not checked.")

        return {
            "carrier": carrier,
            "authority": authority,
            "census": census if isinstance(census, list) else None,
            "_notices": notices,
        }

    def _throttle(self) -> None:
        if self._last_request_at is not None:
            wait = self.min_interval - (self._clock() - self._last_request_at)
            if wait > 0:
                self._sleep(wait)
        self._last_request_at = self._clock()

    def _get_json(
        self,
        url: str,
        params: dict[str, str],
        breaker: CircuitBreaker,
        headers: dict[str, str] | None = None,
    ) -> Any:
        breaker.before_call()
        last_error = "no response"
        for attempt in range(self.retry.max_attempts):
            self._throttle()
            delay: float
            try:
                response = self._client.get(url, params=params, headers=headers)
            except httpx.TimeoutException:
                last_error = "timed out"
                delay = self.retry.backoff(attempt, self._rand)
            except httpx.TransportError as exc:
                last_error = f"network error: {type(exc).__name__}"
                delay = self.retry.backoff(attempt, self._rand)
            else:
                status = response.status_code
                if 200 <= status < 300:
                    try:
                        data = response.json()
                    except ValueError:
                        last_error = "response was not JSON (maintenance page?)"
                        delay = self.retry.backoff(attempt, self._rand)
                    else:
                        breaker.record_success()
                        return data
                elif status == 404:
                    breaker.record_success()
                    raise CarrierNotFoundError("Not found")
                elif status in (401, 403):
                    breaker.record_success()
                    raise ProviderConfigError(
                        "FMCSA rejected the request (HTTP "
                        f"{status}). Check that the webKey or app token is valid."
                    )
                elif status == 429:
                    last_error = "rate limited (HTTP 429)"
                    delay = self.retry.retry_after(
                        response.headers.get("Retry-After"), now=self._clock()
                    ) or self.retry.backoff(attempt, self._rand)
                elif status >= 500:
                    last_error = f"HTTP {status}"
                    delay = self.retry.backoff(attempt, self._rand)
                else:
                    breaker.record_success()
                    raise ProviderUnavailableError(f"unexpected HTTP {status}")
            log.warning("FMCSA request attempt %d failed: %s", attempt + 1, last_error)
            if attempt < self.retry.max_attempts - 1:
                self._sleep(delay)
        breaker.record_failure()
        raise ProviderUnavailableError(last_error)
