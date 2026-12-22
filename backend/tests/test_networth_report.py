"""M16: net worth in the report, from a synthetic snapshot plus an archived asset file."""

import json
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlmodel import Session, select

from portfolyzer import report, store
from portfolyzer.db import engine
from portfolyzer.refresh import rebuild, refresh
from tests.ecb_fixture import DEFAULT, ecb_csv
from tests.test_report_and_api import _client
from tests.zerodha_console_fixture import build_workbook

ASSETS = b"""assets:
  - {name: Savings, kind: cash, currency: EUR, value: 1000, as_of: 2026-11-01}
  - {name: Yen, kind: cash, currency: JPY, value: 160000, as_of: 2026-11-01}
  - {name: Typo, kind: nonsense, currency: EUR, value: 5, as_of: 2026-11-01}
liabilities:
  - {name: Loan, currency: INR, value: 10000, as_of: 2026-11-01}
"""


def fetch_ecb(as_of, needed):
    rates = {d: dict(r) for d, r in DEFAULT.items()}
    if "JPY" in needed:
        for r in rates.values():
            r["JPY"] = "160.0"
    return ecb_csv(rates)


def seed(tmp_path, assets=ASSETS):
    path = tmp_path / "live-assets.yaml"
    if assets is not None:
        path.write_bytes(assets)
    with Session(engine) as session:
        store.reset(session)
    with Session(engine) as session:
        return refresh(
            session, raw_root=tmp_path / "raw", as_of=date(2026, 11, 30),
            now=datetime(2026, 11, 30, 15, tzinfo=timezone.utc), t212_client=_client(),
            zerodha_file=build_workbook(tmp_path / "holdings-ZZ9999.xlsx"), fetch_ecb=fetch_ecb, assets_path=path,
        )


def net_worth():
    with Session(engine) as session:
        return report.portfolio(session)["net_worth"]


def test_portfolio_has_net_worth(tmp_path):
    seed(tmp_path)
    with Session(engine) as session:
        body = report.portfolio(session)
    nw = body["net_worth"]

    assert nw["market_eur"] == body["total_eur"]
    assert nw["rows"][0]["kind"] == "market" and nw["rows"][1]["kind"] == "market"
    assert [r["name"] for r in nw["rows"][2:]] == ["Savings", "Yen"]
    assert nw["liabilities"][0]["value_eur"] == "100.00"  # 10000 INR at 100
    assert Decimal(nw["total_eur"]) == Decimal(nw["market_eur"]) + Decimal("2000.00") - Decimal("100.00")


def test_market_rows_use_base_currency_when_everything_is_in_it(tmp_path):
    seed(tmp_path)
    rows = {r["name"]: r for r in net_worth()["rows"] if r["kind"] == "market"}

    assert rows["Zerodha"]["currency"] == "INR"
    assert rows["Trading 212"]["currency"] == "EUR"
    assert rows["Trading 212"]["value_local"] == rows["Trading 212"]["value_eur"]


def test_a_typo_entry_is_listed_and_the_rest_still_count(tmp_path):
    seed(tmp_path)
    nw = net_worth()

    assert nw["partial"] is True and nw["unvalued_count"] == 1
    assert nw["unvalued"][0]["name"] == "Typo" and nw["unvalued"][0]["reason"].startswith("invalid entry:")


def test_jpy_asset_is_valued_after_refresh_and_after_rebuild(tmp_path):
    seed(tmp_path)

    def yen(nw):
        assert "Yen" not in [u["name"] for u in nw["unvalued"]]
        return next(r for r in nw["rows"] if r["name"] == "Yen")["value_eur"]

    assert yen(net_worth()) == "1000.00"
    with Session(engine) as session:
        rebuild(session, tmp_path / "raw")
    assert yen(net_worth()) == "1000.00"


def test_snapshot_without_assets_is_null(tmp_path):
    seed(tmp_path, assets=None)
    with Session(engine) as session:
        assert report.portfolio(session)["net_worth"] is None
        entry = report.snapshots(session)[0]
    assert entry["net_worth_eur"] is None and entry["net_worth_unvalued"] is None


def test_snapshots_carry_net_worth(tmp_path):
    seed(tmp_path)
    with Session(engine) as session:
        entry = report.snapshots(session)[0]
    nw = net_worth()
    assert entry["net_worth_eur"] == nw["total_eur"] and entry["net_worth_unvalued"] == 1


def test_report_json_dumps(tmp_path):
    seed(tmp_path)  # unquoted YAML dates in the file
    with Session(engine) as session:
        json.dumps(report.portfolio(session))
        json.dumps(report.snapshots(session))


def test_invalid_yaml_makes_history_point_hollow(tmp_path):
    seed(tmp_path, assets=b"assets: [unclosed")
    nw = net_worth()
    with Session(engine) as session:
        entry = report.snapshots(session)[0]

    assert nw["partial"] is True and len(nw["problems"]) == 1
    assert entry["net_worth_unvalued"] > 0 and entry["net_worth_eur"] is not None


def test_misspelled_section_is_partial_in_the_report(tmp_path):
    seed(tmp_path, assets=ASSETS.replace(b"liabilities:", b"liabilites:"))
    nw = net_worth()

    assert nw["partial"] is True and nw["unvalued_count"] == 2  # the typo entry and the dropped section
    assert nw["liabilities"] == []


def test_moved_repo_folder_falls_back_to_raw_root(tmp_path, monkeypatch):
    from portfolyzer.models import Snapshot
    seed(tmp_path)
    with Session(engine) as session:
        snap = session.exec(select(Snapshot)).one()
        snap.raw_dir = "/nonexistent/old-location/raw/" + snap.as_of.isoformat()
        session.add(snap)
        session.commit()
    monkeypatch.setattr(report, "RAW_DIR", tmp_path / "raw")

    assert net_worth() is not None and net_worth()["liabilities"][0]["name"] == "Loan"


def test_emergency_fund_in_the_report(tmp_path):
    seed(tmp_path, assets=ASSETS.replace(b"value: 1000, as_of: 2026-11-01}", b"value: 1000, as_of: 2026-11-01, emergency: true}"))
    plan = tmp_path / "plan.yaml"
    plan.write_text("contributions: {emergency_fund_eur: 1500}\nmonths: []\n")
    with Session(engine) as session:
        e = report.portfolio(session, plan_path=plan)["net_worth"]["emergency"]
    assert (e["status"], e["held_eur"], e["gap_eur"], e["target_eur"]) == ("short", "1000.00", "500.00", "1500.00")
    assert [a["name"] for a in e["assets"]] == ["Savings"]


def test_no_emergency_block_without_target_or_marks(tmp_path):
    seed(tmp_path)
    assert net_worth()["emergency"] is None
