"""What the funds cost each year: the TER applied to today's value. Pure, descriptive, no DB and no I/O.

TER and blended rates are percent a year. A fund without a fee is listed as missing, never counted as 0%.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable

ZERO = Decimal(0)
HUNDRED = Decimal(100)
RATE_STEP = Decimal("0.001")


@dataclass(frozen=True)
class Held:
    isin: str
    name: str
    eur: Decimal
    ter: Decimal | None  # percent a year; None = not set
    fund: bool  # a fund (or gold/silver product) that should have a fee


@dataclass(frozen=True)
class Line:
    isin: str
    name: str
    eur: Decimal
    ter: Decimal
    yearly: Decimal  # exact, unrounded


@dataclass(frozen=True)
class Costs:
    lines: tuple[Line, ...]
    missing: tuple[tuple[str, str, Decimal], ...]  # (isin, name, EUR): funds with no fee set
    yearly: Decimal
    funds_eur: Decimal
    blended_funds: Decimal | None  # percent a year on the money in `lines`
    blended_total: Decimal | None  # percent a year on the whole portfolio; None while any fund's fee is not set


def _rate(yearly: Decimal, base: Decimal) -> Decimal | None:
    return (yearly / base * HUNDRED).quantize(RATE_STEP, rounding=ROUND_HALF_UP) if base else None


def compute(held: Iterable[Held], total: Decimal) -> Costs:
    """Lines per ISIN (first name kept), biggest yearly cost first; funds without a fee, biggest first."""
    merged: dict[str, Held] = {}
    for h in held:
        first = merged.get(h.isin)
        merged[h.isin] = h if first is None else Held(first.isin, first.name, first.eur + h.eur, first.ter, first.fund)
    lines = tuple(sorted(
        (Line(h.isin, h.name, h.eur, h.ter, h.eur * h.ter / HUNDRED) for h in merged.values() if h.ter is not None),
        key=lambda line: (-line.yearly, line.name)))
    missing = tuple(sorted(((h.isin, h.name, h.eur) for h in merged.values() if h.ter is None and h.fund),
                           key=lambda m: (-m[2], m[1])))
    yearly = sum((line.yearly for line in lines), ZERO)
    funds_eur = sum((line.eur for line in lines), ZERO)
    # A fund with no fee would count as 0% and make the whole-portfolio rate look too low: wait for every fee.
    blended_total = None if missing else _rate(yearly, total)
    return Costs(lines, missing, yearly, funds_eur, _rate(yearly, funds_eur), blended_total)
