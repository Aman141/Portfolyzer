"""Read model for the dashboard (and later `report --json`).

Values a stored snapshot with the same `valuation` module used by refresh, adds
descriptive exposure from the instrument tags, and returns JSON-ready dicts.
All money/quantities are serialised as exact decimal *strings*; every sum is
done here in Python, never in the browser.
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from portfolyzer.fx import FxRates
from portfolyzer.models import Account, CashBalance, FxRate, Instrument, Position, Snapshot
from portfolyzer.tags import DEFAULT_PATH, Tags, load_tags
from portfolyzer.valuation import Cash, Holding, Valuation, value_portfolio

UNCLASSIFIED = "unclassified"
PRICE_SOURCE_LABELS = {
    "trading212_api": "Trading 212 API (price at fetch time)",
    "zerodha_console_prev_close": "Zerodha Console (previous trading day's close)",
}


def snapshots(session: Session) -> list[dict]:
    """Every snapshot with its EUR total, oldest first (for the value-over-time line)."""
    result = []
    for snap in session.exec(select(Snapshot).order_by(Snapshot.as_of)):
        valuation, _, _ = _value(session, snap)
        result.append({
            "as_of": snap.as_of.isoformat(),
            "fx_date": _iso(snap.fx_date),
            "total_eur": _s(valuation.total_eur),
            "unvalued": len(valuation.unvalued),
        })
    return result


def portfolio(session: Session, as_of: Optional[date] = None, tags_path: Path = DEFAULT_PATH) -> Optional[dict]:
    query = select(Snapshot).order_by(Snapshot.as_of.desc())
    if as_of is not None:
        query = select(Snapshot).where(Snapshot.as_of == as_of)
    snap = session.exec(query).first()
    if snap is None:
        return None

    valuation, meta, account_rows = _value(session, snap)
    tags, tag_problems = load_tags(tags_path)
    total = valuation.total_eur

    holdings = []
    for v in valuation.holdings:
        h, m = v.holding, meta[id(v.holding)]
        tag = tags.get(h.isin) if h.isin else None
        holdings.append({
            "account": h.account,
            "listing_symbol": h.listing_symbol,
            "isin": h.isin,
            "name": (tag.name if tag and tag.name else None) or m["instrument_name"] or h.listing_symbol,
            "sector": m["sector"],
            "currency": h.currency,
            "quantity": _s(h.quantity),
            "avg_cost": _s(h.avg_cost),
            "price": _s(h.price),
            "price_as_of": _iso(m["price_as_of"]),
            "price_source": m["price_source"],
            "local_value": _s(v.local_value),
            "local_cost": _s(v.local_cost),
            "local_pnl": _s(v.local_pnl),
            "local_pnl_pct": _s(_pct(v.local_pnl, v.local_cost)),
            "fx_rate": _s(v.fx_rate),
            "eur_value": _s(v.eur_value),
            "weight": _s(_ratio(v.eur_value, total)),
            "status": v.status,
            "tags": None if tag is None else {d: getattr(tag, d) for d in ("asset_class", "region", "exposure_currency")},
        })

    accounts = []
    for name, totals in sorted(valuation.accounts.items()):
        account = account_rows[name]
        price_freshness = sorted({
            (PRICE_SOURCE_LABELS.get(meta[id(v.holding)]["price_source"], meta[id(v.holding)]["price_source"] or "unknown"),
             _iso(meta[id(v.holding)]["price_as_of"]))
            for v in valuation.holdings if v.holding.account == name
        })
        accounts.append({
            "name": name,
            "broker": account.broker.value,
            "base_currency": account.base_currency,
            "local_holdings": {ccy: _s(amount) for ccy, amount in sorted(totals.local_holdings.items())},
            "eur_holdings": _s(totals.eur_holdings),
            "eur_cash": _s(totals.eur_cash),
            "eur_total": _s(totals.eur_total),
            "weight": _s(_ratio(totals.eur_total, total)),
            "cash": [
                {"currency": c.cash.currency, "amount": _s(c.cash.amount), "eur_value": _s(c.eur_value)}
                for c in valuation.cash if c.cash.account == name
            ],
            "prices": [{"source": source, "as_of": as_of} for source, as_of in price_freshness],
        })

    unclassified = sorted({h["listing_symbol"] for h in holdings if h["tags"] is None})
    notes = snap.notes.splitlines() if snap.notes else []
    return {
        "as_of": snap.as_of.isoformat(),
        "fx_date": _iso(snap.fx_date),
        "fx_source": valuation.fx.source,
        "fx_rates": {ccy: _s(rate) for ccy, rate in sorted(valuation.fx.rates.items())},
        "created_at": snap.created_at.isoformat(),
        "total_eur": _s(total),
        "holdings_eur": _s(sum((a.eur_holdings for a in valuation.accounts.values()), Decimal(0))),
        "cash_eur": _s(sum((a.eur_cash for a in valuation.accounts.values()), Decimal(0))),
        "accounts": accounts,
        "holdings": holdings,
        "exposure": _exposure(valuation, tags, total),
        "unvalued": [h["listing_symbol"] for h in holdings if h["status"] != "ok"],
        "unclassified": unclassified,
        "notes": notes,
        "config_problems": tag_problems,
    }


def _exposure(valuation: Valuation, tags: dict[str, Tags], total: Decimal) -> dict[str, list[dict]]:
    buckets: dict[str, dict[str, Decimal]] = {d: defaultdict(Decimal) for d in ("asset_class", "region", "exposure_currency", "account")}
    for v in valuation.holdings:
        if v.eur_value is None:
            continue  # unvalued: listed separately, never counted as zero
        tag = tags.get(v.holding.isin) if v.holding.isin else None
        for dim in ("asset_class", "region", "exposure_currency"):
            buckets[dim][getattr(tag, dim) if tag else UNCLASSIFIED] += v.eur_value
        buckets["account"][v.holding.account] += v.eur_value
    for c in valuation.cash:
        if c.eur_value is None:
            continue
        buckets["asset_class"]["cash"] += c.eur_value
        buckets["region"]["cash"] += c.eur_value
        buckets["exposure_currency"][c.cash.currency] += c.eur_value
        buckets["account"][c.cash.account] += c.eur_value
    return {
        dim: [
            {"key": key, "eur_value": _s(value), "weight": _s(_ratio(value, total))}
            for key, value in sorted(groups.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        for dim, groups in buckets.items()
    }


def _value(session: Session, snap: Snapshot) -> tuple[Valuation, dict[int, dict], dict[str, Account]]:
    """Value a stored snapshot. Returns (valuation, per-holding metadata keyed by id(holding), accounts by name)."""
    rates = {f.quote: f.rate for f in session.exec(select(FxRate).where(FxRate.date == snap.fx_date))}
    fx = FxRates(date=snap.fx_date, rates=rates)
    accounts = {a.id: a for a in session.exec(select(Account))}
    holdings, cash, meta = [], [], {}
    for p in session.exec(select(Position).where(Position.snapshot_id == snap.id).order_by(Position.id)):
        instrument = session.get(Instrument, p.instrument_id)
        h = Holding(
            accounts[p.account_id].name, p.listing_symbol, instrument.isin, instrument.name or p.listing_symbol,
            p.price_currency, p.quantity, p.avg_cost, p.price,
        )
        holdings.append(h)
        meta[id(h)] = {
            "instrument_name": instrument.name, "sector": instrument.sector,
            "price_as_of": p.price_as_of, "price_source": p.price_source,
        }
    for c in session.exec(select(CashBalance).where(CashBalance.snapshot_id == snap.id).order_by(CashBalance.id)):
        cash.append(Cash(accounts[c.account_id].name, c.currency, c.amount))
    return value_portfolio(holdings, cash, fx), meta, {a.name: a for a in accounts.values()}


def _ratio(part: Optional[Decimal], whole: Decimal) -> Optional[Decimal]:
    if part is None or not whole:
        return None
    return (part / whole).quantize(Decimal("0.000001"))


def _pct(part: Optional[Decimal], whole: Decimal) -> Optional[Decimal]:
    if part is None or not whole:
        return None
    return (part / whole * 100).quantize(Decimal("0.01"))


def _s(value: Optional[Decimal]) -> Optional[str]:
    return None if value is None else format(value, "f")


def _iso(value) -> Optional[str]:
    return None if value is None else value.isoformat()
