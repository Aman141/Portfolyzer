from datetime import date
from decimal import Decimal

import pytest

from portfolyzer import fx as fx_module
from portfolyzer.fx import FxError, FxRates, currencies_to_request, fetch_ecb_history, parse_ecb_csv, parse_ecb_history
from portfolyzer.valuation import Cash, Holding, value_portfolio
from tests.ecb_fixture import HEADER, ecb_csv

D = Decimal


# --- ECB parsing ----------------------------------------------------------------------


def test_uses_rates_of_the_as_of_date():
    fx = parse_ecb_csv(ecb_csv(), date(2026, 11, 30), {"USD", "INR"})
    assert fx.date == date(2026, 11, 30)
    assert fx.rate("USD") == D("1.08") and isinstance(fx.rate("USD"), Decimal)
    assert fx.rate("EUR") == 1
    assert fx.warnings == []


def test_weekend_falls_back_to_previous_business_day():
    fx = parse_ecb_csv(ecb_csv(), date(2026, 11, 29), {"USD"})  # Sunday
    assert fx.date == date(2026, 11, 27)
    assert fx.rate("USD") == D("1.09")


def test_stale_rates_warn():
    fx = parse_ecb_csv(ecb_csv(), date(2026, 12, 7), {"USD"})
    assert fx.date == date(2026, 11, 30)
    assert any("7 days before" in w for w in fx.warnings)


def test_missing_currency_warns_and_has_no_rate():
    fx = parse_ecb_csv(ecb_csv(), date(2026, 11, 30), {"SEK"})
    assert fx.rate("SEK") is None
    assert any("no ECB rate for SEK" in w for w in fx.warnings)


def test_no_rates_before_as_of_is_an_error():
    with pytest.raises(FxError, match="no ECB rates on or before"):
        parse_ecb_csv(ecb_csv(), date(2026, 11, 1))


@pytest.mark.parametrize(
    "row, message",
    [
        ("EXR.D.USD.USD.SP00.A,D,USD,USD,SP00,A,2026-11-30,1.08,USD,0", "against USD"),
        ("EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2026-11-30,1.08,USD,3", "UNIT_MULT"),
        ("EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2026-11-30,abc,USD,0", "expected a number"),
        ("EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2026-11-30,0,USD,0", "non-positive"),
    ],
)
def test_malformed_rows_are_rejected(row, message):
    with pytest.raises(FxError, match=message):
        parse_ecb_csv(f"{HEADER}\n{row}\n", date(2026, 11, 30))


def test_request_never_reveals_holdings():
    # The fixed set is always requested; extra currencies are only added, never narrowed down.
    assert currencies_to_request({"INR"}) == currencies_to_request(set()) == ["CAD", "CHF", "GBP", "INR", "USD"]
    assert "SEK" in currencies_to_request({"SEK", "EUR"})


# --- valuation (hand-checked expected values) -------------------------------------------

FX = FxRates(date=date(2026, 11, 30), rates={"USD": D("1.08"), "INR": D("100"), "GBP": D("0.86")})


def holding(account, symbol, currency, qty, avg, price):
    return Holding(account, symbol, None, symbol, currency, D(qty), D(avg), None if price is None else D(price))


def test_known_eur_inr_usd_gbp_conversion():
    v = value_portfolio(
        [
            holding("T212", "ACME_US_EQ", "USD", "2.5", "100", "110.5"),     # 276.25 USD / 1.08 = 255.787… → 255.79
            holding("T212", "WRLDa_EQ", "EUR", "3", "10", "12.345"),         # 37.035 → 37.04 (EUR rate 1)
            holding("T212", "BRITl_EQ", "GBP", "10", "2.5", "2.6"),          # 26.00 GBP / 0.86 = 30.232… → 30.23
            holding("Zerodha", "ALPHAIND", "INR", "7", "1234.5678", "1300.25"),  # 9101.75 INR / 100 = 91.0175 → 91.02
        ],
        [Cash("T212", "EUR", D("2500"))],
        FX,
    )
    assert [h.eur_value for h in v.holdings] == [D("255.79"), D("37.04"), D("30.23"), D("91.02")]
    assert [h.local_value for h in v.holdings] == [D("276.25"), D("37.04"), D("26.00"), D("9101.75")]
    assert v.holdings[3].local_pnl == D("9101.75") - D("8641.97")  # cost 7 × 1234.5678 = 8641.9746 → 8641.97
    assert v.accounts["T212"].eur_holdings == D("323.06")
    assert v.accounts["T212"].eur_total == D("2823.06")
    assert v.accounts["Zerodha"].local_holdings == {"INR": D("9101.75")}
    assert v.total_eur == D("2914.08")
    assert v.unvalued == [] and v.warnings == []


def test_total_equals_sum_of_displayed_rows():
    v = value_portfolio(
        [holding("A", f"S{i}", "USD", "1", "1", "0.333") for i in range(3)], [], FX
    )  # each 0.333/1.08 = 0.3083 → 0.31; unrounded sum would be 0.925 → 0.92
    assert v.total_eur == sum(h.eur_value for h in v.holdings) == D("0.93")


def test_missing_price_is_unvalued_not_zero():
    v = value_portfolio([holding("Z", "NOPRICE", "INR", "5", "10", None), holding("Z", "OK", "INR", "1", "100", "200")], [], FX)
    assert v.holdings[0].status == "no_price" and v.holdings[0].eur_value is None
    assert v.total_eur == D("2.00")
    assert len(v.unvalued) == 1
    assert any("NOPRICE: unvalued (no price)" in w for w in v.warnings)


def test_missing_fx_rate_is_unvalued_not_zero():
    v = value_portfolio([holding("T", "SWED", "SEK", "1", "100", "120")], [Cash("T", "SEK", D("50"))], FX)
    assert v.holdings[0].status == "no_fx"
    assert v.holdings[0].local_value == D("120.00")  # still known in its own currency
    assert v.total_eur == 0
    assert any("no FX rate for SEK" in w for w in v.warnings)
    assert any("cash excluded" in w for w in v.warnings)


# --- Historical ECB rates ---------------------------------------------------------------


def test_history_rate_on_weekend_uses_friday():
    history = parse_ecb_history(ecb_csv())
    assert history.rate_on("USD", date(2026, 11, 28)) == D("1.09")  # Saturday
    assert history.rate_on("USD", date(2026, 11, 29)) == D("1.09")  # Sunday
    assert history.rate_on("USD", date(2026, 11, 30)) == D("1.08")


def test_history_rate_before_first_date_is_none():
    history = parse_ecb_history(ecb_csv())
    assert history.rate_on("USD", date(2026, 11, 25)) is None
    assert history.rate_on("XXX", date(2026, 11, 30)) is None


def test_history_eur_is_one():
    history = parse_ecb_history(ecb_csv())
    assert history.rate_on("EUR", date(2020, 1, 1)) == 1


def test_fetch_history_url_starts_ten_days_early(monkeypatch):
    seen = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"body"

    def fake_urlopen(request, timeout=None):
        seen["url"] = request.full_url
        return Response()

    monkeypatch.setattr(fx_module.urllib.request, "urlopen", fake_urlopen)
    assert fetch_ecb_history(date(2026, 1, 5), date(2026, 3, 1), {"JPY"}) == b"body"
    assert "startPeriod=2025-12-26" in seen["url"]
    assert "endPeriod=2026-03-01" in seen["url"]
    assert "CAD+CHF+GBP+INR+JPY+USD" in seen["url"]


def test_fetch_history_http_error_raises_fx_error(monkeypatch):
    import urllib.error

    def fake_urlopen(request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, 503, "unavailable", {}, None)

    monkeypatch.setattr(fx_module.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(FxError, match="ECB returned HTTP 503"):
        fetch_ecb_history(date(2026, 1, 5), date(2026, 3, 1))


class _Body:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return b"body"


def test_ecb_request_retries_once_after_a_timeout(monkeypatch):
    calls = []

    def fake_urlopen(request, timeout=None):
        calls.append(timeout)
        if len(calls) == 1:
            raise TimeoutError("The read operation timed out")
        return _Body()

    monkeypatch.setattr(fx_module.urllib.request, "urlopen", fake_urlopen)
    assert fetch_ecb_history(date(2026, 1, 5), date(2026, 3, 1)) == b"body"
    assert calls == [60, 60]


def test_ecb_request_gives_up_after_two_timeouts(monkeypatch):
    calls = []

    def fake_urlopen(request, timeout=None):
        calls.append(timeout)
        raise TimeoutError("The read operation timed out")

    monkeypatch.setattr(fx_module.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(FxError, match="could not reach the ECB"):
        fx_module.fetch_ecb_csv(date(2026, 3, 1))
    assert len(calls) == 2


def test_ecb_http_error_is_not_retried(monkeypatch):
    import urllib.error

    calls = []

    def fake_urlopen(request, timeout=None):
        calls.append(1)
        raise urllib.error.HTTPError(request.full_url, 404, "not found", {}, None)

    monkeypatch.setattr(fx_module.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(FxError, match="HTTP 404"):
        fx_module.fetch_ecb_csv(date(2026, 3, 1))
    assert len(calls) == 1
