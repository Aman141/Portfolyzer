"""Trading 212 transaction history (deposits, withdrawals): fetch, archive and parse.

``GET /equity/history/transactions`` is cursor-paged; each page has ``items`` and
``nextPagePath`` (null on the last page). Pages are archived byte-for-byte.
"""

import json
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from collections import Counter
from pathlib import Path

from portfolyzer.cashflows import Flow
from portfolyzer.sources.trading212 import PRICE_SOURCE, Trading212Client, Trading212Error

TRANSACTIONS_PATH = "/equity/history/transactions?limit=50"
API_PREFIX = "/api/v0"
NOT_A_FLOW = {"FEE", "INTEREST_ON_FREE_CASH"}  # costs and earnings: they show in the value, not in money in or out
MAX_PAGES = 1000  # 50 per page: far more history than any account has; a guard against a runaway cursor


class TransactionsParseError(ValueError):
    pass


def fetch_transaction_pages(
    client: Trading212Client, *, wait_budget: float = 300.0, max_pages: int = MAX_PAGES
) -> list[bytes]:
    """Every page, following ``nextPagePath``. A malformed or repeating cursor, or more than `max_pages`
    pages, is a Trading212Error (the refresh then falls back to an earlier archive's pages)."""
    pages: list[bytes] = []
    path: str | None = TRANSACTIONS_PATH
    seen = {path}
    remaining = wait_budget
    while path:
        if len(pages) >= max_pages:
            raise Trading212Error(f"Trading 212 returned more than {max_pages} pages of transactions; stopped there")
        body, waited = client.get_with_budget(path, remaining)
        remaining -= waited
        pages.append(body)
        try:
            next_path = json.loads(body).get("nextPagePath")
        except (ValueError, AttributeError):
            raise Trading212Error("Trading 212 returned an unreadable transactions page") from None
        if next_path is None or next_path == "":
            break
        if not isinstance(next_path, str):
            raise Trading212Error("Trading 212 returned a transactions page with an unreadable next page link")
        if next_path.startswith(API_PREFIX):
            next_path = next_path[len(API_PREFIX):]
        if next_path in seen:
            raise Trading212Error("Trading 212 repeated a transactions page link; stopped to avoid a loop")
        seen.add(next_path)
        path = next_path
    return pages


def archive_transactions(pages: list[bytes], directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for old in directory.glob("page-*.json"):
        old.unlink()
    for number, body in enumerate(pages, start=1):
        (directory / f"page-{number:03d}.json").write_bytes(body)


def load_transactions(directory: Path) -> list[bytes]:
    return [path.read_bytes() for path in sorted(directory.glob("page-*.json"))]


def parse_transactions(pages: list[bytes], account_currency: str) -> tuple[list[Flow], list[str]]:
    flows: list[Flow] = []
    notes: list[str] = []
    unknown: Counter[str] = Counter()
    for number, body in enumerate(pages, start=1):
        try:
            data = json.loads(body, parse_float=Decimal, parse_int=Decimal)
        except ValueError:
            raise TransactionsParseError(f"transactions page {number} is not JSON") from None
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise TransactionsParseError(f"transactions page {number} has no items list")
        for item in data["items"]:
            flow = _parse_item(item, account_currency, notes, unknown)
            if flow is not None:
                flows.append(flow)
    for kind, count in unknown.items():
        notes.append(
            f"a Trading 212 transaction of unknown type {kind!r} was skipped" if count == 1
            else f"{count} Trading 212 transactions of unknown type {kind!r} were skipped"
        )
    flows.sort(key=lambda f: f.on)
    return flows, notes


def _parse_item(item, account_currency: str, notes: list[str], unknown: Counter[str]) -> Flow | None:
    if not isinstance(item, dict):
        notes.append("a Trading 212 transaction was skipped: not an object")
        return None
    kind = item.get("type")
    if kind in NOT_A_FLOW:
        return None
    if kind not in ("DEPOSIT", "WITHDRAW", "TRANSFER"):
        unknown[str(kind)] += 1
        return None
    try:
        amount = Decimal(item["amount"])
        when = datetime.fromisoformat(str(item["dateTime"]).replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError, InvalidOperation):
        notes.append(f"a Trading 212 {kind} transaction was skipped: unreadable amount or date")
        return None
    if amount == 0 or not amount.is_finite():
        notes.append(f"a Trading 212 {kind} transaction was skipped: zero or invalid amount")
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    if kind == "DEPOSIT":
        direction = "in"
    elif kind == "WITHDRAW":
        direction = "out"
    else:
        direction = "in" if amount > 0 else "out"
    return Flow(
        on=when.astimezone(timezone.utc).date(),
        direction=direction,
        amount=abs(amount),
        currency=item.get("currency") or account_currency,
        source=PRICE_SOURCE,
    )
