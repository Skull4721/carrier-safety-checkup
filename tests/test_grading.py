from dataclasses import replace
from datetime import date, timedelta

import pytest

from carrier_checkup.grading import (
    DEFAULT_RULES,
    GradingRules,
    evaluate,
    letter_for,
)
from carrier_checkup.models import (
    AuthorityStatus,
    CrashStats,
    InspectionStats,
    Insurance,
    Severity,
)

from .helpers import TODAY, good_profile


def codes(result):
    return {f.code for f in result.findings}


def finding(result, code):
    return next(f for f in result.findings if f.code == code)


def test_clean_carrier_gets_an_a_with_no_red_flags():
    result = evaluate(good_profile(), TODAY)
    assert result.grade == "A"
    assert result.score == 100
    assert not [f for f in result.findings if f.severity is Severity.RED_FLAG]
    assert "No significant safety concerns" in result.summary


def test_score_is_sum_of_points_and_every_finding_explains_itself():
    profile = good_profile(mcs150_outdated=True, crashes=CrashStats(towaway=3, total=3))
    result = evaluate(profile, TODAY)
    assert result.score == 100 + sum(f.points for f in result.findings)
    assert all(f.title and f.detail for f in result.findings)


@pytest.mark.parametrize(
    ("score", "letter"),
    [
        (100, "A"),
        (90, "A"),
        (89, "B"),
        (80, "B"),
        (79, "C"),
        (70, "C"),
        (69, "D"),
        (60, "D"),
        (59, "F"),
        (0, "F"),
    ],
)
def test_grade_bands(score, letter):
    assert letter_for(score) == letter


def test_score_never_negative():
    profile = good_profile(
        allowed_to_operate=False,
        usdot_status_active=False,
        common_authority=AuthorityStatus.INACTIVE,
        crashes=CrashStats(fatal=2, total=2),
    )
    result = evaluate(profile, TODAY)
    assert result.score == 0
    assert result.grade == "F"


# --- operating status ------------------------------------------------------------------


def test_not_allowed_to_operate_is_always_f_and_mentions_oos_date():
    profile = good_profile(allowed_to_operate=False, out_of_service_date=date(2026, 4, 2))
    result = evaluate(profile, TODAY)
    assert result.grade == "F"
    f = finding(result, "not_allowed_to_operate")
    assert f.severity is Severity.RED_FLAG
    assert "Apr 02, 2026" in f.detail
    assert "usdot_inactive" not in codes(result)  # not double-reported


def test_unknown_operating_status_is_a_caution():
    result = evaluate(good_profile(allowed_to_operate=None), TODAY)
    assert finding(result, "operating_status_unknown").points == -5


def test_inactive_usdot_number_is_red_flag():
    result = evaluate(good_profile(usdot_status_active=False), TODAY)
    assert finding(result, "usdot_inactive").severity is Severity.RED_FLAG


# --- authority -------------------------------------------------------------------------


def test_inactive_authority_is_red_flag_and_names_docket():
    profile = good_profile(common_authority=AuthorityStatus.INACTIVE)
    result = evaluate(profile, TODAY)
    f = finding(result, "authority_inactive")
    assert f.severity is Severity.RED_FLAG
    assert "MC-111" in f.detail
    assert result.grade in {"D", "F"}


def test_any_active_authority_counts_as_active():
    profile = good_profile(
        common_authority=AuthorityStatus.INACTIVE, broker_authority=AuthorityStatus.ACTIVE
    )
    result = evaluate(profile, TODAY)
    assert "authority_active" in codes(result)
    assert "authority_inactive" not in codes(result)


def test_no_authority_is_informational_for_private_carriers():
    profile = good_profile(
        common_authority=AuthorityStatus.NONE,
        contract_authority=AuthorityStatus.UNKNOWN,
        broker_authority=AuthorityStatus.NONE,
        mc_numbers=(),
    )
    f = finding(evaluate(profile, TODAY), "authority_none")
    assert f.severity is Severity.INFO
    assert f.points == 0


# --- registration age (fraud signal) ---------------------------------------------------


@pytest.mark.parametrize(
    ("days_old", "code", "severity"),
    [
        (0, "very_new_registration", Severity.RED_FLAG),
        (179, "very_new_registration", Severity.RED_FLAG),
        (180, "new_registration", Severity.CAUTION),
        (364, "new_registration", Severity.CAUTION),
        (365, "established_registration", Severity.GOOD),
    ],
)
def test_registration_age_boundaries(days_old, code, severity):
    profile = good_profile(registered_on=TODAY - timedelta(days=days_old))
    assert finding(evaluate(profile, TODAY), code).severity is severity


def test_registration_date_in_future_does_not_crash():
    profile = good_profile(registered_on=TODAY + timedelta(days=3))
    f = finding(evaluate(profile, TODAY), "very_new_registration")
    assert "0 days ago" in f.detail


def test_missing_registration_date_is_info():
    profile = good_profile(registered_on=None)
    assert finding(evaluate(profile, TODAY), "registration_date_unknown").points == 0


def test_red_flag_caps_grade_at_c_even_with_high_score():
    profile = good_profile(registered_on=TODAY - timedelta(days=30))
    result = evaluate(profile, TODAY)
    assert result.score == 85
    assert result.grade == "C"
    assert "limits the grade" in result.summary
    assert "Very new company" in result.summary


# --- insurance -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("insurance", "code", "points"),
    [
        (
            Insurance(bipd_required=True, bipd_required_thousands=750, bipd_on_file_thousands=0),
            "insurance_missing",
            -25,
        ),
        (
            Insurance(bipd_required=True, bipd_required_thousands=750, bipd_on_file_thousands=None),
            "insurance_missing",
            -25,
        ),
        (
            Insurance(bipd_required=True, bipd_required_thousands=750, bipd_on_file_thousands=500),
            "insurance_below_minimum",
            -15,
        ),
        (
            Insurance(bipd_required=True, bipd_required_thousands=750, bipd_on_file_thousands=750),
            "insurance_on_file",
            0,
        ),
        (
            Insurance(bipd_required=True, bipd_required_thousands=None, bipd_on_file_thousands=750),
            "insurance_on_file",
            0,
        ),
        (Insurance(bipd_required=False), "insurance_not_required", 0),
        (Insurance(), "insurance_unknown", 0),
    ],
)
def test_insurance_rules(insurance, code, points):
    f = finding(evaluate(good_profile(insurance=insurance), TODAY), code)
    assert f.points == points


def test_insurance_amounts_are_formatted_in_dollars():
    f = finding(evaluate(good_profile(), TODAY), "insurance_on_file")
    assert "$1,000,000" in f.detail
    assert "$750,000" in f.detail


# --- safety rating ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rating", "code", "points"),
    [
        ("Unsatisfactory", "rating_unsatisfactory", -30),
        ("Conditional", "rating_conditional", -10),
        ("Satisfactory", "rating_satisfactory", 0),
        (None, "not_rated", 0),
        ("Something new", "not_rated", 0),
    ],
)
def test_safety_rating(rating, code, points):
    profile = good_profile(safety_rating=rating, safety_rating_date=date(2024, 3, 1))
    assert finding(evaluate(profile, TODAY), code).points == points


# --- out-of-service rates --------------------------------------------------------------


def vehicle(insp, oos, avg=20.0):
    return InspectionStats(inspections=insp, out_of_service=oos, national_average_pct=avg)


@pytest.mark.parametrize(
    ("insp", "oos", "code", "points"),
    [
        (100, 20, "vehicle_oos_ok", 0),  # exactly average
        (100, 21, "vehicle_oos_above", -5),  # just above
        (100, 30, "vehicle_oos_above", -5),  # exactly 1.5x is not yet a red flag
        (100, 31, "vehicle_oos_high", -15),
        (4, 4, "vehicle_oos_insufficient", 0),  # 100% but too few inspections
        (0, 0, "vehicle_oos_insufficient", 0),
    ],
)
def test_vehicle_oos_thresholds(insp, oos, code, points):
    profile = good_profile(vehicle=vehicle(insp, oos))
    assert finding(evaluate(profile, TODAY), code).points == points


def test_oos_message_compares_with_national_average():
    profile = good_profile(vehicle=vehicle(10, 5))
    f = finding(evaluate(profile, TODAY), "vehicle_oos_high")
    assert "50.0%" in f.detail
    assert "20.0%" in f.detail
    assert "2.5x" in f.detail


def test_hazmat_skipped_when_never_inspected_but_flagged_when_high():
    assert not any(c.startswith("hazmat") for c in codes(evaluate(good_profile(), TODAY)))
    profile = good_profile(hazmat=InspectionStats(10, 3, 4.4))
    assert finding(evaluate(profile, TODAY), "hazmat_oos_high").points == -10


def test_zero_national_average_is_not_divided_by():
    profile = good_profile(driver=InspectionStats(50, 5, 0.0))
    assert "driver_oos_insufficient" in codes(evaluate(profile, TODAY))


def test_missing_inspection_data_produces_no_oos_findings():
    profile = good_profile(vehicle=None, driver=None, hazmat=None)
    result = evaluate(profile, TODAY)
    assert not any("oos" in c for c in codes(result))


def test_custom_rules_change_threshold():
    rules = replace(DEFAULT_RULES, min_inspections_for_rate=1)
    profile = good_profile(vehicle=vehicle(2, 2))
    assert "vehicle_oos_high" in codes(evaluate(profile, TODAY, rules))
    assert isinstance(rules, GradingRules)


# --- crashes ---------------------------------------------------------------------------


def test_fatal_crash_is_red_flag():
    profile = good_profile(crashes=CrashStats(fatal=1, total=1))
    result = evaluate(profile, TODAY)
    f = finding(result, "fatal_crash")
    assert f.severity is Severity.RED_FLAG
    assert "not say who was at fault" in f.detail


@pytest.mark.parametrize(
    ("total", "units", "code"),
    [
        (0, 20, "no_crashes"),
        (2, 20, "crash_rate_ok"),  # 0.10 exactly is not elevated
        (3, 20, "crash_rate_elevated"),
        (5, 20, "crash_rate_elevated"),  # 0.25 exactly is not high
        (6, 20, "crash_rate_high"),
        (1, None, "crashes_unknown_fleet"),
        (1, 0, "crashes_unknown_fleet"),
    ],
)
def test_crash_rate_by_fleet_size(total, units, code):
    profile = good_profile(power_units=units, crashes=CrashStats(towaway=total, total=total))
    assert code in codes(evaluate(profile, TODAY))


def test_crash_detail_uses_correct_plural():
    profile = good_profile(crashes=CrashStats(towaway=2, total=2))
    assert "2 crashes" in finding(evaluate(profile, TODAY), "crash_rate_ok").detail


# --- fleet vs inspections --------------------------------------------------------------


def test_large_fleet_with_no_inspections_is_red_flag():
    profile = good_profile(power_units=60, vehicle=vehicle(0, 0), driver=vehicle(0, 0))
    assert finding(evaluate(profile, TODAY), "fleet_inspection_mismatch").points == -10


def test_small_fleet_with_no_inspections_is_fine():
    profile = good_profile(power_units=3, vehicle=vehicle(0, 0), driver=vehicle(0, 0))
    assert not any(c.startswith("fleet_") for c in codes(evaluate(profile, TODAY)))


def test_few_inspections_for_big_fleet_is_caution():
    profile = good_profile(power_units=100, vehicle=vehicle(5, 0), driver=vehicle(9, 0))
    assert "fleet_low_inspections" in codes(evaluate(profile, TODAY))


def test_many_inspections_for_tiny_fleet_suggests_understated_fleet():
    profile = good_profile(power_units=1, vehicle=vehicle(30, 3), driver=vehicle(40, 1))
    assert "fleet_understated" in codes(evaluate(profile, TODAY))


def test_missing_fleet_size_is_caution():
    assert "fleet_unknown" in codes(evaluate(good_profile(power_units=None), TODAY))


def test_fleet_check_skipped_without_inspection_data():
    profile = good_profile(vehicle=None, driver=None)
    assert not any(c.startswith("fleet_") for c in codes(evaluate(profile, TODAY)))


# --- MCS-150 ---------------------------------------------------------------------------


def test_mcs150_outdated_flag_or_old_date():
    assert "mcs150_outdated" in codes(evaluate(good_profile(mcs150_outdated=True), TODAY))
    old = good_profile(mcs150_outdated=None, mcs150_date=TODAY - timedelta(days=800))
    assert "mcs150_outdated" in codes(evaluate(old, TODAY))
    recent = good_profile(mcs150_outdated=None, mcs150_date=TODAY - timedelta(days=100))
    assert "mcs150_outdated" not in codes(evaluate(recent, TODAY))
