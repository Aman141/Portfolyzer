"""XIRR: the one yearly rate that makes dated cash flows sum to zero. Pure: no I/O.

Excel convention: sum(cf_i / (1 + r) ** (days_i / 365)) == 0, with days counted from the earliest flow.
Amounts are from the investor's side: money put in is negative, money taken out (or held now) is positive.
"""

from datetime import date
from decimal import Decimal
from typing import Optional, Sequence

LOW, HIGH = -0.9999, 100.0  # the bracket for r: from almost everything lost to a 100-fold gain a year
TOLERANCE = 1e-10
MAX_ITERATIONS = 300

CashFlows = Sequence[tuple[date, Decimal]]


def npv(rate: float, cash_flows: CashFlows) -> float:
    start = min(day for day, _ in cash_flows)
    return sum(float(amount) / (1 + rate) ** ((day - start).days / 365) for day, amount in cash_flows)


def xirr(cash_flows: CashFlows) -> Optional[Decimal]:
    """The yearly rate in percent, rounded to 0.01; None when no single rate in the bracket fits."""
    if len(cash_flows) < 2 or len({day for day, _ in cash_flows}) < 2:
        return None
    try:
        return _solve(cash_flows)
    except (ZeroDivisionError, OverflowError):  # a span of many decades (a mis-read date): no usable rate
        return None


def _solve(cash_flows: CashFlows) -> Optional[Decimal]:
    low, high = LOW, HIGH
    low_positive = npv(low, cash_flows) > 0
    if low_positive == (npv(high, cash_flows) > 0):
        return None  # no sign change: deposits only, withdrawals only, or a rate outside the bracket
    for _ in range(MAX_ITERATIONS):
        middle = (low + high) / 2
        if (npv(middle, cash_flows) > 0) == low_positive:
            low = middle
        else:
            high = middle
        if high - low < TOLERANCE:
            break
    rate = (low + high) / 2
    return Decimal(str(round(rate * 100, 2))).quantize(Decimal("0.01"))
