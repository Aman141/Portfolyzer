"""Portfolio valuation in EUR (pure functions, no I/O).

Rules (missing is not zero; FX effects are never mixed into asset P&L):
- market value = quantity × price, in the listing's currency.
- EUR value = local value ÷ ECB rate (units per EUR) of the snapshot's FX date.
- Each row's local and EUR values are rounded to cents (half-even). Totals are
  the sums of the rounded rows, so a displayed total always equals the sum of
  the displayed rows.
- A missing price or FX rate makes the row *unvalued*: it is excluded from
  totals and listed, never counted as zero.
- P&L is reported in the listing currency only. EUR is for value and allocation.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Optional

from portfolyzer.fx import FxRates

CENT = Decimal("0.01")


def money(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_EVEN)


@dataclass(frozen=True)
class Holding:
    account: str  # display name, e.g. "Trading 212"
    listing_symbol: str
    isin: Optional[str]
    name: str
    currency: str
    quantity: Decimal
    avg_cost: Decimal  # per unit, in `currency`
    price: Optional[Decimal]  # per unit, in `currency`; None = no price


@dataclass(frozen=True)
class ValuedHolding:
    holding: Holding
    local_value: Optional[Decimal]
    local_cost: Decimal
    local_pnl: Optional[Decimal]
    fx_rate: Optional[Decimal]  # units of currency per EUR
    eur_value: Optional[Decimal]
    status: str  # "ok" | "no_price" | "no_fx"


@dataclass(frozen=True)
class Cash:
    account: str
    currency: str
    amount: Decimal


@dataclass(frozen=True)
class ValuedCash:
    cash: Cash
    fx_rate: Optional[Decimal]
    eur_value: Optional[Decimal]


@dataclass
class AccountTotal:
    eur_holdings: Decimal = Decimal(0)
    eur_cash: Decimal = Decimal(0)
    local_holdings: dict[str, Decimal] = field(default_factory=lambda: defaultdict(Decimal))

    @property
    def eur_total(self) -> Decimal:
        return self.eur_holdings + self.eur_cash


@dataclass(frozen=True)
class Valuation:
    fx: FxRates
    holdings: list[ValuedHolding]
    cash: list[ValuedCash]
    accounts: dict[str, AccountTotal]
    total_eur: Decimal
    unvalued: list[ValuedHolding]
    warnings: list[str]


def value_portfolio(holdings: list[Holding], cash: list[Cash], fx: FxRates) -> Valuation:
    valued, accounts, warnings = [], defaultdict(AccountTotal), list(fx.warnings)

    for h in holdings:
        rate = fx.rate(h.currency)
        local_cost = money(h.quantity * h.avg_cost)
        if h.price is None:
            valued.append(ValuedHolding(h, None, local_cost, None, rate, None, "no_price"))
            continue
        local_value = money(h.quantity * h.price)
        account = accounts[h.account]
        account.local_holdings[h.currency] += local_value
        if rate is None:
            valued.append(ValuedHolding(h, local_value, local_cost, local_value - local_cost, None, None, "no_fx"))
            continue
        eur_value = money(h.quantity * h.price / rate)
        account.eur_holdings += eur_value
        valued.append(ValuedHolding(h, local_value, local_cost, local_value - local_cost, rate, eur_value, "ok"))

    valued_cash = []
    for c in cash:
        rate = fx.rate(c.currency)
        eur_value = money(c.amount / rate) if rate is not None else None
        valued_cash.append(ValuedCash(c, rate, eur_value))
        if eur_value is None:
            warnings.append(f"{c.account}: no FX rate for cash in {c.currency}; cash excluded from totals")
        else:
            accounts[c.account].eur_cash += eur_value

    unvalued = [v for v in valued if v.status != "ok"]
    for v in unvalued:
        reason = "no price" if v.status == "no_price" else f"no FX rate for {v.holding.currency}"
        warnings.append(f"{v.holding.account} {v.holding.listing_symbol}: unvalued ({reason}); excluded from totals")

    total = sum((a.eur_total for a in accounts.values()), Decimal(0))
    return Valuation(fx, valued, valued_cash, dict(accounts), total, unvalued, warnings)
