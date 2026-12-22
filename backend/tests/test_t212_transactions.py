import json
from decimal import Decimal

import pytest

from portfolyzer.sources.t212_transactions import (
    TransactionsParseError,
    archive_transactions,
    fetch_transaction_pages,
    load_transactions,
    parse_transactions,
)
from portfolyzer.sources.trading212 import Trading212Client, Trading212Error
from tests.t212_transactions_fixture import item, page


class FakeTransport:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        return self.responses.pop(0)


def client(transport, waits=None, clock=lambda: 1000.0):
    sleep = waits.append if waits is not None else (lambda s: None)
    return Trading212Client("k", "s", transport=transport, sleep=sleep, clock=clock)


def test_types_map_to_directions():
    pages = [page([item("DEPOSIT", 100), item("WITHDRAW", -40), item("TRANSFER", 25), item("TRANSFER", -10), item("FEE", -1)])]
    flows, notes = parse_transactions(pages, "EUR")
    assert [(f.direction, f.amount) for f in flows] == [
        ("in", Decimal("100")), ("out", Decimal("40")), ("in", Decimal("25")), ("out", Decimal("10")),
    ]
    assert notes == []


def test_unknown_type_is_a_note():
    flows, notes = parse_transactions([page([item("BONUS", 5)])], "EUR")
    assert flows == [] and len(notes) == 1 and "BONUS" in notes[0]


def test_paging_follows_next_path():
    transport = FakeTransport(
        (200, {}, page([], "/api/v0/equity/history/transactions?cursor=2&limit=50")),
        (200, {}, page([], "/api/v0/equity/history/transactions?cursor=3&limit=50")),
        (200, {}, page([])),
    )
    pages = fetch_transaction_pages(client(transport))
    assert len(pages) == 3
    assert transport.requests[1].full_url.endswith("cursor=2&limit=50")
    assert transport.requests[2].full_url.endswith("cursor=3&limit=50")
    assert "/api/v0/api/v0" not in transport.requests[1].full_url


def test_repeated_429_waits_within_budget():
    waits = []
    limited = (429, {"x-ratelimit-reset": "1010"}, b"")
    transport = FakeTransport(limited, limited, (200, {}, page([])))
    assert len(fetch_transaction_pages(client(transport, waits), wait_budget=60)) == 1
    assert len(waits) == 2 and sum(waits) <= 60


def test_429_beyond_budget_raises():
    transport = FakeTransport((429, {"x-ratelimit-reset": "1060"}, b""))
    with pytest.raises(Trading212Error):
        fetch_transaction_pages(client(transport), wait_budget=5)


def test_403_names_history_permission():
    transport = FakeTransport((403, {}, b"forbidden"))
    with pytest.raises(Trading212Error, match="history:transactions"):
        fetch_transaction_pages(client(transport))


def test_empty_history_parses_to_no_flows():
    assert parse_transactions([page([])], "EUR") == ([], [])


def test_bad_pages_are_rejected():
    with pytest.raises(TransactionsParseError):
        parse_transactions([b"nope"], "EUR")
    with pytest.raises(TransactionsParseError):
        parse_transactions([b"{}"], "EUR")


def test_archive_roundtrip(tmp_path):
    pages = [page([item("DEPOSIT", 1)], "/x"), page([item("DEPOSIT", 2)])]
    archive_transactions(pages, tmp_path / "t212")
    assert load_transactions(tmp_path / "t212") == pages


def test_non_string_next_path_is_a_trading212_error():
    transport = FakeTransport((200, {}, json.dumps({"items": [], "nextPagePath": 123}).encode()))
    with pytest.raises(Trading212Error, match="next page"):
        fetch_transaction_pages(client(transport))


def test_repeating_next_path_is_a_trading212_error():
    again = "/api/v0/equity/history/transactions?cursor=2&limit=50"
    transport = FakeTransport((200, {}, page([], again)), (200, {}, page([], again)), (200, {}, page([], again)))
    with pytest.raises(Trading212Error, match="repeated"):
        fetch_transaction_pages(client(transport))
    assert len(transport.requests) == 2


def test_page_cap_is_a_trading212_error():
    transport = FakeTransport(*[(200, {}, page([], f"/equity/history/transactions?cursor={n}&limit=50")) for n in range(5)])
    with pytest.raises(Trading212Error, match="more than 3 pages"):
        fetch_transaction_pages(client(transport), max_pages=3)
    assert len(transport.requests) == 3


def test_interest_on_free_cash_is_not_a_flow_and_not_a_note():
    flows, notes = parse_transactions([page([item("INTEREST_ON_FREE_CASH", 0.12), item("DEPOSIT", 100)])], "EUR")
    assert [(f.direction, f.amount) for f in flows] == [("in", Decimal("100"))]
    assert notes == []


def test_repeated_unknown_type_is_one_counted_note():
    flows, notes = parse_transactions([page([item("BONUS", 5), item("BONUS", 6)]), page([item("BONUS", 7)])], "EUR")
    assert flows == []
    assert notes == ["3 Trading 212 transactions of unknown type 'BONUS' were skipped"]
