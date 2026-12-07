"""Domain models. Plain frozen dataclasses so they are easy to build in tests."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum


class Severity(StrEnum):
    """How much a finding matters. Ordered from good to bad."""

    GOOD = "good"
    INFO = "info"
    CAUTION = "caution"
    RED_FLAG = "red_flag"


class AuthorityStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    NONE = "none"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class InspectionStats:
    """Roadside inspections for one category over the last 24 months."""

    inspections: int
    out_of_service: int
    national_average_pct: float

    @property
    def oos_rate_pct(self) -> float | None:
        if self.inspections <= 0:
            return None
        return round(self.out_of_service / self.inspections * 100, 1)


@dataclass(frozen=True)
class CrashStats:
    """Reportable crashes in the last 24 months."""

    fatal: int = 0
    injury: int = 0
    towaway: int = 0
    total: int = 0


@dataclass(frozen=True)
class Insurance:
    """Liability (BIPD) insurance, amounts in thousands of dollars as FMCSA reports them."""

    bipd_required: bool | None = None
    bipd_required_thousands: int | None = None
    bipd_on_file_thousands: int | None = None
    cargo_on_file_thousands: int | None = None
    bond_on_file_thousands: int | None = None


@dataclass(frozen=True)
class CarrierProfile:
    """Everything the grading rules need, already parsed and typed."""

    dot_number: str
    legal_name: str
    dba_name: str | None = None
    city: str | None = None
    state: str | None = None
    entity_type: str | None = None
    operation: str | None = None
    allowed_to_operate: bool | None = None
    usdot_status_active: bool | None = None
    out_of_service_date: date | None = None
    common_authority: AuthorityStatus = AuthorityStatus.UNKNOWN
    contract_authority: AuthorityStatus = AuthorityStatus.UNKNOWN
    broker_authority: AuthorityStatus = AuthorityStatus.UNKNOWN
    mc_numbers: tuple[str, ...] = ()
    registered_on: date | None = None
    mcs150_date: date | None = None
    mcs150_outdated: bool | None = None
    power_units: int | None = None
    drivers: int | None = None
    safety_rating: str | None = None
    safety_rating_date: date | None = None
    vehicle: InspectionStats | None = None
    driver: InspectionStats | None = None
    hazmat: InspectionStats | None = None
    crashes: CrashStats = field(default_factory=CrashStats)
    insurance: Insurance = field(default_factory=Insurance)
    national_averages_source: str = ""


@dataclass(frozen=True)
class Finding:
    """One line on the report card. points is the effect on the 100-point score."""

    code: str
    category: str
    severity: Severity
    title: str
    detail: str
    points: int = 0


@dataclass(frozen=True)
class ReportCard:
    profile: CarrierProfile
    score: int
    grade: str
    summary: str
    findings: tuple[Finding, ...]
    data_as_of: datetime
    source: str
    is_demo: bool
    is_stale: bool = False
    stale_reason: str | None = None
    notices: tuple[str, ...] = ()

    @property
    def red_flags(self) -> tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.severity is Severity.RED_FLAG)
