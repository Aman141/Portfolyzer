from datetime import date
from decimal import Decimal

from portfolyzer.cashflows import Flow, FlowHistory
from portfolyzer.fx import FxHistory
from portfolyzer.returns import (
    CAVEAT, MIXED_FLOWS_NOTE, RECENT_NOTE, NO_DATA_NOTE, NO_ECB_NOTE, NO_FLOWS_NOTE, NO_LOCAL_NOTE, NO_RATE_NOTE,
    UNDER_A_YEAR_NOTE, AccountInput, Xirr, compute,
)
from portfolyzer.xirr import xirr

D = Decimal
T212 = "Trading 212"
ZER = "Zerodha"
NO_PCT = "net invested is zero or negative, so a gain % means nothing"


def flow(on, direction, amount, currency="EUR"):
    return Flow(on=on, direction=direction, amount=D(amount), currency=currency, source="test")


def hist(account, currency, flows, complete=True, notes=None):
    return FlowHistory(
        account=account, currency=currency, flows=flows, archive_date=date(2026, 12, 21),
        complete=complete, notes=notes or [],
    )


def t212(flows, value="880", complete=True, partial=False):
    return AccountInput(
        name=T212, currency="EUR", value_local=D(value), value_eur=D(value), value_partial=partial,
        history=hist(T212, "EUR", flows, complete=complete),
    )


FX = FxHistory(by_date={date(2026, 1, 2): {"INR": D("90")}})


def zerodha(flows, history=True):
    return AccountInput(
        name=ZER, currency="INR", value_local=D("18000"), value_eur=D("200"), value_partial=False,
        history=hist(ZER, "INR", flows) if history else None,
    )


def test_net_invested_gain_and_pct():
    r = compute([t212([flow(date(2026, 1, 5), "in", "1000"), flow(date(2026, 2, 5), "out", "200")])], None)
    a = r.accounts[0]
    assert (a.net_invested, a.value_now, a.gain, a.gain_pct) == (D("800"), D("880"), D("80"), D("10.00"))
    assert (a.net_invested_eur, a.gain_eur) == (D("800.00"), D("80.00"))
    assert r.total.gain == D("80.00") and r.total.gain_pct == D("10.00") and not r.total.partial
    assert "XIRR" in CAVEAT


def test_zero_or_negative_net_invested_has_no_pct():
    for flows in ([flow(date(2026, 1, 5), "in", "100"), flow(date(2026, 2, 5), "out", "100")],
                  [flow(date(2026, 1, 5), "out", "100")]):
        r = compute([t212(flows)], None)
        assert r.accounts[0].gain_pct is None
        assert NO_PCT in r.accounts[0].notes
        assert r.total.gain_pct is None and NO_PCT in r.total.notes


def test_inr_flows_converted_on_their_day():
    r = compute([zerodha([flow(date(2026, 1, 4), "in", "9000", "INR")])], FX)
    assert r.flows[0].amount_eur == D("100.00")
    assert r.accounts[0].net_invested_eur == D("100.00")
    assert r.accounts[0].gain_eur == D("100.00")


def test_missing_rate_blanks_eur_line_and_total():
    r = compute([zerodha([flow(date(2026, 1, 1), "in", "9000", "INR")])], FX)
    a = r.accounts[0]
    assert a.net_invested_eur is None and a.gain_eur is None
    assert "ECB history not available" in a.notes
    assert a.net_invested == D("9000") and a.gain == D("9000")
    assert r.flows[0].amount_eur is None
    assert r.total.net_invested is None and r.total.gain is None
    r2 = compute([zerodha([flow(date(2026, 1, 4), "in", "9000", "INR")])], None)
    assert r2.accounts[0].net_invested_eur is None


def test_partial_account_makes_total_partial():
    f = [flow(date(2026, 1, 5), "in", "1000")]
    assert compute([t212(f, partial=True)], None).total.partial
    assert compute([t212(f, complete=False)], None).total.partial
    assert not compute([t212(f)], None).total.partial


def test_account_without_history_blanks_total():
    r = compute([t212([flow(date(2026, 1, 5), "in", "1000")]), zerodha([], history=False)], FX)
    t = r.total
    assert (t.net_invested, t.value_now, t.gain, t.gain_pct) == (None, None, None, None)
    assert any("Zerodha" in n for n in t.notes)
    assert r.accounts[0].gain == D("-120")
    z = r.accounts[1]
    assert z.net_invested is None and z.gain is None and z.value_now_eur == D("200")


def test_empty_flows_with_value():
    r = compute([t212([], value="500", complete=False)], None)
    a = r.accounts[0]
    assert a.net_invested == D("0") and a.gain == D("500") and a.gain_pct is None
    assert a.partial and r.total.partial
    assert r.total.gain == D("500.00")


def test_mixed_currency_account_has_no_local_columns():
    acc = AccountInput(
        name=T212, currency="EUR", value_local=None, value_eur=D("900"), value_partial=False,
        history=hist(T212, "EUR", [flow(date(2026, 1, 5), "in", "1000")]),
    )
    r = compute([acc], None)
    a = r.accounts[0]
    assert (a.value_now, a.gain, a.gain_pct) == (None, None, None)
    assert a.net_invested == D("1000")
    assert a.gain_eur == D("-100.00") and a.value_now_eur == D("900")
    assert a.notes == [NO_LOCAL_NOTE]
    assert r.total.gain == D("-100.00")


def test_flows_newest_first():
    r = compute([t212([flow(date(2026, 1, 5), "in", "1"), flow(date(2026, 3, 5), "in", "2")]),
                 zerodha([flow(date(2026, 2, 5), "in", "90", "INR")])], FX)
    assert [(f.flow.on, f.account) for f in r.flows] == [
        (date(2026, 3, 5), T212), (date(2026, 2, 5), ZER), (date(2026, 1, 5), T212)]


def test_eur_gain_pct_follows_the_eur_line():
    # 9000 INR in at 90 = 100 EUR; worth 9900 INR (gain +10% in INR) but only 99 EUR now (rupee fell)
    acc = AccountInput(
        name=ZER, currency="INR", value_local=D("9900"), value_eur=D("99"), value_partial=False,
        history=hist(ZER, "INR", [flow(date(2026, 1, 4), "in", "9000", "INR")]),
    )
    a = compute([acc], FX).accounts[0]
    assert a.gain_pct == D("10.00")
    assert a.gain_eur == D("-1.00") and a.gain_pct_eur == D("-1.00")


def test_eur_gain_pct_is_none_without_eur_line_or_positive_net():
    assert compute([zerodha([flow(date(2026, 1, 1), "in", "9000", "INR")])], FX).accounts[0].gain_pct_eur is None
    out_only = compute([t212([flow(date(2026, 1, 5), "out", "100")])], None).accounts[0]
    assert out_only.gain_eur is not None and out_only.gain_pct_eur is None
    assert compute([zerodha([], history=False)], FX).accounts[0].gain_pct_eur is None


def test_flow_in_another_currency_blanks_local_columns():
    acc = AccountInput(
        name=T212, currency="EUR", value_local=D("1200"), value_eur=D("1200"), value_partial=False,
        history=hist(T212, "EUR", [flow(date(2026, 1, 5), "in", "1000"), flow(date(2026, 1, 2), "in", "9000", "INR")]),
    )
    a = compute([acc], FX).accounts[0]
    assert (a.net_invested, a.gain, a.gain_pct) == (None, None, None)
    assert a.value_now == D("1200")
    assert a.net_invested_eur == D("1100.00") and a.gain_eur == D("100.00")
    assert "deposits in more than one currency; shown in EUR only" in a.notes


# --- XIRR ---

FX_YEAR = FxHistory(by_date={date(2025, 1, 1): {"INR": D("90")}, date(2026, 1, 1): {"INR": D("100")}})


def inr(flows, value_local="9900", value_eur="99", history=True):
    return AccountInput(
        name=ZER, currency="INR", value_local=D(value_local), value_eur=D(value_eur), value_partial=False,
        history=hist(ZER, "INR", flows) if history else None,
    )


def test_account_with_a_year_gets_yearly_xirr():
    r = compute([t212([flow(date(2025, 1, 1), "in", "1000")], value="1100")], None, as_of=date(2026, 1, 1))
    x = r.accounts[0].xirr
    assert (x.status, x.pct, x.pct_eur, x.since, x.note) == ("yearly", D("10.00"), D("10.00"), date(2025, 1, 1), None)


def test_exactly_365_days_is_yearly():
    r = compute([t212([flow(date(2025, 3, 1), "in", "1000")], value="1100")], None, as_of=date(2026, 3, 1))
    assert r.accounts[0].xirr.status == "yearly" and r.accounts[0].xirr.pct == D("10.00")


def test_364_days_is_under_a_year():
    r = compute([t212([flow(date(2025, 3, 2), "in", "1000")], value="1100")], None, as_of=date(2026, 3, 1))
    assert r.accounts[0].xirr == Xirr("under_a_year", None, None, date(2025, 3, 2), UNDER_A_YEAR_NOTE)


def test_history_without_flows_is_not_available():
    r = compute([t212([])], None, as_of=date(2026, 3, 1))
    assert r.accounts[0].xirr == Xirr("not_available", None, None, None, NO_FLOWS_NOTE)


def test_account_without_history_is_not_available():
    r = compute([zerodha([], history=False)], FX, as_of=date(2026, 3, 1))
    assert r.accounts[0].xirr == Xirr("not_available", None, None, None, NO_DATA_NOTE)


def test_inr_account_has_own_and_eur_xirr():
    # 9000 INR in at 90 = 100 EUR; now 9900 INR (+10 %) but only 99 EUR (-1 %) after the rupee fell to 100
    r = compute([inr([flow(date(2025, 1, 1), "in", "9000", "INR")])], FX_YEAR, as_of=date(2026, 1, 1))
    x = r.accounts[0].xirr
    assert (x.status, x.pct, x.pct_eur, x.note) == ("yearly", D("10.00"), D("-1.00"), None)


def test_missing_ecb_rate_keeps_own_xirr_and_notes_it():
    r = compute([inr([flow(date(2025, 1, 1), "in", "9000", "INR")])], None, as_of=date(2026, 1, 1))
    x = r.accounts[0].xirr
    assert (x.status, x.pct, x.pct_eur, x.note) == ("yearly", D("10.00"), None, NO_ECB_NOTE)


def test_mixed_currency_flows_note_on_own_xirr():
    flows = [flow(date(2025, 1, 1), "in", "9000", "INR"), flow(date(2025, 1, 2), "in", "10", "EUR")]
    r = compute([inr(flows, value_eur="121")], FX_YEAR, as_of=date(2026, 1, 1))
    x = r.accounts[0].xirr
    assert (x.status, x.pct, x.note) == ("yearly", None, MIXED_FLOWS_NOTE)
    assert x.pct_eur is not None


def test_no_rate_note_when_value_zero():
    r = compute([t212([flow(date(2025, 1, 1), "in", "1000")], value="0")], None, as_of=date(2026, 1, 1))
    x = r.accounts[0].xirr
    assert (x.status, x.pct, x.pct_eur, x.note) == ("not_available", None, None, NO_RATE_NOTE)


def test_total_yearly_when_every_account_is():
    accounts = [
        t212([flow(date(2025, 1, 1), "in", "1000")], value="1100"),
        inr([flow(date(2025, 1, 2), "in", "9000", "INR")], value_eur="110"),  # 100 EUR in
    ]
    r = compute(accounts, FX_YEAR, as_of=date(2026, 1, 2))  # both first flows at least 365 days back
    expected = xirr([(date(2025, 1, 1), D("-1000")), (date(2025, 1, 2), D("-100.00")), (date(2026, 1, 2), D("1210"))])
    assert r.total.xirr == Xirr("yearly", expected, None, date(2025, 1, 1), None)


def test_total_waits_for_a_young_account():
    accounts = [
        t212([flow(date(2025, 1, 1), "in", "1000")], value="1100"),
        inr([flow(date(2025, 10, 5), "in", "9000", "INR")]),
    ]
    r = compute(accounts, FX_YEAR, as_of=date(2026, 1, 1))
    assert r.total.xirr == Xirr(
        "under_a_year", None, None, date(2025, 1, 1), "not yet: Zerodha is under a year old (a year on 5 Oct 2026)"
    )


def test_total_not_available_beats_under_a_year():
    accounts = [t212([flow(date(2025, 10, 5), "in", "1000")]), zerodha([], history=False)]
    r = compute(accounts, FX, as_of=date(2026, 1, 1))
    assert r.total.xirr.status == "not_available" and r.total.xirr.pct is None
    assert "no cash-flow data" in r.total.xirr.note


def test_no_as_of_means_not_available():
    r = compute([t212([flow(date(2025, 1, 1), "in", "1000")], value="1100")], None)
    assert r.accounts[0].xirr == Xirr("not_available", None, None, None, "no snapshot date")
    assert r.total.xirr == Xirr("not_available", None, None, None, "no snapshot date")


def test_caveat_mentions_xirr_and_no_longer_says_later():
    assert "XIRR" in CAVEAT and "comes later" not in CAVEAT


def test_mostly_recent_money_gets_a_caution():
    # 100 EUR over a year ago, 10,000 three weeks ago: +2 % turns into a big yearly rate
    flows = [flow(date(2025, 1, 2), "in", "100"), flow(date(2026, 12, 1), "in", "10000")]
    r = compute([t212(flows, value="10300")], None, as_of=date(2026, 12, 22))
    x = r.accounts[0].xirr
    assert x.status == "yearly" and x.pct > D("20") and x.caution == RECENT_NOTE


def test_old_money_has_no_caution():
    r = compute([t212([flow(date(2025, 1, 1), "in", "1000")], value="1100")], None, as_of=date(2026, 1, 1))
    assert r.accounts[0].xirr.caution is None


def test_exactly_half_recent_has_no_caution():
    flows = [flow(date(2025, 1, 2), "in", "5000"), flow(date(2026, 12, 1), "in", "5000")]
    r = compute([t212(flows, value="10600")], None, as_of=date(2026, 12, 22))
    assert r.accounts[0].xirr.status == "yearly" and r.accounts[0].xirr.caution is None


def test_withdrawals_do_not_count_as_recent_money():
    # 1000 in long ago; a recent 900 withdrawal is not money put in
    flows = [flow(date(2025, 1, 2), "in", "1000"), flow(date(2026, 12, 1), "out", "900")]
    r = compute([t212(flows, value="150")], None, as_of=date(2026, 12, 22))
    assert r.accounts[0].xirr.caution is None


def test_total_gets_a_caution_when_its_money_is_mostly_recent():
    accounts = [
        t212([flow(date(2025, 1, 2), "in", "100"), flow(date(2026, 12, 1), "in", "10000")], value="10300"),
        inr([flow(date(2025, 1, 2), "in", "9000", "INR")], value_eur="110"),
    ]
    r = compute(accounts, FX_YEAR, as_of=date(2026, 12, 22))
    assert r.total.xirr.status == "yearly" and r.total.xirr.caution == RECENT_NOTE


FX_SPLIT = FxHistory(by_date={date(2026, 1, 2): {"INR": D("150")}})


def inr_account(value_local, value_eur, flows, complete=True):
    return AccountInput(name=ZER, currency="INR", value_local=D(value_local), value_eur=D(value_eur),
                        value_partial=False, history=hist(ZER, "INR", flows, complete=complete))


def test_eur_gain_splits_into_stock_and_currency_moves():
    # ₹120,000 in at 150 (€800); now ₹108,000 at 120 (€900): stocks lost ₹12,000 (−€100), the rupee gained €200.
    [acc] = compute([inr_account("108000", "900", [flow(date(2026, 1, 2), "in", "120000", "INR")])],
                    FX_SPLIT, as_of=date(2026, 12, 1)).accounts
    assert (acc.gain_eur, acc.gain_pct_eur) == (D("100.00"), D("12.50"))
    s = acc.split
    assert (s.stock_eur, s.currency_eur, s.stock_pct, s.currency_pct) == (D("-100.00"), D("200.00"), D("-12.50"), D("25.00"))
    assert s.stock_eur + s.currency_eur == acc.gain_eur and s.stock_pct + s.currency_pct == acc.gain_pct_eur


def test_partial_history_still_splits():
    [acc] = compute([inr_account("108000", "900", [flow(date(2026, 1, 2), "in", "120000", "INR")], complete=False)],
                    FX_SPLIT, as_of=date(2026, 12, 1)).accounts
    assert acc.partial and acc.split is not None


def test_no_split_for_eur_accounts_zero_value_or_no_pct():
    [eur] = compute([t212([flow(date(2026, 1, 2), "in", "800")])], None, as_of=date(2026, 12, 1)).accounts
    assert eur.split is None
    [sold] = compute([inr_account("0", "0", [flow(date(2026, 1, 2), "in", "120000", "INR")])],
                     FX_SPLIT, as_of=date(2026, 12, 1)).accounts
    assert sold.split is None
    [out] = compute([inr_account("108000", "900", [flow(date(2026, 1, 2), "in", "120000", "INR"),
                                                  flow(date(2026, 1, 2), "out", "180000", "INR")])],
                    FX_SPLIT, as_of=date(2026, 12, 1)).accounts
    assert out.gain_pct_eur is None and out.split is None
