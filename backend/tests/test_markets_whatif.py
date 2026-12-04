import json
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlmodel import Session, select

from portfolyzer import markets, report, store
from portfolyzer.db import engine
from portfolyzer.markets import MARKETS, MarketError, fetch_all, parse_level
from portfolyzer.models import MarketLevel
from portfolyzer.refresh import backfill_markets, rebuild, refresh
from portfolyzer.sources.trading212 import Trading212Client
from tests.ecb_fixture import ecb_csv
from tests.trading212_fixture import raw as t212_raw
from tests.zerodha_console_fixture import build_workbook

SPEC = {m.key: m for m in MARKETS}
NOV27, NOV30 = date(2026, 11, 27), date(2026, 11, 30)


# --- synthetic market data (made-up levels) ------------------------------------------------

def fred_csv(points):
    return ("observation_date,X\n" + "".join(f"{d},{v}\n" for d, v in points)).encode()


def yahoo_json(points, gmtoffset=19800):
    stamps = [int(datetime(d.year, d.month, d.day, 3, 45, tzinfo=timezone.utc).timestamp()) for d, _ in points]
    return json.dumps({"chart": {"result": [{
        "meta": {"gmtoffset": gmtoffset},
        "timestamp": stamps,
        "indicators": {"quote": [{"close": [v for _, v in points]}]},
    }]}}).encode()


def fake_fetch(level_on_27=100.0, level_on_30=110.0, fail=()):
    def fetch(market, as_of):
        if market.key in fail:
            raise MarketError(f"{market.name}: HTTP 503")
        points = [(date(2026, 11, 26), level_on_27 - 1), (NOV27, level_on_27), (NOV30, level_on_30)]
        return fred_csv(points) if market.source == "fred" else yahoo_json(points)
    return fetch


# --- parsing -----------------------------------------------------------------------------


def test_fred_uses_last_close_on_or_before_and_skips_gaps():
    body = b"observation_date,SP500\n2026-11-26,6900.5\n2026-11-27,.\n2026-11-28,\n2026-12-01,7000\n"
    level = parse_level(SPEC["sp500"], body, date(2026, 11, 30))
    assert (level.on, level.close) == (date(2026, 11, 26), Decimal("6900.5"))


def test_yahoo_uses_exchange_local_day_and_skips_nulls():
    points = [(NOV27, 25000.5), (NOV30, None)]
    level = parse_level(SPEC["nifty50"], yahoo_json(points), NOV30)
    assert (level.on, level.close, level.currency) == (NOV27, Decimal("25000.5"), "INR")


def test_yahoo_float_noise_is_normalised():
    level = parse_level(SPEC["msci_world"], yahoo_json([(NOV27, 200.5500030517578)]), NOV30)
    assert str(level.close) == "200.55"


def test_no_close_before_as_of_is_an_error():
    with pytest.raises(ValueError, match="no close on or before"):
        parse_level(SPEC["sp500"], fred_csv([(NOV30, 1)]), NOV27)


def test_fetch_all_is_soft():
    raw, notes = fetch_all(NOV30, fake_fetch(fail={"gold"}))
    assert set(raw) == {m.key for m in MARKETS} - {"gold"}
    assert notes == ["Market context: Gold (COMEX futures) not available (Gold (COMEX futures): HTTP 503)"]


def test_market_list_is_fixed_not_derived_from_holdings():
    assert [m.key for m in MARKETS] == ["msci_world", "sp500", "nasdaq100", "nifty50", "gold"]


# --- refresh, archive, rebuild, report ------------------------------------------------------


@pytest.fixture
def two_snapshots(tmp_path):
    with Session(engine) as session:
        store.reset(session)
    responses = t212_raw()
    client = Trading212Client("k", "s", transport=lambda r, t: (
        200, {}, responses["positions" if r.full_url.endswith("/positions") else "account_summary"]))
    for as_of in (NOV27, NOV30):
        with Session(engine) as session:
            refresh(
                session, raw_root=tmp_path / "raw", as_of=as_of, now=datetime(2026, 12, 1, tzinfo=timezone.utc),
                t212_client=client, zerodha_file=build_workbook(tmp_path / "holdings-ZZ9999.xlsx"),
                fetch_ecb=lambda d, n: ecb_csv(), fetch_markets=fake_fetch(fail={"gold"}),
            )
    return tmp_path / "raw"


def test_markets_are_archived_stored_and_rebuilt(two_snapshots):
    archive = two_snapshots / "2026-11-30" / "markets"
    assert sorted(p.name for p in archive.iterdir()) == ["msci_world.json", "nasdaq100.csv", "nifty50.json", "sp500.csv"]
    manifest = json.loads((two_snapshots / "2026-11-30" / "manifest.json").read_text())
    assert manifest["market_notes"][0].startswith("Market context: Gold")

    def levels():
        with Session(engine) as session:
            return sorted((m.key, m.close_on, m.close) for m in session.exec(select(MarketLevel)))

    before = levels()
    assert len(before) == 8  # 4 markets × 2 snapshots
    with Session(engine) as session:
        rebuild(session, two_snapshots)
    assert levels() == before


def test_report_markets_card(two_snapshots):
    with Session(engine) as session:
        data = report.portfolio(session)
    m = data["markets"]
    assert (m["from"], m["to"]) == ("2026-11-27", "2026-11-30")
    sp = next(i for i in m["items"] if i["key"] == "sp500")
    assert sp["prev"] == {"on": "2026-11-27", "close": "100.0"} and sp["cur"]["close"] == "110.0"
    assert sp["change_pct"] == "10.00"
    assert "gold" not in [i["key"] for i in m["items"]]  # failed source: absent, never zero
    fx = {f["currency"]: f for f in m["fx"]}
    assert fx["USD"]["currency_vs_eur_pct"] == "0.93"   # 1.09 → 1.08 per EUR: USD strengthened
    assert fx["INR"]["currency_vs_eur_pct"] == "-4.00"  # 96 → 100 per EUR: INR weakened
    assert "Market context: Gold (COMEX futures) not available (Gold (COMEX futures): HTTP 503)" in data["notes"]


def test_first_snapshot_has_no_comparison(tmp_path):
    with Session(engine) as session:
        store.reset(session)
        refresh(
            session, raw_root=tmp_path / "raw", as_of=NOV30, now=datetime(2026, 12, 1, tzinfo=timezone.utc),
            t212_client=None, zerodha_file=build_workbook(tmp_path / "h.xlsx"),
            fetch_ecb=lambda d, n: ecb_csv(), fetch_markets=fake_fetch(),
        )
        m = report.portfolio(session)["markets"]
    assert m["from"] is None
    assert all(i["prev"] is None and i["change_pct"] is None and i["cur"] for i in m["items"])


def test_backfill_only_touches_archives_without_market_data(tmp_path):
    with Session(engine) as session:
        store.reset(session)
        refresh(  # an "old" archive, made before M13 (no fetch_markets)
            session, raw_root=tmp_path / "raw", as_of=NOV27, now=datetime(2026, 12, 1, tzinfo=timezone.utc),
            t212_client=None, zerodha_file=build_workbook(tmp_path / "h.xlsx"), fetch_ecb=lambda d, n: ecb_csv(),
        )
    old_holdings = (tmp_path / "raw" / "2026-11-27" / "zerodha" / "holdings.xlsx").read_bytes()
    done = backfill_markets(tmp_path / "raw", fake_fetch())
    assert [(name, count) for name, count, _ in done] == [("2026-11-27", 5)]
    assert (tmp_path / "raw" / "2026-11-27" / "zerodha" / "holdings.xlsx").read_bytes() == old_holdings
    assert backfill_markets(tmp_path / "raw", fake_fetch()) == []  # idempotent


# --- what-if -----------------------------------------------------------------------------------


def test_whatif_per_currency(two_snapshots, tmp_path):
    from portfolyzer.tags import DEFAULT_PATH

    DEFAULT_PATH.write_text("instruments:\n  US0000TEST01: {asset_class: equity, region: us, exposure_currency: USD}\n")
    try:
        with Session(engine) as session:
            data = report.portfolio(session)
    finally:
        DEFAULT_PATH.unlink()
    w = data["whatif"]
    assert w["base"] == "EUR" and [c["currency"] for c in w["currencies"]] == ["USD"]  # EUR cash is not at risk
    usd = w["currencies"][0]
    assert Decimal(usd["eur_per_pct"]) == (Decimal(usd["eur_value"]) / 100).quantize(Decimal("0.0001"))
    # Untagged holdings are not guessed into a currency; reported separately.
    assert Decimal(w["unclassified_eur"]) > 0
    eur_exposure = next(b for b in data["exposure"]["exposure_currency"] if b["key"] == "EUR")
    assert Decimal(usd["eur_value"]) + Decimal(w["unclassified_eur"]) + Decimal(eur_exposure["eur_value"]) == Decimal(data["total_eur"])
