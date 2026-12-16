import json
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlmodel import Session

from portfolyzer import __main__ as cli
from portfolyzer import report, store
from portfolyzer.db import engine
from portfolyzer.refresh import refresh
from portfolyzer.sources.trading212 import Trading212Client
from tests.ecb_fixture import ecb_csv
from tests.test_lookthrough import ETF, URL, _refresh_with, ssga_xlsx
from tests.trading212_fixture import default_positions, position, raw
from tests.zerodha_console_fixture import build_workbook

NOV27, NOV30 = date(2026, 11, 27), date(2026, 11, 30)


def _client(positions):
    responses = raw(positions=positions)
    return Trading212Client("k", "s", transport=lambda req, t: (
        200, {}, responses["positions" if req.full_url.endswith("/positions") else "account_summary"]
    ))


def _refresh(tmp_path, as_of, positions):
    # Both accounts fresh each time (new fetch, new statement date), so every snapshot is a major version.
    statement = as_of.replace(day=as_of.day - 1)
    with Session(engine) as session:
        return refresh(
            session, raw_root=tmp_path / "raw", as_of=as_of,
            now=datetime(as_of.year, as_of.month, as_of.day, 15, tzinfo=timezone.utc),
            t212_client=_client(positions),
            zerodha_file=build_workbook(tmp_path / "holdings-ZZ9999.xlsx",
                                        title=f"Equity Holdings Statement as on {statement}"),
            fetch_ecb=lambda d, n: ecb_csv(),
        )


@pytest.fixture
def two_snapshots(tmp_path):
    with Session(engine) as session:
        store.reset(session)
    before = default_positions()
    after = default_positions()
    after[0] = position("ACME_US_EQ", "US0000TEST01", "USD", "4", "101", "112", fx_rate="1.08")  # bought more
    after[2] = position("WRLDa_EQ", "IE00TEST0027", "EUR", "31.41592653", "18.2734", "19.5")  # same qty, price moved
    del after[3]  # BRITl_EQ sold
    after.append(position("NEWCOd_EQ", "DE000TEST042", "EUR", "2", "50", "52"))  # new
    first = _refresh(tmp_path, NOV27, before)
    second = _refresh(tmp_path, NOV30, after)
    return first, second


def test_changes_describe_what_moved(two_snapshots):
    first, second = two_snapshots
    with Session(engine) as session:
        diff = report.changes(session)

    assert (diff["from"], diff["to"], diff["days"]) == ("2026-11-27", "2026-11-30", 3)
    assert (diff["from_version"], diff["to_version"], diff["compared_with"]) == ("1", "2", "previous major version")
    assert all(a["refreshed"] for a in diff["accounts"])
    assert Decimal(diff["total_eur_prev"]) == first.valuation.total_eur
    assert Decimal(diff["total_eur_cur"]) == second.valuation.total_eur
    assert Decimal(diff["total_eur_change"]) == second.valuation.total_eur - first.valuation.total_eur
    assert "not an investment return" in diff["caveat"]

    status = {(h["account"], h["listing_symbol"]): h["status"] for h in diff["holdings"]}
    assert status[("Trading 212", "ACME_US_EQ")] == "quantity_up"
    assert status[("Trading 212", "BRITl_EQ")] == "closed"
    assert status[("Trading 212", "NEWCOd_EQ")] == "new"
    assert status[("Trading 212", "WRLDa_EQ")] == "same_quantity"
    assert status[("Zerodha", "ALPHAIND")] == "same_quantity"

    world = next(h for h in diff["holdings"] if h["listing_symbol"] == "WRLDa_EQ")
    assert world["price_change_pct"] == "2.07"  # 19.105 → 19.5, in EUR (its own currency)
    closed = next(h for h in diff["holdings"] if h["listing_symbol"] == "BRITl_EQ")
    assert closed["quantity_cur"] is None and closed["eur_value_cur"] is None and closed["eur_value_change"] is None

    fx = {f["currency"]: f for f in diff["fx"]}
    assert fx["INR"]["eur_rate_prev"] == "96.0" and fx["INR"]["eur_rate_cur"] == "100.0"
    assert fx["INR"]["currency_vs_eur_pct"] == "-4.00"  # rupee weakened: 96 → 100 per EUR
    assert fx["USD"]["currency_vs_eur_pct"] == "0.93"  # dollar strengthened: 1.09 → 1.08 per EUR
    assert "GBP" in fx  # still listed: held in the earlier snapshot

    assert {"asset_class", "region", "exposure_currency", "account"} == set(diff["exposure_weights"])


def test_changes_need_an_earlier_snapshot(tmp_path):
    with Session(engine) as session:
        store.reset(session)
    _refresh(tmp_path, NOV30, default_positions())
    with Session(engine) as session:
        assert report.changes(session) is None
        assert report.changes(session, NOV30) is None


def test_report_cli_prints_json(two_snapshots, capsys):
    assert cli.main(["report"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["portfolio"]["as_of"] == "2026-11-30"
    assert out["changes_since_previous"]["from"] == "2026-11-27"
    assert [s["as_of"] for s in out["snapshot_totals"]] == ["2026-11-27", "2026-11-30"]
    assert isinstance(out["snapshot_age_days"], int)

    assert cli.main(["report", "--as-of", "2026-11-27"]) == 0
    earlier = json.loads(capsys.readouterr().out)
    assert earlier["portfolio"]["as_of"] == "2026-11-27" and earlier["changes_since_previous"] is None


def test_report_cli_errors(capsys):
    with Session(engine) as session:
        store.reset(session)
    assert cli.main(["report"]) == 1
    assert "run `make refresh` first" in capsys.readouterr().err
    assert cli.main(["report", "--as-of", "not-a-date"]) == 1
    assert capsys.readouterr().err.startswith("error:")


def test_trim_companies():
    section = {"rows": [{"key": str(i)} for i in range(30)], "count": 30, "blocks": []}
    trimmed = report.trim_companies(section)
    assert len(trimmed["rows"]) == 25 and trimmed["rows_shown"] == 25 and trimmed["count"] == 30
    assert len(section["rows"]) == 30 and "rows_shown" not in section  # a copy: the input is unchanged
    assert report.trim_companies(section, limit=40)["rows_shown"] == 30


def test_report_cli_prints_top_25_companies(tmp_path, capsys):
    rows = [(f"US0000TEST{n:02d}", f"Company {n}", "USD", 3.333, "United States", "Industrials") for n in range(30)]
    _refresh_with(tmp_path, lambda url: ssga_xlsx(rows=rows), {ETF: {"issuer": "ssga", "url": URL}})
    with Session(engine) as session:
        count = report.portfolio(session)["companies"]["count"]
    assert count > 25

    assert cli.main(["report"]) == 0
    companies = json.loads(capsys.readouterr().out)["portfolio"]["companies"]
    assert (len(companies["rows"]), companies["rows_shown"], companies["count"]) == (25, 25, count)
    assert companies["overlap"]["sides"] and companies["blocks"]  # the rest is printed in full

    assert cli.main(["report", "--all-companies"]) == 0
    companies = json.loads(capsys.readouterr().out)["portfolio"]["companies"]
    assert len(companies["rows"]) == count and "rows_shown" not in companies
