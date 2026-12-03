import base64
import urllib.error
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from portfolyzer.sources.trading212 import (
    Trading212Client,
    Trading212Error,
    Trading212ParseError,
    archive_raw,
    load_archive,
    parse_trading212,
)
from tests.trading212_fixture import default_positions, position, raw, summary_for

FETCHED = datetime(2026, 12, 2, 14, 30, tzinfo=timezone.utc)
KEY, SECRET = "test-key-123", "test-secret-456"


def parse(**kwargs):
    return parse_trading212(raw(**kwargs), FETCHED)


def rejected(**kwargs) -> str:
    with pytest.raises(Trading212ParseError) as info:
        parse(**kwargs)
    return str(info.value)


# --- parser: happy path ----------------------------------------------------------


def test_parses_positions_and_cash_exactly():
    snap = parse()
    assert snap.account_currency == "EUR"
    assert snap.fetched_at == FETCHED
    assert snap.price_source == "trading212_api"
    assert snap.cash == Decimal("2500")
    assert snap.warnings == []
    assert [p.ticker for p in snap.positions] == ["ACME_US_EQ", "ACMEd_EQ", "WRLDa_EQ", "BRITl_EQ"]

    acme = snap.positions[0]
    assert acme.isin == "US0000TEST01"
    assert acme.currency == "USD"
    # Parsed straight from JSON text into Decimal: no float rounding anywhere.
    assert acme.avg_price == Decimal("100.12345678") and isinstance(acme.avg_price, Decimal)
    assert acme.quantity == Decimal("2.5")
    assert acme.fx_impact == Decimal("-0.42")
    assert snap.positions[2].quantity == Decimal("31.41592653")


def test_same_isin_through_two_listings_is_kept_separate():
    snap = parse()
    listings = [(p.ticker, p.currency) for p in snap.positions if p.isin == "US0000TEST01"]
    assert listings == [("ACME_US_EQ", "USD"), ("ACMEd_EQ", "EUR")]


def test_gbx_prices_are_converted_to_gbp():
    brit = parse().positions[3]
    assert brit.currency == "GBP"
    assert brit.current_price == Decimal("2.6")
    assert brit.avg_price == Decimal("2.505")


def test_cash_includes_reserved_and_pie_cash():
    positions = default_positions()
    assert parse(positions=positions, summary=summary_for(positions, cash=("10.5", "2", "0.25"))).cash == Decimal("12.75")


def test_negative_cash_warns():
    positions = default_positions()
    snap = parse(positions=positions, summary=summary_for(positions, cash=("-29.5", "0", "0")))
    assert any("negative" in w for w in snap.warnings)


def test_no_positions():
    snap = parse(positions=[])
    assert snap.positions == [] and snap.cash == Decimal("2500")


# --- parser: consistency checks -------------------------------------------------


def test_summary_gap_within_fx_fee_is_accepted():
    # Built with T212's 0.15% FX fee deducted in the summary (as observed for real).
    parse()


def test_missing_position_is_rejected_by_summary_check():
    positions = default_positions()
    summary = summary_for(positions)
    message = rejected(positions=positions[1:], summary=summary)
    assert "missing or extra positions?" in message


def test_total_value_must_equal_investments_plus_cash():
    positions = default_positions()
    summary = summary_for(positions)
    summary["totalValue"] += Decimal("5")
    assert "totalValue" in rejected(positions=positions, summary=summary)


def test_wallet_pnl_identity():
    positions = default_positions()
    positions[0]["walletImpact"]["unrealizedProfitLoss"] += Decimal("3")
    assert "position ACME_US_EQ: walletImpact currentValue − totalCost ≠ unrealizedProfitLoss" in rejected(
        positions=positions, summary=summary_for(default_positions())
    )


def test_same_currency_value_must_match_quantity_times_price():
    positions = default_positions()
    positions[2]["currentPrice"] = Decimal("17.5")
    assert "position WRLDa_EQ: quantity × currentPrice" in rejected(positions=positions, summary=summary_for(default_positions()))


def test_quantity_in_pies_is_rejected_not_guessed():
    positions = default_positions()
    positions[1]["quantityInPies"] = Decimal("0.5")
    assert "position ACMEd_EQ: quantityInPies is 0.5" in rejected(positions=positions, summary=summary_for(positions))


def test_duplicate_listing_is_rejected():
    positions = default_positions()
    positions.append(position("WRLDa_EQ", "IE00TEST0027", "EUR", "1", "16", "16.5"))
    assert "position WRLDa_EQ: listed twice" in rejected(positions=positions, summary=summary_for(positions))


def test_all_problems_reported_together():
    positions = default_positions()
    positions[0]["instrument"]["isin"] = "BAD"
    positions[2]["quantity"] = Decimal("0")
    message = rejected(positions=positions, summary=summary_for(default_positions()))
    assert "position ACME_US_EQ: invalid ISIN 'BAD'" in message
    assert "position WRLDa_EQ: quantity must be positive" in message


def test_missing_field_is_reported():
    positions = default_positions()
    del positions[1]["averagePricePaid"]
    assert "position ACMEd_EQ: field 'averagePricePaid' missing" in rejected(positions=positions, summary=summary_for(default_positions()))


def test_wallet_currency_must_be_account_currency():
    positions = default_positions()
    positions[0]["walletImpact"]["currency"] = "USD"
    assert "walletImpact currency USD differs" in rejected(positions=positions, summary=summary_for(default_positions()))


def test_invalid_json():
    with pytest.raises(Trading212ParseError, match="invalid JSON"):
        parse_trading212({"account_summary": b"{", "positions": b"[]"}, FETCHED)


def test_archive_round_trip_is_byte_exact(tmp_path):
    responses = raw()
    directory = archive_raw(responses, tmp_path / "2026-12-02" / "trading212")
    assert load_archive(directory) == responses


# --- client ------------------------------------------------------------------------


class FakeTransport:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def client(transport, **kwargs):
    return Trading212Client(KEY, SECRET, transport=transport, sleep=kwargs.pop("sleep", lambda s: None), **kwargs)


def test_uses_http_basic_auth_with_key_and_secret():
    transport = FakeTransport((200, {}, b"{}"))
    client(transport).get("/equity/account/summary")
    request = transport.requests[0]
    expected = "Basic " + base64.b64encode(f"{KEY}:{SECRET}".encode()).decode()
    assert request.get_header("Authorization") == expected
    assert request.full_url == "https://live.trading212.com/api/v0/equity/account/summary"


def test_fetch_raw_returns_bytes_per_endpoint():
    transport = FakeTransport((200, {}, b'{"a": 1}'), (200, {}, b"[]"))
    assert client(transport).fetch_raw() == {"account_summary": b'{"a": 1}', "positions": b"[]"}
    assert [r.full_url.rsplit("/v0", 1)[1] for r in transport.requests] == ["/equity/account/summary", "/equity/positions"]


def test_rate_limit_waits_until_reset_then_retries():
    waits = []
    transport = FakeTransport((429, {"x-ratelimit-reset": "1005"}, b""), (200, {}, b"[]"))
    assert client(transport, sleep=waits.append, clock=lambda: 1000.0).get("/equity/positions") == b"[]"
    assert waits == [5.5]


def test_rate_limit_gives_up_after_one_retry():
    transport = FakeTransport((429, {}, b""), (429, {}, b""))
    with pytest.raises(Trading212Error, match="rate limit"):
        client(transport).get("/equity/positions")


@pytest.mark.parametrize(
    "status, body, expected",
    [
        (401, b"Bad API key", "rejected the credentials"),
        (403, b"Scope( portfolio ) missing for API key", "Scope( portfolio ) missing"),
        (500, b"oops", "HTTP 500"),
    ],
)
def test_errors_are_explained_without_leaking_credentials(status, body, expected):
    with pytest.raises(Trading212Error) as info:
        client(FakeTransport((status, {}, body))).get("/equity/positions")
    message = str(info.value)
    assert expected in message
    assert KEY not in message and SECRET not in message
    assert base64.b64encode(f"{KEY}:{SECRET}".encode()).decode() not in message


def test_network_failure_is_wrapped():
    with pytest.raises(Trading212Error, match="could not reach Trading 212"):
        client(FakeTransport(urllib.error.URLError("no route"))).get("/equity/positions")


def test_repr_hides_credentials():
    text = repr(client(FakeTransport()))
    assert KEY not in text and SECRET not in text


# --- opened date (M7) ---------------------------------------------------------------


def test_opened_date_is_parsed_with_its_offset():
    acme = parse().positions[0]
    assert acme.opened_at.isoformat() == "2026-11-02T09:00:00+02:00"


def test_missing_opened_date_is_none_not_guessed():
    positions = default_positions()
    del positions[1]["createdAt"]
    assert parse(positions=positions, summary=summary_for(positions)).positions[1].opened_at is None


def test_malformed_opened_date_is_rejected():
    positions = default_positions()
    positions[1]["createdAt"] = "last tuesday"
    assert "position ACMEd_EQ: createdAt 'last tuesday' is not an ISO 8601 timestamp" in rejected(
        positions=positions, summary=summary_for(positions)
    )
