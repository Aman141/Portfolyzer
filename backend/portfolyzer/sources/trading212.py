"""Trading 212 public API (read-only): client, raw archiving and parser.

Facts (docs.trading212.com, plus a real response checked on 2026-12-02; see plan.md M2):
- Auth is HTTP Basic with API key as username and API secret as password.
- ``GET /equity/account/summary`` (scope ``account``, 1 req/5 s) returns the
  account currency, totalValue, cash parts and investment totals.
- ``GET /equity/positions`` (scope ``portfolio``, 1 req/1 s) returns one item
  per listing, with ``instrument.{ticker,isin,name,currency}``.
  ``averagePricePaid``/``currentPrice`` are in the *instrument* currency, and
  ``walletImpact`` holds value/cost/P&L in the *account* currency. The
  instruments metadata endpoint is not needed, because positions already carry
  ISIN and currency.
- Prices carry no timestamp, so the fetch time is the price time.
- LSE instruments can be quoted in GBX (pence); these are normalised to GBP.
"""

import base64
import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Callable, Optional

LIVE_URL = "https://live.trading212.com/api/v0"
ENDPOINTS = {
    "account_summary": "/equity/account/summary",
    "positions": "/equity/positions",
}
PRICE_SOURCE = "trading212_api"

ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
CURRENCY_RE = re.compile(r"^[A-Z]{3}$")

CENT = Decimal("0.01")
# The account summary's investment totals sit below the sum of the positions by
# ~0.15% of the value of non-account-currency positions. This matches T212's FX
# fee exactly on real data (2026-12-02). That is a hypothesis, not documented,
# so the check allows up to 0.16% of such positions and rejects bigger gaps,
# e.g. a missing position.
FX_FEE_TOLERANCE = Decimal("0.0016")


# --- client -------------------------------------------------------------------

Transport = Callable[[urllib.request.Request, float], tuple[int, dict, bytes]]


class Trading212Error(RuntimeError):
    pass


def _urllib_transport(request: urllib.request.Request, timeout: float) -> tuple[int, dict, bytes]:
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, dict(response.headers.items()), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()) if exc.headers else {}, exc.read()


class Trading212Client:
    def __init__(
        self,
        api_key: str,
        api_secret: str,
        *,
        base_url: str = LIVE_URL,
        transport: Transport = _urllib_transport,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
        max_wait_seconds: float = 60,
        timeout_seconds: float = 30,
    ):
        token = base64.b64encode(f"{api_key}:{api_secret}".encode()).decode()
        self._authorization = f"Basic {token}"
        self._base_url = base_url.rstrip("/")
        self._transport = transport
        self._sleep = sleep
        self._clock = clock
        self._max_wait = max_wait_seconds
        self._timeout = timeout_seconds

    def __repr__(self) -> str:  # never expose credentials
        return f"Trading212Client(base_url={self._base_url!r})"

    def get(self, path: str) -> bytes:
        request = urllib.request.Request(
            self._base_url + path,
            headers={"Authorization": self._authorization, "Accept": "application/json"},
        )
        for attempt in (1, 2):
            try:
                status, headers, body = self._transport(request, self._timeout)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                reason = getattr(exc, "reason", exc)
                raise Trading212Error(f"could not reach Trading 212 ({type(exc).__name__}: {reason})") from None
            if status == 200:
                return body
            if status == 429 and attempt == 1:
                wait = self._retry_after(headers)
                if wait <= self._max_wait:
                    self._sleep(wait)
                    continue
            raise Trading212Error(_explain(status, path, body))
        raise AssertionError("unreachable")

    def get_with_budget(self, path: str, budget: float) -> tuple[bytes, float]:
        """Like `get`, but retries 429 as long as the total wait stays within `budget` seconds.

        Returns the body and the seconds spent waiting.
        """
        request = urllib.request.Request(
            self._base_url + path,
            headers={"Authorization": self._authorization, "Accept": "application/json"},
        )
        waited = 0.0
        while True:
            try:
                status, headers, body = self._transport(request, self._timeout)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                reason = getattr(exc, "reason", exc)
                raise Trading212Error(f"could not reach Trading 212 ({type(exc).__name__}: {reason})") from None
            if status == 200:
                return body, waited
            if status == 429:
                wait = self._retry_after(headers)
                if waited + wait <= budget:
                    self._sleep(wait)
                    waited += wait
                    continue
            raise Trading212Error(_explain(status, path, body))

    def fetch_raw(self) -> dict[str, bytes]:
        return {name: self.get(path) for name, path in ENDPOINTS.items()}

    def _retry_after(self, headers: dict) -> float:
        lowered = {k.lower(): v for k, v in headers.items()}
        try:
            reset = float(lowered["x-ratelimit-reset"])  # epoch seconds
            return max(1.0, reset - self._clock() + 0.5)
        except (KeyError, ValueError):
            return 5.0


def _explain(status: int, path: str, body: bytes) -> str:
    detail = body.decode("utf-8", errors="replace").strip()[:200]
    if status == 401:
        return (
            "Trading 212 rejected the credentials (401). Check T212_API_KEY / T212_API_SECRET in .env, "
            "and that the key belongs to the live (not practice) Invest account."
        )
    if status == 403 and "/history/" in path:
        return (
            f"Trading 212 refused {path} (403): {detail or 'missing permission'}. "
            "The key needs the history:transactions permission to read deposits and withdrawals."
        )
    if status == 403:
        return f"Trading 212 refused {path} (403): {detail or 'missing permission'}. The key needs read scopes account + portfolio."
    if status == 429:
        return f"Trading 212 rate limit hit on {path} (429); try again in a minute."
    return f"Trading 212 returned HTTP {status} for {path}: {detail}"


def archive_raw(raw: dict[str, bytes], directory: Path) -> Path:
    """Store the responses byte-for-byte; `refresh --rebuild` re-parses these."""
    directory.mkdir(parents=True, exist_ok=True)
    for name, body in raw.items():
        (directory / f"{name}.json").write_bytes(body)
    return directory


def load_archive(directory: Path) -> dict[str, bytes]:
    return {name: (directory / f"{name}.json").read_bytes() for name in ENDPOINTS}


# --- parser -------------------------------------------------------------------


@dataclass(frozen=True)
class Trading212Position:
    ticker: str  # listing, e.g. "ABCd_EQ"; one ISIN can have several
    isin: str
    name: str
    currency: str  # instrument currency; GBX already converted to GBP
    quantity: Decimal
    avg_price: Decimal  # in `currency`
    current_price: Decimal  # in `currency`
    # As reported by T212 in the account currency (cost at historical FX):
    value_in_account_currency: Decimal
    cost_in_account_currency: Decimal
    fx_impact: Optional[Decimal]
    opened_at: Optional[datetime] = None  # `createdAt`: when the position was opened


@dataclass(frozen=True)
class Trading212Snapshot:
    account_currency: str
    fetched_at: datetime
    positions: list[Trading212Position]
    cash: Decimal  # account currency: available + reserved for orders + in pies
    warnings: list[str] = field(default_factory=list)
    price_source: str = PRICE_SOURCE


class Trading212ParseError(ValueError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("Trading 212 response rejected:\n- " + "\n- ".join(problems))


class _Missing(Exception):
    pass


def parse_trading212(raw: dict[str, bytes | str], fetched_at: datetime) -> Trading212Snapshot:
    problems: list[str] = []
    try:
        summary = _load(raw["account_summary"])
        positions_json = _load(raw["positions"])
    except KeyError as exc:
        raise Trading212ParseError([f"missing response {exc.args[0]!r}"]) from None
    except ValueError as exc:
        raise Trading212ParseError([f"invalid JSON ({exc})"]) from None

    try:
        account_currency = _text(summary, "currency", "account summary")
        total_value = _num(summary, "totalValue", "account summary")
        cash_parts = {k: _num(summary, f"cash.{k}", "account summary") for k in ("availableToTrade", "reservedForOrders", "inPies")}
        invested = {k: _num(summary, f"investments.{k}", "account summary") for k in ("currentValue", "totalCost", "unrealizedProfitLoss")}
    except _Missing as exc:
        raise Trading212ParseError([str(exc)]) from None
    if not CURRENCY_RE.match(account_currency):
        raise Trading212ParseError([f"account summary: invalid currency {account_currency!r}"])
    if not isinstance(positions_json, list):
        raise Trading212ParseError(["positions response is not a list"])

    positions = []
    for index, item in enumerate(positions_json):
        position = _parse_position(index, item, account_currency, problems)
        if position is not None:
            positions.append(position)

    tickers = [p.ticker for p in positions]
    for ticker in sorted({t for t in tickers if tickers.count(t) > 1}):
        problems.append(f"position {ticker}: listed twice")

    cash = sum(cash_parts.values(), Decimal(0))
    if not problems:
        _check_summary(positions, account_currency, total_value, cash, invested, problems)
    if problems:
        raise Trading212ParseError(problems)

    warnings = []
    if cash < 0:
        warnings.append(f"cash balance is negative ({cash} {account_currency})")
    return Trading212Snapshot(
        account_currency=account_currency, fetched_at=fetched_at, positions=positions, cash=cash, warnings=warnings
    )


def _load(body: bytes | str):
    # Every JSON number becomes an exact Decimal; no float ever exists.
    return json.loads(body, parse_float=Decimal, parse_int=Decimal)


def _lookup(obj, dotted: str, where: str):
    value = obj
    for part in dotted.split("."):
        if not isinstance(value, dict) or part not in value:
            raise _Missing(f"{where}: field {dotted!r} missing")
        value = value[part]
    return value


def _num(obj, dotted: str, where: str, *, nullable: bool = False) -> Optional[Decimal]:
    value = _lookup(obj, dotted, where)
    if value is None and nullable:
        return None
    if not isinstance(value, Decimal) or not value.is_finite():
        raise _Missing(f"{where}: field {dotted!r} is not a number ({value!r})")
    return value


def _text(obj, dotted: str, where: str) -> str:
    value = _lookup(obj, dotted, where)
    if not isinstance(value, str) or not value.strip():
        raise _Missing(f"{where}: field {dotted!r} is not a non-empty string")
    return value.strip()


def _parse_position(index, item, account_currency, problems) -> Optional[Trading212Position]:
    instrument = item.get("instrument") if isinstance(item, dict) else None
    ticker = instrument.get("ticker") if isinstance(instrument, dict) else None
    where = f"position {ticker}" if isinstance(ticker, str) and ticker else f"position #{index + 1}"
    try:
        ticker = _text(item, "instrument.ticker", where)
        isin = _text(item, "instrument.isin", where)
        name = _text(item, "instrument.name", where)
        currency = _text(item, "instrument.currency", where)
        quantity = _num(item, "quantity", where)
        in_pies = _num(item, "quantityInPies", where)
        current_price = _num(item, "currentPrice", where)
        avg_price = _num(item, "averagePricePaid", where)
        wallet_currency = _text(item, "walletImpact.currency", where)
        value = _num(item, "walletImpact.currentValue", where)
        cost = _num(item, "walletImpact.totalCost", where)
        pnl = _num(item, "walletImpact.unrealizedProfitLoss", where)
        fx_impact = _num(item, "walletImpact.fxImpact", where, nullable=True)
    except _Missing as exc:
        problems.append(str(exc))
        return None
    opened_at = None
    if item.get("createdAt") is not None:
        try:
            opened_at = datetime.fromisoformat(str(item["createdAt"]))
        except ValueError:
            problems.append(f"{where}: createdAt {item['createdAt']!r} is not an ISO 8601 timestamp")
            return None

    before = len(problems)
    if not ISIN_RE.match(isin):
        problems.append(f"{where}: invalid ISIN {isin!r}")
    if not CURRENCY_RE.match(currency):
        problems.append(f"{where}: invalid currency {currency!r}")
    if wallet_currency != account_currency:
        problems.append(f"{where}: walletImpact currency {wallet_currency} differs from account currency {account_currency}")
    if quantity <= 0:
        problems.append(f"{where}: quantity must be positive, got {quantity}")
    if in_pies != 0:
        problems.append(
            f"{where}: quantityInPies is {in_pies}; pies are not supported yet "
            "(unclear whether quantity includes it, so the response is rejected rather than guessed)"
        )
    if current_price <= 0:
        problems.append(f"{where}: currentPrice must be positive, got {current_price}")
    if avg_price < 0:
        problems.append(f"{where}: averagePricePaid is negative ({avg_price})")
    if abs(value - cost - pnl) > CENT:
        problems.append(f"{where}: walletImpact currentValue − totalCost ≠ unrealizedProfitLoss")
    if currency == account_currency:
        if abs(quantity * current_price - value) > CENT:
            problems.append(f"{where}: quantity × currentPrice = {quantity * current_price:.4f} ≠ walletImpact.currentValue {value}")
        if abs(quantity * avg_price - cost) > CENT:
            problems.append(f"{where}: quantity × averagePricePaid = {quantity * avg_price:.4f} ≠ walletImpact.totalCost {cost}")
    if len(problems) > before:
        return None

    if currency == "GBX":  # LSE pence → pounds
        currency, current_price, avg_price = "GBP", current_price / 100, avg_price / 100

    return Trading212Position(
        ticker=ticker, isin=isin, name=name, currency=currency, quantity=quantity, avg_price=avg_price,
        current_price=current_price, value_in_account_currency=value, cost_in_account_currency=cost, fx_impact=fx_impact,
        opened_at=opened_at,
    )


def _check_summary(positions, account_currency, total_value, cash, invested, problems):
    if abs(total_value - (invested["currentValue"] + cash)) > CENT:
        problems.append(f"account summary: totalValue {total_value} ≠ investments.currentValue + cash ({invested['currentValue'] + cash})")

    foreign = [p for p in positions if p.currency != account_currency]
    slack = CENT * (len(positions) + 1)
    value_tolerance = FX_FEE_TOLERANCE * sum((p.value_in_account_currency for p in foreign), Decimal(0)) + slack
    cost_tolerance = FX_FEE_TOLERANCE * sum((p.cost_in_account_currency for p in foreign), Decimal(0)) + slack
    for label, total, tolerance in (
        ("currentValue", sum((p.value_in_account_currency for p in positions), Decimal(0)), value_tolerance),
        ("totalCost", sum((p.cost_in_account_currency for p in positions), Decimal(0)), cost_tolerance),
    ):
        if abs(total - invested[label]) > tolerance:
            problems.append(
                f"positions add up to {label} {total} but the account summary says {invested[label]} "
                f"(allowed gap {tolerance:.2f}); missing or extra positions?"
            )
