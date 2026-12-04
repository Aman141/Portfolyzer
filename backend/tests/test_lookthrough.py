import io
from datetime import date, datetime, timezone
from decimal import Decimal

import openpyxl
import pytest
from sqlmodel import Session, select

from portfolyzer import report, store
from portfolyzer.db import engine
from portfolyzer.etf import EtfError, parse
from portfolyzer.models import EtfConstituent
from portfolyzer.refresh import backfill_etfs, rebuild, refresh
from portfolyzer.report import _round_to_total
from portfolyzer.sources.trading212 import Trading212Client
from portfolyzer.tags import DEFAULT_PATH, load_tags
from tests.ecb_fixture import ecb_csv
from tests.trading212_fixture import raw as t212_raw
from tests.zerodha_console_fixture import build_workbook

ETF = "IE00TEST0027"  # the fixture's EUR-listed "World" ETF (WRLDa_EQ)
URL = "https://www.ssga.com/test/holdings-daily-emea-en-wrld-gy.xlsx"
NOV30 = date(2026, 11, 30)


def ssga_xlsx(isin=ETF, as_of="27-Nov-2026", rows=None):
    """Synthetic file in SSGA's layout: header block, table, cash lines, disclaimer."""
    rows = rows if rows is not None else [
        ("US0000TEST01", "Acme Corp", "USD", 60.0, "United States", "Information Technology"),
        ("US0000TEST19", "Bolt Industries", "USD", 25.5, "United States", "Industrials"),
        ("JP0000TEST05", "Cherry Foods", "JPY", 14.49, "Japan", "Consumer Staples"),
    ]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "holdings"
    ws.append(["Fund Name:", "Synthetic World UCITS ETF"])
    ws.append(["ISIN:", isin])
    ws.append(["Ticker Symbol:", "WRLD GY"])
    ws.append(["Holdings As Of:", as_of])
    ws.append([])
    ws.append(["ISIN", "SEDOL", "Security Name", "Currency", "Number of Shares", "Percent of Fund",
               "Trade Country Name", "Local Price", "Sector Classification", "Industry Classification", "Base Market Value"])
    for i, name, ccy, weight, country, sector in rows:
        ws.append([i, "X", name, ccy, 100, weight, country, 1.0, sector, "Ind", 1.0])
    ws.append(["Unassigned", "Unassigned", "U.S. Dollar", "USD", 5, "-", "United States", 1.0, "Unassigned", "Unassigned", 5])
    ws.append(["Marketing communication: lorem ipsum disclaimer text"])
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


TAGS = f"""
instruments:
  US0000TEST01: {{name: "Acme Corp", asset_class: equity, region: us, exposure_currency: USD, sector: Information Technology}}
  {ETF}: {{name: "World ETF", asset_class: equity, region: global, exposure_currency: USD, lookthrough: {{issuer: ssga, url: "{URL}"}}}}
  GB00TEST0035: {{name: "Brit Fund", asset_class: equity, region: europe, exposure_currency: GBP, fund: true}}
  INETEST00011: {{asset_class: equity, region: india, exposure_currency: INR, sector: Materials}}
  INFTEST00037: {{name: "Gold ETF", asset_class: gold, region: global, exposure_currency: USD}}
"""


# --- parser ------------------------------------------------------------------------------


def test_parse_ssga_layout():
    h = parse("ssga", ssga_xlsx(), ETF)
    assert (h.issuer, h.as_of, len(h.constituents)) == ("ssga", date(2026, 11, 27), 3)
    assert h.constituents[0].weight == Decimal("60.0") and h.constituents[0].sector == "Information Technology"
    assert h.other_weight == Decimal("0.01")  # cash lines and the disclaimer are not constituents


@pytest.mark.parametrize("body, expected, message", [
    (lambda: ssga_xlsx(isin="IE00OTHER001"), ETF, "file is for ISIN IE00OTHER001"),
    (lambda: ssga_xlsx(as_of="soon"), ETF, "Holdings As Of"),
    (lambda: ssga_xlsx(rows=[("US0000TEST01", "Acme", "USD", 40.0, "US", "Energy")]), ETF, "add up to 40%"),
    (lambda: b"<html>not a file</html>", ETF, "not a readable XLSX"),
])
def test_parse_rejects_wrong_files(body, expected, message):
    with pytest.raises(EtfError, match=message):
        parse("ssga", body(), expected)


def test_tag_validation(tmp_path):
    path = tmp_path / "t.yaml"
    path.write_text(
        "instruments:\n"
        "  US0000TEST01: {asset_class: equity, region: us, exposure_currency: USD, sector: Tech}\n"
        f"  {ETF}: {{asset_class: equity, region: us, exposure_currency: USD, lookthrough: {{issuer: ssga, url: 'https://evil.example/x'}}}}\n"
        "  INETEST00011: {asset_class: equity, region: india, exposure_currency: INR, fund: yes-please}\n"
    )
    tags, problems = load_tags(path)
    assert tags == {}
    assert any("not a GICS sector" in p for p in problems)
    assert any("must start with https://www.ssga.com/" in p for p in problems)
    assert any("fund must be true or false" in p for p in problems)


def test_round_to_total_is_exact():
    parts = {"a": Decimal("1.005"), "b": Decimal("2.005"), "c": Decimal("3.000")}
    rounded = _round_to_total(parts, Decimal("6.01"))
    assert sum(rounded.values()) == Decimal("6.01") and all(v == v.quantize(Decimal("0.01")) for v in rounded.values())


# --- refresh, archive, report ---------------------------------------------------------------


def _client():
    r = t212_raw()
    return Trading212Client("k", "s", transport=lambda q, t: (200, {}, r["positions" if q.full_url.endswith("/positions") else "account_summary"]))


@pytest.fixture
def snapshot_with_etf(tmp_path):
    with Session(engine) as session:
        store.reset(session)
    fetched = []

    def fetch(url):
        fetched.append(url)
        return ssga_xlsx()

    sources = {ETF: {"issuer": "ssga", "url": URL}, "IE00NOTHELD1": {"issuer": "ssga", "url": URL + "?not-held"}}
    with Session(engine) as session:
        result = refresh(
            session, raw_root=tmp_path / "raw", as_of=NOV30, now=datetime(2026, 12, 1, tzinfo=timezone.utc),
            t212_client=_client(), zerodha_file=build_workbook(tmp_path / "h.xlsx"), fetch_ecb=lambda d, n: ecb_csv(),
            fetch_etf=fetch, etf_sources=sources,
        )
    DEFAULT_PATH.write_text(TAGS)
    yield result, fetched, tmp_path / "raw"
    DEFAULT_PATH.unlink(missing_ok=True)


def test_only_held_etfs_are_fetched_and_archived(snapshot_with_etf):
    _, fetched, raw = snapshot_with_etf
    assert fetched == [URL]  # IE00NOTHELD1 is not in the portfolio: never requested
    assert (raw / "2026-11-30" / "etf" / f"{ETF}.xlsx").is_file()


def test_lookthrough_report(snapshot_with_etf):
    result, _, raw = snapshot_with_etf
    with Session(engine) as session:
        lt = report.portfolio(session)["lookthrough"]
    total = result.valuation.total_eur
    for view in ("sectors", "sectors_direct"):
        assert sum(Decimal(b["eur_value"]) for b in lt[view]) == total, view  # exact, nothing lost
    direct = {b["key"] for b in lt["sectors_direct"]}
    assert {"Funds (not split)", "Commodities", "Cash", "Information Technology", "Materials"} <= direct
    split = {b["key"] for b in lt["sectors"]}
    assert {"Industrials", "Consumer Staples", "Other inside ETFs"} <= split

    acme = next(c for c in lt["top_companies"] if c["isin"] == "US0000TEST01")
    world_value = next(v.eur_value for v in result.valuation.holdings if v.holding.isin == ETF)
    assert acme["via"] == [{"etf": "World ETF", "eur_value": str((world_value * Decimal("0.6")).quantize(Decimal("0.01")))}]
    assert Decimal(acme["direct"]) > 0  # ACME_US_EQ + ACMEd_EQ held directly: one company line
    assert Decimal(acme["eur_value"]) == Decimal(acme["direct"]) + Decimal(acme["via_total"])
    etfs = {e["isin"]: e for e in lt["etfs"]}
    assert etfs[ETF]["looked_through"] is True and etfs[ETF]["holdings_as_of"] == "2026-11-27"
    assert etfs["GB00TEST0035"]["looked_through"] is False  # tagged fund without a source


def test_etf_failure_is_soft_and_rebuild_reproduces(tmp_path, snapshot_with_etf):
    _, _, raw = snapshot_with_etf
    with Session(engine) as session:
        before = sorted((c.isin, c.weight) for c in session.exec(select(EtfConstituent)))
        rebuild(session, raw)
        assert sorted((c.isin, c.weight) for c in session.exec(select(EtfConstituent))) == before

    def broken(url):
        raise EtfError("HTTP 503")

    with Session(engine) as session:
        result = refresh(
            session, raw_root=tmp_path / "raw2", as_of=NOV30, now=datetime(2026, 12, 1, tzinfo=timezone.utc),
            t212_client=_client(), zerodha_file=None, fetch_ecb=lambda d, n: ecb_csv(),
            fetch_etf=broken, etf_sources={ETF: {"issuer": "ssga", "url": URL}},
        )
    assert result.snapshot.as_of == NOV30  # the snapshot still exists
    assert any("ETF look-through" in n and "HTTP 503" in n for n in result.notes)


def test_backfill_etfs(tmp_path):
    with Session(engine) as session:
        store.reset(session)
        refresh(
            session, raw_root=tmp_path / "raw", as_of=NOV30, now=datetime(2026, 12, 1, tzinfo=timezone.utc),
            t212_client=_client(), zerodha_file=None, fetch_ecb=lambda d, n: ecb_csv(),
        )
    done = backfill_etfs(tmp_path / "raw", lambda url: ssga_xlsx(), {ETF: {"issuer": "ssga", "url": URL}})
    assert [(name, count) for name, count, _ in done] == [("2026-11-30", 1)]
    assert backfill_etfs(tmp_path / "raw", lambda url: ssga_xlsx(), {ETF: {"issuer": "ssga", "url": URL}}) == []
