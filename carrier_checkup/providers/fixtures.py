"""Demo data: fictional carriers stored in the same shape FMCSA returns.

The fixture USDOT numbers (99000001-99000006) are eight digits long and far above the
range FMCSA has issued, so they cannot collide with a real company. Names are invented.

Dates in fixtures are written as tokens such as "{{days_ago:120|%Y%m%d}}" so that a
"new carrier" stays new no matter when the demo is run.

Two ways to use the fixtures:
* FixtureProvider: returns bundles directly. Fast; used by unit tests and `--demo`.
* FixtureTransport: an httpx transport that answers QCMobile and Socrata URLs from the
  fixtures. Plugging it into LiveFmcsaProvider exercises the real HTTP, retry, cache and
  circuit-breaker code in demo mode, including a switchable simulated outage.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from importlib import resources
from typing import Any

import httpx

from .base import CarrierNotFoundError, ProviderResult

_TOKEN = re.compile(r"\{\{days_ago:(\d+)(?:\|([^}]*))?\}\}")
DEMO_SOURCE = "DEMO DATA - fictional carrier, not a real FMCSA record"


def _today_utc() -> date:
    return datetime.now(UTC).date()


class FixtureStore:
    """Loads fixture JSON files packaged in carrier_checkup/fixtures."""

    def __init__(self, today: Callable[[], date] = _today_utc) -> None:
        self._today = today
        self._raw: dict[str, str] = {}
        folder = resources.files("carrier_checkup") / "fixtures"
        for item in folder.iterdir():
            if item.name.endswith(".json"):
                self._raw[item.name.removesuffix(".json")] = item.read_text(encoding="utf-8")

    def dot_numbers(self) -> list[str]:
        return sorted(self._raw)

    def describe(self) -> list[tuple[str, str, str]]:
        """(dot, name, scenario) for each fixture, for the demo picker."""
        out = []
        for dot in self.dot_numbers():
            data = json.loads(self._raw[dot])
            name = data["carrier"]["content"]["carrier"]["legalName"]
            out.append((dot, name, data.get("_scenario", "")))
        return out

    def bundle(self, dot_number: str) -> dict[str, Any]:
        raw = self._raw.get(dot_number)
        if raw is None:
            raise CarrierNotFoundError(
                f"USDOT {dot_number} is not in the demo data. Demo USDOT numbers: "
                + ", ".join(self.dot_numbers())
            )
        today = self._today()

        def substitute(match: re.Match[str]) -> str:
            day = today - timedelta(days=int(match.group(1)))
            return day.strftime(match.group(2) or "%Y-%m-%d")

        data = json.loads(_TOKEN.sub(substitute, raw))
        data.pop("_scenario", None)
        return data


class FixtureProvider:
    """CarrierDataProvider that serves fixtures directly."""

    name = "demo-fixtures"
    is_demo = True

    def __init__(
        self,
        store: FixtureStore | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.store = store or FixtureStore()
        self._now = now

    def fetch(self, dot_number: str) -> ProviderResult:
        return ProviderResult(
            bundle=self.store.bundle(dot_number),
            fetched_at=self._now(),
            source=DEMO_SOURCE,
            is_demo=True,
        )


class FixtureTransport(httpx.BaseTransport):
    """Answers FMCSA-shaped URLs from fixtures. Set `outage = True` to return HTTP 503."""

    def __init__(self, store: FixtureStore | None = None) -> None:
        self.store = store or FixtureStore()
        self.outage = False
        self.requests = 0

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        if self.outage:
            return httpx.Response(503, text="Service Unavailable (simulated outage)")
        path = request.url.path
        if "/qc/services/carriers/" in path:
            parts = path.split("/qc/services/carriers/", 1)[1].strip("/").split("/")
            dot = parts[0]
            try:
                bundle = self.store.bundle(dot)
            except CarrierNotFoundError:
                return httpx.Response(200, json={"content": None})
            if len(parts) == 1:
                return httpx.Response(200, json=bundle["carrier"])
            if parts[1] == "authority":
                return httpx.Response(200, json=bundle.get("authority") or {"content": []})
            return httpx.Response(404)
        if path.endswith(".json") and "dot_number" in request.url.params:
            dot = request.url.params["dot_number"]
            try:
                return httpx.Response(200, json=self.store.bundle(dot).get("census") or [])
            except CarrierNotFoundError:
                return httpx.Response(200, json=[])
        return httpx.Response(404)
