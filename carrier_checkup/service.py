"""Glue between input validation, a data provider, parsing and grading."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime

from .dot import normalize_dot_number
from .grading import DEFAULT_RULES, GradingRules, evaluate
from .models import ReportCard
from .parsing import CarrierNotInPayloadError, parse_bundle
from .providers.base import CarrierDataProvider, CarrierNotFoundError

DISCLAIMER = (
    "Informational only. This report summarizes public FMCSA data and may be incomplete or "
    "out of date. It is not an official safety rating. Always verify a carrier on FMCSA's "
    "official SAFER site (https://safer.fmcsa.dot.gov) before making decisions."
)


def safer_url(dot_number: str) -> str:
    return (
        "https://safer.fmcsa.dot.gov/query.asp?searchtype=ANY&query_type=queryCarrierSnapshot"
        f"&query_param=USDOT&query_string={dot_number}"
    )


class CheckupService:
    def __init__(
        self,
        provider: CarrierDataProvider,
        today: Callable[[], date] = lambda: datetime.now(UTC).date(),
        rules: GradingRules = DEFAULT_RULES,
    ) -> None:
        self.provider = provider
        self._today = today
        self._rules = rules

    def check(self, raw_dot: str | int) -> ReportCard:
        """Validate input, fetch data, and grade. Raises InvalidDotNumberError,
        CarrierNotFoundError, ProviderUnavailableError or ProviderConfigError."""
        dot = normalize_dot_number(raw_dot)
        result = self.provider.fetch(dot)
        try:
            profile = parse_bundle(dot, result.bundle)
        except CarrierNotInPayloadError as exc:
            raise CarrierNotFoundError(f"FMCSA has no carrier with USDOT number {dot}.") from exc
        graded = evaluate(profile, self._today(), self._rules)
        return ReportCard(
            profile=profile,
            score=graded.score,
            grade=graded.grade,
            summary=graded.summary,
            findings=graded.findings,
            data_as_of=result.fetched_at,
            source=result.source,
            is_demo=result.is_demo,
            is_stale=result.is_stale,
            stale_reason=result.stale_reason,
            notices=result.notices,
        )
