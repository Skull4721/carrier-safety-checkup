import pytest

from carrier_checkup.dot import InvalidDotNumberError, normalize_dot_number


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1234567", "1234567"),
        ("  1234567 ", "1234567"),
        (1234567, "1234567"),
        ("USDOT 1234567", "1234567"),
        ("usdot#1234567", "1234567"),
        ("US DOT No. 1,234,567", "1234567"),
        ("U.S. DOT 44110", "44110"),
        ("DOT# 44110", "44110"),
        ("DOT: 44110", "44110"),
        ("DOT Number 44110", "44110"),
        ("0044110", "44110"),
        ("99000001", "99000001"),
    ],
)
def test_accepts_common_formats(raw, expected):
    assert normalize_dot_number(raw) == expected


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (None, "Enter a USDOT number"),
        ("", "Enter a USDOT number"),
        ("   ", "Enter a USDOT number"),
        ("USDOT", "Enter a USDOT number"),
        (True, "Enter a USDOT number"),
        ("12a4567", "digits only"),
        ("-1234", "digits only"),
        ("1234.5", "digits only"),
        ("\uff11\uff12\uff13", "digits only"),  # full-width digits are not ASCII
        ("0000", "cannot be zero"),
        ("123456789", "at most 8 digits"),
        ("MC-123456", "docket number"),
        ("mc 123456", "docket number"),
        ("MX123", "docket number"),
        ("1234567; DROP TABLE carriers", "digits only"),
    ],
)
def test_rejects_bad_input_with_helpful_message(raw, message):
    with pytest.raises(InvalidDotNumberError, match=message):
        normalize_dot_number(raw)
