"""Market context: a few index levels at each snapshot date (plan.md M13).

Context only, never compared with the portfolio. The list is FIXED (never derived from
holdings), so requests reveal nothing about what you own. Sources, verified 2026-12-04:
- FRED (St. Louis Fed, official public CSV): S&P 500, Nasdaq 100.
- Yahoo Finance chart endpoint (unofficial, may change): Nifty 50, MSCI World (via the
  URTH ETF, USD), gold (COMEX futures, USD). Stooq was rejected: it now serves a bot
  challenge instead of data.

Raw responses are archived under data/raw/<date>/markets/ (public data). A failure here
never blocks a refresh: the item is simply "not available" and noted.
"""

import csv
import io
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Callable, Optional

from portfolyzer.numbers import NotANumber, to_decimal

WINDOW_DAYS = 20  # enough to find the last close on or before the snapshot date
YAHOO_DP = Decimal("0.01")  # float32 carries ~7 significant digits; index levels are quoted to 2 dp


@dataclass(frozen=True)
class Market:
    key: str
    name: str
    currency: str
    source: str  # "fred" | "yahoo"
    series: str  # FRED series id or Yahoo symbol

    @property
    def filename(self) -> str:
        return f"{self.key}.{'csv' if self.source == 'fred' else 'json'}"


MARKETS = (
    Market("msci_world", "MSCI World (URTH ETF)", "USD", "yahoo", "URTH"),
    Market("sp500", "S&P 500", "USD", "fred", "SP500"),
    Market("nasdaq100", "Nasdaq 100", "USD", "fred", "NASDAQ100"),
    Market("nifty50", "Nifty 50", "INR", "yahoo", "^NSEI"),
    Market("gold", "Gold (COMEX futures)", "USD", "yahoo", "GC=F"),
)


@dataclass(frozen=True)
class Level:
    key: str
    name: str
    currency: str
    source: str
    on: date  # date of the close used (last one on or before the snapshot date)
    close: Decimal


class MarketError(RuntimeError):
    pass


def _url(market: Market, as_of: date) -> str:
    start = as_of - timedelta(days=WINDOW_DAYS)
    if market.source == "fred":
        query = urllib.parse.urlencode({"id": market.series, "cosd": start.isoformat(), "coed": as_of.isoformat()})
        return f"https://fred.stlouisfed.org/graph/fredgraph.csv?{query}"
    period1 = int(datetime.combine(start, time.min, timezone.utc).timestamp())
    period2 = int(datetime.combine(as_of + timedelta(days=1), time.min, timezone.utc).timestamp())
    symbol = urllib.parse.quote(market.series, safe="")
    return f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?period1={period1}&period2={period2}&interval=1d"


def fetch_market(market: Market, as_of: date, *, timeout: float = 20) -> bytes:
    request = urllib.request.Request(_url(market, as_of), headers={"User-Agent": "portfolyzer"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        raise MarketError(f"{market.name}: HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise MarketError(f"{market.name}: {type(exc).__name__}") from None


MarketFetcher = Callable[[Market, date], bytes]


def fetch_all(as_of: date, fetch: MarketFetcher = fetch_market) -> tuple[dict[str, bytes], list[str]]:
    """Soft: returns whatever could be fetched plus one note per failure."""
    raw, notes = {}, []
    for market in MARKETS:
        try:
            body = fetch(market, as_of)
            parse_level(market, body, as_of)  # only archive what parses
            raw[market.key] = body
        except (MarketError, ValueError, KeyError, TypeError) as exc:
            notes.append(f"Market context: {market.name} not available ({exc})")
    return raw, notes


def parse_level(market: Market, body: bytes | str, as_of: date) -> Level:
    """The last close on or before `as_of`. Raises ValueError if there is none."""
    text = body.decode("utf-8-sig") if isinstance(body, bytes) else body
    points = _fred(text) if market.source == "fred" else _yahoo(text)
    eligible = [(d, v) for d, v in points if d <= as_of]
    if not eligible:
        raise ValueError(f"no close on or before {as_of}")
    on, close = max(eligible)
    if close <= 0:
        raise ValueError(f"non-positive close {close}")
    return Level(market.key, market.name, market.currency, market.source, on, close)


def _fred(text: str) -> list[tuple[date, Decimal]]:
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or len(rows[0]) < 2:
        raise ValueError("not a FRED CSV")
    points = []
    for row in rows[1:]:
        if len(row) < 2 or row[1].strip() in ("", "."):
            continue  # holiday / missing observation
        try:
            points.append((date.fromisoformat(row[0]), to_decimal(row[1])))
        except (ValueError, NotANumber):
            raise ValueError(f"bad FRED row {row!r}") from None
    return points


def _yahoo(text: str) -> list[tuple[date, Decimal]]:
    result = json.loads(text)["chart"]["result"][0]
    offset = timedelta(seconds=int(result["meta"].get("gmtoffset", 0)))
    stamps = result.get("timestamp") or []
    closes = result["indicators"]["quote"][0]["close"]
    points = []
    for ts, close in zip(stamps, closes):
        if close is None:
            continue
        day = (datetime.fromtimestamp(ts, timezone.utc) + offset).date()  # exchange-local trading day
        # Yahoo serves float32-derived values (200.55 arrives as 200.5500030517578): normalise to 2 dp.
        points.append((day, to_decimal(close).quantize(YAHOO_DP)))
    return points


def load_levels(directory, as_of: date) -> tuple[list[Level], list[str]]:
    """Parse an archived markets/ folder; unparseable files become notes, never errors."""
    levels, notes = [], []
    for market in MARKETS:
        path = directory / market.filename
        if not path.is_file():
            continue
        try:
            levels.append(parse_level(market, path.read_bytes(), as_of))
        except (ValueError, KeyError, TypeError) as exc:
            notes.append(f"Market context: archived {market.name} unreadable ({exc})")
    return levels, notes


def change_pct(before: Optional[Decimal], after: Optional[Decimal]) -> Optional[Decimal]:
    if before is None or after is None or not before:
        return None
    return ((after - before) / before * 100).quantize(Decimal("0.01"))
