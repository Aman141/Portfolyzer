"""Returns: net invested, value now and gain per account and in total. Pure: no I/O, no DB."""

from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

from .cashflows import Flow, FlowHistory
from .fx import FxHistory
from .valuation import money
from .xirr import xirr

CAVEAT = (
    "Gain is value now minus net invested; it is not yearly. The yearly return (XIRR) weighs each deposit by how long "
    "it has been invested, and is shown once an account has a year of history. The EUR figures include currency moves."
)
NO_PCT_NOTE = "net invested is zero or negative, so a gain % means nothing"
NO_LOCAL_NOTE = "value mixes currencies; gain shown in EUR only"
NO_ECB_NOTE = "ECB history not available"
MIXED_FLOWS_NOTE = "deposits in more than one currency; shown in EUR only"
YEAR_DAYS = 365
UNDER_A_YEAR_NOTE = "under a year of history; see Gain %"
NO_RATE_NOTE = "no single yearly rate fits these deposits and withdrawals"
NO_FLOWS_NOTE = "no deposits recorded"
NO_DATA_NOTE = "no cash-flow data"
NO_DATE_NOTE = "no snapshot date"
RECENT_NOTE = "most of this money went in under a year ago, so the yearly rate leans on a short period"


@dataclass(frozen=True)
class Xirr:
    """The yearly return (XIRR) in percent: status "yearly", "under_a_year" or "not_available"."""

    status: str
    pct: Optional[Decimal]  # own currency (the total: EUR)
    pct_eur: Optional[Decimal]  # always None on the total
    since: Optional[date]  # first flow
    note: Optional[str]  # why a figure is missing
    caution: Optional[str] = None  # set on a yearly figure when most of the money put in is under a year old


NO_DATE = Xirr("not_available", None, None, None, NO_DATE_NOTE)


@dataclass(frozen=True)
class AccountInput:
    name: str
    currency: str
    value_local: Optional[Decimal]  # None when the account's value mixes currencies
    value_eur: Decimal
    value_partial: bool  # some holding unvalued
    history: Optional[FlowHistory]  # None = no cash-flow data for this account


@dataclass(frozen=True)
class CurrencySplit:
    """A non-EUR account's EUR gain = stock moves (the own-currency gain at today's rate) + currency moves (the
    own-currency net invested at today's rate minus its EUR value on the deposit days). Parts add up exactly."""
    stock_eur: Decimal
    stock_pct: Decimal
    currency_eur: Decimal
    currency_pct: Decimal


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
    xirr: Xirr = NO_DATE
    split: Optional[CurrencySplit] = None


@dataclass(frozen=True)
class TotalReturn:
    net_invested: Optional[Decimal]
    value_now: Optional[Decimal]
    gain: Optional[Decimal]
    gain_pct: Optional[Decimal]
    partial: bool
    notes: list[str]
    xirr: Xirr = NO_DATE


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


def _day(d: date) -> str:
    """A date as the page writes it: 5 Oct 2027."""
    return f"{d.day} {d:%b %Y}"


def _pct(gain: Decimal, net: Decimal) -> Optional[Decimal]:
    if net > 0:
        return (gain / net * 100).quantize(Decimal("0.01"))
    return None


def _split(acc: AccountInput, gain: Optional[Decimal], net_eur: Optional[Decimal], gain_eur: Optional[Decimal],
           gain_pct_eur: Optional[Decimal]) -> Optional[CurrencySplit]:
    """Spec 2026-12-23-currency-split. Today's rate is the snapshot's: value now in own currency / in EUR."""
    if acc.currency == "EUR" or None in (gain, net_eur, gain_eur, gain_pct_eur, acc.value_local) or not acc.value_eur:
        return None
    rate = acc.value_local / acc.value_eur
    if not rate:
        return None
    stock_eur = money(gain / rate)
    stock_pct = _pct(stock_eur, net_eur)
    return CurrencySplit(stock_eur, stock_pct, gain_eur - stock_eur, gain_pct_eur - stock_pct)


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
        split=_split(acc, gain, net_eur, gain_eur, gain_pct_eur),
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


def _investor_side(rows: list[tuple[Flow, Decimal]], as_of: date, value: Decimal) -> list[tuple[date, Decimal]]:
    """Money put in is negative, money taken out and the value now are positive."""
    return [(f.on, -_signed(f, amount)) for f, amount in rows] + [(as_of, value)]


def _eur_rows(rows: list[FlowRow]) -> list[tuple[Flow, Decimal]]:
    return [(r.flow, r.amount_eur) for r in rows]


def _mostly_recent(rows: list[tuple[Flow, Decimal]], as_of: date) -> bool:
    """Over half of the money put in (deposits only) went in during the last YEAR_DAYS days."""
    deposits = [(f, amount) for f, amount in rows if f.direction == "in"]
    total = sum((amount for _, amount in deposits), Decimal(0))
    recent = sum((amount for f, amount in deposits if (as_of - f.on).days < YEAR_DAYS), Decimal(0))
    return total > 0 and recent * 2 > total


def _account_xirr(ret: AccountReturn, rows: list[FlowRow], as_of: date) -> Xirr:
    h = ret.history
    if h is None:
        return Xirr("not_available", None, None, None, NO_DATA_NOTE)
    if not h.flows:
        return Xirr("not_available", None, None, None, NO_FLOWS_NOTE)
    since = h.first_on
    if (as_of - since).days < YEAR_DAYS:
        return Xirr("under_a_year", None, None, since, UNDER_A_YEAR_NOTE)

    no_rate = False
    pct = pct_eur = None
    if ret.net_invested is not None and ret.value_now is not None:
        pct = xirr(_investor_side([(f, f.amount) for f in h.flows], as_of, ret.value_now))
        no_rate = no_rate or pct is None
    if ret.net_invested_eur is not None:
        pct_eur = xirr(_investor_side(_eur_rows(rows), as_of, ret.value_now_eur))
        no_rate = no_rate or pct_eur is None

    note = None
    if pct is None or pct_eur is None:
        if no_rate:
            note = NO_RATE_NOTE
        elif pct_eur is None:
            note = NO_ECB_NOTE
        elif any(f.currency != ret.currency for f in h.flows):
            note = MIXED_FLOWS_NOTE
        else:
            note = NO_LOCAL_NOTE
    status = "yearly" if pct is not None or pct_eur is not None else "not_available"
    weighed = _eur_rows(rows) if ret.net_invested_eur is not None else [(f, f.amount) for f in h.flows]
    caution = RECENT_NOTE if status == "yearly" and _mostly_recent(weighed, as_of) else None
    return Xirr(status, pct, pct_eur, since, note, caution)


def _total_xirr(results: list[AccountReturn], rows: dict[str, list[FlowRow]], total: TotalReturn, as_of: date) -> Xirr:
    firsts = [a.history.first_on for a in results if a.history is not None and a.history.flows]
    since = min(firsts, default=None)
    missing = [a for a in results if a.xirr.status == "not_available"]
    if total.net_invested is None or missing:
        note = "; ".join(f"{a.name}: {a.xirr.note}" for a in missing) or "; ".join(total.notes) or "not available"
        return Xirr("not_available", None, None, since, note)
    young = [a for a in results if a.xirr.status == "under_a_year"]
    if young:
        parts = [
            f"{a.name} is under a year old (a year on {_day(a.xirr.since + timedelta(days=YEAR_DAYS))})"
            for a in young
        ]
        return Xirr("under_a_year", None, None, since, "not yet: " + "; ".join(parts))
    blank = [a for a in results if a.xirr.pct_eur is None]
    if blank:
        return Xirr("not_available", None, None, since, f"{blank[0].name}: {blank[0].xirr.note}")
    eur_rows = [row for name in rows for row in _eur_rows(rows[name])]
    pct = xirr(_investor_side(eur_rows, as_of, total.value_now))
    if pct is None:
        return Xirr("not_available", None, None, since, NO_RATE_NOTE)
    return Xirr("yearly", pct, None, since, None, RECENT_NOTE if _mostly_recent(eur_rows, as_of) else None)


def compute(accounts: list[AccountInput], fx: Optional[FxHistory], as_of: Optional[date] = None) -> Returns:
    results: list[AccountReturn] = []
    flows: list[FlowRow] = []
    rows_by_account: dict[str, list[FlowRow]] = {}
    for acc in accounts:
        ret, rows = _account(acc, fx)
        if as_of is not None:
            ret = replace(ret, xirr=_account_xirr(ret, rows, as_of))
        results.append(ret)
        rows_by_account[acc.name] = rows
        flows.extend(rows)
    flows.sort(key=lambda r: r.flow.on, reverse=True)
    total = _total(results)
    if as_of is not None:
        total = replace(total, xirr=_total_xirr(results, rows_by_account, total, as_of))
    return Returns(accounts=results, total=total, flows=flows)
