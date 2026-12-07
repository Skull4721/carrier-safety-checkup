"""Turn a ReportCard into text (CLI) or a JSON-ready dict. Pure functions."""

from __future__ import annotations

import textwrap
from typing import Any

from .models import CarrierProfile, ReportCard, Severity
from .service import DISCLAIMER, safer_url

SEVERITY_MARK = {
    Severity.RED_FLAG: "[RED FLAG]",
    Severity.CAUTION: "[CAUTION] ",
    Severity.INFO: "[INFO]    ",
    Severity.GOOD: "[OK]      ",
}

_ORDER = {Severity.RED_FLAG: 0, Severity.CAUTION: 1, Severity.INFO: 2, Severity.GOOD: 3}


def fmt_count(value: int | None) -> str:
    return "not reported" if value is None else f"{value:,}"


def fmt_location(p: CarrierProfile) -> str:
    parts = [x for x in (p.city, p.state) if x]
    return ", ".join(parts) if parts else "not reported"


def fmt_data_as_of(card: ReportCard) -> str:
    return card.data_as_of.strftime("%Y-%m-%d %H:%M UTC")


def sorted_findings(card: ReportCard) -> list:
    return sorted(card.findings, key=lambda f: (_ORDER[f.severity], f.points))


def render_text(card: ReportCard, width: int = 88) -> str:
    p = card.profile
    lines: list[str] = []
    if card.is_demo:
        lines.append("*** DEMO MODE: fictional carrier, not real FMCSA data ***")
    if card.is_stale and card.stale_reason:
        lines.append(f"*** STALE DATA: {card.stale_reason} ***")
    title = p.legal_name + (f" (DBA {p.dba_name})" if p.dba_name else "")
    lines += [
        f"{title}",
        f"USDOT {p.dot_number}" + (f" | {', '.join(p.mc_numbers)}" if p.mc_numbers else ""),
        "",
        f"GRADE: {card.grade}   SCORE: {card.score}/100",
        *textwrap.wrap(card.summary, width),
        "",
        f"  Location:       {fmt_location(p)}",
        f"  Entity type:    {p.entity_type or 'not reported'}",
        f"  Operation:      {p.operation or 'not reported'}",
        f"  Power units:    {fmt_count(p.power_units)}",
        f"  Drivers:        {fmt_count(p.drivers)}",
        f"  Safety rating:  {p.safety_rating or 'Not rated'}",
        "",
        "How the score was built (starts at 100):",
    ]
    indent = " " * 15
    for f in sorted_findings(card):
        pts = f"{f.points:+d}" if f.points else "  0"
        lines.append(f"  {SEVERITY_MARK[f.severity]} {pts:>4}  {f.title}")
        lines += textwrap.wrap(f.detail, width, initial_indent=indent, subsequent_indent=indent)
    lines.append("")
    for notice in card.notices:
        lines.append(f"Note: {notice}")
    lines += [
        f"Data as of: {fmt_data_as_of(card)}  |  Source: {card.source}",
        f"National averages: {p.national_averages_source}",
        f"Verify: {safer_url(p.dot_number)}",
        "",
        *textwrap.wrap(DISCLAIMER, width),
    ]
    return "\n".join(lines)


def to_dict(card: ReportCard) -> dict[str, Any]:
    p = card.profile

    def stats(s: Any) -> dict[str, Any] | None:
        if s is None:
            return None
        return {
            "inspections": s.inspections,
            "out_of_service": s.out_of_service,
            "oos_rate_pct": s.oos_rate_pct,
            "national_average_pct": s.national_average_pct,
        }

    return {
        "dot_number": p.dot_number,
        "legal_name": p.legal_name,
        "dba_name": p.dba_name,
        "grade": card.grade,
        "score": card.score,
        "summary": card.summary,
        "is_demo": card.is_demo,
        "is_stale": card.is_stale,
        "stale_reason": card.stale_reason,
        "data_as_of": card.data_as_of.isoformat(),
        "source": card.source,
        "profile": {
            "location": fmt_location(p),
            "entity_type": p.entity_type,
            "operation": p.operation,
            "allowed_to_operate": p.allowed_to_operate,
            "power_units": p.power_units,
            "drivers": p.drivers,
            "mc_numbers": list(p.mc_numbers),
            "registered_on": p.registered_on.isoformat() if p.registered_on else None,
            "safety_rating": p.safety_rating,
            "vehicle": stats(p.vehicle),
            "driver": stats(p.driver),
            "hazmat": stats(p.hazmat),
            "crashes_24m": {
                "fatal": p.crashes.fatal,
                "injury": p.crashes.injury,
                "towaway": p.crashes.towaway,
                "total": p.crashes.total,
            },
            "insurance_bipd_on_file_usd": (
                p.insurance.bipd_on_file_thousands * 1000
                if p.insurance.bipd_on_file_thousands is not None
                else None
            ),
        },
        "findings": [
            {
                "code": f.code,
                "category": f.category,
                "severity": f.severity.value,
                "title": f.title,
                "detail": f.detail,
                "points": f.points,
            }
            for f in card.findings
        ],
        "notices": list(card.notices),
        "national_averages_source": p.national_averages_source,
        "verify_url": safer_url(p.dot_number),
        "disclaimer": DISCLAIMER,
    }
