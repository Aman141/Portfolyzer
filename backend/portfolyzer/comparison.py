"""Same money in an ETF: replay each account's deposits and withdrawals into a fixed benchmark. Pure: no I/O."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional

from .benchmark import ACCOUNT_BENCHMARKS, BENCHMARKS, TOTALS, Benchmark, Prices, price_on
from .returns import YEAR_DAYS, AccountReturn
from .valuation import money

CAVEAT = (
    "Each deposit and withdrawal is replayed into the ETF on the same day at that day's price (the previous close "
    "on weekends). Accumulating ETFs include reinvested dividends; fund costs are in the price. Your value includes "
    "cash you had not invested yet."
)
NOISE_NOTE = "under a year of history: the difference is mostly short-term noise"
BY_KEY = {b.key: b for b in BENCHMARKS}
BORROW_NOTE = "the ETF money would have run out before a withdrawal; figure shown as if borrowing"


@dataclass(frozen=True)
class Comparison:
    account: str
    key: str
    name: str
    symbol: str
    currency: str
    value_now: Optional[Decimal]
    etf_value: Optional[Decimal]
    difference: Optional[Decimal]
    difference_pct: Optional[Decimal]
    price_date: Optional[date]
    partial: bool
    note: Optional[str]
    caution: Optional[str]


@dataclass(frozen=True)
class TotalComparison:
    keys: tuple[str, ...]
    name: str
    value_now: Optional[Decimal]
    etf_value: Optional[Decimal]
    difference: Optional[Decimal]
    difference_pct: Optional[Decimal]
    partial: bool
    note: Optional[str]


@dataclass(frozen=True)
class Comparisons:
    accounts: list[Comparison]
    totals: list[TotalComparison]
    caveat: str


def _pct(difference: Decimal, etf_value: Decimal) -> Optional[Decimal]:
    return (difference / etf_value * 100).quantize(Decimal("0.01")) if etf_value > 0 else None


def _replay(acc: AccountReturn, b: Benchmark, points: Prices, as_of: date):
    """(etf value, price date, note) or (None, None, why not)."""
    units, borrowed = Decimal(0), False
    # Within a day, deposits count before withdrawals: the order rows were stored in is not the order of events.
    for f in sorted(acc.history.flows, key=lambda f: (f.on, f.direction != "in")):
        hit = price_on(points, f.on)
        if hit is None:
            return None, None, f"no {b.symbol} price on or before {f.on.isoformat()}"
        bought = f.amount / hit[1]
        units = units + bought if f.direction == "in" else units - bought
        borrowed = borrowed or units < 0
    now = price_on(points, as_of)
    if now is None:
        return None, None, f"no {b.symbol} price on or before {as_of.isoformat()}"
    return money(units * now[1]), now[0], BORROW_NOTE if borrowed else None


def _account(acc: AccountReturn, b: Benchmark, prices: dict[str, Prices], missing: dict[str, str], as_of: date):
    """`as_of` here is the date the account's value refers to (its statement or fetch date)."""
    h = acc.history
    note = None
    if h is None:
        note = "no cash-flow data"
    elif not h.flows:
        note = "no deposits recorded"
    elif acc.value_now is None:
        note = f"value not available in {acc.currency}"
    elif any(f.currency != b.currency for f in h.flows):
        note = f"deposits not in {b.currency}"
    elif b.key in missing or b.key not in prices:
        note = missing.get(b.key, "not fetched")
    etf_value = price_date = difference = pct = None
    if note is None:
        etf_value, price_date, note = _replay(acc, b, prices[b.key], as_of)
    if etf_value is not None:
        difference = money(acc.value_now - etf_value)
        pct = _pct(difference, etf_value)
    young = h is not None and bool(h.flows) and (as_of - h.first_on).days < YEAR_DAYS
    return Comparison(
        account=acc.name, key=b.key, name=b.name, symbol=b.symbol, currency=b.currency, value_now=acc.value_now,
        etf_value=etf_value, difference=difference, difference_pct=pct, price_date=price_date,
        partial=acc.partial, note=note, caution=NOISE_NOTE if young else None,
    )


def _total(keys: tuple[str, ...], name: str, rows: list[Comparison], accounts: list[AccountReturn],
           inr_per_eur: Optional[Decimal]) -> TotalComparison:
    parts = [next((c for c in rows if c.key == key), None) for key in keys]
    partial = any(c.partial for c in parts if c is not None)

    def blank(note: str) -> TotalComparison:
        return TotalComparison(keys, name, None, None, None, None, partial, note)

    for key, c in zip(keys, parts):
        if c is None:
            return blank(f"no account to compare with the {BY_KEY[key].name}")
        if c.etf_value is None:
            return blank(f"{c.account} ({c.symbol}): {c.note}")
    etf_eur = Decimal(0)
    for c in parts:
        if c.currency == "EUR":
            etf_eur += c.etf_value
        elif c.currency == "INR" and inr_per_eur:
            etf_eur += c.etf_value / inr_per_eur
        else:
            return blank(f"no {c.currency} rate for the snapshot")
    involved = {c.account for c in parts}
    value_now = sum((a.value_now_eur for a in accounts if a.name in involved), Decimal(0))
    etf_value = money(etf_eur)
    difference = money(value_now - etf_value)
    return TotalComparison(keys, name, value_now, etf_value, difference, _pct(difference, etf_value), partial, None)


def compare(accounts: list[AccountReturn], prices: dict[str, Prices], missing: dict[str, str], as_of: date,
            inr_per_eur: Optional[Decimal], value_dates: Optional[dict[str, date]] = None) -> Comparisons:
    """`value_dates`: per account, the date its value refers to (default `as_of`). The ETF is priced on that date,
    so a value from an older statement or a carried-forward account is never compared with a later ETF price."""
    by_key = {b.key: b for b in BENCHMARKS}
    dates = value_dates or {}
    rows = [
        _account(acc, by_key[key], prices, missing, dates.get(acc.name, as_of))
        for acc in accounts
        for key in ACCOUNT_BENCHMARKS.get(acc.name, ())
    ]
    totals = [_total(keys, name, rows, accounts, inr_per_eur) for keys, name in TOTALS]
    return Comparisons(accounts=rows, totals=totals, caveat=CAVEAT)
