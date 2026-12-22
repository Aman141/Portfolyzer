from datetime import date
from decimal import Decimal as D

from portfolyzer.xirr import npv, xirr


def test_excel_reference_example():
    # Microsoft's XIRR documentation example; Excel gives 0.373362535.
    flows = [(date(2008, 1, 1), D("-10000")), (date(2008, 3, 1), D("2750")), (date(2008, 10, 30), D("4250")),
             (date(2009, 2, 15), D("3250")), (date(2009, 4, 1), D("2750"))]
    assert xirr(flows) == D("37.34")


def test_one_year_ten_percent():
    assert xirr([(date(2025, 1, 1), D("-1000")), (date(2026, 1, 1), D("1100"))]) == D("10.00")


def test_loss_and_tripling():
    assert xirr([(date(2025, 1, 1), D("-1000")), (date(2026, 1, 1), D("500"))]) == D("-50.00")
    assert xirr([(date(2025, 1, 1), D("-1000")), (date(2026, 1, 1), D("3000"))]) == D("200.00")


def test_order_does_not_matter():
    flows = [(date(2026, 1, 1), D("1100")), (date(2025, 1, 1), D("-1000"))]
    assert xirr(flows) == D("10.00")


def test_withdrawal_history_has_npv_zero_at_result():
    flows = [(date(2025, 1, 1), D("-1000")), (date(2025, 3, 1), D("1500")), (date(2025, 6, 1), D("-200")),
             (date(2026, 2, 1), D("100"))]
    result = xirr(flows)
    assert result is not None
    assert abs(npv(float(result) / 100, flows)) < 0.1  # within the rounding of 0.01 percentage points


def test_all_negative_is_none():
    assert xirr([(date(2025, 1, 1), D("-1000")), (date(2026, 1, 1), D("0"))]) is None


def test_too_few_or_same_day_is_none():
    assert xirr([]) is None
    assert xirr([(date(2025, 1, 1), D("-1000"))]) is None
    assert xirr([(date(2025, 1, 1), D("-1000")), (date(2025, 1, 1), D("1100"))]) is None


def test_absurd_span_is_none_not_a_crash():
    # a mis-read date (year 1900) must give "no rate", never break the report
    assert xirr([(date(1900, 1, 1), D("-1000")), (date(2026, 1, 1), D("1100"))]) is None
    assert xirr([(date(1850, 1, 1), D("-1000")), (date(2026, 1, 1), D("1100"))]) is None
