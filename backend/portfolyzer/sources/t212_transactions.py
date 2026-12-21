"""Trading 212 transaction history (deposits, withdrawals): fetch, archive and parse.

``GET /equity/history/transactions`` is cursor-paged; each page has ``items`` and
``nextPagePath`` (null on the last page). Pages are archived byte-for-byte.
"""

import json
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from portfolyzer.cashflows import Flow
from portfolyzer.sources.trading212 import PRICE_SOURCE, Trading212Client, Trading212Error

TRANSACTIONS_PATH = "/equity/history/transactions?limit=50"
API_PREFIX = "/api/v0"
NOT_A_FLOW = {"FEE"}


class TransactionsParseError(ValueError):
    pass


def fetch_transaction_pages(client: Trading212Client, *, wait_budget: float = 300.0) -> list[bytes]:
    pages: list[bytes] = []
    path: str | None = TRANSACTIONS_PATH
    remaining = wait_budget
    while path:
        body, waited = client.get_with_budget(path, remaining)
        remaining -= waited
        pages.append(body)
        try:
            next_path = json.loads(body).get("nextPagePath")
        except (ValueError, AttributeError):
            raise Trading212Error("Trading 212 returned an unreadable transactions page") from None
        if next_path and next_path.startswith(API_PREFIX):
            next_path = next_path[len(API_PREFIX):]
        path = next_path or None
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
    for number, body in enumerate(pages, start=1):
        try:
            data = json.loads(body, parse_float=Decimal, parse_int=Decimal)
        except ValueError:
            raise TransactionsParseError(f"transactions page {number} is not JSON") from None
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise TransactionsParseError(f"transactions page {number} has no items list")
        for item in data["items"]:
            flow = _parse_item(item, account_currency, notes)
            if flow is not None:
                flows.append(flow)
    flows.sort(key=lambda f: f.on)
    return flows, notes


def _parse_item(item, account_currency: str, notes: list[str]) -> Flow | None:
    if not isinstance(item, dict):
        notes.append("a Trading 212 transaction was skipped: not an object")
        return None
    kind = item.get("type")
    if kind in NOT_A_FLOW:
        return None
    if kind not in ("DEPOSIT", "WITHDRAW", "TRANSFER"):
        notes.append(f"a Trading 212 transaction of unknown type {kind!r} was skipped")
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
