from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlmodel import Session

from portfolyzer import report, store
from portfolyzer.db import engine
from portfolyzer.refresh import refresh
from portfolyzer.sources.trading212 import Trading212Client
from portfolyzer.tags import DEFAULT_PATH, load_tags
from tests.ecb_fixture import ecb_csv
from tests.trading212_fixture import raw as t212_raw
from tests.zerodha_console_fixture import build_workbook

TAGS = """
instruments:
  US0000TEST01: {name: Acme Corp, asset_class: equity, region: us, exposure_currency: USD}
  IE00TEST0027: {name: World ETF, asset_class: equity, region: global, exposure_currency: USD}
  INETEST00011: {asset_class: equity, region: india, exposure_currency: INR}
  INFTEST00037: {name: Gold ETF, asset_class: gold, region: global, exposure_currency: USD}
"""
# Untagged on purpose: GB00TEST0035 (T212 BRITl_EQ) and INETEST00029 (Zerodha BETAFIN).


def _client():
    responses = t212_raw()
    return Trading212Client("k", "s", transport=lambda req, t: (
        200, {}, responses["positions" if req.full_url.endswith("/positions") else "account_summary"]
    ))


def seed(tmp_path, as_of=date(2026, 11, 30)):
    with Session(engine) as session:
        store.reset(session)
    with Session(engine) as session:
        return refresh(
            session, raw_root=tmp_path / "raw", as_of=as_of, now=datetime(2026, 11, 30, 15, tzinfo=timezone.utc),
            t212_client=_client(), zerodha_file=build_workbook(tmp_path / "holdings-ZZ9999.xlsx"),
            fetch_ecb=lambda d, n: ecb_csv(),
        )


@pytest.fixture
def tags_file():
    DEFAULT_PATH.write_text(TAGS)
    yield DEFAULT_PATH
    DEFAULT_PATH.unlink(missing_ok=True)


# --- tags -------------------------------------------------------------------------------


def test_load_tags(tmp_path):
    path = tmp_path / "instruments.yaml"
    path.write_text(TAGS)
    tags, problems = load_tags(path)
    assert problems == []
    assert tags["INFTEST00037"].asset_class == "gold" and tags["INFTEST00037"].exposure_currency == "USD"
    assert tags["INETEST00011"].name is None


@pytest.mark.parametrize(
    "text, problem",
    [
        ("instruments:\n  INETEST00011: {asset_class: crypto, region: india, exposure_currency: INR}", "asset_class 'crypto'"),
        ("instruments:\n  INETEST00011: {asset_class: equity, region: mars, exposure_currency: INR}", "region 'mars'"),
        ("instruments:\n  INETEST00011: {asset_class: equity, region: india, exposure_currency: rupee}", "not an ISO 4217"),
        ("instruments:\n  INETEST00011: {asset_class: equity, region: india}", "missing exposure_currency"),
        ("instruments:\n  INETEST00011: {asset_class: equity, region: india, exposure_currency: INR, target: 0.3}", "unknown keys target"),
        ("instruments:\n  NOT-AN-ISIN: {asset_class: equity, region: india, exposure_currency: INR}", "not a valid ISIN"),
        ("instruments: [1, 2]", "expected a top-level 'instruments:' mapping"),
        ("instruments: {a: [", "not valid YAML"),
    ],
)
def test_invalid_tags_are_reported_not_guessed(tmp_path, text, problem):
    path = tmp_path / "instruments.yaml"
    path.write_text(text)
    tags, problems = load_tags(path)
    assert tags == {}
    assert any(problem in p for p in problems), problems


def test_missing_tags_file(tmp_path):
    tags, problems = load_tags(tmp_path / "nope.yaml")
    assert tags == {} and "not found" in problems[0]


# --- report -------------------------------------------------------------------------------


def test_portfolio_report_matches_refresh_and_adds_exposure(tmp_path, tags_file):
    result = seed(tmp_path)
    with Session(engine) as session:
        data = report.portfolio(session)

    assert data["as_of"] == "2026-11-30" and data["fx_date"] == "2026-11-30"
    assert Decimal(data["total_eur"]) == result.valuation.total_eur  # same valuation code as refresh
    assert len(data["holdings"]) == 7
    assert all(isinstance(h["quantity"], str) for h in data["holdings"])  # exact decimals, as strings

    # Every exposure dimension adds up to the total (nothing dropped, nothing double counted).
    for dim, buckets in data["exposure"].items():
        assert sum(Decimal(b["eur_value"]) for b in buckets) == Decimal(data["total_eur"]), dim
    asset = {b["key"]: b for b in data["exposure"]["asset_class"]}
    assert set(asset) == {"equity", "gold", "cash", "unclassified"}
    assert asset["cash"]["eur_value"] == "2500.00"
    currencies = {b["key"] for b in data["exposure"]["exposure_currency"]}
    assert "EUR" in currencies  # T212 cash counts as EUR exposure
    assert data["unclassified"] == ["BETAFIN", "BRITl_EQ"]

    acme = [h for h in data["holdings"] if h["isin"] == "US0000TEST01"]
    assert {h["listing_symbol"] for h in acme} == {"ACME_US_EQ", "ACMEd_EQ"}
    assert all(h["name"] == "Acme Corp" for h in acme)  # tag name wins over broker name
    assert all(h["tags"]["exposure_currency"] == "USD" for h in acme)  # even the EUR-listed one

    zerodha = next(a for a in data["accounts"] if a["name"] == "Zerodha")
    assert zerodha["base_currency"] == "INR" and set(zerodha["local_holdings"]) == {"INR"}
    assert zerodha["prices"] == [{"source": "Zerodha Console (previous trading day's close)", "as_of": "2026-11-30"}]
    assert sum(Decimal(a["eur_total"]) for a in data["accounts"]) == Decimal(data["total_eur"])
    assert Decimal(data["holdings_eur"]) + Decimal(data["cash_eur"]) == Decimal(data["total_eur"])
    assert data["cash_eur"] == "2500.00"
    assert "Zerodha cash is not tracked (not in the holdings export)" in data["notes"]
    assert data["config_problems"] == []

    # Broker extras (M7): T212 opened date + EUR values; Zerodha long-term quantity; never invented.
    acme_usd = next(h for h in data["holdings"] if h["listing_symbol"] == "ACME_US_EQ")
    assert acme_usd["opened_at"] == "2026-11-02T07:00:00"  # stored as UTC
    assert acme_usd["broker"]["currency"] == "EUR" and acme_usd["broker"]["fx_impact"] == "-0.42"
    acme_eur = next(h for h in data["holdings"] if h["listing_symbol"] == "ACMEd_EQ")
    assert acme_eur["broker"]["fx_impact"] is None  # EUR listing: no currency effect reported
    beta = next(h for h in data["holdings"] if h["listing_symbol"] == "BETAFIN")
    assert beta["long_term_quantity"] == "20" and beta["broker"] is None and beta["opened_at"] is None


def test_snapshots_series(tmp_path):
    first = seed(tmp_path)
    with Session(engine) as session:
        series = report.snapshots(session)
    assert series == [{"as_of": "2026-11-30", "version": "1", "major": True, "fx_date": "2026-11-30",
                       "total_eur": str(first.valuation.total_eur), "unvalued": 0,
                       "net_worth_eur": None, "net_worth_unvalued": None,
                       "accounts": {name: str(acc.eur_total)
                                    for name, acc in sorted(first.valuation.accounts.items())},
                       "total_change_eur": None,
                       "account_changes": {name: None for name in first.valuation.accounts}}]
    assert len(series[0]["accounts"]) == 2


def test_snapshot_changes_skip_gaps():
    rows = [
        {"total_eur": "100.00", "accounts": {"A": "100.00"}},
        {"total_eur": "150.50", "accounts": {"A": "90.00", "B": "60.50"}},
        {"total_eur": "95.00", "accounts": {"A": "95.00"}},
        {"total_eur": "160.00", "accounts": {"A": "100.00", "B": "60.00"}},
    ]
    report._add_changes(rows)
    assert [r["total_change_eur"] for r in rows] == [None, "50.50", "-55.50", "65.00"]
    assert [r["account_changes"] for r in rows] == [
        {"A": None},
        {"A": "-10.00", "B": None},          # B's first appearance: no change
        {"A": "5.00"},                       # B missing: no entry, no zero
        {"A": "5.00", "B": "-0.50"},         # B compared with its last value, across the gap
    ]


def test_report_without_tags_marks_everything_unclassified(tmp_path):
    seed(tmp_path)
    with Session(engine) as session:
        data = report.portfolio(session)
    assert len(data["unclassified"]) == 7
    assert "not found" in data["config_problems"][0]


# --- API ------------------------------------------------------------------------------------


def test_api_without_snapshots(client):
    with Session(engine) as session:
        store.reset(session)
    response = client.get("/api/portfolio")
    assert response.status_code == 404
    assert "make refresh" in response.json()["detail"]
    assert client.get("/api/snapshots").json() == []


def test_api_portfolio_and_snapshots(client, tmp_path, tags_file):
    seed(tmp_path)
    response = client.get("/api/portfolio")
    assert response.status_code == 200
    body = response.json()
    assert body["as_of"] == "2026-11-30" and len(body["holdings"]) == 7
    assert client.get("/api/portfolio", params={"as_of": "2026-11-30"}).status_code == 200
    assert client.get("/api/portfolio", params={"as_of": "2020-01-01"}).status_code == 404
    assert client.get("/api/portfolio", params={"as_of": "yesterday"}).status_code == 422
    assert [s["as_of"] for s in client.get("/api/snapshots").json()] == ["2026-11-30"]


def test_api_is_read_only(client):
    for path in ("/api/portfolio", "/api/snapshots"):
        assert client.post(path).status_code == 403  # write guard (no X-Portfolyzer header)
        local = {"x-portfolyzer": "1"}
        assert client.post(path, headers=local).status_code == 405  # past the guard: no write route
        assert client.delete(path, headers=local).status_code == 405


def test_committed_example_tags_file_is_valid():
    # Names with commas must be quoted in YAML flow mappings; this caught a real mistake once.
    from portfolyzer.config import REPO_ROOT

    tags, problems = load_tags(REPO_ROOT / "config" / "instruments.example.yaml")
    assert problems == [] and len(tags) == 5


def test_treemap_tiles(tmp_path, tags_file):
    seed(tmp_path)
    with Session(engine) as session:
        data = report.portfolio(session)
    tm = data["treemap"]
    assert set(tm) == {"account", "asset_class", "exposure_currency"}
    for dim, groups in tm.items():
        # Every grouping covers the whole total, exactly (holdings + cash, nothing counted twice).
        assert sum(Decimal(g["eur_value"]) for g in groups) == Decimal(data["total_eur"]), dim
        for g in groups:
            assert sum(Decimal(t["eur_value"]) for t in g["tiles"]) == Decimal(g["eur_value"])

    t212 = next(g for g in tm["account"] if g["key"] == "Trading 212")
    acme = next(t for t in t212["tiles"] if t["isin"] == "US0000TEST01")
    assert acme["symbols"] == ["ACME_US_EQ", "ACMEd_EQ"]  # two listings, one tile
    cash = next(t for t in t212["tiles"] if t["kind"] == "cash")
    assert cash["pnl_pct"] is None and cash["eur_value"] == "2500.00"

    # Single listing: tile P&L % equals the holding's own-currency P&L %.
    world = next(t for g in tm["asset_class"] for t in g["tiles"] if t["isin"] == "IE00TEST0027")
    world_row = next(h for h in data["holdings"] if h["isin"] == "IE00TEST0027")
    assert world["pnl_pct"] == world_row["local_pnl_pct"]
    # Untagged holdings sit in an explicit "unclassified" group, never dropped.
    assert any(g["key"] == "unclassified" for g in tm["asset_class"])
    assert {g["key"] for g in tm["exposure_currency"]} >= {"USD", "EUR"}


def test_currency_effect_and_holding_age(tmp_path, tags_file):
    seed(tmp_path)
    with Session(engine) as session:
        data = report.portfolio(session)
    ce = data["currency_effect"]
    assert ce["currency"] == "EUR" and ce["source"].startswith("Trading 212")
    # Identity: P&L = price part + currency part, per position and in total.
    for row in ce["positions"]:
        fx = Decimal(row["fx_impact"] or 0)
        assert Decimal(row["price_effect"]) + fx == Decimal(row["pnl"])
    assert Decimal(ce["price_effect"]) + Decimal(ce["fx_impact"]) == Decimal(ce["pnl"])
    assert Decimal(ce["fx_impact"]) == Decimal("-0.42") + Decimal("0.10")  # ACME_US_EQ + BRITl_EQ
    eur_listing = next(r for r in ce["positions"] if r["listing_symbol"] == "ACMEd_EQ")
    assert eur_listing["fx_impact"] is None  # not applicable, shown as such (counted as 0 in totals)
    # EUR-listed but USD-exposed (per tags): its currency effect is inside the price, and we say so.
    assert [h["listing_symbol"] for h in ce["hidden_in_price"]] == ["ACMEd_EQ", "WRLDa_EQ"]
    assert {h["exposure_currency"] for h in ce["hidden_in_price"]} == {"USD"}

    acme = next(h for h in data["holdings"] if h["listing_symbol"] == "ACME_US_EQ")
    assert acme["held_days"] == 28  # opened 2026-11-02, snapshot 2026-11-30
    beta = next(h for h in data["holdings"] if h["listing_symbol"] == "BETAFIN")
    assert beta["held_days"] is None  # Zerodha: no purchase dates (by decision)


def test_currency_effect_absent_without_trading212(tmp_path):
    with Session(engine) as session:
        store.reset(session)
    with Session(engine) as session:
        refresh(
            session, raw_root=tmp_path / "raw", as_of=date(2026, 11, 30), now=datetime(2026, 11, 30, tzinfo=timezone.utc),
            t212_client=None, zerodha_file=build_workbook(tmp_path / "holdings-ZZ9999.xlsx"), fetch_ecb=lambda d, n: ecb_csv(),
        )
        assert report.portfolio(session)["currency_effect"] is None
