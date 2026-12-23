from datetime import date
from decimal import Decimal as D

from portfolyzer.cashflows import Flow
from portfolyzer.contributions import Plan, PlanMonth, build, load_plan


def flow(on, amount, direction="in", currency="EUR"):
    return Flow(on, direction, D(amount), currency, "trading212_api")


def test_load_plan(tmp_path):
    p = tmp_path / "plan.yaml"
    p.write_text("""updated: 2026-12-01
months:
  - {month: 2026-11, to_trading212_eur: 1000, status: planned}
  - {month: 2026-12, to_trading212_eur: "1000 + bonus", status: skipped}
  - {month: 2027-01, to_trading212_eur: 500, status: done, buys: []}
  - {month: 13-2026, to_trading212_eur: 10}
  - {month: 2026-11, to_trading212_eur: 99}
  - {month: 2027-02, to_trading212_eur: true}
""")
    plan, problems = load_plan(p)
    assert plan.months == [PlanMonth("2026-11", D(1000), None, "planned"), PlanMonth("2026-12", None, "1000 + bonus", "skipped"),
                    PlanMonth("2027-01", D(500), None, "done")]
    assert len(problems) == 3 and all(x.startswith("plan.yaml") for x in problems)
    assert any("2026-11" in x for x in problems)


def test_load_plan_missing_and_broken(tmp_path):
    assert load_plan(tmp_path / "nope.yaml") == (None, [])
    p = tmp_path / "plan.yaml"
    p.write_text("months: [")
    plan, problems = load_plan(p)
    assert plan == Plan([], None) and len(problems) == 1
    p.write_text("months: {}")
    plan, problems = load_plan(p)
    assert plan == Plan([], None) and len(problems) == 1


def test_build_compares_with_plan():
    plan = [PlanMonth("2026-11", D(1000), None, "planned"), PlanMonth("2026-12", None, "1000 + bonus", "skipped"),
            PlanMonth("2027-01", D(500), None, "planned")]
    t212 = [flow(date(2026, 11, 3), 800), flow(date(2026, 11, 20), 100, "out"), flow(date(2026, 12, 1), 1500),
            flow(date(2027, 1, 5), 200)]
    t = build(plan, t212, [], date(2027, 1, 10))
    rows = {r.month: r for r in t.rows}
    assert [r.month for r in t.rows] == ["2026-11", "2026-12", "2027-01"]
    assert (rows["2026-11"].in_eur, rows["2026-11"].out_eur, rows["2026-11"].diff) == (D(800), D(100), D(-300))
    assert rows["2026-12"].diff is None and rows["2026-12"].text == "1000 + bonus" and rows["2026-12"].in_eur == D(1500)
    assert rows["2027-01"].diff == D(-300) and rows["2027-01"].so_far and not rows["2026-11"].so_far
    # January is still running and below plan: shown on its row, not yet in the totals.
    assert (t.planned_total, t.net_total, t.diff_total) == (D(1000), D(700), D(-300))


def test_build_unknown_future_and_recent_window():
    plan = [PlanMonth("2027-03", D(500), None, "planned")]
    t = build(plan, [flow(date(2025, 6, 1), 10), flow(date(2026, 8, 1), 20)], [], date(2027, 1, 10))
    rows = {r.month: r for r in t.rows}
    assert list(rows) == ["2026-08", "2027-03"]  # 2025-06 is older than the last 12 months
    assert rows["2027-03"].in_eur is None and rows["2027-03"].diff is None and not rows["2027-03"].so_far
    assert rows["2026-08"].in_eur == D(20) and rows["2026-08"].planned is None
    assert (t.planned_total, t.net_total, t.diff_total) == (D(0), D(0), D(0))  # the plan month is not known yet


def test_zerodha_column_and_other_currencies():
    zerodha = [Flow(date(2026, 11, 7), "in", D(50000), "INR", "zerodha_ledger")]
    t = build([], [flow(date(2026, 11, 3), 800), flow(date(2026, 11, 4), 50, currency="USD")], zerodha, date(2026, 12, 2))
    [row] = t.rows
    assert (row.month, row.in_eur, row.zerodha_in_inr) == ("2026-11", D(800), D(50000))
    assert len(t.notes) == 1 and "USD" in t.notes[0]


def test_no_trading212_history():
    t = build([PlanMonth("2026-11", D(1000), None, None)], [], [], None)
    [row] = t.rows
    assert row.in_eur is None and row.diff is None and t.planned_total == D(0)


def test_unreadable_plan_is_a_problem(tmp_path):
    p = tmp_path / "plan.yaml"
    p.write_bytes(b"months: []\n# \xff\xfe not UTF-8\n")
    plan, problems = load_plan(p)
    assert plan == Plan([], None) and len(problems) == 1 and problems[0].startswith("plan.yaml")


def test_running_month_counts_once_its_plan_is_met():
    plan = [PlanMonth("2026-11", D(1000), None, None), PlanMonth("2026-12", D(1000), None, None)]
    early = build(plan, [flow(date(2026, 11, 2), 1000)], [], date(2026, 12, 3))
    assert {r.month: r.diff for r in early.rows}["2026-12"] == D(-1000)  # the row still shows it
    assert (early.planned_total, early.diff_total) == (D(1000), D(0))  # not "behind" before the transfer arrives
    met = build(plan, [flow(date(2026, 11, 2), 1000), flow(date(2026, 12, 2), 1200)], [], date(2026, 12, 3))
    assert (met.planned_total, met.net_total, met.diff_total) == (D(2000), D(2200), D(200))


def test_emergency_target(tmp_path):
    p = tmp_path / "plan.yaml"
    p.write_text("contributions: {emergency_fund_eur: 4000}\nmonths: []\n")
    plan, problems = load_plan(p)
    assert plan.emergency_fund_eur == D(4000) and problems == []
    for bad in ("-1", '"lots"', "true", ".nan"):
        p.write_text(f"contributions: {{emergency_fund_eur: {bad}}}\nmonths: []\n")
        plan, problems = load_plan(p)
        assert plan.emergency_fund_eur is None and len(problems) == 1, bad
        assert "contributions.emergency_fund_eur must be a number of 0 or more" in problems[0]
    p.write_text("months: []\n")
    plan, problems = load_plan(p)
    assert plan.emergency_fund_eur is None and problems == []


def test_plan_amount_quoted_number_and_nan(tmp_path):
    p = tmp_path / "plan.yaml"
    p.write_text("""months:
  - {month: 2026-11, to_trading212_eur: "1000"}
  - {month: 2026-12, to_trading212_eur: .nan}
""")
    plan, problems = load_plan(p)
    assert plan.months == [PlanMonth("2026-11", D(1000), None, None)]
    assert problems == ["plan.yaml: 2026-12 to_trading212_eur must be a number or text; skipped"]


def test_plan_amount_too_big_to_be_money_stays_text(tmp_path):
    p = tmp_path / "plan.yaml"
    p.write_text('months:\n  - {month: 2026-11, to_trading212_eur: "1e30"}\n')
    plan, _ = load_plan(p)
    assert plan.months == [PlanMonth("2026-11", None, "1e30", None)]
