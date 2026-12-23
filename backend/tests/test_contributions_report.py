"""The contributions section: the snapshot's Trading 212 flows by month against a made-up plan."""

from tests import test_returns_report
from tests.refresh_helpers import t212_client
from tests.test_returns_report import portfolio, seed


def test_contributions_against_plan(tmp_path):
    seed(tmp_path)
    plan = tmp_path / "plan.yaml"
    plan.write_text("months:\n  - {month: 2026-01, to_trading212_eur: 1200, status: done}\n"
                    "  - {month: 2026-06, to_trading212_eur: 0}\n"
                    "  - {month: 2027-02, to_trading212_eur: \"500 + bonus\", status: planned}\n")
    c = portfolio(plan_path=plan)["contributions"]
    assert c["plan_found"] is True and c["known_until"] == "2026-11-30" and c["plan_months"] == 3
    rows = {r["month"]: r for r in c["rows"]}
    assert list(rows) == ["2026-01", "2026-03", "2026-06", "2027-02"]
    assert rows["2026-01"] == {"month": "2026-01", "planned_eur": "1200.00", "planned_text": None, "status": "done",
                               "in_eur": "1000.00", "out_eur": "0.00", "diff_eur": "-200.00", "so_far": False,
                               "zerodha_in_inr": None}
    assert rows["2026-03"]["zerodha_in_inr"] == "10000.00" and rows["2026-03"]["planned_eur"] is None
    assert rows["2026-06"]["diff_eur"] == "-200.00"
    assert rows["2027-02"]["in_eur"] is None and rows["2027-02"]["planned_text"] == "500 + bonus"
    assert (c["planned_eur"], c["net_eur"], c["diff_eur"]) == ("1200.00", "800.00", "-400.00")
    assert c["notes"] == []


def test_contributions_without_a_plan(tmp_path):
    seed(tmp_path)
    body = portfolio(plan_path=tmp_path / "missing.yaml")
    c = body["contributions"]
    assert c["plan_found"] is False and [r["month"] for r in c["rows"]] == ["2026-01", "2026-03", "2026-06"]
    assert not any("plan.yaml" in p for p in body["config_problems"])


def test_broken_plan_is_a_config_problem(tmp_path):
    seed(tmp_path)
    plan = tmp_path / "plan.yaml"
    plan.write_text("months: [")
    body = portfolio(plan_path=plan)
    assert body["contributions"]["plan_found"] is True and body["contributions"]["rows"]
    assert body["contributions"]["plan_months"] == 0  # the card says the plan has no usable months
    assert any(p.startswith("plan.yaml") for p in body["config_problems"])


def test_no_trading212_history_gives_no_section(tmp_path, monkeypatch):
    # The key lacks the history permission: Trading 212 refuses, and no flow source is stored.
    monkeypatch.setattr(test_returns_report, "t212_client",
                        lambda transactions=None: t212_client(transactions=transactions, transactions_status=403))
    seed(tmp_path, ledger=False)
    assert portfolio()["contributions"] is None
