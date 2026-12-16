import json
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlmodel import Session

from portfolyzer import __main__ as cli
from portfolyzer import report, strategy
from portfolyzer.db import engine
from portfolyzer.refresh import refresh
from portfolyzer.tags import DEFAULT_PATH
from tests.ecb_fixture import ecb_csv
from tests.zerodha_console_fixture import build_workbook
from tests.test_lookthrough import ETF, TAGS, snapshot_with_etf  # noqa: F401  (fixture reused here)

STRATEGY = """
profile: {horizon: long}
targets:
  region:
    us: {weight: 25}
    global: {weight: 30}
    europe: {weight: 15}
    india: {weight: 30}
limits: {%s}
new_money: {cash_buffer_eur: %s, zerodha_buckets: [india]}
theses:
  US0000TEST01: "Acme is the thesis"
"""


@pytest.fixture
def write_strategy():
    def write(limits="", buffer=0):
        strategy.DEFAULT_PATH.write_text(STRATEGY % (limits, buffer))

    yield write
    strategy.DEFAULT_PATH.unlink(missing_ok=True)


def _portfolio(**kwargs):
    with Session(engine) as session:
        return report.portfolio(session, **kwargs)


def _classified_sum(result):
    tagged = {"US0000TEST01", ETF, "GB00TEST0035", "INETEST00011", "INFTEST00037"}
    return sum((v.eur_value for v in result.valuation.holdings if v.holding.isin in tagged), Decimal(0))


def test_no_strategy_file_gives_null(snapshot_with_etf):
    assert _portfolio()["strategy"] is None


def test_strategy_section_end_to_end(snapshot_with_etf, write_strategy):
    result, _, _ = snapshot_with_etf
    write_strategy()
    section = _portfolio()["strategy"]
    assert Decimal(section["base_eur"]) == _classified_sum(result)
    assert {r["key"] for r in section["drift"]["region"]} == {"us", "global", "europe", "india"}
    t212 = section["new_money"]["trading212"]
    assert t212["cash_eur"] == "2500.00" and t212["cash_refreshed"] is True
    assert sum(Decimal(r["eur"]) for r in t212["split"]) == Decimal(t212["available_eur"])
    assert section["new_money"]["zerodha"] is None
    assert section["theses"] == [{"isin": "US0000TEST01", "name": "Acme Corp", "held": True, "thesis": "Acme is the thesis"}]
    assert section["problems"] == [] and section["journal"]["problems"] == []


def test_company_limit_counts_lookthrough(snapshot_with_etf, write_strategy):
    write_strategy()
    section = _portfolio()["strategy"]
    base = Decimal(section["base_eur"])
    rows = _portfolio()["companies"]["rows"]
    acme = next(r for r in rows if r["key"] == "US0000TEST01")
    assert acme["via"] and Decimal(acme["direct"]) > 0
    limit = Decimal(acme["eur_value"]) / base * 100 * Decimal("0.99")
    write_strategy(limits=f"max_company: {limit}")
    found = [b for b in _portfolio()["strategy"]["breaches"] if b["kind"] == "company"]
    assert [b["key"] for b in found] == ["US0000TEST01"]
    assert abs(Decimal(found[0]["weight"]) - Decimal(acme["eur_value"]) / base) < Decimal("0.00001")

    # A company group counts as one company: the breach key is the group name.
    DEFAULT_PATH.write_text(TAGS + "companies:\n  Acme Group: [US0000TEST01, US0000TEST19]\n")
    group = next(r for r in _portfolio()["companies"]["rows"] if r["key"] == "Acme Group")
    assert Decimal(group["eur_value"]) > Decimal(acme["eur_value"])
    write_strategy(limits=f"max_company: {Decimal(group['eur_value']) / base * 100 * Decimal('0.99')}")
    found = [b for b in _portfolio()["strategy"]["breaches"] if b["kind"] == "company"]
    assert [(b["key"], b["name"]) for b in found] == [("Acme Group", "Acme Group")]
    assert abs(Decimal(found[0]["weight"]) - Decimal(group["eur_value"]) / base) < Decimal("0.00001")


def test_unclassified_excluded(snapshot_with_etf, write_strategy):
    result, _, _ = snapshot_with_etf
    write_strategy()
    DEFAULT_PATH.write_text("\n".join(l for l in TAGS.splitlines() if "INETEST00011" not in l) + "\n")
    section = _portfolio()["strategy"]
    unclassified = [e for e in section["excluded"] if e["reason"] == "unclassified"]
    gone = [v for v in result.valuation.holdings if v.holding.isin == "INETEST00011"]
    assert gone and {e["symbol"] for e in unclassified} >= {v.holding.listing_symbol for v in gone}
    assert Decimal(section["base_eur"]) == _classified_sum(result) - sum(v.eur_value for v in gone)


def test_stale_cash_is_flagged(snapshot_with_etf, write_strategy, tmp_path):
    _, _, raw = snapshot_with_etf
    write_strategy()
    with Session(engine) as session:
        refresh(session, raw_root=raw, as_of=date(2026, 12, 2), now=datetime(2026, 12, 2, 15, tzinfo=timezone.utc),
                t212_client=None, zerodha_file=build_workbook(tmp_path / "h2.xlsx", title="Equity Holdings Statement as on 2026-12-01"),
                fetch_ecb=lambda d, n: ecb_csv())
    t212 = _portfolio()["strategy"]["new_money"]["trading212"]
    assert t212["cash_refreshed"] is False and t212["cash_data_as_of"] == "2026-12-01"  # first fetch (fixture fetched Dec 1)


def test_zerodha_split_in_inr(snapshot_with_etf, write_strategy):
    write_strategy()
    zerodha = _portfolio(zerodha_new_money_inr=Decimal("50000"))["strategy"]["new_money"]["zerodha"]
    assert zerodha["split"] == [{"key": "india", "inr": "50000.00"}]


def test_cli_flag(snapshot_with_etf, write_strategy, capsys):
    write_strategy()
    assert cli.main(["report", "--zerodha-new-money", "50000"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["portfolio"]["strategy"]["new_money"]["zerodha"]["split"][0]["key"] == "india"
    assert cli.main(["report", "--zerodha-new-money", "-1"]) == 1


def test_buffer_leaves_nothing(snapshot_with_etf, write_strategy):
    write_strategy(buffer=2500)
    assert "reason" in _portfolio()["strategy"]["new_money"]["trading212"]


def test_no_base_gives_reasons_not_division_by_zero(snapshot_with_etf, write_strategy):
    write_strategy()
    DEFAULT_PATH.write_text("instruments: {}\n")
    section = _portfolio(zerodha_new_money_inr=Decimal("1000"))["strategy"]
    assert section["drift"] is None and section["drift_reason"]
    assert "reason" in section["new_money"]["trading212"] and "reason" in section["new_money"]["zerodha"]


# ---- final-review fixes ----


def test_cli_report_survives_dates_in_strategy(snapshot_with_etf, capsys):
    strategy.DEFAULT_PATH.write_text(
        "targets:\n  region:\n    us: {weight: 100}\n"
        "watchlist:\n  - {name: Example, added: 2026-12-10}\n"
        "changes:\n  - {date: 2026-12-10, change: created}\n  - 2026-12-11: keyed by a date\n"
    )
    try:
        assert cli.main(["report"]) == 0
    finally:
        strategy.DEFAULT_PATH.unlink(missing_ok=True)
    section = json.loads(capsys.readouterr().out)["portfolio"]["strategy"]
    assert section["watchlist"][0]["added"] == "2026-12-10"
    assert section["changes"] == [{"date": "2026-12-10", "change": "created"}, {"2026-12-11": "keyed by a date"}]


def test_unclassified_looked_through_etf_is_fully_excluded(snapshot_with_etf, write_strategy):
    result, _, _ = snapshot_with_etf
    write_strategy(limits="max_company: 1, max_sector: 1")
    DEFAULT_PATH.write_text("\n".join(l for l in TAGS.splitlines() if ETF not in l) + "\n")
    section = _portfolio()["strategy"]
    assert any(e["reason"] == "unclassified" and e["name"] for e in section["excluded"])
    world = next(v for v in result.valuation.holdings if v.holding.isin == ETF)
    assert any(e["eur_value"] == str(world.eur_value) for e in section["excluded"])
    # companies held only through the excluded ETF must not appear anywhere
    assert not [b for b in section["breaches"] if b["key"] in ("US0000TEST19", "JP0000TEST05")]
    acme = [b for b in section["breaches"] if b["key"] == "US0000TEST01"]
    direct = sum((v.eur_value for v in result.valuation.holdings if v.holding.isin == "US0000TEST01"), Decimal(0))
    assert acme
    for b in acme:  # only Acme's own, directly held value counts
        assert abs(Decimal(b["weight"]) * Decimal(section["base_eur"]) - direct) < Decimal("0.01")
    assert all(Decimal(b["excess_eur"]) > 0 for b in section["breaches"])


def test_unclassified_etf_sector_values_add_up_to_base(snapshot_with_etf, write_strategy, monkeypatch):
    write_strategy()
    DEFAULT_PATH.write_text("\n".join(l for l in TAGS.splitlines() if ETF not in l) + "\n")
    seen = []
    real = strategy.evaluate
    monkeypatch.setattr(strategy, "evaluate", lambda s, p, inputs, *a, **k: (seen.append(inputs), real(s, p, inputs, *a, **k))[1])
    _portfolio()
    inputs = seen[0]
    assert min(inputs.sectors.values()) >= 0
    assert sum(inputs.sectors.values(), Decimal(0)) == inputs.base_eur
    assert not {"US0000TEST19", "JP0000TEST05"} & set(inputs.companies)


def test_held_flag_counts_untagged_holdings(snapshot_with_etf, write_strategy):
    write_strategy()
    strategy.DEFAULT_PATH.write_text(strategy.DEFAULT_PATH.read_text() + "  INETEST00011: 'why'\n")
    DEFAULT_PATH.write_text("\n".join(l for l in TAGS.splitlines() if "INETEST00011" not in l) + "\n")
    rows = {t["isin"]: t for t in _portfolio()["strategy"]["theses"]}
    assert rows["INETEST00011"]["held"] is True


def test_trading212_buckets_limit_the_split(snapshot_with_etf):
    strategy.DEFAULT_PATH.write_text((STRATEGY % ("", 0)).replace(
        "zerodha_buckets: [india]", "zerodha_buckets: [india], trading212_buckets: [us, europe]"))
    try:
        t212 = _portfolio()["strategy"]["new_money"]["trading212"]
        assert {r["key"] for r in t212["split"]} <= {"us", "europe"}
        assert sum(Decimal(r["eur"]) for r in t212["split"]) == Decimal(t212["available_eur"])
    finally:
        strategy.DEFAULT_PATH.unlink(missing_ok=True)


def test_trading212_buckets_without_targets_give_reason(snapshot_with_etf):
    strategy.DEFAULT_PATH.write_text((STRATEGY % ("", 0)).replace(
        "zerodha_buckets: [india]", "trading212_buckets: [taiwan]"))
    try:
        t212 = _portfolio()["strategy"]["new_money"]["trading212"]
        assert t212 == {"reason": "no Trading 212 bucket has a target above 0"}
    finally:
        strategy.DEFAULT_PATH.unlink(missing_ok=True)
