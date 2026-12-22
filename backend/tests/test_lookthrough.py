import io
import json
from datetime import date, datetime, timezone
from decimal import Decimal

import openpyxl
import pytest
from sqlmodel import Session, select

from portfolyzer import report, store
from portfolyzer.db import engine
from portfolyzer.etf import EtfError, parse
from portfolyzer.models import EtfConstituent, EtfSource
from portfolyzer.refresh import backfill_etfs, rebuild, refresh
from portfolyzer.numbers import round_to_total
from portfolyzer.sources.trading212 import Trading212Client
from portfolyzer.tags import DEFAULT_PATH, load_tags
from tests.ecb_fixture import ecb_csv
from tests.etf_fixtures import XTRACKERS_ROWS, xtrackers_xlsx
from tests.trading212_fixture import raw as t212_raw
from tests.zerodha_console_fixture import build_workbook

ETF = "IE00TEST0027"  # the fixture's EUR-listed "World" ETF (WRLDa_EQ)
URL = "https://www.ssga.com/test/holdings-daily-emea-en-wrld-gy.xlsx"
NOV30 = date(2026, 11, 30)
PROXY = "IE00TEST0100"  # made-up fund the proxy file describes
XURL = f"https://etf.example-issuer.test/products/{PROXY}"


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
    rounded = round_to_total(parts, Decimal("6.01"))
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
        portfolio = report.portfolio(session)
    lt = portfolio["lookthrough"]
    total = result.valuation.total_eur
    for view in ("sectors", "sectors_direct"):
        assert sum(Decimal(b["eur_value"]) for b in lt[view]) == total, view  # exact, nothing lost
    direct = {b["key"] for b in lt["sectors_direct"]}
    assert {"Funds (not split)", "Commodities", "Cash", "Information Technology", "Materials"} <= direct
    split = {b["key"] for b in lt["sectors"]}
    assert {"Industrials", "Consumer Staples", "Other inside ETFs"} <= split

    assert "top_companies" not in lt and "companies_count" not in lt  # moved to portfolio["companies"]

    companies = portfolio["companies"]
    rows, blocks = companies["rows"], companies["blocks"]
    assert companies["count"] == len(rows) and companies["sources"] == lt["etfs"]
    assert sum(Decimal(r["eur_value"]) for r in rows) + sum(Decimal(b["eur_value"]) for b in blocks) == total
    assert [b["key"] for b in blocks] == ["Cash", "Commodities", "Funds (not split)", "Other inside ETFs"]
    acme = next(r for r in rows if r["key"] == "US0000TEST01")
    assert (acme["name"], acme["isins"], acme["sector"]) == ("Acme Corp", ["US0000TEST01"], "Information Technology")
    world_value = next(v.eur_value for v in result.valuation.holdings if v.holding.isin == ETF)
    assert [(v["etf"], v["isin"]) for v in acme["via"]] == [("World ETF", ETF)]
    assert abs(Decimal(acme["via"][0]["eur_value"]) - world_value * Decimal("0.6")) <= Decimal("0.01")
    assert Decimal(acme["direct"]) > 0  # ACME_US_EQ + ACMEd_EQ held directly: one company line
    assert Decimal(acme["eur_value"]) == Decimal(acme["direct"]) + sum(Decimal(v["eur_value"]) for v in acme["via"])
    assert Decimal(acme["weight"]) == (Decimal(acme["eur_value"]) / total).quantize(Decimal("0.000001"))
    assert [Decimal(r["eur_value"]) for r in rows] == sorted((Decimal(r["eur_value"]) for r in rows), reverse=True)
    etfs = {e["isin"]: e for e in lt["etfs"]}
    assert etfs[ETF]["looked_through"] is True and etfs[ETF]["holdings_as_of"] == "2026-11-27"
    assert (etfs[ETF]["proxy"], etfs[ETF]["file_isin"], etfs[ETF]["label"]) == (False, ETF, None)  # own file
    assert etfs[ETF]["issuer_name"] == "State Street SPDR"
    assert etfs["GB00TEST0035"]["looked_through"] is False  # tagged fund without a source
    assert etfs["GB00TEST0035"]["proxy"] is False

    sides = {s["key"]: s for s in companies["overlap"]["sides"]}
    assert set(sides) == {"direct", ETF} and sides["direct"]["name"] == "Your direct shares"
    assert sides[ETF]["companies"] == 3
    [pair] = companies["overlap"]["pairs"]
    assert {pair["a"], pair["b"]} == {"direct", ETF} and pair["shared"] == 1  # Acme
    assert pair["top_shared"][0]["key"] == "US0000TEST01" and pair["same_file"] is False
    assert Decimal(companies["multi_way"]["eur_value"]) == Decimal(acme["eur_value"])


def test_companies_section_with_groups_and_proxy(tmp_path):
    label = "Proxy: Synthetic World"
    _refresh_with(tmp_path, lambda url: xtrackers_xlsx(),
                  {ETF: {"issuer": "xtrackers", "url": XURL, "file_isin": PROXY}}, zerodha=True)
    DEFAULT_PATH.write_text(
        TAGS.replace(f'lookthrough: {{issuer: ssga, url: "{URL}"}}',
                     f'lookthrough: {{issuer: xtrackers, url: "https://etf.dws.com/test/{PROXY}/", '
                     f'file_isin: {PROXY}, label: "{label}"}}')
        + "companies:\n  Acme Group: [US0000TEST01, CH0000TEST07]\n  Bad Group: [not-an-isin]\n"
    )
    try:
        with Session(engine) as session:
            portfolio = report.portfolio(session)
    finally:
        DEFAULT_PATH.unlink(missing_ok=True)
    companies = portfolio["companies"]
    grouped = [r for r in companies["rows"] if "US0000TEST01" in r["isins"] or "CH0000TEST07" in r["isins"]]
    assert len(grouped) == 1
    assert (grouped[0]["key"], grouped[0]["name"], grouped[0]["isins"]) == (
        "Acme Group", "Acme Group", ["US0000TEST01", "CH0000TEST07"])
    etfs = {e["isin"]: e for e in portfolio["lookthrough"]["etfs"]}
    assert (etfs[ETF]["proxy"], etfs[ETF]["file_isin"], etfs[ETF]["label"]) == (True, PROXY, label)
    sides = {s["key"] for s in companies["overlap"]["sides"]}
    [pair] = companies["overlap"]["pairs"]
    assert {pair["a"], pair["b"]} <= sides and pair["a"] != pair["b"]
    assert [p for p in portfolio["config_problems"] if "Bad Group" not in p] == []  # the tags are valid
    assert any("Bad Group" in p for p in portfolio["config_problems"])
    total = Decimal(portfolio["total_eur"])
    assert sum(Decimal(r["eur_value"]) for r in companies["rows"]) + sum(
        Decimal(b["eur_value"]) for b in companies["blocks"]) == total


def test_proxy_label_defaults_to_issuer_and_file_isin(tmp_path):
    _refresh_with(tmp_path, lambda url: xtrackers_xlsx(), {ETF: {"issuer": "xtrackers", "url": XURL, "file_isin": PROXY}})
    with Session(engine) as session:
        etf = report.portfolio(session)["lookthrough"]["etfs"][0]  # no tags file: label from the issuer
    assert (etf["proxy"], etf["label"]) == (True, f"Xtrackers {PROXY}")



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


def _refresh_with(tmp_path, fetch, sources, name="raw", zerodha=False):
    with Session(engine) as session:
        store.reset(session)
        return refresh(
            session, raw_root=tmp_path / name, as_of=NOV30, now=datetime(2026, 12, 1, tzinfo=timezone.utc),
            t212_client=_client(), zerodha_file=build_workbook(tmp_path / "h.xlsx") if zerodha else None,
            fetch_ecb=lambda d, n: ecb_csv(), fetch_etf=fetch, etf_sources=sources,
        )


def test_proxy_file_is_archived_and_rebuilt(tmp_path):
    source = {"issuer": "xtrackers", "url": XURL, "file_isin": PROXY}
    result = _refresh_with(tmp_path, lambda url: xtrackers_xlsx(), {ETF: {**source, "label": "ignored"}})
    manifest = json.loads((tmp_path / "raw" / "2026-11-30" / "manifest.json").read_text())
    assert manifest["etf"][ETF] == source  # label is display-only, never archived
    with Session(engine) as session:
        row = session.exec(select(EtfSource)).one()
        assert (row.etf_isin, row.file_isin) == (ETF, PROXY)
        before = sorted((c.isin, c.weight) for c in session.exec(select(EtfConstituent)))
        assert before
        rebuilt, _ = rebuild(session, tmp_path / "raw")
        assert session.exec(select(EtfSource)).one().file_isin == PROXY
        assert sorted((c.isin, c.weight) for c in session.exec(select(EtfConstituent))) == before
        assert any("sector names not mapped: Sonstiges" in n for n in rebuilt[0].notes)
    assert any("sector names not mapped: Sonstiges" in n for n in result.notes)


def test_xtrackers_failure_is_soft(tmp_path):
    result = _refresh_with(
        tmp_path, lambda url: ssga_xlsx(), {ETF: {"issuer": "xtrackers", "url": XURL, "file_isin": PROXY}},
    )
    assert result.snapshot.as_of == NOV30
    assert any(f"ETF look-through: {ETF} not available" in n for n in result.notes)
    with Session(engine) as session:
        assert session.exec(select(EtfSource)).all() == []


def test_old_manifest_without_url_rebuilds(tmp_path, snapshot_with_etf):
    _, _, raw = snapshot_with_etf
    path = raw / "2026-11-30" / "manifest.json"
    manifest = json.loads(path.read_text())
    assert manifest["etf"][ETF] == {"issuer": "ssga", "url": URL, "file_isin": ETF}
    manifest["etf"][ETF] = {"issuer": "ssga"}
    path.write_text(json.dumps(manifest))
    with Session(engine) as session:
        rebuild(session, raw)
        assert len(session.exec(select(EtfConstituent)).all()) == 3


def test_backfill_adds_missing_etf_to_existing_folder(tmp_path):
    other = "INETEST00011"  # held in the Zerodha fixture
    ssga = {"issuer": "ssga", "url": URL}
    _refresh_with(tmp_path, lambda url: ssga_xlsx(), {ETF: ssga}, zerodha=True)
    sources = {ETF: ssga, other: {"issuer": "xtrackers", "url": f"https://etf.example-issuer.test/products/{other}"}}
    done = backfill_etfs(tmp_path / "raw", lambda url: xtrackers_xlsx() if "products" in url else ssga_xlsx(), sources)
    assert done == [("2026-11-30", 1, [])]
    manifest = json.loads((tmp_path / "raw" / "2026-11-30" / "manifest.json").read_text())
    assert set(manifest["etf"]) == {ETF, other}
    assert manifest["etf"][ETF]["issuer"] == "ssga"
    assert backfill_etfs(tmp_path / "raw", lambda url: xtrackers_xlsx(), sources) == []


def test_backfill_replaces_old_etf_notes(tmp_path):
    def broken(url):
        raise EtfError("HTTP 503")

    _refresh_with(tmp_path, broken, {ETF: {"issuer": "ssga", "url": URL}})
    path = tmp_path / "raw" / "2026-11-30" / "manifest.json"

    def failing_notes():
        return [n for n in json.loads(path.read_text())["etf_notes"] if f"{ETF} not available" in n]

    assert len(failing_notes()) == 1
    backfill_etfs(tmp_path / "raw", broken, {ETF: {"issuer": "ssga", "url": URL}})
    backfill_etfs(tmp_path / "raw", broken, {ETF: {"issuer": "ssga", "url": URL}})
    assert len(failing_notes()) == 1  # a repeated failure does not pile up notes

    done = backfill_etfs(tmp_path / "raw", lambda url: ssga_xlsx(), {ETF: {"issuer": "ssga", "url": URL}})
    assert [(name, count) for name, count, _ in done] == [("2026-11-30", 1)]
    assert failing_notes() == []
    with Session(engine) as session:
        [rebuilt], _ = rebuild(session, tmp_path / "raw")
    assert not any(f"{ETF} not available" in n for n in rebuilt.notes)


def test_rows_of_other_types_are_noted(tmp_path):
    rows = XTRACKERS_ROWS + [("US0000TEST27", "SOME FUTURE", "-", 0.002, "Futures")]
    result = _refresh_with(tmp_path, lambda url: xtrackers_xlsx(rows=rows),
                           {ETF: {"issuer": "xtrackers", "url": XURL, "file_isin": PROXY}})
    note = f"ETF look-through: {ETF} rows not counted as companies: Futures"
    assert note in result.notes
    with Session(engine) as session:
        [rebuilt], _ = rebuild(session, tmp_path / "raw")
    assert rebuilt.notes.count(note) == 1


def test_diversification_section(snapshot_with_etf):
    from portfolyzer.diversification import effective_number

    result, _, _ = snapshot_with_etf
    with Session(engine) as session:
        portfolio = report.portfolio(session)
    div = portfolio["diversification"]
    total = result.valuation.total_eur
    rows = portfolio["companies"]["rows"]

    companies = div["companies"]
    held = [Decimal(r["eur_value"]) for r in rows if Decimal(r["eur_value"]) > 0]
    assert companies["count"] == len(held)  # a company held directly and via the ETF counts once
    assert abs(Decimal(companies["effective"]) - effective_number(held)) <= Decimal("0.1")
    assert Decimal("0") < Decimal(companies["coverage"]) < Decimal("1")  # cash, gold and the Brit fund left out
    assert companies["top"][0]["name"] == rows[0]["name"]
    assert len(companies["top"]) <= 3 and all(Decimal(t["weight"]) <= 1 for t in companies["top"])

    sectors = {t["name"] for t in div["sectors"]["top"]}
    assert sectors <= {r["sector"] for r in rows if r["sector"]}  # no "No sector", no blocks

    countries = div["countries"]
    names = [t["name"] for t in countries["top"]]
    assert names[0] == "United States" and set(names) <= {"United States", "Japan", "India"}
    assert countries["count"] <= 3  # europe/global tags and untagged holdings are not countries
    assert Decimal(countries["coverage"]) < 1
    assert sum(Decimal(t["weight"]) for t in countries["top"]) <= 1
    assert total > 0


def test_diversification_of_nothing():
    from portfolyzer.diversification import Measure

    assert report._diversification_json(Measure(None, 0, Decimal(0), ()), Decimal(0)) == {
        "effective": None, "count": 0, "coverage": "0", "top": []}
