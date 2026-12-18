"""ISIN validation (ISO 6166).

An ISIN has a two-letter country code, nine alphanumeric characters and a
check digit. The check digit is the Luhn digit of the code with every letter
replaced by its value (A = 10, ..., Z = 35). Only the format and the check
digit are verified, not whether the security exists.
"""

from __future__ import annotations

import re
from typing import Final

__all__ = ["isin_check_digit", "validate_isin"]

_BODY: Final = re.compile(r"[A-Z]{2}[A-Z0-9]{9}")
_ISIN: Final = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")


def isin_check_digit(body: str) -> int:
    """Check digit for the first 11 characters of an ISIN."""
    if not _BODY.fullmatch(body):
        raise ValueError(f"an ISIN body is 2 letters and 9 letters or digits; got {body!r}")
    digits = "".join(str(int(ch, 36)) for ch in body)
    total = 0
    for position, ch in enumerate(reversed(digits)):
        d = int(ch)
        if position % 2 == 0:  # rightmost digit of the body is doubled
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return (10 - total % 10) % 10


def validate_isin(code: str) -> str:
    """Return ``code`` stripped and upper-cased if it is a valid ISIN, else raise ``ValueError``."""
    isin = code.strip().upper()
    if not _ISIN.fullmatch(isin):
        raise ValueError(f"an ISIN is 2 letters, 9 letters or digits and a check digit; got {code!r}")
    expected = isin_check_digit(isin[:11])
    if int(isin[11]) != expected:
        raise ValueError(f"invalid ISIN check digit in {code!r}: expected {expected}")
    return isin
