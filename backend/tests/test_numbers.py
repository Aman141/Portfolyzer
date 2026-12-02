from decimal import Decimal

import pytest

from portfolyzer.numbers import NotANumber, to_decimal


@pytest.mark.parametrize(
    "value, expected",
    [
        (61.2347, Decimal("61.2347")),  # not 61.2346999999999965...
        (0.1, Decimal("0.1")),
        (5.0, Decimal("5.0")),
        (7, Decimal("7")),
        (" 12.50 ", Decimal("12.50")),
        ("-1234.56", Decimal("-1234.56")),
        (Decimal("1.23"), Decimal("1.23")),
    ],
)
def test_exact_conversion(value, expected):
    result = to_decimal(value)
    assert result == expected and isinstance(result, Decimal)


@pytest.mark.parametrize("value", [None, True, "", "  ", "abc", "1,234.5", float("nan"), float("inf"), "NaN", [1]])
def test_rejects_non_numbers(value):
    with pytest.raises(NotANumber):
        to_decimal(value)
