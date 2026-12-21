"""Returns: net invested, value now and gain per account and in total. Pure: no I/O, no DB."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from .cashflows import Flow, FlowHistory
from .fx import FxHistory
from .valuation import money

CAVEAT = (
    "Gain is value now minus net invested. It is not yearly and not a rate of return; "
    "XIRR comes later. The EUR figures include currency moves."
)
NO_PCT_NOTE = "net invested is zero or negative, so a gain % means nothing"
NO_LOCAL_NOTE = "value mixes currencies; gain shown in EUR only"
NO_ECB_NOTE = "ECB history not available"
MIXED_FLOWS_NOTE = "deposits in more than one currency; shown in EUR only"


@dataclass(frozen=True)
class AccountInput:
    name: str
    currency: str
    value_local: Optional[Decimal]  # None when the account's value mixes currencies
    value_eur: Decimal
    value_partial: bool  # some holding unvalued
    history: Optional[FlowHistory]  # None = no cash-flow data for this account


@dataclass(frozen=True)
class AccountReturn:
    name: str
    currency: str
    net_invested: Optional[Decimal]
    value_now: Optional[Decimal]
    gain: Optional[Decimal]
    gain_pct: Optional[Decimal]
    net_invested_eur: Optional[Decimal]
    value_now_eur: Decimal
    gain_eur: Optional[Decimal]
    gain_pct_eur: Optional[Decimal]  # gain_eur over net_invested_eur; it can differ in sign from gain_pct
    history: Optional[FlowHistory]
    partial: bool
    notes: list[str]


@dataclass(frozen=True)
class TotalReturn:
    net_invested: Optional[Decimal]
    value_now: Optional[Decimal]
    gain: Optional[Decimal]
    gain_pct: Optional[Decimal]
    partial: bool
    notes: list[str]


@dataclass(frozen=True)
class FlowRow:
    flow: Flow
    account: str
    amount_eur: Optional[Decimal]


@dataclass(frozen=True)
class Returns:
    accounts: list[AccountReturn]
    total: TotalReturn
    flows: list[FlowRow]  # newest first


def _signed(flow: Flow, amount: Decimal) -> Decimal:
    return amount if flow.direction == "in" else -amount


def _pct(gain: Decimal, net: Decimal) -> Optional[Decimal]:
    if net > 0:
        return (gain / net * 100).quantize(Decimal("0.01"))
    return None


def _eur(flow: Flow, fx: Optional[FxHistory]) -> Optional[Decimal]:
    rate = (fx or FxHistory(by_date={})).rate_on(flow.currency, flow.on)  # EUR needs no history
    return None if rate is None else money(flow.amount / rate)


def _account(acc: AccountInput, fx: Optional[FxHistory]) -> tuple[AccountReturn, list[FlowRow]]:
    notes: list[str] = []
    h = acc.history
    if h is None:
        notes.append(f"no cash-flow data for {acc.name}")
        ret = AccountReturn(
            name=acc.name, currency=acc.currency, net_invested=None, value_now=acc.value_local,
            gain=None, gain_pct=None, net_invested_eur=None, value_now_eur=acc.value_eur,
            gain_eur=None, gain_pct_eur=None, history=None, partial=acc.value_partial, notes=notes,
        )
        return ret, []

    rows = [FlowRow(flow=f, account=acc.name, amount_eur=_eur(f, fx)) for f in h.flows]
    value = acc.value_local
    net: Optional[Decimal] = None
    if any(f.currency != acc.currency for f in h.flows):
        notes.append(MIXED_FLOWS_NOTE)
    else:
        net = sum((_signed(f, f.amount) for f in h.flows), Decimal(0))
    if value is None:
        notes.append(NO_LOCAL_NOTE)
    gain = None if value is None or net is None else value - net
    gain_pct = None if gain is None else _pct(gain, net)

    if any(r.amount_eur is None for r in rows):
        net_eur = gain_eur = gain_pct_eur = None
        notes.append(NO_ECB_NOTE)
    else:
        net_eur = sum((_signed(r.flow, r.amount_eur) for r in rows), Decimal(0))
        gain_eur = acc.value_eur - net_eur
        gain_pct_eur = _pct(gain_eur, net_eur)

    if (gain is not None and net <= 0) or (net is None and gain_eur is not None and net_eur <= 0):
        notes.append(NO_PCT_NOTE)

    ret = AccountReturn(
        name=acc.name, currency=acc.currency, net_invested=net, value_now=value, gain=gain,
        gain_pct=gain_pct, net_invested_eur=net_eur, value_now_eur=acc.value_eur, gain_eur=gain_eur,
        gain_pct_eur=gain_pct_eur, history=h, partial=(not h.complete) or acc.value_partial, notes=notes,
    )
    return ret, rows


def _total(accounts: list[AccountReturn]) -> TotalReturn:
    partial = any(a.partial for a in accounts)
    blank = [a for a in accounts if a.history is None or a.net_invested_eur is None]
    if blank:
        notes = [
            f"{a.name}: no cash-flow data" if a.history is None else f"{a.name}: {NO_ECB_NOTE}"
            for a in blank
        ]
        return TotalReturn(None, None, None, None, partial, notes)
    net = sum((a.net_invested_eur for a in accounts), Decimal(0))
    value = sum((a.value_now_eur for a in accounts), Decimal(0))
    gain = value - net
    notes = [] if net > 0 else [NO_PCT_NOTE]
    return TotalReturn(net, value, gain, _pct(gain, net), partial, notes)


def compute(accounts: list[AccountInput], fx: Optional[FxHistory]) -> Returns:
    results: list[AccountReturn] = []
    flows: list[FlowRow] = []
    for acc in accounts:
        ret, rows = _account(acc, fx)
        results.append(ret)
        flows.extend(rows)
    flows.sort(key=lambda r: r.flow.on, reverse=True)
    return Returns(accounts=results, total=_total(results), flows=flows)
