from datetime import date
from decimal import Decimal

import pytest

from portfolyzer.cashflows import Flow
from portfolyzer.sources.zerodha_ledger import LedgerError, join_ledgers, parse_ledger
from tests.zerodha_ledger_fixture import charge, ledger_csv, payment, receipt, settlement

TODAY = date(2026, 12, 21)
D = date


def parse(rows, name="a.csv", **kw):
    return parse_ledger(ledger_csv(rows, **kw), name, today=TODAY)


def basic_rows():
    return [
        receipt("2026-03-02", "1000.00", "1000.00"),
        settlement("2026-03-05", "600.00", "400.00"),
        payment("2026-03-10", "200.00", "200.00"),
    ]


def test_receipts_and_payments_are_flows():
    joined = join_ledgers([parse(basic_rows())])
    assert joined.flows_until(D(2026, 12, 1)) == [
        Flow(D(2026, 3, 2), "in", Decimal("1000.00"), "INR", "zerodha_ledger"),
        Flow(D(2026, 3, 10), "out", Decimal("200.00"), "INR", "zerodha_ledger"),
    ]
    assert joined.flows_until(D(2026, 3, 5)) == [joined.flows_until(D(2026, 12, 1))[0]]


def test_balance_mismatch_rejected():
    with pytest.raises(LedgerError) as e:
        parse(basic_rows(), closing="999.00")
    assert any("closing balance" in p for p in e.value.problems)


def test_broken_running_balance_rejected():
    rows = basic_rows()
    rows[1] = settlement("2026-03-05", "600.00", "450.00")
    with pytest.raises(LedgerError) as e:
        parse(rows)
    assert any("2026-03-05" in p for p in e.value.problems)


def test_missing_column_rejected():
    body = ledger_csv(basic_rows()).replace(b"cost_center,", b"")
    with pytest.raises(LedgerError) as e:
        parse_ledger(body, "a.csv", today=TODAY)
    assert any("cost_center" in p for p in e.value.problems)


def test_future_date_rejected():
    with pytest.raises(LedgerError) as e:
        parse([receipt("2026-12-22", "10.00", "10.00")])
    assert any("future" in p for p in e.value.problems)


def test_bom_and_crlf_parse_identically():
    assert parse(basic_rows()) == parse(basic_rows(), bom=True, crlf=True)


def test_nonzero_opening_marks_partial_note():
    rows = [receipt("2026-03-02", "100.00", "600.00")]
    joined = join_ledgers([parse(rows, opening="500.00")])
    assert any("starts on 2026-03-02 with money already in the account" in n for n in joined.notes)
    assert not join_ledgers([parse(basic_rows())]).notes


def test_unknown_voucher_type_is_a_note():
    rows = [("2026-03-02", "Mystery Entry", "x", "0", "5.00", "5.00")]
    joined = join_ledgers([parse(rows)])
    assert any("Mystery Entry" in n for n in joined.notes)
    assert joined.flows_until(D(2026, 12, 1)) == []


def test_join_overlap_counted_once():
    rows = [
        receipt("2026-03-02", "1000.00", "1000.00"),
        payment("2026-03-10", "200.00", "800.00"),
        receipt("2026-04-02", "300.00", "1100.00", ref="REF0000000003"),
        payment("2026-04-10", "100.00", "1000.00", ref="REF0000000004"),
    ]
    first = parse(rows[:3], name="a.csv")
    second = parse(rows[1:], name="b.csv", opening="1000.00")
    joined = join_ledgers([second, first])
    flows = joined.flows_until(D(2026, 12, 1))
    assert [(f.on, f.direction, f.amount) for f in flows] == [
        (D(2026, 3, 2), "in", Decimal("1000.00")),
        (D(2026, 3, 10), "out", Decimal("200.00")),
        (D(2026, 4, 2), "in", Decimal("300.00")),
        (D(2026, 4, 10), "out", Decimal("100.00")),
    ]


def test_join_gap_rejected():
    first = parse([receipt("2026-03-02", "1000.00", "1000.00")], name="a.csv")
    second = parse([payment("2026-05-10", "200.00", "300.00")], name="b.csv", opening="500.00")
    with pytest.raises(LedgerError) as e:
        join_ledgers([first, second])
    assert "gap" in e.value.problems[0]


def test_balance_at():
    joined = join_ledgers([parse([
        receipt("2026-03-02", "1000.00", "1000.00"),
        payment("2026-03-10", "200.00", "800.00"),
        payment("2026-03-10", "100.00", "700.00", ref="REF0000000005"),
    ], opening="0.00")])
    assert joined.balance_at(D(2026, 3, 1)) == Decimal("0.00")
    assert joined.balance_at(D(2026, 3, 2)) == Decimal("1000.00")
    assert joined.balance_at(D(2026, 3, 5)) == Decimal("1000.00")
    assert joined.balance_at(D(2026, 3, 10)) == Decimal("700.00")
    assert (joined.first_on, joined.last_on) == (D(2026, 3, 2), D(2026, 3, 10))


def test_empty_ledger_does_not_take_over_opening():
    real = parse(basic_rows(), name="b.csv")
    empty = parse([], name="a.csv", opening="1000.00")
    joined = join_ledgers([empty, real])
    assert joined.opening == Decimal("0.00")
    assert joined.flows_until(D(2026, 12, 1)) == join_ledgers([real]).flows_until(D(2026, 12, 1))


def test_all_empty_ledgers_must_agree():
    a, b = parse([], name="a.csv", opening="500.00"), parse([], name="b.csv", opening="500.00")
    joined = join_ledgers([a, b])
    assert joined.opening == Decimal("500.00") and joined.flows_until(D(2026, 12, 1)) == []
    with pytest.raises(LedgerError) as e:
        join_ledgers([a, parse([], name="c.csv", opening="700.00")])
    assert "disagree" in e.value.problems[0]


def test_unbalanced_quote_past_field_limit_is_a_ledger_error():
    body = ("particulars,posting_date,cost_center,voucher_type,debit,credit,net_balance\n\"" + "x" * 140_000).encode()
    with pytest.raises(LedgerError) as e:
        parse_ledger(body, "a.csv", today=TODAY)
    assert e.value.problems == ["a.csv: not a readable CSV (csv.Error)"]


def test_reversed_receipt_is_money_out_and_bounced_payout_is_money_in():
    rows = [
        receipt("2026-03-02", "1000.00", "1000.00"),
        ("2026-03-03", "Bank Receipts", "Reversal of funds added, reference number REF0000000003", "300.00", "0", "700.00"),
        payment("2026-03-10", "200.00", "500.00"),
        ("2026-03-11", "Bank Payments", "Payout returned, reference number REF0000000004", "0", "200.00", "700.00"),
    ]
    assert join_ledgers([parse(rows)]).flows_until(D(2026, 12, 1)) == [
        Flow(D(2026, 3, 2), "in", Decimal("1000.00"), "INR", "zerodha_ledger"),
        Flow(D(2026, 3, 3), "out", Decimal("300.00"), "INR", "zerodha_ledger"),
        Flow(D(2026, 3, 10), "out", Decimal("200.00"), "INR", "zerodha_ledger"),
        Flow(D(2026, 3, 11), "in", Decimal("200.00"), "INR", "zerodha_ledger"),
    ]


def test_flow_row_with_both_debit_and_credit_is_two_flows():
    rows = [("2026-03-02", "Bank Receipts", "Funds added, reference number REF0000000005", "100.00", "1000.00", "900.00")]
    assert join_ledgers([parse(rows)]).flows_until(D(2026, 12, 1)) == [
        Flow(D(2026, 3, 2), "in", Decimal("1000.00"), "INR", "zerodha_ledger"),
        Flow(D(2026, 3, 2), "out", Decimal("100.00"), "INR", "zerodha_ledger"),
    ]
