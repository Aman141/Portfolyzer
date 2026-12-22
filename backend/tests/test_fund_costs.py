from decimal import Decimal as D

from portfolyzer.fund_costs import Held, compute


def test_yearly_cost_and_blends():
    c = compute([Held("A", "Alpha", D(1000), D("0.2"), True), Held("B", "Beta", D(3000), D("0.1"), True),
                 Held("S", "Share", D(1000), None, False)], D(6000))
    assert (c.yearly, c.funds_eur) == (D(5), D(4000))
    assert (c.blended_funds, c.blended_total) == (D("0.125"), D("0.083"))
    assert [line.isin for line in c.lines] == ["B", "A"] and c.missing == ()
    assert c.lines[0].yearly == D(3)


def test_same_isin_merges():
    c = compute([Held("A", "Alpha", D(500), D("0.2"), True), Held("A", "Alpha (2)", D(500), D("0.2"), True)], D(1000))
    [line] = c.lines
    assert (line.name, line.eur, line.yearly) == ("Alpha", D(1000), D(2))


def test_zero_fee_is_a_line():
    c = compute([Held("G", "Gold", D(100), D(0), True)], D(100))
    assert [(line.isin, line.yearly) for line in c.lines] == [("G", D(0))] and c.missing == ()
    assert c.blended_funds == D("0.000")


def test_fee_not_set():
    c = compute([Held("F", "Fund", D(200), None, True), Held("E", "Big", D(300), None, True)], D(500))
    assert c.missing == (("E", "Big", D(300)), ("F", "Fund", D(200))) and c.lines == ()
    assert c.blended_funds is None and c.blended_total is None  # unknown fees: no whole-portfolio rate


def test_whole_portfolio_rate_waits_for_every_fee():
    c = compute([Held("A", "Alpha", D(1000), D("0.2"), True), Held("F", "Fund", D(1000), None, True)], D(2000))
    assert c.blended_funds == D("0.200") and c.blended_total is None


def test_nothing():
    c = compute([], D(0))
    assert (c.lines, c.missing, c.yearly, c.funds_eur) == ((), (), D(0), D(0))
    assert c.blended_funds is None and c.blended_total is None
