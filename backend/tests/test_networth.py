"""M16: pure net-worth computation."""

from datetime import date, timedelta
from decimal import Decimal as D

from portfolyzer.assets import AssetBook, Entry, Rejected
from portfolyzer.fx import FxRates
from portfolyzer.networth import compute

TODAY = date(2026, 12, 10)
FX = FxRates(date=TODAY, rates={"INR": D("100")})


def asset(name, kind="cash", currency="EUR", value="50", days=0, **extra):
    return Entry(name, kind, None, currency, D(value), TODAY - timedelta(days=days), **extra)


def liability(name="Loan", currency="INR", value="5000", days=0):
    return Entry(name, None, None, currency, D(value), TODAY - timedelta(days=days))


def run(book, accounts=(("Broker", "EUR", D("100"), D("100")),), market="100", problems=(), buckets=(("USD", D("100")),)):
    return compute(book, list(problems), FX, list(accounts), D(market), list(buckets), TODAY)


def test_totals_and_rows():
    book = AssetBook([asset("Savings"), asset("FD", "deposit", "INR", "10000")], [liability()], [])
    nw = run(book)

    assert (nw["gross_eur"], nw["liabilities_eur"], nw["total_eur"]) == ("250.00", "50.00", "200.00")
    assert (nw["market_eur"], nw["outside_eur"]) == ("100.00", "150.00")
    assert [r["weight"] for r in nw["rows"]] == ["0.400000", "0.200000", "0.400000"]
    assert [r["kind"] for r in nw["rows"]] == ["market", "cash", "deposit"]
    assert [k["key"] for k in nw["by_kind"]] == ["market", "cash", "deposit"]
    assert [(c["key"], c["eur_value"]) for c in nw["by_currency"]] == [("INR", "100.00"), ("USD", "100.00"), ("EUR", "50.00")]
    assert nw["liabilities_by_currency"] == [{"key": "INR", "eur_value": "50.00"}]
    assert nw["rows"][2]["value_local"] == "10000" and nw["rows"][2]["value_eur"] == "100.00"
    assert nw["partial"] is False and nw["unvalued_count"] == 0


def test_missing_rate_and_rejected_are_listed_not_counted():
    book = AssetBook([asset("Yen", currency="JPY", value="9000")], [], [Rejected("Typo", "value 'x': not a number", None)])
    nw = run(book)

    assert nw["gross_eur"] == "100.00"
    assert nw["unvalued_count"] == 2 and nw["partial"] is True
    assert {"name": "Yen", "reason": "no ECB rate for JPY"} in nw["unvalued"]
    assert {"name": "Typo", "reason": "invalid entry: value 'x': not a number"} in nw["unvalued"]
    assert [r["name"] for r in nw["rows"]] == ["Broker"]


def test_liability_bigger_than_assets():
    nw = run(AssetBook([], [liability(value="50000")], []))

    assert nw["total_eur"] == "-400.00"
    assert sum(D(k["weight"]) for k in nw["by_kind"]) == 1


def test_zero_gross_has_null_weights():
    nw = run(AssetBook([], [liability()], []), accounts=(), market="0", buckets=())

    assert nw["gross_eur"] == "0.00"
    assert nw["total_eur"] == "-50.00"
    assert nw["rows"] == [] and nw["by_kind"] == []


def test_zero_gross_with_a_zero_row_has_null_weight():
    nw = run(AssetBook([], [], []), accounts=(("Broker", "EUR", D("0"), D("0")),), market="0", buckets=())

    assert nw["rows"][0]["weight"] is None


def test_stale_thresholds():
    book = AssetBook([
        asset("c91", days=91), asset("c90", days=90),
        asset("i366", "immovable", days=366), asset("i365", "immovable", days=365),
    ], [liability(days=91)], [])
    nw = run(book)

    assert [r["stale"] for r in nw["rows"]] == [False, True, False, True, False]
    assert nw["liabilities"][0]["stale"] is True


def test_no_book_no_problems_is_none():
    assert run(None) is None


def test_problems_without_book():
    nw = run(None, problems=["assets.yaml is not valid YAML: x"])

    assert nw["problems"] == ["assets.yaml is not valid YAML: x"]
    assert [r["name"] for r in nw["rows"]] == ["Broker"]
    assert nw["partial"] is False and nw["total_eur"] == "100.00"
