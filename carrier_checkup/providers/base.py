"""The CarrierDataProvider interface and the errors every provider may raise."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, runtime_checkable


class CarrierNotFoundError(LookupError):
    """FMCSA has no carrier with this USDOT number."""


class ProviderUnavailableError(RuntimeError):
    """The data source could not be reached and no usable cached copy exists."""


class ProviderConfigError(RuntimeError):
    """The provider is misconfigured (for example a missing or rejected webKey)."""


@dataclass(frozen=True)
class ProviderResult:
    """Raw data for one carrier plus where it came from and how old it is."""

    bundle: dict[str, Any]
    fetched_at: datetime
    source: str
    is_demo: bool
    is_stale: bool = False
    stale_reason: str | None = None
    notices: tuple[str, ...] = field(default_factory=tuple)


@runtime_checkable
class CarrierDataProvider(Protocol):
    """Anything that can return a raw carrier bundle for a normalized DOT number."""

    name: str
    is_demo: bool

    def fetch(self, dot_number: str) -> ProviderResult:
        """Return the bundle or raise CarrierNotFoundError / ProviderUnavailableError."""
        ...
