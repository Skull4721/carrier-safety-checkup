"""Turn raw FMCSA payloads into a typed CarrierProfile.

Pure functions only: no network, no clock. The raw "bundle" is what providers return:

    {
      "carrier":   <QCMobile GET /carriers/{dot} JSON>,
      "authority": <QCMobile GET /carriers/{dot}/authority JSON or null>,
      "census":    <list of Company Census File rows from data.transportation.gov or null>
    }

FMCSA payloads are loosely typed: numbers arrive as strings, flags as "Y"/"N", fields
are omitted when empty, and date formats differ between systems. Every helper here
tolerates that and returns None rather than guessing.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from typing import Any

from .models import (
    AuthorityStatus,
    CarrierProfile,
    CrashStats,
    InspectionStats,
    Insurance,
)
from .national_averages import FALLBACK_NATIONAL_AVERAGES

_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%Y%m%d", "%d-%b-%y", "%d-%b-%Y")

_AUTHORITY_CODES = {
    "A": AuthorityStatus.ACTIVE,
    "I": AuthorityStatus.INACTIVE,
    "N": AuthorityStatus.NONE,
}

_SAFETY_RATINGS = {
    "S": "Satisfactory",
    "C": "Conditional",
    "U": "Unsatisfactory",
}


class CarrierNotInPayloadError(LookupError):
    """The payload is well formed but holds no carrier (FMCSA returns content: null)."""


def parse_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def parse_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    text = str(value).strip().rstrip("%")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_flag(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    text = str(value).strip().upper()
    if text in {"Y", "YES", "TRUE", "1"}:
        return True
    if text in {"N", "NO", "FALSE", "0"}:
        return False
    return None


def parse_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    # ISO timestamps such as "2019-04-02T00:00:00.000" (Socrata) or with a zone suffix.
    if "T" in text:
        text = text.split("T", 1)[0]
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_authority(value: Any) -> AuthorityStatus:
    if value is None:
        return AuthorityStatus.UNKNOWN
    return _AUTHORITY_CODES.get(str(value).strip().upper(), AuthorityStatus.UNKNOWN)


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def _nested_desc(value: Any, key: str) -> str | None:
    if isinstance(value, Mapping):
        return _clean_text(value.get(key))
    return _clean_text(value)


def _inspection_stats(
    carrier: Mapping[str, Any], prefix: str, fallback_avg: float
) -> InspectionStats | None:
    inspections = parse_int(carrier.get(f"{prefix}Insp"))
    if inspections is None:
        return None
    oos = parse_int(carrier.get(f"{prefix}OosInsp")) or 0
    national = parse_float(carrier.get(f"{prefix}OosRateNationalAverage"))
    return InspectionStats(
        inspections=max(inspections, 0),
        out_of_service=max(min(oos, inspections), 0),
        national_average_pct=national if national is not None else fallback_avg,
    )


def _crash_stats(carrier: Mapping[str, Any]) -> CrashStats:
    fatal = max(parse_int(carrier.get("fatalCrash")) or 0, 0)
    injury = max(parse_int(carrier.get("injCrash")) or 0, 0)
    towaway = max(parse_int(carrier.get("towawayCrash")) or 0, 0)
    total = max(parse_int(carrier.get("crashTotal")) or 0, fatal + injury + towaway)
    return CrashStats(fatal=fatal, injury=injury, towaway=towaway, total=total)


def _extract_carrier(raw: Any) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise CarrierNotInPayloadError("Carrier payload is missing or not an object.")
    content = raw.get("content")
    if content is None:
        raise CarrierNotInPayloadError("FMCSA returned no carrier for this USDOT number.")
    if isinstance(content, list):
        content = content[0] if content else None
    if isinstance(content, Mapping) and isinstance(content.get("carrier"), Mapping):
        return content["carrier"]
    raise CarrierNotInPayloadError("FMCSA returned no carrier for this USDOT number.")


def _authority_records(raw: Any) -> list[Mapping[str, Any]]:
    if not isinstance(raw, Mapping):
        return []
    content = raw.get("content")
    if isinstance(content, Mapping):
        content = [content]
    if not isinstance(content, list):
        return []
    records = []
    for item in content:
        if isinstance(item, Mapping):
            inner = item.get("carrierAuthority", item)
            if isinstance(inner, Mapping):
                records.append(inner)
    return records


def _docket_numbers(
    authority: list[Mapping[str, Any]], census: Mapping[str, Any] | None
) -> tuple[str, ...]:
    found: list[str] = []
    for rec in authority:
        number = parse_int(rec.get("docketNumber"))
        if number:
            found.append(f"{(rec.get('prefix') or 'MC').strip().upper()}-{number}")
    if census:
        for i in (1, 2, 3):
            number = parse_int(census.get(f"docket{i}"))
            if number:
                prefix = (census.get(f"docket{i}prefix") or "MC").strip().upper()
                found.append(f"{prefix}-{number}")
    return tuple(dict.fromkeys(found))


def _merge_authority(
    carrier: Mapping[str, Any], authority: list[Mapping[str, Any]], key: str
) -> AuthorityStatus:
    """Authority records are more detailed than the carrier snapshot; any ACTIVE wins."""
    statuses = [parse_authority(rec.get(key)) for rec in authority]
    statuses.append(parse_authority(carrier.get(key)))
    for preferred in (
        AuthorityStatus.ACTIVE,
        AuthorityStatus.INACTIVE,
        AuthorityStatus.NONE,
    ):
        if preferred in statuses:
            return preferred
    return AuthorityStatus.UNKNOWN


def parse_bundle(dot_number: str, bundle: Mapping[str, Any]) -> CarrierProfile:
    """Build a CarrierProfile from a provider bundle. Raises CarrierNotInPayloadError."""
    carrier = _extract_carrier(bundle.get("carrier"))
    authority = _authority_records(bundle.get("authority"))
    census_rows = bundle.get("census") or []
    census: Mapping[str, Any] | None = (
        census_rows[0] if isinstance(census_rows, list) and census_rows else None
    )

    fallback = FALLBACK_NATIONAL_AVERAGES
    vehicle = _inspection_stats(carrier, "vehicle", fallback.vehicle_pct)
    driver = _inspection_stats(carrier, "driver", fallback.driver_pct)
    hazmat = _inspection_stats(carrier, "hazmat", fallback.hazmat_pct)
    api_has_averages = carrier.get("vehicleOosRateNationalAverage") is not None
    averages_source = (
        "FMCSA national averages returned with this carrier record"
        if api_has_averages
        else fallback.source
    )

    rating_code = _clean_text(carrier.get("safetyRating"))
    safety_rating = _SAFETY_RATINGS.get(rating_code.upper(), rating_code) if rating_code else None

    allowed = parse_flag(carrier.get("allowedToOperate", carrier.get("allowToOperate")))
    status_code = _clean_text(carrier.get("statusCode"))
    if status_code is None and census:
        status_code = _clean_text(census.get("status_code"))

    power_units = parse_int(carrier.get("totalPowerUnits"))
    if power_units is None and census:
        power_units = parse_int(census.get("power_units"))
    drivers = parse_int(carrier.get("totalDrivers"))
    if drivers is None and census:
        drivers = parse_int(census.get("total_drivers"))

    entity = _nested_desc(carrier.get("censusTypeId"), "censusTypeDesc")
    if entity is None and census:
        entity = _clean_text(census.get("classdef"))

    return CarrierProfile(
        dot_number=str(parse_int(carrier.get("dotNumber")) or dot_number),
        legal_name=_clean_text(carrier.get("legalName"))
        or (census and _clean_text(census.get("legal_name")))
        or "Unknown carrier",
        dba_name=_clean_text(carrier.get("dbaName")),
        city=_clean_text(carrier.get("phyCity")),
        state=_clean_text(carrier.get("phyState")),
        entity_type=entity,
        operation=_nested_desc(carrier.get("carrierOperation"), "carrierOperationDesc"),
        allowed_to_operate=allowed,
        usdot_status_active=None if status_code is None else status_code.upper() == "A",
        out_of_service_date=parse_date(carrier.get("oosDate") or carrier.get("outOfServiceDate")),
        common_authority=_merge_authority(carrier, authority, "commonAuthorityStatus"),
        contract_authority=_merge_authority(carrier, authority, "contractAuthorityStatus"),
        broker_authority=_merge_authority(carrier, authority, "brokerAuthorityStatus"),
        mc_numbers=_docket_numbers(authority, census),
        registered_on=parse_date(census.get("add_date")) if census else None,
        mcs150_date=parse_date(census.get("mcs150_date")) if census else None,
        mcs150_outdated=parse_flag(carrier.get("mcs150Outdated")),
        power_units=power_units,
        drivers=drivers,
        safety_rating=safety_rating,
        safety_rating_date=parse_date(carrier.get("safetyRatingDate")),
        vehicle=vehicle,
        driver=driver,
        hazmat=hazmat,
        crashes=_crash_stats(carrier),
        insurance=Insurance(
            bipd_required=parse_flag(carrier.get("bipdInsuranceRequired")),
            bipd_required_thousands=parse_int(carrier.get("bipdRequiredAmount")),
            bipd_on_file_thousands=parse_int(carrier.get("bipdInsuranceOnFile")),
            cargo_on_file_thousands=parse_int(carrier.get("cargoInsuranceOnFile")),
            bond_on_file_thousands=parse_int(carrier.get("bondInsuranceOnFile")),
        ),
        national_averages_source=averages_source,
    )
