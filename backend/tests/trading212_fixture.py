"""Synthetic Trading 212 API responses (made-up tickers, ISINs and amounts).

Shapes mirror a real response from 2026-12-02: account summary with cash parts
and investment totals; positions with `instrument` and `walletImpact`, prices
in instrument currency, wallet values in the account currency (EUR), and the
summary totals reduced by T212's ~0.15% FX fee on non-EUR positions.
"""

import json
from decimal import ROUND_HALF_UP, Decimal

FX_FEE = Decimal("0.0015")


def position(ticker, isin, currency, qty, avg, price, *, fx_rate="1", fx_impact=None, name=None, **overrides):
    """fx_rate: units of instrument currency per 1 EUR (1 for EUR listings).
    For GBX listings pass the GBP rate × 100."""
    q, a, p, r = (Decimal(x) for x in (qty, avg, price, fx_rate))
    value, cost = _cent(q * p / r), _cent(q * a / r)
    item = {
        "instrument": {"ticker": ticker, "name": name or f"{ticker} Corp", "isin": isin, "currency": currency},
        "createdAt": "2026-11-02T09:00:00.000+02:00",
        "quantity": q,
        "quantityAvailableForTrading": q,
        "quantityInPies": 0,
        "currentPrice": p,
        "averagePricePaid": a,
        "walletImpact": {
            "currency": "EUR",
            "totalCost": cost,
            "currentValue": value,
            "unrealizedProfitLoss": value - cost,
            "fxImpact": fx_impact if currency != "EUR" else None,
        },
    }
    for key, val in overrides.items():
        _set(item, key, val)
    return item


def default_positions():
    return [
        position("ACME_US_EQ", "US0000TEST01", "USD", "2.5", "100.12345678", "110.5", fx_rate="1.08", fx_impact=Decimal("-0.42")),
        position("ACMEd_EQ", "US0000TEST01", "EUR", "1.25", "95.5", "101.2"),  # same ISIN, second listing
        position("WRLDa_EQ", "IE00TEST0027", "EUR", "31.41592653", "18.2734", "19.105"),
        position("BRITl_EQ", "GB00TEST0035", "GBX", "10", "250.5", "260", fx_rate="86.0", fx_impact=Decimal("0.10")),
    ]


def summary_for(positions, *, cash=("2500", "0", "0"), fee=FX_FEE):
    value = sum(p["walletImpact"]["currentValue"] for p in positions)
    cost = sum(p["walletImpact"]["totalCost"] for p in positions)
    foreign = [p for p in positions if p["instrument"]["currency"] != "EUR"]
    value -= sum(_cent(p["walletImpact"]["currentValue"] * fee) for p in foreign)
    cost -= sum(_cent(p["walletImpact"]["totalCost"] * fee) for p in foreign)
    available, reserved, in_pies = (Decimal(c) for c in cash)
    return {
        "id": 12345678,
        "currency": "EUR",
        "totalValue": value + available + reserved + in_pies,
        "cash": {"availableToTrade": available, "reservedForOrders": reserved, "inPies": in_pies},
        "investments": {
            "currentValue": value,
            "totalCost": cost,
            "realizedProfitLoss": 0,
            "unrealizedProfitLoss": value - cost,
        },
    }


def raw(positions=None, summary=None) -> dict[str, bytes]:
    positions = default_positions() if positions is None else positions
    summary = summary_for(positions) if summary is None else summary
    return {"account_summary": _dump(summary), "positions": _dump(positions)}


def _dump(obj) -> bytes:
    """JSON with Decimals written as exact bare numbers, as the API sends them."""
    return _json(obj).encode()


def _json(obj) -> str:
    if isinstance(obj, Decimal):
        return format(obj, "f")
    if isinstance(obj, dict):
        return "{" + ", ".join(f"{json.dumps(k)}: {_json(v)}" for k, v in obj.items()) + "}"
    if isinstance(obj, list):
        return "[" + ", ".join(_json(v) for v in obj) + "]"
    return json.dumps(obj)


def _set(obj, dotted, value):
    *path, last = dotted.split(".")
    for part in path:
        obj = obj[part]
    obj[last] = value


def _cent(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
