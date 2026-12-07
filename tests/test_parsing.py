from datetime import date

import pytest

from carrier_checkup.models import AuthorityStatus
from carrier_checkup.national_averages import FALLBACK_NATIONAL_AVERAGES
from carrier_checkup.parsing import (
    CarrierNotInPayloadError,
    parse_authority,
    parse_bundle,
    parse_date,
    parse_flag,
    parse_float,
    parse_int,
)


def qc(**carrier):
    return {"content": {"carrier": {"dotNumber": 1234567, "legalName": "ACME", **carrier}}}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (5, 5),
        ("12", 12),
        (" 1,200 ", 1200),
        ("7.0", 7),
        (3.9, 3),
        ("", None),
        (None, None),
        ("abc", None),
        (True, None),
    ],
)
def test_parse_int(value, expected):
    assert parse_int(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("23.2", 23.2),
        ("6.4%", 6.4),
        (5, 5.0),
        ("", None),
        (None, None),
        ("n/a", None),
        (False, None),
    ],
)
def test_parse_float(value, expected):
    assert parse_float(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Y", True),
        ("n", False),
        (True, True),
        ("yes", True),
        ("0", False),
        ("u", None),
        (None, None),
    ],
)
def test_parse_flag(value, expected):
    assert parse_flag(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2024-03-01", date(2024, 3, 1)),
        ("03/01/2024", date(2024, 3, 1)),
        ("20240301", date(2024, 3, 1)),
        ("2024-03-01T00:00:00.000", date(2024, 3, 1)),
        ("2024-03-01T06:00:00.000+0000", date(2024, 3, 1)),
        ("01-MAR-24", date(2024, 3, 1)),
        (date(2024, 3, 1), date(2024, 3, 1)),
        ("not a date", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_date(value, expected):
    assert parse_date(value) == expected


def test_parse_authority_codes():
    assert parse_authority("A") is AuthorityStatus.ACTIVE
    assert parse_authority(" i ") is AuthorityStatus.INACTIVE
    assert parse_authority("N") is AuthorityStatus.NONE
    assert parse_authority("X") is AuthorityStatus.UNKNOWN
    assert parse_authority(None) is AuthorityStatus.UNKNOWN


@pytest.mark.parametrize(
    "carrier_payload",
    [
        None,
        "oops",
        {"content": None},
        {"content": []},
        {"content": {"carrier": None}},
        {"nothing": 1},
    ],
)
def test_missing_carrier_raises(carrier_payload):
    with pytest.raises(CarrierNotInPayloadError):
        parse_bundle("1", {"carrier": carrier_payload})


def test_minimal_payload_parses_with_safe_defaults():
    p = parse_bundle("1234567", {"carrier": qc()})
    assert p.legal_name == "ACME"
    assert p.allowed_to_operate is None
    assert p.vehicle is None
    assert p.crashes.total == 0
    assert p.common_authority is AuthorityStatus.UNKNOWN
    assert p.registered_on is None
    assert p.national_averages_source == FALLBACK_NATIONAL_AVERAGES.source


def test_content_as_list_is_accepted():
    payload = {"content": [{"carrier": {"dotNumber": "55", "legalName": "LIST CO"}}]}
    assert parse_bundle("55", {"carrier": payload}).legal_name == "LIST CO"


def test_full_payload_mapping():
    carrier = qc(
        allowedToOperate="Y",
        statusCode="A",
        dbaName="  ACME   EXPRESS ",
        phyCity="RAPID CITY",
        phyState="SD",
        censusTypeId={"censusTypeDesc": "CARRIER"},
        carrierOperation={"carrierOperationDesc": "Interstate"},
        commonAuthorityStatus="I",
        totalPowerUnits="12",
        totalDrivers="14",
        safetyRating="C",
        safetyRatingDate="2024-03-01",
        mcs150Outdated="N",
        vehicleInsp="20",
        vehicleOosInsp="5",
        vehicleOosRateNationalAverage="21.4",
        driverInsp=30,
        driverOosInsp=1,
        driverOosRateNationalAverage="5.5",
        hazmatInsp=0,
        hazmatOosInsp=0,
        hazmatOosRateNationalAverage="4.4",
        fatalCrash=1,
        injCrash=2,
        towawayCrash=3,
        crashTotal=6,
        bipdInsuranceRequired="Y",
        bipdRequiredAmount="750",
        bipdInsuranceOnFile="1000",
    )
    authority = {
        "content": [
            {
                "carrierAuthority": {
                    "commonAuthorityStatus": "A",
                    "docketNumber": 98765,
                    "prefix": "MC",
                }
            },
            "garbage",
        ]
    }
    census = [
        {
            "add_date": "20150106",
            "mcs150_date": "2025-01-02T00:00:00.000",
            "docket1prefix": "mc",
            "docket1": "98765",
            "docket2": "11",
            "docket2prefix": "FF",
        }
    ]
    p = parse_bundle("1234567", {"carrier": carrier, "authority": authority, "census": census})

    assert p.dba_name == "ACME EXPRESS"
    assert p.entity_type == "CARRIER"
    assert p.operation == "Interstate"
    assert p.allowed_to_operate is True
    assert p.usdot_status_active is True
    # authority endpoint says ACTIVE, snapshot says INACTIVE: active wins
    assert p.common_authority is AuthorityStatus.ACTIVE
    assert p.mc_numbers == ("MC-98765", "FF-11")  # de-duplicated, order kept
    assert p.registered_on == date(2015, 1, 6)
    assert p.mcs150_date == date(2025, 1, 2)
    assert p.power_units == 12
    assert p.safety_rating == "Conditional"
    assert p.vehicle.oos_rate_pct == 25.0
    assert p.vehicle.national_average_pct == 21.4
    assert p.driver.national_average_pct == 5.5
    assert p.hazmat.oos_rate_pct is None
    assert p.crashes.total == 6
    assert p.insurance.bipd_on_file_thousands == 1000
    assert "returned with this carrier record" in p.national_averages_source


def test_oos_count_is_clamped_to_inspection_count():
    p = parse_bundle("1", {"carrier": qc(vehicleInsp=3, vehicleOosInsp=9)})
    assert p.vehicle.out_of_service == 3


def test_crash_total_never_below_sum_of_parts():
    p = parse_bundle("1", {"carrier": qc(fatalCrash=1, injCrash=1, crashTotal=0)})
    assert p.crashes.total == 2


def test_census_fills_gaps_in_qc_record():
    census = [
        {
            "legal_name": "CENSUS NAME",
            "status_code": "I",
            "power_units": "9",
            "total_drivers": "10",
            "classdef": "AUTHORIZED FOR HIRE",
        }
    ]
    p = parse_bundle("1", {"carrier": {"content": {"carrier": {}}}, "census": census})
    assert p.legal_name == "CENSUS NAME"
    assert p.usdot_status_active is False
    assert p.power_units == 9
    assert p.drivers == 10
    assert p.entity_type == "AUTHORIZED FOR HIRE"
    assert p.dot_number == "1"


def test_alternative_field_names_from_docs():
    p = parse_bundle("1", {"carrier": qc(allowToOperate="N", outOfServiceDate="04/02/2026")})
    assert p.allowed_to_operate is False
    assert p.out_of_service_date == date(2026, 4, 2)


def test_unknown_safety_rating_code_kept_as_is():
    assert parse_bundle("1", {"carrier": qc(safetyRating="X")}).safety_rating == "X"


def test_authority_content_as_single_object():
    authority = {"content": {"commonAuthorityStatus": "A"}}
    p = parse_bundle("1", {"carrier": qc(), "authority": authority})
    assert p.common_authority is AuthorityStatus.ACTIVE
