"""Settings from environment variables, plus the provider factory."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from .cache import SqliteCache
from .providers import FixtureProvider, FixtureStore, FixtureTransport, LiveFmcsaProvider
from .providers.base import CarrierDataProvider, ProviderConfigError
from .providers.fixtures import DEMO_SOURCE
from .resilience import CircuitBreaker, RetryPolicy

VALID_MODES = ("auto", "demo", "live")


def _default_cache_path() -> Path:
    return Path.home() / ".cache" / "carrier-checkup" / "cache.sqlite3"


@dataclass(frozen=True)
class Settings:
    web_key: str | None = None
    socrata_app_token: str | None = None
    mode: str = "auto"
    cache_path: Path = field(default_factory=_default_cache_path)
    cache_ttl_hours: float = 12.0
    max_stale_days: float = 7.0
    timeout_seconds: float = 10.0

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env

        def num(name: str, default: float) -> float:
            raw = env.get(name, "").strip()
            try:
                value = float(raw) if raw else default
            except ValueError:
                return default
            return value if value > 0 else default

        mode = env.get("CARRIER_CHECKUP_MODE", "auto").strip().lower() or "auto"
        if mode not in VALID_MODES:
            mode = "auto"
        cache = env.get("CARRIER_CHECKUP_CACHE", "").strip()
        return cls(
            web_key=env.get("FMCSA_WEBKEY", "").strip() or None,
            socrata_app_token=env.get("SOCRATA_APP_TOKEN", "").strip() or None,
            mode=mode,
            cache_path=Path(cache) if cache else _default_cache_path(),
            cache_ttl_hours=num("CARRIER_CHECKUP_CACHE_TTL_HOURS", 12.0),
            max_stale_days=num("CARRIER_CHECKUP_MAX_STALE_DAYS", 7.0),
            timeout_seconds=num("CARRIER_CHECKUP_TIMEOUT_SECONDS", 10.0),
        )

    def use_demo(self) -> bool:
        if self.mode == "demo":
            return True
        if self.mode == "live":
            return False
        return not self.web_key


def build_live_provider(settings: Settings) -> LiveFmcsaProvider:
    if not settings.web_key:
        raise ProviderConfigError(
            "Live mode needs an FMCSA webKey. Set FMCSA_WEBKEY or use demo mode."
        )
    return LiveFmcsaProvider(
        web_key=settings.web_key,
        cache=SqliteCache(settings.cache_path),
        app_token=settings.socrata_app_token,
        ttl_seconds=settings.cache_ttl_hours * 3600,
        max_stale_seconds=settings.max_stale_days * 86400,
        timeout_seconds=settings.timeout_seconds,
    )


def build_demo_http_provider(
    transport: FixtureTransport | None = None,
    cache: SqliteCache | None = None,
    ttl_seconds: float = 120.0,
) -> tuple[LiveFmcsaProvider, FixtureTransport]:
    """The real HTTP provider wired to fixtures. Lets the UI demo caching and outages.

    A short TTL keeps the demo honest: after two minutes the provider goes back to the
    "network", so the simulated outage switch shows the stale-copy fallback.
    """
    transport = transport or FixtureTransport(FixtureStore())
    provider = LiveFmcsaProvider(
        web_key="demo-key-not-secret",
        cache=cache or SqliteCache(":memory:"),
        transport=transport,
        retry=RetryPolicy(max_attempts=3, base_delay=0.1, max_delay=0.4),
        qc_breaker=CircuitBreaker(failure_threshold=2, reset_timeout=30),
        census_breaker=CircuitBreaker(failure_threshold=2, reset_timeout=30),
        ttl_seconds=ttl_seconds,
        min_interval_seconds=0.0,
        is_demo=True,
        source_label=DEMO_SOURCE,
        qc_base_url="https://demo.invalid/qc/services",
        census_url="https://demo.invalid/resource/census.json",
    )
    return provider, transport


def build_provider(settings: Settings, force_demo: bool | None = None) -> CarrierDataProvider:
    demo = settings.use_demo() if force_demo is None else force_demo
    if demo:
        return FixtureProvider()
    return build_live_provider(settings)
