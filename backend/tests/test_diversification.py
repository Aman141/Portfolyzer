from decimal import Decimal as D

from portfolyzer.diversification import Measure, country_name, effective_number, measure


def test_equal_weights_give_the_count():
    assert effective_number([D(10)] * 4) == D("4.0")


def test_one_big_holding_dominates():
    assert effective_number([D(90), D(5), D(5)]) == D("1.2")  # 10000 / 8150 = 1.227


def test_nothing_counted():
    assert effective_number([]) is None and effective_number([D(0), D(-3)]) is None


def test_measure_ignores_non_positive_and_ranks_top():
    m = measure({"a": D(50), "b": D(30), "c": D(20), "d": D(0), "e": D(-1)}, {"a": "Alpha"})
    assert (m.effective, m.count, m.covered) == (D("2.6"), 3, D(100))  # 10000 / 3800
    assert m.top == (("Alpha", D("0.5")), ("b", D("0.3")), ("c", D("0.2")))


def test_measure_breaks_ties_by_label():
    m = measure({"z": D(10), "y": D(10), "x": D(10), "w": D(10)}, top=2)
    assert [label for label, _ in m.top] == ["w", "x"]


def test_measure_of_nothing():
    assert measure({}) == Measure(None, 0, D(0), ())


def test_country_names():
    assert country_name("Vereinigte Staaten von Amerika") == "United States"
    assert country_name("Großbritannien (UK)") == "United Kingdom"
    assert country_name(" Japan ") == "Japan"
    assert country_name("Atlantis") == "Atlantis"
    assert country_name("") is None and country_name(None) is None
