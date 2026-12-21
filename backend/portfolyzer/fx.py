"""ECB euro foreign exchange reference rates.

Source: ECB Data Portal SDMX API, dataset EXR, daily series ``D.<CCY>.EUR.SP00.A``.
Each row's OBS_VALUE is **units of CURRENCY per 1 EUR**, published on TARGET
business days around 16:00 CET. To value a snapshot dated D we use the latest
ECB date ≤ D (weekends, holidays and "before publication" fall back to the
previous business day), and that date is recorded with the snapshot.

The request always asks for a fixed set of currencies (plus any others the
portfolio needs), so it does not reveal which currencies are held.
"""

import csv
import io
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Callable, Iterable, Optional

from portfolyzer.numbers import NotANumber, to_decimal

SOURCE = "ecb"
BASE = "EUR"
STANDARD_CURRENCIES = ("USD", "GBP", "INR", "CHF", "CAD")
LOOKBACK_DAYS = 10
STALE_AFTER_DAYS = 4
URL = (
    "https://data-api.ecb.europa.eu/service/data/EXR/D.{currencies}.EUR.SP00.A"
    "?startPeriod={start}&endPeriod={end}&format=csvdata"
)


class FxError(RuntimeError):
    pass


@dataclass(frozen=True)
class FxRates:
    """Rates for one ECB date: units of currency per 1 EUR."""

    date: date
    rates: dict[str, Decimal]
    source: str = SOURCE
    warnings: list[str] = field(default_factory=list)

    def rate(self, currency: str) -> Optional[Decimal]:
        return Decimal(1) if currency == BASE else self.rates.get(currency)


def currencies_to_request(needed: Iterable[str]) -> list[str]:
    return sorted(set(STANDARD_CURRENCIES) | {c for c in needed if c != BASE})


def fetch_ecb_csv(as_of: date, needed: Iterable[str] = (), *, timeout: float = 30) -> bytes:
    url = URL.format(
        currencies="+".join(currencies_to_request(needed)),
        start=(as_of - timedelta(days=LOOKBACK_DAYS)).isoformat(),
        end=as_of.isoformat(),
    )
    request = urllib.request.Request(url, headers={"Accept": "text/csv", "User-Agent": "portfolyzer"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        raise FxError(f"ECB returned HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise FxError(f"could not reach the ECB ({type(exc).__name__}: {getattr(exc, 'reason', exc)})") from None


EcbFetcher = Callable[[date, Iterable[str]], bytes]


def _rows_by_date(body: bytes | str) -> dict[date, dict[str, Decimal]]:
    text = body.decode("utf-8-sig") if isinstance(body, bytes) else body
    by_date: dict[date, dict[str, Decimal]] = {}
    for line_no, row in enumerate(csv.DictReader(io.StringIO(text)), start=2):
        try:
            currency, denom = row["CURRENCY"], row["CURRENCY_DENOM"]
            period, value, unit_mult = row["TIME_PERIOD"], row["OBS_VALUE"], row.get("UNIT_MULT", "0")
        except KeyError as exc:
            raise FxError(f"ECB CSV line {line_no}: column {exc.args[0]} missing") from None
        if denom != BASE:
            raise FxError(f"ECB CSV line {line_no}: rate is against {denom}, expected EUR")
        if unit_mult not in ("", "0"):
            raise FxError(f"ECB CSV line {line_no}: unexpected UNIT_MULT {unit_mult}")
        if not value:
            continue  # no observation that day
        try:
            rate = to_decimal(value)
            day = date.fromisoformat(period)
        except (NotANumber, ValueError) as exc:
            raise FxError(f"ECB CSV line {line_no}: {exc}") from None
        if rate <= 0:
            raise FxError(f"ECB CSV line {line_no}: non-positive rate {rate}")
        by_date.setdefault(day, {})[currency] = rate
    return by_date


def parse_ecb_csv(body: bytes | str, as_of: date, needed: Iterable[str] = ()) -> FxRates:
    by_date = _rows_by_date(body)
    candidates = [d for d in by_date if d <= as_of]
    if not candidates:
        raise FxError(f"no ECB rates on or before {as_of}")
    chosen = max(candidates)
    rates = by_date[chosen]

    warnings = []
    if (as_of - chosen).days > STALE_AFTER_DAYS:
        warnings.append(f"ECB rates are from {chosen}, {(as_of - chosen).days} days before {as_of}")
    missing = sorted({c for c in needed if c != BASE} - set(rates))
    if missing:
        warnings.append(f"no ECB rate for {', '.join(missing)} on {chosen}; those positions are unvalued")
    return FxRates(date=chosen, rates=rates, warnings=warnings)


HISTORY_LOOKBACK_DAYS = 10


def fetch_ecb_history(start: date, end: date, needed: Iterable[str] = (), *, timeout: float = 30) -> bytes:
    """Daily rates from ``start`` minus a lookback (so a weekend start still has a prior rate) to ``end``."""
    url = URL.format(
        currencies="+".join(currencies_to_request(needed)),
        start=(start - timedelta(days=HISTORY_LOOKBACK_DAYS)).isoformat(),
        end=end.isoformat(),
    )
    request = urllib.request.Request(url, headers={"Accept": "text/csv", "User-Agent": "portfolyzer"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        raise FxError(f"ECB returned HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise FxError(f"could not reach the ECB ({type(exc).__name__}: {getattr(exc, 'reason', exc)})") from None


EcbHistoryFetcher = Callable[[date, date, Iterable[str]], bytes]


@dataclass(frozen=True)
class FxHistory:
    """Rates for many ECB dates: units of currency per 1 EUR."""

    by_date: dict[date, dict[str, Decimal]]

    def rate_on(self, currency: str, day: date) -> Optional[Decimal]:
        if currency == BASE:
            return Decimal(1)
        for published in sorted((d for d in self.by_date if d <= day), reverse=True):
            if currency in self.by_date[published]:
                return self.by_date[published][currency]
        return None


def parse_ecb_history(body: bytes | str) -> FxHistory:
    return FxHistory(by_date=_rows_by_date(body))
