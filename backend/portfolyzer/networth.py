"""Net worth: brokerage value plus the hand-kept assets, minus liabilities (pure; no DB, no I/O).

Money is Decimal; each EUR value is rounded to cents per row and totals are sums of rounded rows.
An entry that is rejected or has no ECB rate is listed in `unvalued` and never counted: missing is not zero.
Weights are shares of gross assets (market plus valued outside assets); liabilities are only subtracted in the total.
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Optional

from portfolyzer.assets import AssetBook, Entry, is_entry_problem
from portfolyzer.fx import FxRates
from portfolyzer.numbers import ratio, to_str
from portfolyzer.valuation import money

KIND_ORDER = ("market", "cash", "deposit", "immovable", "other")
STALE_DAYS = {"cash": 90, "deposit": 90, "immovable": 365, "other": 365, None: 90}  # None: liabilities


def _eur(entry: Entry, fx: FxRates) -> Optional[Decimal]:
    rate = fx.rate(entry.currency)
    return None if not rate else money(entry.value / rate)


def _stale(entry: Entry, snapshot_date: date) -> bool:
    return (snapshot_date - entry.as_of).days > STALE_DAYS[entry.kind]


def _iso(value) -> Optional[str]:
    return None if value is None else value.isoformat()


def compute(book: Optional[AssetBook], problems: list[str], fx: FxRates,
            accounts: list[tuple[str, str, Decimal, Decimal]], market_eur: Decimal,
            by_currency_market: list[tuple[str, Decimal]], snapshot_date: date,
            emergency_target: Optional[Decimal] = None) -> Optional[dict]:
    """accounts: (name, currency, local value, EUR value). Returns None when there is no asset file at all.
    emergency_target: the plan's emergency fund in EUR, compared with the assets marked `emergency: true`."""
    if book is None and not problems:
        return None
    unvalued = [{"name": r.name or "(unnamed)", "reason": f"invalid entry: {r.message}"}
                for r in (book.rejected if book else [])]
    # A broken file or section (invalid YAML, a misspelled `liabilites:`) may have dropped entries we never saw.
    unvalued += [{"name": problem.split(" ", 1)[0].rstrip(":"), "reason": problem}
                 for problem in problems if not is_entry_problem(problem)]

    rows = [{"name": name, "kind": "market", "region": None, "currency": ccy, "value_local": local,
             "value_eur": eur, "as_of": None, "stale": False, "rate": None, "maturity": None, "note": None}
            for name, ccy, local, eur in accounts]
    for entry in (book.assets if book else []):
        eur = _eur(entry, fx)
        if eur is None:
            unvalued.append({"name": entry.name, "reason": f"no ECB rate for {entry.currency}"})
            continue
        rows.append({"name": entry.name, "kind": entry.kind, "region": entry.region, "currency": entry.currency,
                     "value_local": entry.value, "value_eur": eur, "as_of": _iso(entry.as_of),
                     "stale": _stale(entry, snapshot_date), "rate": entry.rate, "maturity": _iso(entry.maturity),
                     "note": entry.note})

    liabilities = []
    for entry in (book.liabilities if book else []):
        eur = _eur(entry, fx)
        if eur is None:
            unvalued.append({"name": entry.name, "reason": f"no ECB rate for {entry.currency}"})
            continue
        liabilities.append({"name": entry.name, "currency": entry.currency, "value_local": entry.value,
                            "value_eur": eur, "as_of": _iso(entry.as_of), "stale": _stale(entry, snapshot_date),
                            "rate": entry.rate, "secured_by": entry.secured_by, "note": entry.note})

    market_eur = money(market_eur)
    outside = money(sum((r["value_eur"] for r in rows if r["kind"] != "market"), Decimal(0)))
    liabilities_eur = money(sum((x["value_eur"] for x in liabilities), Decimal(0)))
    gross = market_eur + outside

    kinds: dict[str, Decimal] = defaultdict(Decimal)
    kinds["market"] += market_eur
    currencies: dict[str, Decimal] = defaultdict(Decimal)
    for key, value in by_currency_market:
        currencies[key] += value
    for r in rows:
        if r["kind"] != "market":
            kinds[r["kind"]] += r["value_eur"]
            currencies[r["currency"]] += r["value_eur"]
    liability_currencies: dict[str, Decimal] = defaultdict(Decimal)
    for x in liabilities:
        liability_currencies[x["currency"]] += x["value_eur"]

    def groups(values: dict, order) -> list[dict]:
        return [{"key": k, "eur_value": to_str(money(values[k])), "weight": to_str(ratio(values[k], gross))}
                for k in order if values[k]]

    for r in rows:
        r["weight"] = to_str(ratio(r["value_eur"], gross))
        for key in ("value_local", "value_eur", "rate"):
            r[key] = to_str(r[key])
    for x in liabilities:
        for key in ("value_local", "value_eur", "rate"):
            x[key] = to_str(x[key])

    return {
        "total_eur": to_str(gross - liabilities_eur),
        "gross_eur": to_str(gross),
        "market_eur": to_str(market_eur),
        "outside_eur": to_str(outside),
        "liabilities_eur": to_str(liabilities_eur),
        "partial": bool(unvalued),
        "unvalued_count": len(unvalued),
        "rows": rows,
        "liabilities": liabilities,
        "by_kind": groups(kinds, [k for k in KIND_ORDER if k in kinds]),
        "by_currency": groups(currencies, sorted(currencies, key=lambda k: (-currencies[k], k))),
        "liabilities_by_currency": [
            {"key": k, "eur_value": to_str(liability_currencies[k])}
            for k in sorted(liability_currencies, key=lambda k: (-liability_currencies[k], k))
        ],
        "unvalued": unvalued,
        "problems": list(problems),
        "emergency": _emergency(book, fx, emergency_target, snapshot_date),
    }


def _emergency(book: Optional[AssetBook], fx: FxRates, target: Optional[Decimal], snapshot_date: date) -> Optional[dict]:
    """The assets marked `emergency: true` against the target (spec 2026-12-22-emergency-fund); None when there is
    neither a target nor a marked asset. A marked asset with no ECB rate is not counted and makes it partial."""
    marked = [e for e in (book.assets if book else []) if e.emergency]
    if target is None and not marked:
        return None
    counted, partial = [], False
    for entry in marked:
        eur = _eur(entry, fx)
        if eur is None:
            partial = True
            continue
        counted.append((entry, eur))
    held = money(sum((eur for _, eur in counted), Decimal(0)))
    if not marked:
        status = "nothing_marked"
    elif target is None:
        status = "no_target"
    else:
        status = "covered" if held >= money(target) else "short"
    stale = [_stale(entry, snapshot_date) for entry, _ in counted]
    return {
        "status": status,
        "target_eur": to_str(money(target)) if target is not None else None,
        "held_eur": to_str(held),
        "gap_eur": to_str(money(target) - held) if status == "short" else None,  # the shown target minus held: at least 0.01
        "partial": partial,
        "stale": any(stale),
        "assets": [{"name": e.name, "currency": e.currency, "value_local": to_str(e.value), "value_eur": to_str(eur),
                    "as_of": _iso(e.as_of), "stale": s} for (e, eur), s in zip(counted, stale)],
    }
