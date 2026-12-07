"""Fallback national out-of-service averages.

The QCMobile carrier response normally carries FMCSA's current national averages
(vehicleOosRateNationalAverage etc.) and those are preferred. When a response does not
include them, these published figures are used instead.

Source: FMCSA SMS carrier profile pages, "Out of Service Rates" table, US national
average column, as of 2026-02-22 (https://ai.fmcsa.dot.gov/SMS/).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class NationalAverages:
    vehicle_pct: float
    driver_pct: float
    hazmat_pct: float
    source: str


FALLBACK_NATIONAL_AVERAGES = NationalAverages(
    vehicle_pct=23.2,
    driver_pct=6.4,
    hazmat_pct=4.4,
    source="FMCSA SMS national averages as of 2026-02-22 (built-in fallback)",
)
