"""M19: the returns section of the report and API, seeded by a real refresh with synthetic flows."""

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlmodel import Session, delete, select

from portfolyzer import report, returns, store, strategy
from portfolyzer.db import engine
from portfolyzer.models import Account, CashBalance, CashFlowSource
from portfolyzer.refresh import refresh
from tests.ecb_fixture import ecb_csv
from tests.refresh_helpers import t212_client
from tests.test_refresh_cashflows import LEDGER_ROWS, TRANSACTIONS, fake_history, write_ledger
from tests.test_report_and_api import TAGS
from tests.test_strategy_report import STRATEGY
from tests.zerodha_console_fixture import build_workbook

AS_OF = date(2026, 11, 30)
NO_DATA_NOTE = (
    "No deposit history yet: add the history:transactions permission to the Trading 212 API key and drop the "
    "Zerodha ledger CSV into data/inbox/, then refresh."
)


def seed(tmp_path, transactions=TRANSACTIONS, ledger=True, **extra):
    with Session(engine) as session:
        store.reset(session)
    files = [write_ledger(tmp_path / "ledger-ZZ9999.csv")] if ledger else []
    with Session(engine) as session:
        return refresh(
            session, raw_root=tmp_path / "raw", as_of=AS_OF, now=datetime(2026, 11, 30, 15, tzinfo=timezone.utc),
            t212_client=t212_client(transactions=transactions),
            zerodha_file=build_workbook(tmp_path / "holdings-ZZ9999.xlsx"),
            fetch_ecb=lambda d, n: ecb_csv(),
            ledger_files=files, fetch_ecb_history=fake_history([]), **extra,
        )


def portfolio(**kwargs):
    with Session(engine) as session:
        return report.portfolio(session, **kwargs)


def test_report_returns_shape(tmp_path):
    seed(tmp_path)
    body = portfolio()
    section = body["returns"]

    assert body["returns_note"] is None
    assert set(section) == {"accounts", "total_eur", "flows", "caveat", "benchmarks"}
    assert section["caveat"] == returns.CAVEAT
    accounts = {a["name"]: a for a in section["accounts"]}
    t212 = accounts["Trading 212"]
    assert set(t212) == {
        "name", "currency", "net_invested", "value_now", "gain", "gain_pct",
        "net_invested_eur", "value_now_eur", "gain_eur", "gain_pct_eur", "history", "partial", "notes", "xirr",
        "split_eur",
    }
    assert t212["split_eur"] is None  # a EUR account has no currency part
    assert t212["xirr"] == {"status": "under_a_year", "pct": None, "pct_eur": None, "since": "2026-01-05",
                            "note": "under a year of history; see Gain %", "caution": None}
    assert isinstance(t212["partial"], bool) and isinstance(t212["notes"], list)
    assert t212["currency"] == "EUR" and t212["net_invested"] == "800.00"
    assert t212["net_invested_eur"] == "800.00"
    assert t212["history"] == {
        "first_on": "2026-01-05", "last_on": "2026-06-01", "complete": True,
        "archive_date": "2026-11-30", "notes": [],
    }
    zerodha = accounts["Zerodha"]
    assert zerodha["currency"] == "INR" and zerodha["net_invested"] == "9000.00"
    assert zerodha["net_invested_eur"] == "90.00"  # 9000 INR at 100
    assert "gain_pct_eur" in zerodha and t212["gain_pct_eur"] == t212["gain_pct"]  # a EUR account: the same %
    assert set(section["total_eur"]) == {"net_invested", "value_now", "gain", "gain_pct", "partial", "notes", "xirr"}
    total_x = section["total_eur"]["xirr"]
    assert total_x["status"] == "under_a_year" and total_x["pct"] is None
    assert "Trading 212 is under a year old (a year on 5 Jan 2027)" in total_x["note"]
    assert section["total_eur"]["net_invested"] == "890.00"
    assert isinstance(section["total_eur"]["notes"], list)
    flows = section["flows"]
    assert [f["on"] for f in flows] == ["2026-09-30", "2026-06-01", "2026-03-02", "2026-01-05"]
    assert flows[0] == {
        "on": "2026-09-30", "account": "Zerodha", "direction": "out", "amount": "1000.00",
        "currency": "INR", "amount_eur": "10.00",
    }


def test_eur_account_with_usd_listings_has_local_value(tmp_path):
    seed(tmp_path)  # the Trading 212 fixture holds GBP and USD positions
    t212 = {a["name"]: a for a in portfolio()["returns"]["accounts"]}["Trading 212"]
    assert t212["currency"] == "EUR"
    assert t212["value_now"] is not None and t212["value_now"] == t212["value_now_eur"]
    assert t212["gain"] is not None and t212["gain_pct"] is not None


def test_report_returns_null_without_data(tmp_path):
    seed(tmp_path, ledger=False)
    with Session(engine) as session:
        session.exec(delete(CashFlowSource))
        session.commit()
    body = portfolio()

    assert body["returns"] is None
    assert body["returns_note"] == NO_DATA_NOTE


def test_zerodha_missing_total_dash(tmp_path):
    seed(tmp_path, ledger=False)  # Trading 212 only
    section = portfolio()["returns"]
    accounts = {a["name"]: a for a in section["accounts"]}

    assert accounts["Trading 212"]["net_invested"] == "800.00"
    assert accounts["Zerodha"]["net_invested"] is None and accounts["Zerodha"]["history"] is None
    total = section["total_eur"]
    assert total["net_invested"] is None and total["gain"] is None and total["gain_pct"] is None
    assert any("Zerodha" in n for n in total["notes"])


def test_api_portfolio_includes_returns(client, tmp_path):
    seed(tmp_path)
    body = client.get("/api/portfolio").json()

    assert body["returns"]["caveat"] == returns.CAVEAT
    assert body["returns_note"] is None
    assert len(body["returns"]["flows"]) == 4


def test_strategy_section_unchanged_by_zerodha_cash(tmp_path):
    from portfolyzer.tags import DEFAULT_PATH

    DEFAULT_PATH.write_text(TAGS)
    strategy.DEFAULT_PATH.write_text(STRATEGY % ("", 0))
    try:
        seed(tmp_path)
        with_cash = portfolio()["strategy"]
        with Session(engine) as session:
            zerodha = session.exec(select(Account).where(Account.name == "Zerodha")).one()
            rows = session.exec(select(CashBalance).where(CashBalance.account_id == zerodha.id)).all()
            assert rows  # the ledger gave Zerodha a cash balance
            for row in rows:
                session.delete(row)
            session.commit()
        without_cash = portfolio()["strategy"]
    finally:
        DEFAULT_PATH.unlink(missing_ok=True)
        strategy.DEFAULT_PATH.unlink(missing_ok=True)

    assert with_cash is not None and with_cash == without_cash


BENCH_ROW_KEYS = {
    "account", "key", "name", "symbol", "currency", "value_now", "etf_value", "difference", "difference_pct",
    "price_date", "partial", "note", "caution",
}
BENCH_TOTAL_KEYS = {"keys", "name", "value_now", "etf_value", "difference", "difference_pct", "partial", "note"}


def test_report_benchmarks_shape(tmp_path):
    from portfolyzer import comparison
    from tests.test_refresh_benchmarks import fake_fetch

    seed(tmp_path, fetch_benchmark=fake_fetch([]))
    bench = portfolio()["returns"]["benchmarks"]
    assert set(bench) == {"accounts", "total_eur", "caveat"} and bench["caveat"] == comparison.CAVEAT
    rows = bench["accounts"]
    assert [(r["account"], r["key"]) for r in rows] == [
        ("Trading 212", "world"), ("Trading 212", "sp500"), ("Zerodha", "nifty50"),
    ]
    assert all(set(r) == BENCH_ROW_KEYS for r in rows)
    world = rows[0]
    assert world["symbol"] == "EUNL.DE" and world["currency"] == "EUR" and world["price_date"] == "2026-11-27"
    assert world["etf_value"] is not None and world["difference"] is not None
    assert world["caution"] == comparison.NOISE_NOTE  # the synthetic history is under a year old
    totals = bench["total_eur"]
    assert [t["keys"] for t in totals] == [["world", "nifty50"], ["sp500", "nifty50"]]
    assert all(set(t) == BENCH_TOTAL_KEYS for t in totals)


def test_report_without_benchmarks_folder(tmp_path):
    seed(tmp_path)  # an archive made before this feature: no benchmarks/ folder
    bench = portfolio()["returns"]["benchmarks"]
    assert all(r["etf_value"] is None and "benchmark-backfill" in r["note"] for r in bench["accounts"])
    assert all(t["etf_value"] is None for t in bench["total_eur"])


def test_report_survives_a_corrupt_manifest_and_price_file(tmp_path):
    from tests.test_refresh_benchmarks import fake_fetch

    result = seed(tmp_path, fetch_benchmark=fake_fetch([]))
    (result.raw_dir / "manifest.json").write_text("{ not json")
    (result.raw_dir / "benchmarks" / "world.json").write_text("garbage")
    bench = portfolio()["returns"]["benchmarks"]
    world = next(r for r in bench["accounts"] if r["key"] == "world")
    assert world["etf_value"] is None and world["note"] == "price file unreadable"


def test_report_prices_each_account_at_its_value_date(tmp_path, monkeypatch):
    from portfolyzer import comparison
    from tests.test_refresh_benchmarks import fake_fetch

    seed(tmp_path, fetch_benchmark=fake_fetch([]))
    seen = {}
    real = comparison.compare
    monkeypatch.setattr(comparison, "compare", lambda *a, **kw: seen.update(kw) or real(*a, **kw))
    portfolio()
    with Session(engine) as session:
        snap = session.exec(select(report.Snapshot)).one()
    assert seen["value_dates"] == {"Trading 212": snap.t212_fetched_at.date(), "Zerodha": snap.zerodha_as_of}


def test_zerodha_eur_gain_is_split(tmp_path):
    seed(tmp_path)
    zerodha = next(a for a in portfolio()["returns"]["accounts"] if a["name"] == "Zerodha")
    split = zerodha["split_eur"]
    assert set(split) == {"stock_eur", "stock_pct", "currency_eur", "currency_pct"}
    assert Decimal(split["stock_eur"]) + Decimal(split["currency_eur"]) == Decimal(zerodha["gain_eur"])
    if zerodha["gain_pct_eur"] is not None:
        assert Decimal(split["stock_pct"]) + Decimal(split["currency_pct"]) == Decimal(zerodha["gain_pct_eur"])


def test_corrupt_archived_rate_history_does_not_break_the_page(tmp_path):
    seed(tmp_path)
    for f in (tmp_path / "raw").glob("**/fx/ecb-history.csv"):
        f.write_text("not,a,rate,file\n1,2,3,4\n")
    section = portfolio()["returns"]
    assert any("rate history" in n for n in section["total_eur"]["notes"])


def test_rate_history_too_damaged_for_csv_does_not_break_the_page(tmp_path):
    seed(tmp_path)
    for f in (tmp_path / "raw").glob("**/fx/ecb-history.csv"):
        f.write_text('CURRENCY,CURRENCY_DENOM,TIME_PERIOD,OBS_VALUE\n"' + "x" * 200_000 + "\n")
    section = portfolio()["returns"]
    assert any("rate history" in n for n in section["total_eur"]["notes"])
