"""Read model for the dashboard (and later `report --json`).

Values a stored snapshot with the same `valuation` module used by refresh, adds
descriptive exposure from the instrument tags, and returns JSON-ready dicts.
All money/quantities are serialised as exact decimal *strings*; every sum is
done here in Python, never in the browser.
"""

import csv
import json
from collections import defaultdict
from dataclasses import replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from portfolyzer import benchmark, cashflow_inputs, companies, contributions, comparison, diversification, etf, fund_costs, networth, returns, store, strategy, versions
from portfolyzer.assets import ASSETS_FILE, load_assets
from portfolyzer.config import RAW_DIR
from portfolyzer.cashflows import Flow, FlowHistory
from portfolyzer.fx import FxError, FxRates, parse_ecb_history
from portfolyzer.markets import change_pct as market_change
from portfolyzer.numbers import ratio, round_to_total, to_str
from portfolyzer.models import (
    Account, CashBalance, CashFlow, CashFlowSource, EtfConstituent, EtfSource, FxRate, Instrument, MarketLevel, Position, Snapshot,
)
from portfolyzer.tags import DEFAULT_PATH, Tags, load_company_groups, load_tags
from portfolyzer.valuation import Cash, Holding, Valuation, money, value_portfolio

UNCLASSIFIED = "unclassified"
PRICE_SOURCE_LABELS = {
    "trading212_api": "Trading 212 API (price at fetch time)",
    "zerodha_console_prev_close": "Zerodha Console (previous trading day's close)",
}


def snapshots(session: Session) -> list[dict]:
    """Every snapshot with its EUR total, oldest first (for the value-over-time line)."""
    result = []
    for snap in session.exec(select(Snapshot).order_by(Snapshot.as_of)):
        valuation, _, account_rows = _value(session, snap)
        nw = _net_worth(snap, valuation, account_rows, {})
        result.append({
            "as_of": snap.as_of.isoformat(),
            "version": versions.label(snap),
            "major": snap.version_minor == 0,
            "fx_date": _iso(snap.fx_date),
            "total_eur": _s(valuation.total_eur),
            "unvalued": len(valuation.unvalued),
            "net_worth_eur": nw["total_eur"] if nw else None,
            "net_worth_unvalued": nw["unvalued_count"] if nw else None,
            # per-account EUR totals, so the value chart can show which account moved the total
            "accounts": {name: _s(acc.eur_total) for name, acc in sorted(valuation.accounts.items())},
        })
    _add_changes(result)
    return result


def _add_changes(rows: list[dict]) -> None:
    """Add the change since the previous snapshot: `total_change_eur` and, per account in that snapshot,
    `account_changes[name]` against that account's last earlier value (across gaps). None where there is
    nothing to compare with (first snapshot, or an account's first appearance)."""
    last_total: Optional[Decimal] = None
    last_account: dict[str, Decimal] = {}
    for row in rows:
        total = Decimal(row["total_eur"])
        row["total_change_eur"] = None if last_total is None else _s(total - last_total)
        last_total = total
        row["account_changes"] = {}
        for name, value in row["accounts"].items():
            value = Decimal(value)
            row["account_changes"][name] = _s(value - last_account[name]) if name in last_account else None
            last_account[name] = value


def portfolio(session: Session, as_of: Optional[date] = None, tags_path: Path = DEFAULT_PATH,
              strategy_path: Path = strategy.DEFAULT_PATH, journal_dir: Path = strategy.JOURNAL_DIR,
              zerodha_new_money_inr: Optional[Decimal] = None, today: Optional[date] = None,
              plan_path: Path = contributions.DEFAULT_PATH) -> Optional[dict]:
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
            "opened_at": _iso(m["opened_at"]),
            "held_days": (snap.as_of - m["opened_at"].date()).days if m["opened_at"] else None,
            "long_term_quantity": _s(m["long_term_quantity"]),
            # Broker-reported, in the account currency (T212 only; null elsewhere):
            "broker": None if m["broker_value"] is None else {
                "currency": m["account_currency"],
                "value": _s(m["broker_value"]),
                "cost": _s(m["broker_cost"]),
                "fx_impact": _s(m["broker_fx_impact"]),
            },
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
    names = {(h["account"], h["listing_symbol"]): h["name"] for h in holdings}
    groups, group_problems = load_company_groups(tags_path)
    lookthrough, companies_section, lt_totals, diversification_section = _lookthrough(
        session, snap, valuation, tags, total, names, groups)
    sources = _sources(session, snap)
    loaded, strategy_problems = strategy.load_strategy(strategy_path)
    strategy_section = None
    if loaded is not None or strategy_problems:
        inputs = _strategy_inputs(valuation, tags, lt_totals, sources, names)
        strategy_section = strategy.evaluate(
            loaded, strategy_problems, inputs, strategy.journal_status(journal_dir, today or date.today()),
            zerodha_new_money_inr,
        )
    notes = snap.notes.splitlines() if snap.notes else []
    returns_section, returns_note = _returns(session, snap, valuation, account_rows)
    plan, plan_problems = contributions.load_plan(plan_path)
    return {
        "as_of": snap.as_of.isoformat(),
        "version": versions.label(snap),
        "major": snap.version_minor == 0,
        "sources": sources,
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
        "currency_effect": _currency_effect(holdings),
        "markets": _markets(session, snap),
        "whatif": _whatif(valuation, tags, total),
        "lookthrough": lookthrough,
        "companies": companies_section,
        "diversification": diversification_section,
        "fund_costs": _fund_costs(valuation, tags, total, names),
        "treemap": _treemap(valuation, tags, total, names),
        "unvalued": [h["listing_symbol"] for h in holdings if h["status"] != "ok"],
        "unclassified": unclassified,
        "notes": notes,
        "config_problems": tag_problems + group_problems + plan_problems,
        "strategy": strategy_section,
        "net_worth": _net_worth(snap, valuation, account_rows, tags, plan.emergency_fund_eur if plan else None),
        "returns": returns_section,
        "returns_note": returns_note,
        "contributions": _contributions(session, snap, account_rows, plan.months if plan else None),
    }


def _strategy_inputs(valuation: Valuation, tags: dict[str, Tags], lt_totals: dict, sources: list[dict],
                     names: dict) -> strategy.Inputs:
    """What the strategy is measured on: valued holdings with tags (cash and unclassified left out)."""
    buckets: dict[str, dict[str, Decimal]] = {d: defaultdict(Decimal) for d in ("asset_class", "region", "exposure_currency")}
    sectors = lt_totals["sectors"]
    base, excluded, held = Decimal(0), [], {}
    for v in valuation.holdings:
        h = v.holding
        tag = tags.get(h.isin) if h.isin else None
        name = names[(h.account, h.listing_symbol)]
        if h.isin:
            held[h.isin] = name
        if v.eur_value is None or tag is None:
            excluded.append({"name": name, "symbol": h.listing_symbol, "account": h.account,
                             "eur_value": _s(v.eur_value), "reason": "unvalued" if v.eur_value is None else "unclassified"})
        if v.eur_value is None:
            continue
        if tag is None:
            continue
        base += v.eur_value
        for dim in buckets:
            buckets[dim][getattr(tag, dim)] += v.eur_value
    t212 = valuation.accounts.get(store.T212_ACCOUNT)
    source = next((s for s in sources if s["account"] == store.T212_ACCOUNT), None)
    return strategy.Inputs(
        buckets={d: dict(b) for d, b in buckets.items()}, base_eur=base,
        sectors={k: v for k, v in sectors.items() if v}, companies=lt_totals["companies"], excluded=excluded,
        t212_cash_eur=t212.eur_cash if t212 else None,
        cash_data_as_of=source["data_as_of"] if source else None,
        cash_refreshed=source["refreshed"] if source else None,
        inr_per_eur=valuation.fx.rates.get("INR"), held=held,
    )


def _sources(session: Session, snap: Snapshot) -> list[dict]:
    """Per account: which data the snapshot uses, and since which version it is unchanged."""
    firsts = versions.since(session, snap)
    result = []
    for account, marker in sorted(versions.markers(snap).items()):
        first = firsts[account]
        result.append({
            "account": account,
            "data_as_of": marker.date().isoformat() if hasattr(marker, "date") else marker.isoformat(),
            "kind": "fetched" if account == versions.T212 else "export statement date",
            "since_version": versions.label(first),
            "since_as_of": first.as_of.isoformat(),
            "refreshed": first.id == snap.id,
        })
    return result


CHANGE_CAVEAT = (
    "The change in total value includes any deposits and withdrawals, which Portfolyzer does not track. "
    "It is not an investment return. Quantity changes show buying or selling; price changes are in each "
    "listing's own currency; FX changes show how each currency moved against the EUR."
)


def changes(session: Session, as_of: Optional[date] = None, tags_path: Path = DEFAULT_PATH) -> Optional[dict]:
    """Descriptive comparison of a snapshot with its baseline (None if it has none).

    The baseline is the previous major version for a major version, and the start of its own
    version for a minor one (versions.baseline). Holdings of an account whose data is the same
    in both (carried forward) are left out: nothing about them was refreshed.
    """
    query = select(Snapshot).order_by(Snapshot.as_of.desc())
    if as_of is not None:
        query = select(Snapshot).where(Snapshot.as_of == as_of)
    current = session.exec(query).first()
    if current is None:
        return None
    previous = versions.baseline(session, current)
    if previous is None:
        return None
    cur_markers, prev_markers = versions.markers(current), versions.markers(previous)
    unchanged = {a for a in cur_markers if prev_markers.get(a) == cur_markers[a]}

    cur, cur_meta, _ = _value(session, current)
    prev, prev_meta, _ = _value(session, previous)
    tags, _ = load_tags(tags_path)

    def by_listing(valuation):
        return {(v.holding.account, v.holding.listing_symbol): v for v in valuation.holdings}

    cur_rows, prev_rows = by_listing(cur), by_listing(prev)
    holdings = []
    for key in sorted(set(cur_rows) | set(prev_rows)):
        if key[0] in unchanged:
            continue
        c, p = cur_rows.get(key), prev_rows.get(key)
        ref = (c or p).holding
        meta = cur_meta[id(c.holding)] if c else prev_meta[id(p.holding)]
        tag = tags.get(ref.isin) if ref.isin else None
        if p is None:
            status = "new"
        elif c is None:
            status = "closed"
        elif c.holding.quantity > p.holding.quantity:
            status = "quantity_up"
        elif c.holding.quantity < p.holding.quantity:
            status = "quantity_down"
        else:
            status = "same_quantity"
        price_prev = p.holding.price if p else None
        price_cur = c.holding.price if c else None
        eur_prev = p.eur_value if p else None
        eur_cur = c.eur_value if c else None
        holdings.append({
            "account": ref.account,
            "listing_symbol": ref.listing_symbol,
            "isin": ref.isin,
            "name": (tag.name if tag and tag.name else None) or meta["instrument_name"] or ref.listing_symbol,
            "currency": ref.currency,
            "status": status,
            "quantity_prev": _s(p.holding.quantity) if p else None,
            "quantity_cur": _s(c.holding.quantity) if c else None,
            "price_prev": _s(price_prev),
            "price_cur": _s(price_cur),
            "price_change_pct": _s(_change_pct(price_prev, price_cur)),
            "eur_value_prev": _s(eur_prev),
            "eur_value_cur": _s(eur_cur),
            "eur_value_change": _s(eur_cur - eur_prev) if eur_cur is not None and eur_prev is not None else None,
        })

    accounts = []
    for name in sorted(set(cur.accounts) | set(prev.accounts)):
        a_cur, a_prev = cur.accounts.get(name), prev.accounts.get(name)
        accounts.append({
            "name": name,
            "eur_total_prev": _s(a_prev.eur_total) if a_prev else None,
            "eur_total_cur": _s(a_cur.eur_total) if a_cur else None,
            "eur_total_change": _s(a_cur.eur_total - a_prev.eur_total) if a_cur and a_prev else None,
            "eur_cash_prev": _s(a_prev.eur_cash) if a_prev else None,
            "eur_cash_cur": _s(a_cur.eur_cash) if a_cur else None,
            # False: same data in both (carried forward), so any EUR change is FX only.
            "refreshed": name not in unchanged,
        })

    currencies = sorted(
        {v.holding.currency for v in cur.holdings + prev.holdings} | {c.cash.currency for c in cur.cash + prev.cash}
    )
    fx = []
    for ccy in currencies:
        if ccy == "EUR":
            continue
        r_prev, r_cur = prev.fx.rate(ccy), cur.fx.rate(ccy)
        fx.append({
            "currency": ccy,
            "eur_rate_prev": _s(r_prev),  # units of currency per 1 EUR
            "eur_rate_cur": _s(r_cur),
            # + means the currency strengthened against the EUR (fewer units per EUR)
            "currency_vs_eur_pct": _s(_change_pct(r_cur, r_prev)) if r_prev and r_cur else None,
        })

    cur_exp, prev_exp = _exposure(cur, tags, cur.total_eur), _exposure(prev, tags, prev.total_eur)
    exposure = {}
    for dim in cur_exp:
        before = {b["key"]: b["weight"] for b in prev_exp[dim]}
        after = {b["key"]: b["weight"] for b in cur_exp[dim]}
        exposure[dim] = [
            {"key": k, "weight_prev": before.get(k), "weight_cur": after.get(k)} for k in sorted(set(before) | set(after))
        ]

    return {
        "from": previous.as_of.isoformat(),
        "to": current.as_of.isoformat(),
        "from_version": versions.label(previous),
        "to_version": versions.label(current),
        "compared_with": "previous major version" if current.version_minor == 0 else "start of this version",
        "days": (current.as_of - previous.as_of).days,
        "caveat": CHANGE_CAVEAT,
        "total_eur_prev": _s(prev.total_eur),
        "total_eur_cur": _s(cur.total_eur),
        "total_eur_change": _s(cur.total_eur - prev.total_eur),
        "accounts": accounts,
        "holdings": holdings,
        "fx": fx,
        "exposure_weights": exposure,
    }


def _cents(value: Optional[Decimal]) -> Optional[Decimal]:
    # Broker money is already in cents; this only normalises the representation (no rounding loss).
    return None if value is None else value.quantize(Decimal("0.01"))


def _change_pct(before: Optional[Decimal], after: Optional[Decimal]) -> Optional[Decimal]:
    if before is None or after is None or not before:
        return None
    return ((after - before) / before * 100).quantize(Decimal("0.01"))


MARKET_FX = ("USD", "INR")  # fixed list for the markets card (ECB rates already stored per snapshot)


def _markets(session: Session, snap: Snapshot) -> dict:
    """Index levels and EUR exchange rates at this snapshot and its baseline (as for changes). Context only."""
    previous = versions.baseline(session, snap)

    def levels(s):
        if s is None:
            return {}
        return {m.key: m for m in session.exec(select(MarketLevel).where(MarketLevel.snapshot_id == s.id))}

    def rates(s):
        if s is None or s.fx_date is None:
            return {}
        return {f.quote: f.rate for f in session.exec(select(FxRate).where(FxRate.date == s.fx_date))}

    cur, prev = levels(snap), levels(previous)
    order = [m for m in ("msci_world", "sp500", "nasdaq100", "nifty50", "gold") if m in cur or m in prev]
    items = []
    for key in order:
        c, p = cur.get(key), prev.get(key)
        ref = c or p
        items.append({
            "key": key, "name": ref.name, "currency": ref.currency, "source": ref.source,
            "prev": None if p is None else {"on": p.close_on.isoformat(), "close": _s(p.close)},
            "cur": None if c is None else {"on": c.close_on.isoformat(), "close": _s(c.close)},
            "change_pct": _s(market_change(p.close if p else None, c.close if c else None)),
        })
    r_cur, r_prev = rates(snap), rates(previous)
    fx = []
    for ccy in MARKET_FX:
        a, b = r_prev.get(ccy), r_cur.get(ccy)
        fx.append({
            "currency": ccy,
            "eur_rate_prev": _s(a), "eur_rate_cur": _s(b),
            # + = that currency strengthened against the EUR (fewer units per EUR)
            "currency_vs_eur_pct": _s(market_change(b, a)) if a and b else None,
        })
    return {
        "from": previous.as_of.isoformat() if previous else None,
        "to": snap.as_of.isoformat(),
        "items": items,
        "fx": fx,
    }


CENT = Decimal("0.01")
FRACTION = Decimal("0.000001")
NO_SECTOR, COMMODITIES, CASH, FUNDS, ETF_OTHER = (
    "No sector", "Commodities", "Cash", "Funds (not split)", "Other inside ETFs",
)
COMPANY_BLOCKS = (CASH, COMMODITIES, FUNDS, ETF_OTHER)
ISSUER_LABELS = {"ssga": "State Street SPDR", "xtrackers": "Xtrackers"}
COMPANY_ROWS_SHOWN = 25


def trim_companies(section: dict, limit: int = COMPANY_ROWS_SHOWN) -> dict:
    """A copy of the companies section with only the first `limit` rows (for `make report`)."""
    rows = section["rows"][:limit]
    return {**section, "rows": rows, "rows_shown": len(rows)}


def _lookthrough(session: Session, snap: Snapshot, valuation: Valuation, tags: dict[str, Tags], total: Decimal,
                 names: dict, groups: dict[str, str]) -> tuple[dict, dict, dict, dict]:
    """What the portfolio holds underneath: an adapter around `companies.build` (spec 2026-12-16, 5.2-5.4).

    Sorts each valued holding into a split ETF, a block (commodities, funds that cannot be split) or a
    directly held company; cash is a block. Descriptive only.
    Returns (lookthrough JSON, companies JSON, {"companies": key -> (name, EUR), "sectors": sector -> EUR}
    for the strategy: classified holdings only, so unclassified ones are never counted, and no Cash,
    diversification JSON).
    """
    sources = {s.etf_isin: s for s in session.exec(select(EtfSource).where(EtfSource.snapshot_id == snap.id))}
    direct: dict[str, companies.Direct] = {}  # per ISIN (or symbol): listings of one ISIN merged
    splits: dict[str, dict] = {}  # ETF ISIN -> {"name", "eur", "classified"}
    unsplit: dict[str, dict] = {}  # fund ISIN -> {"name", "eur", "tag"}
    blocks: dict[str, Decimal] = defaultdict(Decimal)
    strat_blocks: dict[str, Decimal] = defaultdict(Decimal)
    direct_sectors: dict[str, Decimal] = defaultdict(Decimal)

    for v in valuation.holdings:
        if v.eur_value is None:
            continue
        h = v.holding
        tag = tags.get(h.isin) if h.isin else None
        name = names[(h.account, h.listing_symbol)]
        if h.isin in sources:
            splits.setdefault(h.isin, {"name": name, "eur": Decimal(0), "classified": tag is not None})["eur"] += v.eur_value
            direct_sectors[FUNDS] += v.eur_value
            continue
        if tag and tag.asset_class in ("gold", "silver"):
            sector = COMMODITIES
        elif tag and tag.fund:
            sector = FUNDS  # a fund we cannot split: one block, listed as not looked through
            unsplit.setdefault(h.isin, {"name": name, "eur": Decimal(0), "tag": tag})["eur"] += v.eur_value
        else:
            sector = (tag.sector if tag else None) or NO_SECTOR
            key = h.isin or h.listing_symbol
            d = direct.get(key)
            country = diversification.REGION_COUNTRY.get(tag.region) if tag else None
            direct[key] = companies.Direct(key, name, tag.sector if tag else None, v.eur_value, tag is not None, country) \
                if d is None else replace(d, eur=d.eur + v.eur_value)
        if sector in (COMMODITIES, FUNDS):
            blocks[sector] += v.eur_value
            if tag is not None:
                strat_blocks[sector] += v.eur_value
        direct_sectors[sector] += v.eur_value
    for c in valuation.cash:
        if c.eur_value is not None:
            blocks[CASH] += c.eur_value
            direct_sectors[CASH] += c.eur_value

    split_list = []
    for isin, s in splits.items():
        source = sources[isin]
        rows = session.exec(select(EtfConstituent).where(EtfConstituent.source_id == source.id)).all()
        split_list.append(companies.Split(
            isin, s["name"], s["eur"], source.issuer, source.file_isin or isin, s["classified"],
            tuple(etf.Constituent(c.isin, c.name, c.sector, c.country, None, c.weight) for c in rows),
        ))
    view = companies.build(list(direct.values()), split_list, groups)
    blocks[ETF_OTHER] = view.etf_other_eur
    strat_blocks[ETF_OTHER] = view.strategy_etf_other_eur

    def source_entry(isin, name, eur, file_isin, issuer, label):
        proxy = file_isin is not None and file_isin != isin
        if label is None and proxy:
            label = f"{ISSUER_LABELS.get(issuer, issuer)} {file_isin}"
        return {"isin": isin, "name": name, "eur_value": _s(eur), "proxy": proxy, "file_isin": file_isin,
                "label": label}

    etfs = []
    for s in split_list:
        source, tag = sources[s.isin], tags.get(s.isin)
        etfs.append({**source_entry(s.isin, s.name, s.eur, s.file_isin, s.issuer,
                                    (tag.lookthrough or {}).get("label") if tag else None),
                     "looked_through": True, "issuer": s.issuer, "issuer_name": ISSUER_LABELS.get(s.issuer, s.issuer),
                     "holdings_as_of": source.holdings_as_of.isoformat(), "constituents": len(s.constituents)})
    for isin, f in unsplit.items():
        lt = f["tag"].lookthrough or {}
        etfs.append({**source_entry(isin, f["name"], f["eur"], lt.get("file_isin") or (isin if lt else None),
                                    lt.get("issuer"), lt.get("label")),
                     "looked_through": False,
                     **({"issuer_name": ISSUER_LABELS.get(lt.get("issuer"), lt.get("issuer"))} if lt.get("issuer") else {}),
                     "reason": "issuer file not available for this snapshot" if lt
                     else "no automatic holdings source"})

    def buckets(parts):
        parts = {k: v for k, v in parts.items() if v}
        rounded = {k: v for k, v in round_to_total(parts, total).items() if v}  # drop buckets that round to €0
        return [{"key": k, "eur_value": _s(rounded[k]), "weight": _s(_ratio(rounded[k], total))}
                for k in sorted(rounded, key=lambda k: (-rounded[k], k))]

    def with_blocks(sector_eur: dict, block_eur: dict) -> dict[str, Decimal]:
        out: dict[str, Decimal] = defaultdict(Decimal)
        for k, v in sector_eur.items():
            out[k or NO_SECTOR] += v
        for k, v in block_eur.items():
            out[k] += v
        return out

    lookthrough = {
        "etfs": etfs,
        "sectors_direct": buckets(direct_sectors),
        "sectors": buckets(with_blocks(view.sector_eur, blocks)),
    }
    totals = {
        "companies": {k: v for k, v in view.strategy_companies.items() if v[1]},
        "sectors": {k: v for k, v in with_blocks(view.strategy_sector_eur, strat_blocks).items() if v},
    }
    return lookthrough, _companies_json(view, blocks, etfs, total), totals, _diversification(view, unsplit, total)


def _diversification(view: companies.View, unsplit: dict[str, dict], total: Decimal) -> dict:
    """Effective number of companies, sectors and countries (spec 2026-12-22-diversification).

    Cash, commodities, unsplit funds and "Other inside ETFs" are never in the view's rows, so they are left out;
    sectors also leave out rows with no sector; countries also leave out unknown countries and region tags that
    are not one country. Unsplit funds count as one line under their region's country.
    """
    countries: dict[str, Decimal] = defaultdict(Decimal)
    for raw, eur in view.country_eur.items():
        name = diversification.country_name(raw)
        if name is not None:
            countries[name] += eur
    for fund in unsplit.values():
        name = diversification.REGION_COUNTRY.get(fund["tag"].region)
        if name is not None:
            countries[name] += fund["eur"]
    measures = {
        "companies": diversification.measure({r.key: r.total for r in view.rows}, {r.key: r.name for r in view.rows}),
        "sectors": diversification.measure({k: v for k, v in view.sector_eur.items() if k is not None}),
        "countries": diversification.measure(dict(countries)),
    }
    return {k: _diversification_json(m, total) for k, m in measures.items()}


def _diversification_json(m: diversification.Measure, total: Decimal) -> dict:
    return {
        "effective": _s(m.effective),
        "count": m.count,
        "coverage": _s(_ratio(m.covered, total) or Decimal(0)),
        "top": [{"name": name, "weight": _s(share.quantize(FRACTION))} for name, share in m.top],
    }


def _companies_json(view: companies.View, blocks: dict[str, Decimal], etfs: list[dict], total: Decimal) -> dict:
    """The companies section: every row and block rounded so that together they add up to the total exactly."""
    parts: dict[tuple, Decimal] = {("block", k): blocks[k] for k in COMPANY_BLOCKS if blocks.get(k)}
    for i, r in enumerate(view.rows):
        parts[(i, None)] = r.direct
        parts.update({(i, etf_isin): eur for etf_isin, eur in r.via.items()})
    rounded = round_to_total(parts, total)
    etf_names = {e["isin"]: e["name"] for e in etfs}

    rows = []
    for i, r in enumerate(view.rows):
        via = [{"etf": etf_names.get(n, n), "isin": n, "eur_value": _s(rounded[(i, n)])}
               for n in sorted(r.via, key=lambda n: (etf_names.get(n, n), n))]
        eur = rounded[(i, None)] + sum((rounded[(i, n)] for n in r.via), Decimal(0))
        rows.append({"key": r.key, "name": r.name, "isins": list(r.isins), "sector": r.sector,
                     "eur_value": _s(eur), "weight": _s(_ratio(eur, total)),
                     "direct": _s(rounded[(i, None)]), "via": via})
    block_rows = [{"key": k, "eur_value": _s(rounded[("block", k)]), "weight": _s(_ratio(rounded[("block", k)], total))}
                  for k in COMPANY_BLOCKS if rounded.get(("block", k))]

    def fractions(weights: dict[str, Decimal]) -> dict[str, str]:
        return {k: _s(w.quantize(FRACTION)) for k, w in sorted(weights.items(), key=lambda kv: (-kv[1], kv[0]))}

    multi = view.multi_way_eur.quantize(CENT)
    return {
        "rows": rows,
        "count": len(rows),
        "blocks": block_rows,
        "sources": etfs,
        "multi_way": {"eur_value": _s(multi), "weight": _s(_ratio(multi, total))},
        "overlap": {
            "sides": [{"key": s.key, "name": s.name, "companies": len(s.weights), "sectors": fractions(s.sectors)}
                      for s in view.sides],
            "pairs": [{
                "a": p.a, "b": p.b, "overlap": _s(p.overlap.quantize(FRACTION)), "shared": p.shared,
                "a_also": _s(p.a_also.quantize(FRACTION)), "b_also": _s(p.b_also.quantize(FRACTION)),
                "sector_diff": fractions(p.sector_diff),
                "top_shared": [{"key": k, "name": n, "a": _s(a.quantize(FRACTION)), "b": _s(b.quantize(FRACTION))}
                               for k, n, a, b in p.top_shared],
                "same_file": p.same_file,
            } for p in view.pairs],
        },
    }


def _fund_costs(valuation: Valuation, tags: dict[str, Tags], total: Decimal, names: dict) -> dict:
    """What the funds cost a year at today's value (spec 2026-12-22-fund-costs). Amounts rounded to cents so
    the lines add up to the totals exactly; rates in percent a year."""
    held = []
    for v in valuation.holdings:
        h = v.holding
        if v.eur_value is None or not h.isin:
            continue
        tag = tags.get(h.isin)
        held.append(fund_costs.Held(
            h.isin, names[(h.account, h.listing_symbol)], v.eur_value, tag.ter if tag else None,
            bool(tag and (tag.fund or tag.asset_class in ("gold", "silver")))))
    c = fund_costs.compute(held, total)
    yearly_total = c.yearly.quantize(CENT, rounding=ROUND_HALF_UP)
    funds_total = c.funds_eur.quantize(CENT, rounding=ROUND_HALF_UP)
    yearly = round_to_total({line.isin: line.yearly for line in c.lines}, yearly_total)
    value = round_to_total({line.isin: line.eur for line in c.lines}, funds_total)
    return {
        "lines": [{"isin": line.isin, "name": line.name, "eur_value": _s(value[line.isin]), "ter_pct": _s(line.ter),
                   "yearly_eur": _s(yearly[line.isin])} for line in c.lines],
        "missing": [{"isin": isin, "name": name, "eur_value": _s(eur.quantize(CENT, rounding=ROUND_HALF_UP))}
                    for isin, name, eur in c.missing],
        "yearly_eur": _s(yearly_total),
        "funds_eur": _s(funds_total),
        "blended_funds_pct": _s(c.blended_funds),
        "blended_total_pct": _s(c.blended_total),
    }


def _whatif(valuation: Valuation, tags: dict[str, Tags], total: Decimal) -> dict:
    """Per non-EUR exposure currency: EUR value and the EUR change for a 1% move against the EUR.

    Approximation: assumes the holding's value moves 1:1 with its exposure currency and
    everything else stays unchanged. Not a forecast.
    """
    by_ccy: dict[str, Decimal] = defaultdict(Decimal)
    unclassified = Decimal(0)
    for v in valuation.holdings:
        if v.eur_value is None:
            continue
        tag = tags.get(v.holding.isin) if v.holding.isin else None
        if tag is None:
            unclassified += v.eur_value
        else:
            by_ccy[tag.exposure_currency] += v.eur_value
    for c in valuation.cash:
        if c.eur_value is not None:
            by_ccy[c.cash.currency] += c.eur_value
    currencies = [
        {
            "currency": ccy, "eur_value": _s(value), "weight": _s(_ratio(value, total)),
            "eur_per_pct": _s((value / 100).quantize(Decimal("0.0001"))),
        }
        for ccy, value in sorted(by_ccy.items(), key=lambda kv: (-kv[1], kv[0]))
        if ccy != "EUR"
    ]
    return {"base": "EUR", "total_eur": _s(total), "currencies": currencies, "unclassified_eur": _s(unclassified)}


def _currency_effect(holdings: list[dict]) -> Optional[dict]:
    """How much of the broker-reported EUR P&L came from currency moves (Trading 212 only).

    Uses Trading 212's own `walletImpact` figures (cost at the FX rate you paid, value at
    its current rate): EUR P&L = value − cost; currency part = `fxImpact`; price part = the
    rest. `fxImpact` only exists when the *listing* currency differs from the account
    currency; for account-currency listings no conversion happens, so their currency part
    is 0 by definition. Holdings that are listed in the account currency but whose value
    moves with another currency are listed in `hidden_in_price`, because their currency
    effect is inside the price change and is NOT measured here.
    """
    rows = [h for h in holdings if h["broker"] is not None]
    if not rows:
        return None
    currency = rows[0]["broker"]["currency"]
    positions, total_pnl, total_fx = [], Decimal(0), Decimal(0)
    for h in rows:
        b = h["broker"]
        pnl = Decimal(b["value"]) - Decimal(b["cost"])
        fx = Decimal(b["fx_impact"]) if b["fx_impact"] is not None else None
        total_pnl += pnl
        total_fx += fx or Decimal(0)
        positions.append({
            "account": h["account"], "listing_symbol": h["listing_symbol"], "name": h["name"],
            "listing_currency": h["currency"],
            "pnl": _s(_cents(pnl)), "fx_impact": _s(_cents(fx)), "price_effect": _s(_cents(pnl - (fx or Decimal(0)))),
        })
    hidden = [
        {"listing_symbol": h["listing_symbol"], "name": h["name"], "exposure_currency": h["tags"]["exposure_currency"]}
        for h in rows
        if h["currency"] == currency and h["tags"] and h["tags"]["exposure_currency"] != currency
    ]
    return {
        "source": "Trading 212 (walletImpact)",
        "currency": currency,
        "pnl": _s(_cents(total_pnl)),
        "fx_impact": _s(_cents(total_fx)),
        "price_effect": _s(_cents(total_pnl - total_fx)),
        "positions": sorted(positions, key=lambda r: Decimal(r["fx_impact"] or 0)),
        "hidden_in_price": hidden,
    }


def _treemap(valuation: Valuation, tags: dict[str, Tags], total: Decimal, names: dict) -> dict[str, list[dict]]:
    """Tiles for the holdings map, grouped three ways. Listings of one ISIN merge into one tile.

    Tile P&L % = Σ(P&L ÷ today's rate) / Σ(cost ÷ today's rate): for a single listing this is
    exactly its own-currency P&L %; for listings in different currencies it compares them at
    today's rates instead of mixing currencies. Cash tiles have no P&L. Unvalued holdings are
    left out (they are listed separately), never drawn as zero.
    """
    def group_key(dim, v, tag):
        if dim == "account":
            return v.holding.account
        return getattr(tag, dim) if tag else UNCLASSIFIED

    result = {}
    for dim in ("account", "asset_class", "exposure_currency"):
        groups: dict[str, dict] = {}
        for v in valuation.holdings:
            if v.eur_value is None:
                continue
            h = v.holding
            tag = tags.get(h.isin) if h.isin else None
            tile_id = f"isin:{h.isin}" if h.isin else f"listing:{h.account}:{h.listing_symbol}"
            tile = groups.setdefault(group_key(dim, v, tag), {}).setdefault(tile_id, {
                "id": tile_id, "kind": "holding", "isin": h.isin, "name": names[(h.account, h.listing_symbol)],
                "symbols": set(), "accounts": set(), "eur": Decimal(0), "pnl": Decimal(0), "cost": Decimal(0),
            })
            tile["symbols"].add(h.listing_symbol)
            tile["accounts"].add(h.account)
            tile["eur"] += v.eur_value
            tile["pnl"] += v.local_pnl / v.fx_rate
            tile["cost"] += v.local_cost / v.fx_rate
        for c in valuation.cash:
            if c.eur_value is None:
                continue
            key = {"account": c.cash.account, "asset_class": "cash", "exposure_currency": c.cash.currency}[dim]
            tile_id = f"cash:{c.cash.account}:{c.cash.currency}"
            groups.setdefault(key, {})[tile_id] = {
                "id": tile_id, "kind": "cash", "isin": None, "name": f"Cash ({c.cash.currency}, {c.cash.account})",
                "symbols": set(), "accounts": {c.cash.account}, "eur": c.eur_value, "pnl": None, "cost": None,
            }
        out = []
        for key, tiles in groups.items():
            rendered = [{
                "id": t["id"], "kind": t["kind"], "isin": t["isin"], "name": t["name"],
                "symbols": sorted(t["symbols"]), "accounts": sorted(t["accounts"]),
                "eur_value": _s(t["eur"]), "weight": _s(_ratio(t["eur"], total)),
                "pnl_pct": _s(_pct(t["pnl"], t["cost"])) if t["pnl"] is not None else None,
            } for t in sorted(tiles.values(), key=lambda t: (-t["eur"], t["name"]))]
            group_total = sum((t["eur"] for t in tiles.values()), Decimal(0))
            out.append({"key": key, "eur_value": _s(group_total), "weight": _s(_ratio(group_total, total)), "tiles": rendered})
        result[dim] = sorted(out, key=lambda g: (-Decimal(g["eur_value"]), g["key"]))
    return result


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


def _net_worth(snap: Snapshot, valuation: Valuation, account_rows: dict[str, Account], tags: dict[str, Tags],
               emergency_target: Optional[Decimal] = None) -> Optional[dict]:
    """Brokerage value plus the archived hand-kept asset file; None when the snapshot has no such file."""
    book, problems = load_assets(_archive_dir(snap) / ASSETS_FILE)
    if book is None and not problems:
        return None
    accounts = []
    for name, totals in sorted(valuation.accounts.items()):
        base = account_rows[name].base_currency
        cash = [c.cash for c in valuation.cash if c.cash.account == name]
        local = _local_total(base, totals, cash)
        if local is not None:
            accounts.append((name, base, local, totals.eur_total))
        else:
            accounts.append((name, "EUR", totals.eur_total, totals.eur_total))
    market_currency = [
        (e["key"], Decimal(e["eur_value"])) for e in _exposure(valuation, tags, valuation.total_eur)["exposure_currency"]
    ]
    return networth.compute(book, problems, valuation.fx, accounts, valuation.total_eur, market_currency, snap.as_of,
                            emergency_target)


def _archive_dir(snap: Snapshot) -> Path:
    archive = Path(snap.raw_dir)
    if not archive.is_dir():  # the repo folder moved: the archive is still under the configured raw root
        archive = RAW_DIR / archive.name
    return archive


def _local_total(base: str, totals, cash: list[Cash]) -> Optional[Decimal]:
    """An account's value in its own currency; None when its holdings or cash mix currencies."""
    if set(totals.local_holdings) <= {base} and all(c.currency == base for c in cash):
        return money(sum(totals.local_holdings.values(), Decimal(0)) + sum((c.amount for c in cash), Decimal(0)))
    return None


NO_RETURNS_NOTE = (
    "No deposit history yet: add the history:transactions permission to the Trading 212 API key and drop the "
    "Zerodha ledger CSV into data/inbox/, then refresh."
)


def _contributions(session: Session, snap: Snapshot, account_rows: dict[str, Account],
                   plan: Optional[list[contributions.PlanMonth]]) -> Optional[dict]:
    """Trading 212 deposits by month against the plan (spec 2026-12-22-contributions); None without Trading 212 flows."""
    t212, zerodha = account_rows.get(store.T212_ACCOUNT), account_rows.get(store.ZERODHA_ACCOUNT)
    source = t212 and session.exec(select(CashFlowSource).where(
        CashFlowSource.snapshot_id == snap.id, CashFlowSource.account_id == t212.id)).first()
    if not source:
        return None

    def flows(account: Optional[Account]) -> list[Flow]:
        if account is None:
            return []
        rows = session.exec(select(CashFlow).where(CashFlow.snapshot_id == snap.id, CashFlow.account_id == account.id)
                            .order_by(CashFlow.on, CashFlow.id))
        return [Flow(f.on, f.direction, f.amount, f.currency, f.source) for f in rows]

    table = contributions.build(plan or [], flows(t212), flows(zerodha), source.archive_date)
    return {
        "plan_found": plan is not None,
        "plan_months": len(plan or []),
        "known_until": _iso(source.archive_date),
        "rows": [{
            "month": r.month, "planned_eur": _cents_s(r.planned), "planned_text": r.text, "status": r.status,
            "in_eur": _cents_s(r.in_eur), "out_eur": _cents_s(r.out_eur), "diff_eur": _cents_s(r.diff),
            "so_far": r.so_far, "zerodha_in_inr": _cents_s(r.zerodha_in_inr),
        } for r in table.rows],
        "planned_eur": _cents_s(table.planned_total),
        "net_eur": _cents_s(table.net_total),
        "diff_eur": _cents_s(table.diff_total),
        "notes": list(table.notes),
    }


def _returns(session: Session, snap: Snapshot, valuation: Valuation, account_rows: dict[str, Account]
             ) -> tuple[Optional[dict], Optional[str]]:
    """Net invested, value now and gain per account from the snapshot's stored cash flows."""
    sources = {s.account_id: s for s in session.exec(select(CashFlowSource).where(CashFlowSource.snapshot_id == snap.id))}
    if not sources:
        return None, NO_RETURNS_NOTE
    stored: dict[int, list[Flow]] = defaultdict(list)
    for f in session.exec(select(CashFlow).where(CashFlow.snapshot_id == snap.id).order_by(CashFlow.on, CashFlow.id)):
        stored[f.account_id].append(Flow(f.on, f.direction, f.amount, f.currency, f.source))
    unvalued = {v.holding.account for v in valuation.holdings if v.status != "ok"}
    inputs = []
    for name, totals in sorted(valuation.accounts.items()):
        account = account_rows[name]
        cash = [c.cash for c in valuation.cash if c.cash.account == name]
        source = sources.get(account.id)
        history = None if source is None else FlowHistory(
            account=name, currency=account.base_currency, flows=stored.get(account.id, []),
            archive_date=source.archive_date, complete=source.complete,
            notes=source.notes.splitlines() if source.notes else [],
        )
        # A EUR account's own-currency value is its EUR value, even when it holds USD or GBP listings.
        value_local = totals.eur_total if account.base_currency == "EUR" else _local_total(account.base_currency, totals, cash)
        inputs.append(returns.AccountInput(
            name=name, currency=account.base_currency, value_local=value_local,
            value_eur=totals.eur_total, value_partial=name in unvalued, history=history,
        ))
    ecb_file = _archive_dir(snap) / cashflow_inputs.ECB_HISTORY_FILE
    fx, fx_note = None, None
    if ecb_file.is_file():
        try:
            fx = parse_ecb_history(ecb_file.read_bytes())
        except (FxError, OSError, UnicodeDecodeError, csv.Error) as exc:
            fx_note = f"the saved ECB rate history could not be read ({exc}), so EUR figures that need it are missing"
    result = returns.compute(inputs, fx, as_of=snap.as_of)
    total = result.total if fx_note is None else replace(result.total, notes=[*result.total.notes, fx_note])
    return {
        "accounts": [{
            "name": a.name, "currency": a.currency,
            "net_invested": _cents_s(a.net_invested), "value_now": _cents_s(a.value_now), "gain": _cents_s(a.gain), "gain_pct": _s(a.gain_pct),
            "net_invested_eur": _cents_s(a.net_invested_eur), "value_now_eur": _cents_s(a.value_now_eur), "gain_eur": _cents_s(a.gain_eur),
            "gain_pct_eur": _s(a.gain_pct_eur), "partial": a.partial, "notes": list(a.notes), "xirr": _xirr_json(a.xirr),
            "split_eur": None if a.split is None else {
                "stock_eur": _cents_s(a.split.stock_eur), "stock_pct": _s(a.split.stock_pct),
                "currency_eur": _cents_s(a.split.currency_eur), "currency_pct": _s(a.split.currency_pct),
            },
            "history": None if a.history is None else {
                "first_on": _iso(a.history.first_on), "last_on": _iso(a.history.last_on),
                "complete": a.history.complete, "archive_date": _iso(a.history.archive_date),
                "notes": list(a.history.notes),
            },
        } for a in result.accounts],
        "total_eur": {
            "net_invested": _cents_s(total.net_invested), "value_now": _cents_s(total.value_now), "gain": _cents_s(total.gain),
            "gain_pct": _s(total.gain_pct), "partial": total.partial, "notes": list(total.notes),
            "xirr": _xirr_json(total.xirr),
        },
        "flows": [{
            "on": _iso(r.flow.on), "account": r.account, "direction": r.flow.direction, "amount": _cents_s(r.flow.amount),
            "currency": r.flow.currency, "amount_eur": _cents_s(r.amount_eur),
        } for r in result.flows],
        "caveat": returns.CAVEAT,
        "benchmarks": _benchmarks(session, snap, result.accounts),
    }, None


NOT_FETCHED = "not fetched (run make benchmark-backfill, or refresh)"


def _benchmarks(session: Session, snap: Snapshot, accounts: list[returns.AccountReturn]) -> dict:
    """Same money in an ETF, from the snapshot's archived benchmark prices."""
    archive = _archive_dir(snap)
    try:  # a hand-edited or damaged manifest only costs the fetch notes, never the dashboard
        fetch_notes = json.loads((archive / "manifest.json").read_text()).get("benchmark_notes", [])
        fetch_notes = [n for n in fetch_notes if isinstance(n, str)]
    except (OSError, ValueError, AttributeError):
        fetch_notes = []
    prices, missing = {}, {}
    for b in benchmark.BENCHMARKS:
        path = archive / "benchmarks" / b.filename
        if not path.is_file():
            named = [n.removeprefix("ETF comparison: ") for n in fetch_notes if b.name in n]
            missing[b.key] = named[0] if named else NOT_FETCHED
            continue
        try:
            prices[b.key] = benchmark.parse_prices(path.read_bytes())
        except (OSError, ValueError):
            missing[b.key] = "price file unreadable"
    inr = session.exec(select(FxRate).where(FxRate.date == snap.fx_date, FxRate.quote == "INR")).first()
    value_dates = {}  # the date each account's value refers to; a carried-forward account keeps its own
    if snap.t212_fetched_at is not None:
        value_dates["Trading 212"] = snap.t212_fetched_at.date()
    if snap.zerodha_as_of is not None:
        value_dates["Zerodha"] = snap.zerodha_as_of
    result = comparison.compare(accounts, prices, missing, snap.as_of, inr.rate if inr else None, value_dates=value_dates)
    return {
        "accounts": [{
            "account": c.account, "key": c.key, "name": c.name, "symbol": c.symbol, "currency": c.currency,
            "value_now": _cents_s(c.value_now), "etf_value": _cents_s(c.etf_value), "difference": _cents_s(c.difference),
            "difference_pct": _s(c.difference_pct), "price_date": _iso(c.price_date), "partial": c.partial,
            "note": c.note, "caution": c.caution,
        } for c in result.accounts],
        "total_eur": [{
            "keys": list(t.keys), "name": t.name, "value_now": _cents_s(t.value_now), "etf_value": _cents_s(t.etf_value),
            "difference": _cents_s(t.difference), "difference_pct": _s(t.difference_pct), "partial": t.partial,
            "note": t.note,
        } for t in result.totals],
        "caveat": result.caveat,
    }


def _xirr_json(x: returns.Xirr) -> dict:
    return {"status": x.status, "pct": _s(x.pct), "pct_eur": _s(x.pct_eur), "since": _iso(x.since), "note": x.note,
            "caution": x.caution}


def _cents_s(value: Optional[Decimal]) -> Optional[str]:
    return None if value is None else _s(money(value))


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
            "opened_at": p.opened_at, "long_term_quantity": p.long_term_quantity,
            "broker_value": p.broker_value, "broker_cost": p.broker_cost, "broker_fx_impact": p.broker_fx_impact,
            "account_currency": accounts[p.account_id].base_currency,
        }
    for c in session.exec(select(CashBalance).where(CashBalance.snapshot_id == snap.id).order_by(CashBalance.id)):
        cash.append(Cash(accounts[c.account_id].name, c.currency, c.amount))
    return value_portfolio(holdings, cash, fx), meta, {a.name: a for a in accounts.values()}


def _pct(part: Optional[Decimal], whole: Decimal) -> Optional[Decimal]:
    if part is None or not whole:
        return None
    return (part / whole * 100).quantize(Decimal("0.01"))


_s = to_str
_ratio = ratio


def _iso(value) -> Optional[str]:
    return None if value is None else value.isoformat()
