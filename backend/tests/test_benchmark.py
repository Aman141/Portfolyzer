import urllib.error
from datetime import date
from decimal import Decimal as D

import pytest

from portfolyzer import benchmark
from portfolyzer.benchmark import (
    ACCOUNT_BENCHMARKS, BENCHMARKS, TOTALS, BenchmarkError, fetch_all, fetch_benchmark, parse_prices, price_on, url,
)
from tests.benchmark_fixture import yahoo_body


def by_key(key):
    return next(b for b in BENCHMARKS if b.key == key)


def test_fixed_list_and_mapping():
    assert [(b.key, b.symbol, b.currency) for b in BENCHMARKS] == [
        ("world", "EUNL.DE", "EUR"), ("sp500", "SXR8.DE", "EUR"), ("nifty50", "NIFTYBEES.NS", "INR"),
    ]
    assert ACCOUNT_BENCHMARKS == {"Trading 212": ("world", "sp500"), "Zerodha": ("nifty50",)}
    assert [keys for keys, _ in TOTALS] == [("world", "nifty50"), ("sp500", "nifty50")]
    assert by_key("world").filename == "world.json"


def test_url_starts_mid_december_before_earliest_year():
    u = url(by_key("nifty50"), date(2025, 8, 29), date(2026, 12, 22))
    # 2024-12-15 UTC: a deposit on 1 January (no exchange trades) still finds the previous close
    assert "NIFTYBEES.NS" in u and "period1=1734220800" in u and "period2=1797984000" in u
    assert "includeAdjustedClose=true" in u and "interval=1d" in u


def test_parse_reads_adjclose_not_close():
    body = yahoo_body([(date(2026, 1, 5), 100.0), (date(2026, 1, 6), 101.5)], close_offset=7.0)
    assert parse_prices(body) == [(date(2026, 1, 5), D("100.0000")), (date(2026, 1, 6), D("101.5000"))]


def test_null_adjclose_points_are_skipped():
    body = yahoo_body([(date(2026, 1, 5), 100.0), (date(2026, 1, 6), None), (date(2026, 1, 7), 102.0)])
    assert [d for d, _ in parse_prices(body)] == [date(2026, 1, 5), date(2026, 1, 7)]


def test_parse_rejects_empty_and_non_positive():
    with pytest.raises(ValueError):
        parse_prices(yahoo_body([]))
    with pytest.raises(ValueError):
        parse_prices(yahoo_body([(date(2026, 1, 5), 0.0)]))
    with pytest.raises(ValueError):
        parse_prices(b'{"chart": {"result": null}}')


def test_price_on_uses_previous_close():
    points = parse_prices(yahoo_body([(date(2026, 1, 8), 100.0), (date(2026, 1, 9), 101.0)]))  # Thu, Fri
    assert price_on(points, date(2026, 1, 10)) == (date(2026, 1, 9), D("101.0000"))  # Saturday
    assert price_on(points, date(2026, 1, 7)) is None


def test_fetch_all_is_soft():
    def fetch(b, earliest, as_of):
        if b.key == "sp500":
            raise BenchmarkError("S&P 500 ETF: HTTP 503")
        if b.key == "nifty50":
            return b"not json"
        return yahoo_body([(date(2026, 1, 5), 100.0)])

    raw, notes = fetch_all(date(2026, 1, 1), date(2026, 1, 6), fetch)
    assert set(raw) == {"world"}
    assert len(notes) == 2 and all(n.startswith("ETF comparison: ") for n in notes)


class _Body:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return b"body"


def test_fetch_retries_once_after_timeout(monkeypatch):
    calls = []

    def fake_urlopen(request, timeout=None):
        calls.append(timeout)
        if len(calls) == 1:
            raise TimeoutError("timed out")
        return _Body()

    monkeypatch.setattr(benchmark.urllib.request, "urlopen", fake_urlopen)
    assert fetch_benchmark(by_key("world"), date(2026, 1, 1), date(2026, 1, 6)) == b"body"
    assert calls == [20, 20]


def test_fetch_http_error_not_retried(monkeypatch):
    calls = []

    def fake_urlopen(request, timeout=None):
        calls.append(1)
        raise urllib.error.HTTPError(request.full_url, 404, "not found", {}, None)

    monkeypatch.setattr(benchmark.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(BenchmarkError, match="HTTP 404"):
        fetch_benchmark(by_key("world"), date(2026, 1, 1), date(2026, 1, 6))
    assert len(calls) == 1


def test_fetch_all_survives_malformed_bodies_and_broken_reads():
    import http.client
    import json as _json

    null_adj = _json.dumps({"chart": {"result": [{"meta": {}, "timestamp": [1], "indicators": {"adjclose": [{"adjclose": None}]}}]}}).encode()
    null_meta = _json.dumps({"chart": {"result": [{"meta": None, "timestamp": [1], "indicators": {"adjclose": [{"adjclose": [1.0]}]}}]}}).encode()

    def fetch(b, earliest, as_of):
        if b.key == "world":
            return null_adj
        if b.key == "sp500":
            return null_meta
        raise http.client.IncompleteRead(b"partial")

    raw, notes = fetch_all(date(2026, 1, 1), date(2026, 1, 6), fetch)
    assert raw == {} and len(notes) == 3


def test_fetch_converts_incomplete_read(monkeypatch):
    import http.client

    class Broken(_Body):
        def read(self):
            raise http.client.IncompleteRead(b"partial")

    monkeypatch.setattr(benchmark.urllib.request, "urlopen", lambda request, timeout=None: Broken())
    with pytest.raises(BenchmarkError):
        fetch_benchmark(by_key("world"), date(2026, 1, 1), date(2026, 1, 6))
