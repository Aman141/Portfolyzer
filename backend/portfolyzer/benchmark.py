"""ETF comparison: daily prices of a few fixed ETFs, to replay the owner's deposits into (roadmap step 3).

The list is FIXED in code, never derived from holdings. A request names one of three ETFs and a date range that
starts on 1 January of the year of the first deposit, so it reveals nothing about what the owner holds and only
the year they started. Source: Yahoo Finance chart endpoint (unofficial, may change), the dividend- and
split-adjusted close (`adjclose`). Raw responses are archived under data/raw/<date>/benchmarks/ (public data).
The range starts on 15 December of the year before (a deposit on 1 January, when no exchange trades, still finds
the previous close) and ends on the day of the request. A failure never blocks a refresh: that comparison is simply
"not available" and noted.
"""

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Callable, Optional

from portfolyzer.numbers import NotANumber, to_decimal

TIMEOUT = 20
ATTEMPTS = 2  # one retry after a timeout
PRICE_DP = Decimal("0.0001")


@dataclass(frozen=True)
class Benchmark:
    key: str
    name: str
    symbol: str
    currency: str

    @property
    def filename(self) -> str:
        return f"{self.key}.json"


BENCHMARKS = (
    Benchmark("world", "World ETF (iShares Core MSCI World, Xetra)", "EUNL.DE", "EUR"),
    Benchmark("sp500", "S&P 500 ETF (iShares Core S&P 500, Xetra)", "SXR8.DE", "EUR"),
    Benchmark("nifty50", "Nifty 50 ETF (Nippon India Nifty BeES, NSE)", "NIFTYBEES.NS", "INR"),
)
ACCOUNT_BENCHMARKS: dict[str, tuple[str, ...]] = {"Trading 212": ("world", "sp500"), "Zerodha": ("nifty50",)}
TOTALS: tuple[tuple[tuple[str, str], str], ...] = (
    (("world", "nifty50"), "World ETF + Nifty 50 ETF"),
    (("sp500", "nifty50"), "S&P 500 ETF + Nifty 50 ETF"),
)


class BenchmarkError(RuntimeError):
    pass


BenchmarkFetcher = Callable[[Benchmark, date, date], bytes]
Prices = list[tuple[date, Decimal]]


def _epoch(day: date) -> int:
    return int(datetime.combine(day, time.min, timezone.utc).timestamp())


def url(b: Benchmark, earliest: date, as_of: date) -> str:
    query = urllib.parse.urlencode({
        "period1": _epoch(date(earliest.year - 1, 12, 15)),
        "period2": _epoch(as_of + timedelta(days=1)),
        "interval": "1d",
        "events": "div",
        "includeAdjustedClose": "true",
    })
    return f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(b.symbol, safe='')}?{query}"


def fetch_benchmark(b: Benchmark, earliest: date, as_of: date, *, timeout: float = TIMEOUT) -> bytes:
    request = urllib.request.Request(url(b, earliest, as_of), headers={"User-Agent": "portfolyzer"})
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            raise BenchmarkError(f"HTTP {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
            if attempt == ATTEMPTS:
                raise BenchmarkError(type(exc).__name__) from None
    raise BenchmarkError("not fetched")  # unreachable: the loop returns or raises


def parse_prices(body: bytes | str) -> Prices:
    """Adjusted closes by exchange-local trading day, oldest first. Raises ValueError when unusable."""
    try:
        text = body.decode("utf-8-sig") if isinstance(body, bytes) else body
        result = json.loads(text)["chart"]["result"][0]
        offset = timedelta(seconds=int(result["meta"].get("gmtoffset", 0)))
        stamps = result.get("timestamp") or []
        closes = result["indicators"]["adjclose"][0]["adjclose"]
        points = []
        for ts, close in zip(stamps, closes):
            if close is None:
                continue  # a gap or half day: the previous close stands
            price = to_decimal(close).quantize(PRICE_DP)
            if price <= 0:
                raise ValueError(f"non-positive price {price}")
            points.append(((datetime.fromtimestamp(ts, timezone.utc) + offset).date(), price))
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError, TypeError, AttributeError,
            OverflowError, OSError, NotANumber) as exc:
        raise ValueError(f"not a Yahoo chart response ({type(exc).__name__})") from None
    if not points:
        raise ValueError("no prices")
    return sorted(points)


def price_on(points: Prices, day: date) -> Optional[tuple[date, Decimal]]:
    """The last price on or before `day`; None when there is none."""
    eligible = [p for p in points if p[0] <= day]
    return max(eligible) if eligible else None


def fetch_all(earliest: date, as_of: date, fetch: BenchmarkFetcher,
              only: Optional[set[str]] = None) -> tuple[dict[str, bytes], list[str]]:
    """Soft: whatever could be fetched and parsed, plus one note per failure. Never raises."""
    raw, notes = {}, []
    for b in BENCHMARKS:
        if only is not None and b.key not in only:
            continue
        try:
            body = fetch(b, earliest, as_of)
            parse_prices(body)  # only archive what parses
            raw[b.key] = body
        except Exception as exc:  # noqa: BLE001 - soft by contract: any failure is a note, never a failed refresh
            notes.append(f"ETF comparison: {b.name} not available ({exc or type(exc).__name__})")
    return raw, notes
