"""USDOT number validation.

People paste DOT numbers in many shapes: "1234567", "USDOT 1234567", "DOT# 1234567",
"US DOT No. 1,234,567". This module turns those into a clean digit string or explains
in plain English why the input is not a DOT number.
"""

from __future__ import annotations

import re

MAX_DOT_DIGITS = 8

_PREFIX = re.compile(
    r"^\s*(u\.?\s*s\.?\s*)?d\.?\s*o\.?\s*t\.?\s*(number|no\.?|#)?\s*[:#]?\s*", re.I
)
_MC_PREFIX = re.compile(r"^\s*(mc|mx|ff)\s*[-#:]?\s*\d", re.I)


class InvalidDotNumberError(ValueError):
    """Raised when user input cannot be read as a USDOT number."""


def normalize_dot_number(raw: str | int | None) -> str:
    """Return the DOT number as a string of digits without leading zeros.

    Raises InvalidDotNumberError with a message that is safe to show to end users.
    """
    if raw is None:
        raise InvalidDotNumberError("Enter a USDOT number.")
    if isinstance(raw, bool):
        raise InvalidDotNumberError("Enter a USDOT number.")
    if isinstance(raw, int):
        raw = str(raw)

    text = raw.strip()
    if not text:
        raise InvalidDotNumberError("Enter a USDOT number.")
    if _MC_PREFIX.match(text):
        raise InvalidDotNumberError(
            "That looks like an MC/MX/FF docket number, not a USDOT number. "
            "Search the docket on FMCSA's SAFER site to find the USDOT number."
        )

    text = _PREFIX.sub("", text, count=1)
    digits = re.sub(r"[\s,]", "", text)

    if not digits:
        raise InvalidDotNumberError("Enter a USDOT number.")
    if not digits.isascii() or not digits.isdigit():
        raise InvalidDotNumberError("A USDOT number contains digits only (for example 1234567).")
    stripped = digits.lstrip("0")
    if not stripped:
        raise InvalidDotNumberError("A USDOT number cannot be zero.")
    if len(stripped) > MAX_DOT_DIGITS:
        raise InvalidDotNumberError(
            f"A USDOT number has at most {MAX_DOT_DIGITS} digits; that one has {len(stripped)}."
        )
    return stripped
