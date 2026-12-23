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
    assert nw["partial"] is True and nw["unvalued_count"] == 1 and nw["total_eur"] == "100.00"
    assert nw["unvalued"][0]["reason"] == "assets.yaml is not valid YAML: x"


def test_misspelled_section_makes_net_worth_partial():
    from portfolyzer.assets import parse_assets
    book, problems = parse_assets(
        "assets:\n  - {name: A, kind: cash, currency: EUR, value: 5, as_of: 2026-12-10}\n"
        "liabilites:\n  - {name: Loan, currency: EUR, value: 9, as_of: 2026-12-10}\n")
    nw = run(book, problems=problems)

    assert nw["partial"] is True and nw["unvalued_count"] == 1 and nw["problems"] == problems
    assert nw["unvalued"][0]["name"] == "assets.yaml" and "liabilites" in nw["unvalued"][0]["reason"]


def test_assets_as_a_mapping_makes_net_worth_partial():
    from portfolyzer.assets import parse_assets
    book, problems = parse_assets("assets:\n  name: A\n")
    nw = run(book, problems=problems)

    assert nw["partial"] is True and nw["unvalued_count"] == 1 and len(nw["problems"]) == 1


def test_entry_problems_are_not_counted_twice():
    from portfolyzer.assets import parse_assets
    book, problems = parse_assets("assets:\n  - {name: A, kind: nonsense, currency: EUR, value: 5, as_of: 2026-12-10}\n")
    nw = run(book, problems=problems)

    assert nw["unvalued_count"] == 1 and len(nw["problems"]) == 1


def emergency(book, target, problems=()):
    return compute(book, list(problems), FX, [("Broker", "EUR", D("100"), D("100"))], D("100"), [], TODAY,
                   emergency_target=target)["emergency"]


MARKED = [asset("Rainy day", value="3000", emergency=True), asset("Rupee buffer", currency="INR", value="80000", emergency=True),
          asset("Holiday", value="999")]


def test_emergency_short_and_covered():
    e = emergency(AssetBook(MARKED, [], []), D(4000))
    assert (e["status"], e["target_eur"], e["held_eur"], e["gap_eur"]) == ("short", "4000.00", "3800.00", "200.00")
    assert [a["name"] for a in e["assets"]] == ["Rainy day", "Rupee buffer"]  # the unmarked asset is not counted
    assert e["assets"][1]["value_eur"] == "800.00" and e["partial"] is False and e["stale"] is False
    e = emergency(AssetBook(MARKED, [], []), D(3000))
    assert (e["status"], e["gap_eur"]) == ("covered", None)


def test_emergency_without_target_or_marks():
    assert emergency(AssetBook(MARKED, [], []), None)["status"] == "no_target"
    e = emergency(AssetBook([asset("Holiday")], [], []), D(1000))
    assert (e["status"], e["held_eur"], e["assets"]) == ("nothing_marked", "0.00", [])
    assert emergency(AssetBook([asset("Holiday")], [], []), None) is None
    broken = emergency(None, D(1000), ["assets.yaml is not valid YAML (parse error)"])
    assert broken["status"] == "nothing_marked"  # a broken file with a target: still says so


def test_emergency_missing_rate_and_stale():
    book = AssetBook([asset("Rainy day", value="3000", emergency=True, days=120),
                      asset("Yen", currency="JPY", value="9000", emergency=True)], [], [])
    e = emergency(book, D(2000))
    assert (e["status"], e["held_eur"], e["partial"], e["stale"]) == ("covered", "3000.00", True, True)
    assert [(a["name"], a["stale"]) for a in e["assets"]] == [("Rainy day", True)]


def test_emergency_sub_cent_short_counts_as_covered():
    e = emergency(AssetBook(MARKED, [], []), D("3800.004"))
    assert (e["status"], e["target_eur"], e["gap_eur"]) == ("covered", "3800.00", None)


def test_emergency_gap_is_the_shown_target_minus_held():
    e = emergency(AssetBook([asset("Rainy day", value="3800.01", emergency=True)], [], []), D("3800.015"))
    assert (e["status"], e["target_eur"], e["gap_eur"]) == ("short", "3800.02", "0.01")
