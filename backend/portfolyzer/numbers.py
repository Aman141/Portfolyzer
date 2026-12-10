"""Exact-decimal conversion for values coming out of files and APIs."""

from decimal import ROUND_DOWN, Decimal, InvalidOperation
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


def round_to_total(parts: dict[str, Decimal], total: Decimal, step: Decimal = Decimal("0.01")) -> dict[str, Decimal]:
    """Round each part down to a multiple of `step`, then hand out the shortfall by largest remainder,
    so the rounded parts add up exactly to `total`."""
    floored = {k: (v / step).to_integral_value(rounding=ROUND_DOWN) * step for k, v in parts.items()}
    shortfall = int(((total - sum(floored.values(), Decimal(0))) / step).to_integral_value())
    for k in sorted(parts, key=lambda k: parts[k] - floored[k], reverse=True)[: max(shortfall, 0)]:
        floored[k] += step
    return floored


def ratio(part: Optional[Decimal], whole: Decimal) -> Optional[Decimal]:
    """part / whole to 6 decimal places; None when either is missing or whole is 0."""
    if part is None or not whole:
        return None
    return (part / whole).quantize(Decimal("0.000001"))
