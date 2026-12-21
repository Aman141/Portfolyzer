from datetime import date
from decimal import Decimal

from portfolyzer.cashflows import Flow, FlowHistory
from portfolyzer.fx import FxHistory
from portfolyzer.returns import CAVEAT, NO_LOCAL_NOTE, AccountInput, compute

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
