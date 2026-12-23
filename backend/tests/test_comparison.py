from datetime import date
from decimal import Decimal as D

from portfolyzer import returns
from portfolyzer.cashflows import Flow, FlowHistory
from portfolyzer.comparison import BORROW_NOTE, CAVEAT, NOISE_NOTE, compare
from portfolyzer.returns import AccountInput

T212, ZER = "Trading 212", "Zerodha"
AS_OF = date(2026, 1, 5)


def flow(on, direction, amount, currency="EUR"):
    return Flow(on=on, direction=direction, amount=D(amount), currency=currency, source="test")


def account(name, currency, flows, value, value_eur=None, history=True, complete=True, as_of=AS_OF):
    acc = AccountInput(
        name=name, currency=currency, value_local=D(value), value_eur=D(value_eur or value), value_partial=False,
        history=FlowHistory(account=name, currency=currency, flows=flows, archive_date=as_of, complete=complete,
                            notes=[]) if history else None,
    )
    return returns.compute([acc], None, as_of=as_of).accounts[0]


def prices(*points):
    return [(d, D(str(p))) for d, p in points]


EUR_PRICES = prices((date(2025, 1, 2), 100), (date(2025, 6, 2), 110), (date(2026, 1, 2), 110))
ALL = {"world": EUR_PRICES, "sp500": EUR_PRICES, "nifty50": prices((date(2025, 1, 2), 100), (date(2026, 1, 2), 90))}


def row(result, key):
    return next(c for c in result.accounts if c.key == key)


def test_single_deposit_replay():
    a = account(T212, "EUR", [flow(date(2025, 1, 2), "in", "1000")], "1050")
    c = row(compare([a], ALL, {}, AS_OF, None), "world")
    assert (c.etf_value, c.difference, c.difference_pct, c.price_date) == (
        D("1100.00"), D("-50.00"), D("-4.55"), date(2026, 1, 2))
    assert c.note is None and c.caution is None and c.value_now == D("1050")


def test_weekend_flow_uses_previous_close():
    # 2025-06-07 is a Saturday: buys at the 2025-06-02 price of 110
    a = account(T212, "EUR", [flow(date(2025, 1, 2), "in", "1000"), flow(date(2025, 6, 7), "in", "1100")], "2000")
    assert row(compare([a], ALL, {}, AS_OF, None), "world").etf_value == D("2200.00")


def test_withdrawal_sells_units():
    p = {**ALL, "world": prices((date(2025, 1, 2), 100), (date(2025, 6, 2), 110), (date(2026, 1, 2), 120))}
    a = account(T212, "EUR", [flow(date(2025, 1, 2), "in", "1000"), flow(date(2025, 6, 2), "out", "550")], "600")
    assert row(compare([a], p, {}, AS_OF, None), "world").etf_value == D("600.00")


def test_withdrawal_beyond_holding_notes_borrowing():
    p = {**ALL, "world": prices((date(2025, 1, 2), 100))}
    a = account(T212, "EUR", [flow(date(2025, 1, 2), "in", "100"), flow(date(2025, 1, 3), "out", "300")], "10")
    c = row(compare([a], p, {}, AS_OF, None), "world")
    assert c.etf_value == D("-200.00") and c.note == BORROW_NOTE and c.difference_pct is None


def test_flow_before_first_price_is_not_available():
    a = account(T212, "EUR", [flow(date(2024, 12, 30), "in", "1000")], "1050")
    c = row(compare([a], ALL, {}, AS_OF, None), "world")
    assert c.etf_value is None and c.difference is None
    assert c.note == "no EUNL.DE price on or before 2024-12-30"


def test_missing_benchmark_uses_reason():
    a = account(T212, "EUR", [flow(date(2025, 1, 2), "in", "1000")], "1050")
    p = {k: v for k, v in ALL.items() if k != "sp500"}
    c = row(compare([a], p, {"sp500": "not fetched (run make benchmark-backfill, or refresh)"}, AS_OF, None), "sp500")
    assert c.etf_value is None and "benchmark-backfill" in c.note


def test_currency_mismatch_is_not_available():
    a = account(T212, "EUR", [flow(date(2025, 1, 2), "in", "1000", "USD")], "1050")
    c = row(compare([a], ALL, {}, AS_OF, None), "world")
    assert c.etf_value is None and c.note == "deposits not in EUR"


def test_no_history_and_no_flows():
    none = account(T212, "EUR", [], "1050", history=False)
    empty = account(T212, "EUR", [], "1050")
    assert row(compare([none], ALL, {}, AS_OF, None), "world").note == "no cash-flow data"
    assert row(compare([empty], ALL, {}, AS_OF, None), "world").note == "no deposits recorded"


def test_under_a_year_gets_noise_caution():
    a = account(T212, "EUR", [flow(date(2025, 1, 6), "in", "1000")], "1050")  # 364 days before AS_OF
    assert row(compare([a], ALL, {}, AS_OF, None), "world").caution == NOISE_NOTE


def test_a_year_has_no_caution():
    a = account(T212, "EUR", [flow(date(2025, 1, 5), "in", "1000")], "1050")  # 365 days
    assert row(compare([a], ALL, {}, AS_OF, None), "world").caution is None


def test_partial_follows_account():
    a = account(T212, "EUR", [flow(date(2025, 1, 2), "in", "1000")], "1050", complete=False)
    assert row(compare([a], ALL, {}, AS_OF, None), "world").partial is True


def test_trading212_gets_two_comparisons_zerodha_one():
    t = account(T212, "EUR", [flow(date(2025, 1, 2), "in", "1000")], "1050")
    z = account(ZER, "INR", [flow(date(2025, 1, 2), "in", "9000", "INR")], "8000", value_eur="80")
    result = compare([t, z], ALL, {}, AS_OF, D("90"))
    assert [(c.account, c.key) for c in result.accounts] == [(T212, "world"), (T212, "sp500"), (ZER, "nifty50")]
    assert result.caveat == CAVEAT


def test_total_world_plus_nifty_converts_inr_at_snapshot_rate():
    t = account(T212, "EUR", [flow(date(2025, 1, 2), "in", "1000")], "1050")
    z = account(ZER, "INR", [flow(date(2025, 1, 2), "in", "10000", "INR")], "8000", value_eur="80")
    result = compare([t, z], ALL, {}, AS_OF, D("90"))
    total = result.totals[0]
    assert total.keys == ("world", "nifty50") and total.name == "World ETF + Nifty 50 ETF"
    # T212 ETF 1100 EUR + Zerodha ETF 9000 INR (100 units at 90) / 90 = 100 EUR
    assert (total.etf_value, total.value_now, total.difference) == (D("1200.00"), D("1130"), D("-70.00"))
    assert total.note is None and len(result.totals) == 2


def test_total_not_available_when_a_part_is():
    t = account(T212, "EUR", [flow(date(2025, 1, 2), "in", "1000")], "1050")
    z = account(ZER, "INR", [flow(date(2025, 1, 2), "in", "9000", "INR")], "8000", value_eur="80")
    p = {k: v for k, v in ALL.items() if k != "nifty50"}
    total = compare([t, z], p, {"nifty50": "Yahoo down"}, AS_OF, D("90")).totals[0]
    assert total.etf_value is None and total.difference is None
    assert total.note == "Zerodha (NIFTYBEES.NS): Yahoo down"


def test_each_account_is_priced_at_its_own_value_date():
    # Zerodha's value is from a statement of 2025-06-02; the ETF must be priced then, not on the snapshot date
    z = account(ZER, "INR", [flow(date(2025, 1, 2), "in", "10000", "INR")], "8000", value_eur="80")
    p = {**ALL, "nifty50": prices((date(2025, 1, 2), 100), (date(2025, 6, 2), 80), (date(2026, 1, 2), 120))}
    c = row(compare([z], p, {}, AS_OF, D("90"), value_dates={ZER: date(2025, 6, 2)}), "nifty50")
    assert (c.etf_value, c.price_date) == (D("8000.00"), date(2025, 6, 2))
    assert c.difference == D("0.00")


def test_same_day_deposit_counts_before_a_withdrawal():
    p = {**ALL, "world": prices((date(2025, 1, 2), 100))}
    a = account(T212, "EUR", [flow(date(2025, 1, 2), "in", "100"), flow(date(2025, 1, 3), "out", "150"),
                              flow(date(2025, 1, 3), "in", "100")], "50")
    c = row(compare([a], p, {}, AS_OF, None), "world")
    assert c.etf_value == D("50.00") and c.note is None  # never borrowed: the day's deposit covers the withdrawal


def test_total_without_an_account_names_the_etf():
    t = account(T212, "EUR", [flow(date(2025, 1, 2), "in", "1000")], "1050")
    total = compare([t], ALL, {}, AS_OF, None).totals[0]
    assert total.note == "no account to compare with the Nifty 50 ETF (Nippon India Nifty BeES, NSE)"
