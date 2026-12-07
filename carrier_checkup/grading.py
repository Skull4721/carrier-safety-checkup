"""Report card rules.

Every rule is a small pure function that looks at a CarrierProfile and returns zero or
more Findings. A Finding carries its own point effect and a plain-English explanation,
so the final score can always be explained line by line.

Scoring: start at 100, apply every finding's points, clamp to 0..100, then map to a
letter. A carrier that FMCSA says is not allowed to operate always gets an F.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date

from .models import AuthorityStatus, CarrierProfile, Finding, InspectionStats, Severity


@dataclass(frozen=True)
class GradingRules:
    """Thresholds in one place so they are visible, testable and easy to tune."""

    min_inspections_for_rate: int = 5
    oos_red_flag_ratio: float = 1.5
    very_new_days: int = 180
    new_days: int = 365
    crash_rate_red_flag: float = 0.25
    crash_rate_caution: float = 0.10
    fleet_for_mismatch_check: int = 10
    fleet_for_low_inspection_check: int = 25
    low_inspections_per_unit: float = 0.10
    high_inspections_per_unit: float = 25.0
    mcs150_max_age_days: int = 730


DEFAULT_RULES = GradingRules()

RED_FLAG_GRADE_CAP = "C"
"""Best letter a carrier with any red flag can get: a red flag always needs a closer look."""

GRADE_BANDS: tuple[tuple[int, str], ...] = ((90, "A"), (80, "B"), (70, "C"), (60, "D"), (0, "F"))

GRADE_MEANING = {
    "A": "No significant safety concerns in the public record.",
    "B": "Minor concerns. Read the cautions below.",
    "C": "Several concerns. Ask the carrier about them before you commit.",
    "D": "Serious concerns. Verify directly with FMCSA before doing business.",
    "F": "Major red flags. Do not use this carrier without independent verification.",
}

Rule = Callable[[CarrierProfile, date, GradingRules], Iterable[Finding]]


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {plural or word + 's'}"


def _money_thousands(value: int) -> str:
    return f"${value * 1000:,}"


# --- rules -----------------------------------------------------------------------------


def rule_operating_status(p: CarrierProfile, today: date, r: GradingRules) -> Iterable[Finding]:
    if p.allowed_to_operate is False:
        when = (
            f" An out-of-service order was issued on {p.out_of_service_date:%b %d, %Y}."
            if p.out_of_service_date
            else ""
        )
        yield Finding(
            "not_allowed_to_operate",
            "Operating status",
            Severity.RED_FLAG,
            "Not allowed to operate",
            "FMCSA records say this carrier is not allowed to operate commercial vehicles "
            f"in interstate commerce.{when} Hiring it, or driving for it, is a serious risk.",
            -100,
        )
        return
    if p.allowed_to_operate is True:
        yield Finding(
            "allowed_to_operate",
            "Operating status",
            Severity.GOOD,
            "Allowed to operate",
            "FMCSA records say this carrier is currently allowed to operate.",
        )
    else:
        yield Finding(
            "operating_status_unknown",
            "Operating status",
            Severity.CAUTION,
            "Operating status not reported",
            "The record does not say whether the carrier is allowed to operate. "
            "Check the SAFER company snapshot before relying on it.",
            -5,
        )
    if p.usdot_status_active is False:
        yield Finding(
            "usdot_inactive",
            "Operating status",
            Severity.RED_FLAG,
            "USDOT number is inactive",
            "The USDOT registration is marked inactive. An inactive carrier should not be "
            "hauling freight under this number.",
            -30,
        )


def rule_authority(p: CarrierProfile, today: date, r: GradingRules) -> Iterable[Finding]:
    statuses = {
        "common (for-hire)": p.common_authority,
        "contract": p.contract_authority,
        "broker": p.broker_authority,
    }
    dockets = f" ({', '.join(p.mc_numbers)})" if p.mc_numbers else ""
    active = [name for name, s in statuses.items() if s is AuthorityStatus.ACTIVE]
    inactive = [name for name, s in statuses.items() if s is AuthorityStatus.INACTIVE]
    if active:
        yield Finding(
            "authority_active",
            "Authority",
            Severity.GOOD,
            "Active operating authority",
            f"Active {', '.join(active)} authority on file{dockets}.",
        )
    elif inactive:
        yield Finding(
            "authority_inactive",
            "Authority",
            Severity.RED_FLAG,
            "Operating authority inactive or revoked",
            f"The {', '.join(inactive)} authority{dockets} is not active. FMCSA revokes "
            "authority for reasons such as lapsed insurance. A for-hire carrier without "
            "active authority cannot legally haul regulated freight across state lines.",
            -40,
        )
    else:
        yield Finding(
            "authority_none",
            "Authority",
            Severity.INFO,
            "No for-hire authority on record",
            "Private carriers (hauling their own goods) and intrastate-only carriers do not "
            "need operating authority. A carrier offering to haul your freight across state "
            "lines does.",
        )


def rule_registration_age(p: CarrierProfile, today: date, r: GradingRules) -> Iterable[Finding]:
    if p.registered_on is None:
        yield Finding(
            "registration_date_unknown",
            "Authority",
            Severity.INFO,
            "Registration date not available",
            "The USDOT registration date could not be retrieved, so the age of this "
            "company was not checked.",
        )
        return
    days = (today - p.registered_on).days
    since = f"{p.registered_on:%b %d, %Y}"
    if days < r.very_new_days:
        yield Finding(
            "very_new_registration",
            "Authority",
            Severity.RED_FLAG,
            "Very new company",
            f"Registered with FMCSA on {since}, only {_plural(max(days, 0), 'day')} ago. "
            "Brand-new authorities are a common sign of double-brokering and identity fraud. "
            "Confirm the phone number and contacts on the SAFER record before tendering loads.",
            -15,
        )
    elif days < r.new_days:
        yield Finding(
            "new_registration",
            "Authority",
            Severity.CAUTION,
            "Less than a year old",
            f"Registered with FMCSA on {since}. New carriers have little safety history, "
            "so this report has less to go on.",
            -5,
        )
    else:
        yield Finding(
            "established_registration",
            "Authority",
            Severity.GOOD,
            "Established company",
            f"Registered with FMCSA since {since} (about {_plural(days // 365, 'year')}).",
        )


def rule_insurance(p: CarrierProfile, today: date, r: GradingRules) -> Iterable[Finding]:
    ins = p.insurance
    if ins.bipd_required is None:
        yield Finding(
            "insurance_unknown",
            "Insurance",
            Severity.INFO,
            "Insurance filing not reported",
            "The record does not say whether liability insurance is required or on file. "
            "Ask the carrier for a certificate of insurance.",
        )
        return
    if ins.bipd_required is False:
        yield Finding(
            "insurance_not_required",
            "Insurance",
            Severity.INFO,
            "Federal insurance filing not required",
            "This type of operation does not have to file liability insurance with FMCSA. "
            "Ask the carrier for a certificate of insurance.",
        )
        return
    on_file = ins.bipd_on_file_thousands or 0
    required = ins.bipd_required_thousands or 0
    if on_file <= 0:
        yield Finding(
            "insurance_missing",
            "Insurance",
            Severity.RED_FLAG,
            "Required liability insurance not on file",
            "This carrier must file liability insurance with FMCSA but none is on file. "
            "Missing insurance usually leads to authority revocation.",
            -25,
        )
    elif on_file < required:
        yield Finding(
            "insurance_below_minimum",
            "Insurance",
            Severity.RED_FLAG,
            "Liability insurance below the required minimum",
            f"{_money_thousands(on_file)} on file, but {_money_thousands(required)} is required.",
            -15,
        )
    else:
        req = f" (required: {_money_thousands(required)})" if required else ""
        yield Finding(
            "insurance_on_file",
            "Insurance",
            Severity.GOOD,
            "Liability insurance on file",
            f"{_money_thousands(on_file)} of liability coverage is on file with FMCSA{req}.",
        )


def rule_safety_rating(p: CarrierProfile, today: date, r: GradingRules) -> Iterable[Finding]:
    rating = (p.safety_rating or "").lower()
    when = f" (rated {p.safety_rating_date:%b %Y})" if p.safety_rating_date else ""
    if rating == "unsatisfactory":
        yield Finding(
            "rating_unsatisfactory",
            "Safety rating",
            Severity.RED_FLAG,
            "Unsatisfactory safety rating",
            f"FMCSA gave this carrier an Unsatisfactory rating{when} after a compliance "
            "review. Carriers that do not fix this are ordered off the road.",
            -30,
        )
    elif rating == "conditional":
        yield Finding(
            "rating_conditional",
            "Safety rating",
            Severity.CAUTION,
            "Conditional safety rating",
            f"FMCSA found compliance problems in a review{when}. Many shippers and brokers "
            "will not use a Conditional carrier without extra review.",
            -10,
        )
    elif rating == "satisfactory":
        yield Finding(
            "rating_satisfactory",
            "Safety rating",
            Severity.GOOD,
            "Satisfactory safety rating",
            f"FMCSA reviewed this carrier and rated it Satisfactory{when}.",
        )
    else:
        yield Finding(
            "not_rated",
            "Safety rating",
            Severity.INFO,
            "Not rated",
            "Most carriers have never had a full compliance review, so having no rating is "
            "normal and is not counted against the score.",
        )


_OOS_LABELS = {
    "vehicle": (
        "Vehicle",
        "trucks or trailers were put out of service for mechanical problems",
        15,
    ),
    "driver": ("Driver", "drivers were put out of service (hours, license, or fitness)", 15),
    "hazmat": ("Hazmat", "hazmat loads were put out of service", 10),
}


def _oos_finding(kind: str, stats: InspectionStats | None, r: GradingRules) -> Finding | None:
    label, what, red_points = _OOS_LABELS[kind]
    category = "Inspections"
    if stats is None:
        return None
    if kind == "hazmat" and stats.inspections == 0:
        return None
    rate = stats.oos_rate_pct
    avg = stats.national_average_pct
    if rate is None or stats.inspections < r.min_inspections_for_rate or avg <= 0:
        return Finding(
            f"{kind}_oos_insufficient",
            category,
            Severity.INFO,
            f"{label} out-of-service rate: not enough inspections",
            f"Only {_plural(stats.inspections, 'inspection')} in 24 months. At least "
            f"{r.min_inspections_for_rate} are needed for a meaningful rate.",
        )
    ratio = rate / avg
    base = (
        f"{rate:.1f}% of {_plural(stats.inspections, 'inspection')} in 24 months: "
        f"{stats.out_of_service} {what}. National average: {avg:.1f}%."
    )
    if ratio > r.oos_red_flag_ratio:
        return Finding(
            f"{kind}_oos_high",
            category,
            Severity.RED_FLAG,
            f"{label} out-of-service rate far above average",
            f"{base} That is {ratio:.1f}x the national average.",
            -red_points,
        )
    if ratio > 1.0:
        return Finding(
            f"{kind}_oos_above",
            category,
            Severity.CAUTION,
            f"{label} out-of-service rate above average",
            base,
            -5,
        )
    return Finding(
        f"{kind}_oos_ok",
        category,
        Severity.GOOD,
        f"{label} out-of-service rate at or below average",
        base,
    )


def rule_oos_rates(p: CarrierProfile, today: date, r: GradingRules) -> Iterable[Finding]:
    for kind, stats in (("vehicle", p.vehicle), ("driver", p.driver), ("hazmat", p.hazmat)):
        finding = _oos_finding(kind, stats, r)
        if finding:
            yield finding


def rule_crashes(p: CarrierProfile, today: date, r: GradingRules) -> Iterable[Finding]:
    c = p.crashes
    breakdown = f"{c.fatal} fatal, {c.injury} injury, {c.towaway} tow-away"
    if c.fatal > 0:
        yield Finding(
            "fatal_crash",
            "Crashes",
            Severity.RED_FLAG,
            "Fatal crash in the last 24 months",
            f"{_plural(c.fatal, 'crash', 'crashes')} involving a death in the last 24 months. "
            "FMCSA crash records do not say who was at fault; ask the carrier what happened.",
            -15,
        )
    if c.total == 0:
        yield Finding(
            "no_crashes",
            "Crashes",
            Severity.GOOD,
            "No reportable crashes in the last 24 months",
            "No tow-away, injury or fatal crashes are on record for the last 24 months.",
        )
        return
    units = p.power_units or 0
    if units <= 0:
        yield Finding(
            "crashes_unknown_fleet",
            "Crashes",
            Severity.CAUTION,
            f"{_plural(c.total, 'crash', 'crashes')} in the last 24 months",
            f"{breakdown}. Fleet size is not reported, so the crash rate cannot be judged.",
            -5,
        )
        return
    rate = c.total / units
    per_100 = rate * 100
    detail = (
        f"{_plural(c.total, 'crash', 'crashes')} ({breakdown}) across "
        f"{_plural(units, 'power unit')}: about {per_100:.0f} crashes per 100 trucks "
        "over 24 months."
    )
    if rate > r.crash_rate_red_flag:
        yield Finding(
            "crash_rate_high",
            "Crashes",
            Severity.RED_FLAG,
            "High crash rate for fleet size",
            detail,
            -10,
        )
    elif rate > r.crash_rate_caution:
        yield Finding(
            "crash_rate_elevated",
            "Crashes",
            Severity.CAUTION,
            "Elevated crash rate for fleet size",
            detail,
            -5,
        )
    else:
        yield Finding(
            "crash_rate_ok",
            "Crashes",
            Severity.INFO,
            "Crash rate in a normal range for fleet size",
            detail,
        )


def rule_fleet_vs_inspections(p: CarrierProfile, today: date, r: GradingRules) -> Iterable[Finding]:
    units = p.power_units
    if not units or units <= 0:
        yield Finding(
            "fleet_unknown",
            "Fleet",
            Severity.CAUTION,
            "Fleet size not reported",
            "The carrier did not report any power units. Ask how many trucks it runs.",
            -5,
        )
        return
    counts = [s.inspections for s in (p.vehicle, p.driver) if s is not None]
    if not counts:
        return
    inspections = max(counts)
    per_unit = inspections / units
    if units >= r.fleet_for_mismatch_check and inspections == 0:
        yield Finding(
            "fleet_inspection_mismatch",
            "Fleet",
            Severity.RED_FLAG,
            "Reported fleet has no roadside inspections",
            f"Reports {_plural(units, 'power unit')} but has zero roadside inspections in 24 "
            "months. A fleet that size is normally inspected. The trucks may not exist or may "
            "be running under another USDOT number.",
            -10,
        )
    elif units >= r.fleet_for_low_inspection_check and per_unit < r.low_inspections_per_unit:
        yield Finding(
            "fleet_low_inspections",
            "Fleet",
            Severity.CAUTION,
            "Few inspections for fleet size",
            f"{_plural(inspections, 'inspection')} for {_plural(units, 'power unit')} in 24 "
            "months is unusually low. The reported fleet size may be overstated.",
            -5,
        )
    elif per_unit > r.high_inspections_per_unit:
        yield Finding(
            "fleet_understated",
            "Fleet",
            Severity.CAUTION,
            "Inspections far exceed reported fleet",
            f"{_plural(inspections, 'inspection')} for only {_plural(units, 'power unit')}. "
            "The fleet size on file is probably out of date or understated.",
            -5,
        )


def rule_mcs150(p: CarrierProfile, today: date, r: GradingRules) -> Iterable[Finding]:
    outdated = p.mcs150_outdated
    if outdated is None and p.mcs150_date is not None:
        outdated = (today - p.mcs150_date).days > r.mcs150_max_age_days
    if outdated:
        yield Finding(
            "mcs150_outdated",
            "Registration",
            Severity.CAUTION,
            "Registration (MCS-150) out of date",
            "Carriers must update their MCS-150 registration every 24 months. An outdated "
            "filing means the fleet size and contact details may be wrong.",
            -5,
        )


RULES: tuple[Rule, ...] = (
    rule_operating_status,
    rule_authority,
    rule_registration_age,
    rule_insurance,
    rule_safety_rating,
    rule_oos_rates,
    rule_crashes,
    rule_fleet_vs_inspections,
    rule_mcs150,
)


# --- scoring ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GradeResult:
    score: int
    grade: str
    summary: str
    findings: tuple[Finding, ...]


def letter_for(score: int) -> str:
    for floor, letter in GRADE_BANDS:
        if score >= floor:
            return letter
    return "F"


def evaluate(
    profile: CarrierProfile,
    today: date,
    rules: GradingRules = DEFAULT_RULES,
) -> GradeResult:
    findings = tuple(f for rule in RULES for f in rule(profile, today, rules))
    score = max(0, min(100, 100 + sum(f.points for f in findings)))
    red = [f for f in findings if f.severity is Severity.RED_FLAG]
    grade = letter_for(score)
    capped = False
    if profile.allowed_to_operate is False:
        grade = "F"
    elif red and grade < RED_FLAG_GRADE_CAP:  # letters sort best-first: "A" < "C"
        grade, capped = RED_FLAG_GRADE_CAP, True
    summary = f"Grade {grade} ({score}/100). {GRADE_MEANING[grade]}"
    if capped:
        summary += (
            f" The points alone would give a {letter_for(score)}, but any red flag limits "
            f"the grade to {RED_FLAG_GRADE_CAP} or lower."
        )
    if red:
        summary += f" {_plural(len(red), 'red flag')}: " + "; ".join(f.title for f in red) + "."
    return GradeResult(score=score, grade=grade, summary=summary, findings=findings)
