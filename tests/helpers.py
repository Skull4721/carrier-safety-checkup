from __future__ import annotations

from dataclasses import replace
from datetime import date

from carrier_checkup.models import (
    AuthorityStatus,
    CarrierProfile,
    CrashStats,
    InspectionStats,
    Insurance,
)

TODAY = date(2026, 6, 1)


class FakeClock:
    """Shared fake time for cache, throttle and breaker. sleep() advances it."""

    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def advance(self, seconds: float) -> None:
        self.now += seconds


def good_profile(**overrides) -> CarrierProfile:
    """A clean, established carrier. Tests override one thing at a time."""
    base = CarrierProfile(
        dot_number="1234567",
        legal_name="TEST FREIGHT LLC",
        city="RAPID CITY",
        state="SD",
        entity_type="CARRIER",
        operation="Interstate",
        allowed_to_operate=True,
        usdot_status_active=True,
        common_authority=AuthorityStatus.ACTIVE,
        contract_authority=AuthorityStatus.NONE,
        broker_authority=AuthorityStatus.NONE,
        mc_numbers=("MC-111",),
        registered_on=date(2015, 1, 1),
        mcs150_date=date(2025, 12, 1),
        mcs150_outdated=False,
        power_units=20,
        drivers=22,
        safety_rating="Satisfactory",
        vehicle=InspectionStats(inspections=50, out_of_service=5, national_average_pct=23.2),
        driver=InspectionStats(inspections=60, out_of_service=2, national_average_pct=6.4),
        hazmat=InspectionStats(inspections=0, out_of_service=0, national_average_pct=4.4),
        crashes=CrashStats(),
        insurance=Insurance(
            bipd_required=True, bipd_required_thousands=750, bipd_on_file_thousands=1000
        ),
    )
    return replace(base, **overrides)
