"""Exact-decimal conversion for values coming out of files and APIs."""

from decimal import Decimal, InvalidOperation
from typing import Optional


class NotANumber(ValueError):
    pass


def to_decimal(value) -> Decimal:
    """Convert a cell/JSON value to Decimal without binary-float artefacts.

    Floats (as returned by openpyxl or json) go through ``str()``, whose
    shortest round-trip repr gives ``61.2347`` rather than
    ``61.2346999999999965...``. Booleans, empty values, NaN and infinity are
    rejected rather than coerced.
    """
    if isinstance(value, bool) or value is None:
        raise NotANumber(f"expected a number, got {value!r}")
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, (int, float)):
        result = Decimal(str(value))
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise NotANumber("expected a number, got an empty value")
        try:
            result = Decimal(text)
        except InvalidOperation:
            raise NotANumber(f"expected a number, got {value!r}") from None
    else:
        raise NotANumber(f"expected a number, got {type(value).__name__}")
    if not result.is_finite():
        raise NotANumber(f"expected a finite number, got {value!r}")
    return result


def to_str(value: Optional[Decimal]) -> Optional[str]:
    """Exact decimal string (never scientific notation); None stays None."""
    return None if value is None else format(value, "f")
