from decimal import Decimal

from portfolyzer.config import REPO_ROOT
from portfolyzer.strategy import Target, load_strategy


def write(tmp_path, text):
    path = tmp_path / "strategy.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_missing_file_is_not_a_problem(tmp_path):
    assert load_strategy(tmp_path / "none.yaml") == (None, [])


def test_loads_example_file():
    s, problems = load_strategy(REPO_ROOT / "config" / "strategy.example.yaml")
    assert problems == []
    assert s.primary_dimension == "region"
    assert s.sell_margin == Decimal("1.25")
    assert sum(t.weight for t in s.targets["region"].values()) == Decimal(1)


def test_percent_becomes_ratio_and_band_defaults(tmp_path):
    s, problems = load_strategy(write(tmp_path, "targets:\n  region:\n    india: {weight: 30}\n    us: {weight: 70}\n"))
    assert problems == []
    assert s.targets["region"]["india"] == Target(Decimal("0.3"), Decimal("0.05"))


def test_fraction_weights_are_reported(tmp_path):
    s, problems = load_strategy(
        write(tmp_path, "targets:\n  region:\n    india: {weight: 0.3}\n    global: {weight: 0.5}\n    us: {weight: 0.2}\n")
    )
    assert "region" not in s.targets
    assert any("region" in p and "add up to 1" in p and "percent" in p for p in problems)


def test_unknown_bucket_drops_only_that_dimension(tmp_path):
    s, problems = load_strategy(
        write(tmp_path, "targets:\n  region:\n    mars: {weight: 100}\n  exposure_currency:\n    USD: {weight: 100}\n")
    )
    assert "region" not in s.targets and "exposure_currency" in s.targets
    assert any("mars" in p for p in problems)


def test_bad_limits_fall_back(tmp_path):
    s, problems = load_strategy(write(tmp_path, "limits: {max_company: -5, sell_margin: 0.9}\n"))
    assert s.max_company is None
    assert s.sell_margin == Decimal("1.25")
    assert len([p for p in problems if "no targets" not in p]) == 2


def test_invalid_yaml_and_unknown_keys(tmp_path):
    s, problems = load_strategy(write(tmp_path, "targets: ["))
    assert s is None and len(problems) == 1
    s, problems = load_strategy(write(tmp_path, "targts: {}\n"))
    assert any("targts" in p for p in problems)


def problems_for(tmp_path, text):
    return load_strategy(write(tmp_path, text))


def test_bad_weight_or_band_drops_dimension(tmp_path):
    for spec in ("{weight: -5}", "{weight: abc}", "{weight: 100, band: -1}", "{weight: 100, band: x}"):
        s, problems = problems_for(tmp_path, f"targets:\n  region:\n    india: {spec}\n")
        assert "region" not in s.targets and len(problems) == 1


def test_weights_slightly_off_100(tmp_path):
    s, problems = problems_for(tmp_path, "targets:\n  region:\n    india: {weight: 59.9}\n    us: {weight: 40}\n")
    assert "region" not in s.targets
    assert any("99.9" in p for p in problems)


def test_invalid_thesis_isin(tmp_path):
    s, problems = problems_for(tmp_path, "theses:\n  BAD: why\n  US0000TEST01: ok\n")
    assert s.theses == {"US0000TEST01": "ok"}
    assert any("BAD" in p for p in problems)


def test_primary_dimension_must_be_a_valid_target(tmp_path):
    region = "targets:\n  region:\n    us: {weight: 100}\n"
    s, problems = problems_for(tmp_path, region + "new_money: {primary_dimension: sector}\n")
    assert any("sector" in p for p in problems)
    # default (region) missing while another dimension is valid
    s, problems = problems_for(tmp_path, "targets:\n  asset_class:\n    equity: {weight: 100}\n")
    assert any("primary_dimension" in p and "region" in p for p in problems)
    # unhashable value must not crash
    s, problems = problems_for(tmp_path, region + "new_money: {primary_dimension: [a]}\n")
    assert s is not None and any("primary_dimension" in p for p in problems)


def test_bad_new_money_values(tmp_path):
    s, problems = problems_for(tmp_path, "new_money: {cash_buffer_eur: -3, zerodha_buckets: india}\n")
    assert s.cash_buffer_eur == 0 and s.zerodha_buckets == ()
    assert len([p for p in problems if "no targets" not in p]) == 2
    s, problems = problems_for(tmp_path, "new_money: {trading212_buckets: us}\n")
    assert s.trading212_buckets is None and any("trading212_buckets" in p for p in problems)
    s, problems = problems_for(tmp_path, "new_money: {cash_buffer_eur: abc}\n")
    assert s.cash_buffer_eur == 0 and len([p for p in problems if "no targets" not in p]) == 1


def test_non_mapping_entries_and_top_level(tmp_path):
    s, problems = problems_for(tmp_path, "watchlist: [a, {name: x}]\nchanges: [1]\n")
    assert s.watchlist == [{"name": "x"}] and s.changes == []
    assert len([p for p in problems if "no targets" not in p]) == 2
    s, problems = problems_for(tmp_path, "- a\n- b\n")
    assert s is None and len(problems) == 1


# --- drift and breaches (Task 2) ---

from portfolyzer.strategy import Inputs, Strategy, breaches, drift, sector_drift  # noqa: E402

D = Decimal


def t(weight, band=5):
    return Target(D(weight) / 100, D(band) / 100)


def make_strategy(max_company=None, max_sector=None, margin="1.25"):
    return Strategy({}, {}, max_company, max_sector, D(margin), "region", D(0), (), {}, [], [])


def make_inputs(sectors=None, companies=None, base="1000"):
    return Inputs({}, D(base), sectors or {}, companies or {}, [], None, None, None, None, {})


def test_drift_statuses():
    targets = {"india": t(30), "global": t(50), "us": t(20)}
    values = {"india": D(200), "global": D(500), "us": D(250), "taiwan": D(50)}
    rows = drift(targets, values, D(1000))
    by = {r["key"]: r for r in rows}
    assert rows[0]["key"] == "india"
    assert by["india"]["status"] == "under"
    assert D(by["india"]["gap"]) == D("-0.1")
    assert D(by["india"]["gap_eur"]) == D("-100")
    assert by["global"]["status"] == "ok"
    assert by["us"]["status"] == "ok"
    assert by["taiwan"]["status"] == "untargeted"


def test_targeted_bucket_with_nothing_held():
    rows = drift({"europe": t(10)}, {}, D(1000))
    assert D(rows[0]["eur_value"]) == 0
    assert rows[0]["status"] == "under"


def test_sector_drift_ignores_placeholders():
    sectors = {"Information Technology": D(300), "Financials": D(100), "Funds (not split)": D(600)}
    targets = {"Information Technology": t(50), "Financials": t(50)}
    result = sector_drift(targets, sectors)
    by = {r["key"]: r for r in result["rows"]}
    assert D(by["Information Technology"]["weight"]) == D("0.75")
    assert D(result["unknown_weight"]) == D("0.6")


def test_company_limit_is_soft_then_sell():
    inputs = make_inputs(companies={"A": ("A Inc", D(110)), "B": ("B Inc", D(130)), "C": ("C Inc", D(100))})
    result = breaches(make_strategy(max_company=D("0.10")), inputs)
    by = {b["key"]: b for b in result}
    assert by["A"]["action"] == "stop_adding"
    assert by["B"]["action"] == "sell_flag"
    assert D(by["B"]["excess_eur"]) == 30
    assert "C" not in by
    assert result[0]["key"] == "B"


def test_sector_limit():
    inputs = make_inputs(sectors={"Information Technology": D(400), "Funds (not split)": D(600)})
    result = breaches(make_strategy(max_sector=D("0.30")), inputs)
    assert [(b["kind"], b["key"], b["action"]) for b in result] == [("sector", "Information Technology", "sell_flag")]


def test_empty_base_returns_reason():
    assert drift({"india": t(100)}, {}, D(0)) == []
    inputs = make_inputs(companies={"A": ("A", D(5))}, base="0")
    assert breaches(make_strategy(max_company=D("0.10")), inputs) == []


def test_over_status_inclusive_edges_and_ordering():
    targets = {"india": t(30), "global": t(40), "us": t(20), "europe": t(10)}
    # india 0.25 and europe 0.05 sit on the lower edge (ok, gap -0.05 each); global 0.50 -> over
    values = {"india": D(250), "global": D(500), "us": D(200), "europe": D(50), "taiwan": D(0)}
    rows = drift(targets, values, D(1000))
    by = {r["key"]: r for r in rows}
    assert by["india"]["status"] == "ok"
    assert by["europe"]["status"] == "ok"
    assert by["global"]["status"] == "over"
    # upper edge: exactly target + band is ok
    assert drift({"us": t(20)}, {"us": D(250)}, D(1000))[0]["status"] == "ok"
    assert drift({"us": t(20)}, {"us": D(251)}, D(1000))[0]["status"] == "over"
    assert drift({"us": t(20)}, {"us": D(149)}, D(1000))[0]["status"] == "under"
    # gaps ascending (ties by key): europe, india (-0.05), us (0), global (+0.10); untargeted last
    assert [r["key"] for r in rows] == ["europe", "india", "us", "global", "taiwan"]
    assert by["taiwan"]["status"] == "untargeted"


# --- new-money split -------------------------------------------------------------------------

from portfolyzer.numbers import round_to_total  # noqa: E402
from portfolyzer.strategy import split_new_money  # noqa: E402

SPLIT_TARGETS = {"india": Target(Decimal("0.3"), Decimal("0.05")), "global": Target(Decimal("0.5"), Decimal("0.05")),
                 "us": Target(Decimal("0.2"), Decimal("0.05"))}
SPLIT_VALUES = {"india": Decimal(200), "global": Decimal(500), "us": Decimal(300)}
SPLIT_ALL = ["india", "global", "us"]


def test_split_fills_biggest_gap_first():
    result = split_new_money(Decimal(100), SPLIT_TARGETS, SPLIT_VALUES, Decimal(1000), SPLIT_ALL)
    assert result["india"].quantize(Decimal("0.01")) == Decimal("72.22")
    assert result["global"].quantize(Decimal("0.01")) == Decimal("27.78")
    assert result["us"] == 0
    assert abs(sum(result.values()) - Decimal(100)) < Decimal("1e-20")


def test_split_deficits_exactly_cover_amount():
    # B' = 2000: deficits india 400, global 500, us 100 add up to the amount, so each gets its deficit
    result = split_new_money(Decimal(1000), SPLIT_TARGETS, SPLIT_VALUES, Decimal(1000), SPLIT_ALL)
    assert result == {"india": Decimal(400), "global": Decimal(500), "us": Decimal(100)}


def test_split_small_gaps_then_by_target():
    # B' = 2000: deficits india 400, us 100 (sum 500) < 1000; the other 500 goes by target 0.3 : 0.2
    result = split_new_money(Decimal(1000), SPLIT_TARGETS, SPLIT_VALUES, Decimal(1000), ["india", "us"])
    assert result == {"india": Decimal(700), "us": Decimal(300)}


def test_split_no_gaps_splits_by_target_weight():
    # everything eligible is already above its target after the new money: pure target split
    values = {"india": Decimal(100), "global": Decimal(700), "us": Decimal(300)}
    result = split_new_money(Decimal(100), SPLIT_TARGETS, values, Decimal(1000), ["global", "us"])
    assert result["global"].quantize(Decimal("0.01")) == Decimal("71.43")
    assert result["us"].quantize(Decimal("0.01")) == Decimal("28.57")
    assert abs(sum(result.values()) - Decimal(100)) < Decimal("1e-20")


def test_split_only_eligible():
    result = split_new_money(Decimal(100), SPLIT_TARGETS, SPLIT_VALUES, Decimal(1000), ["india"])
    assert result == {"india": Decimal(100)}


def test_untargeted_never_gets_money():
    values = {**SPLIT_VALUES, "taiwan": Decimal(50)}
    result = split_new_money(Decimal(100), SPLIT_TARGETS, values, Decimal(1050), SPLIT_ALL + ["taiwan"])
    assert "taiwan" not in result


def test_no_eligible_target_returns_none():
    assert split_new_money(Decimal(100), SPLIT_TARGETS, SPLIT_VALUES, Decimal(1000), ["taiwan"]) is None


def test_round_to_total_step():
    rounded = round_to_total({"a": Decimal("1.5"), "b": Decimal("1.5")}, Decimal("3"), Decimal("1"))
    assert sum(rounded.values()) == Decimal("3")


# ---- journal status ----

import json as _json
from datetime import date as _date

from portfolyzer.strategy import journal_status


def _review(directory, name, review_date, kind, suggestions=()):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(
        _json.dumps({"date": review_date, "kind": kind, "suggestions": list(suggestions)}), encoding="utf-8")


def test_journal_empty_dir(tmp_path):
    status = journal_status(tmp_path / "nope", _date(2026, 11, 10))
    expected = {"reviews": 0, "last_review": None, "last_quarterly": None, "days_since_quarterly": None,
                "quarterly_due": True, "open_suggestions": [], "problems": []}
    assert expected.items() <= status.items()


def test_journal_open_suggestions_and_due(tmp_path):
    _review(tmp_path, "2026-08-01-quarterly.json", "2026-08-01", "quarterly",
            [{"id": "a", "status": "open"}, {"id": "b", "status": "done"}])
    _review(tmp_path, "2026-11-01-monthly.json", "2026-11-01", "monthly", [{"id": "c", "status": "open"}])
    status = journal_status(tmp_path, _date(2026, 11, 10))
    assert status["reviews"] == 2
    assert status["last_review"] == {"date": "2026-11-01", "kind": "monthly"}
    assert status["last_quarterly"] == "2026-08-01"
    assert status["days_since_quarterly"] == 101
    assert status["quarterly_due"] is True
    assert status["open_suggestions"] == [
        {"id": "a", "status": "open", "review_date": "2026-08-01", "review_file": "2026-08-01-quarterly.json"},
        {"id": "c", "status": "open", "review_date": "2026-11-01", "review_file": "2026-11-01-monthly.json"}]


def test_journal_not_due_within_95_days(tmp_path):
    _review(tmp_path, "2026-10-01-quarterly.json", "2026-10-01", "quarterly")
    status = journal_status(tmp_path, _date(2026, 12, 1))
    assert status["days_since_quarterly"] == 61
    assert status["quarterly_due"] is False


def test_corrupt_journal_is_reported(tmp_path):
    _review(tmp_path, "2026-10-01-quarterly.json", "2026-10-01", "quarterly")
    (tmp_path / "2026-11-01-monthly.json").write_text("{", encoding="utf-8")
    status = journal_status(tmp_path, _date(2026, 12, 1))
    assert status["reviews"] == 1
    assert len(status["problems"]) == 1 and "2026-11-01-monthly.json" in status["problems"][0]


def test_journal_bad_kind_date_and_suggestion(tmp_path):
    _review(tmp_path, "a.json", "2026-10-01", "weekly")
    _review(tmp_path, "b.json", "not-a-date", "monthly")
    _review(tmp_path, "c.json", "2026-10-02", "monthly", ["oops", {"id": "x", "status": "open"}])
    status = journal_status(tmp_path, _date(2026, 12, 1))
    assert status["reviews"] == 1
    assert [s["id"] for s in status["open_suggestions"]] == ["x"]
    assert len(status["problems"]) == 3
    assert all(f in " ".join(status["problems"]) for f in ("a.json", "b.json", "c.json"))


# ---- final-review fixes ----

import pytest as _pytest  # noqa: E402

from portfolyzer.strategy import evaluate  # noqa: E402


def test_example_file_evaluates_to_json(tmp_path):
    s, problems = load_strategy(REPO_ROOT / "config" / "strategy.example.yaml")
    section = evaluate(s, problems, make_inputs(), {})
    text = _json.dumps(section)
    assert section["watchlist"][0]["added"] == "2026-12-10"
    assert section["changes"][0]["date"] == "2026-12-10"
    assert "2026-12-10" in text


def test_dates_as_keys_and_nested_are_strings(tmp_path):
    s, problems = problems_for(
        tmp_path,
        "targets:\n  region:\n    us: {weight: 100}\n"
        "changes:\n  - 2026-12-10: created\n  - {date: 2026-12-11, change: x, more: [2026-12-12]}\n"
        "watchlist:\n  - {name: a, added: 2026-12-10}\n",
    )
    assert problems == []
    assert s.changes == [{"2026-12-10": "created"}, {"date": "2026-12-11", "change": "x", "more": ["2026-12-12"]}]
    assert s.watchlist == [{"name": "a", "added": "2026-12-10"}]
    _json.dumps(evaluate(s, problems, make_inputs(), {}))


def test_profile_with_date_is_text(tmp_path):
    s, _ = problems_for(tmp_path, "profile: {since: 2026-01-01}\n")
    assert s.profile == {"since": "2026-01-01"}


def test_money_in_drift_and_breaches_is_rounded_to_cents():
    rows = drift({"us": t(30)}, {"us": D("100.123456"), "x": D("33.3333333")}, D("333.333333"))
    for row in rows:
        for field in ("eur_value", "gap_eur"):
            if row[field] is not None:
                assert D(row[field]) == D(row[field]).quantize(D("0.01")), (row["key"], field)
    by = {r["key"]: r for r in rows}
    assert by["us"]["eur_value"] == "100.12" and by["x"]["eur_value"] == "33.33"
    inputs = make_inputs(companies={"A": ("A", D("133.335"))})
    found = breaches(make_strategy(max_company=D("0.10")), inputs)
    assert found[0]["excess_eur"] == "33.34"  # 133.335 - 100, half up


def test_non_utf8_file_is_a_problem(tmp_path):
    path = tmp_path / "strategy.yaml"
    path.write_bytes(b"profile: {goals: \xff\xfe}\n")
    s, problems = load_strategy(path)
    assert s is None and len(problems) == 1 and "strategy.yaml" in problems[0]


def test_no_targets_is_one_problem(tmp_path):
    for text in ("", "limits: {max_company: 10}\n", "targets: {}\n"):
        s, problems = problems_for(tmp_path, text)
        assert s is not None
        assert len(problems) == 1 and "no targets defined" in problems[0] and "region" in problems[0], text
    # only an invalid dimension: its own problem is enough, no extra "no targets" message
    s, problems = problems_for(tmp_path, "targets:\n  region:\n    mars: {weight: 100}\n")
    assert not any("no targets defined" in p for p in problems)
    s, problems = problems_for(tmp_path, "targets:\n  asset_class:\n    equity: {weight: 100}\n")
    assert len(problems) == 1 and "primary_dimension" in problems[0]


def test_empty_thesis_is_empty_string(tmp_path):
    s, problems = problems_for(tmp_path, "theses:\n  US0000TEST01:\n  US0000TEST02: real\n")
    assert s.theses == {"US0000TEST01": "", "US0000TEST02": "real"}
    assert not any("None" in v for v in s.theses.values())


def test_open_suggestions_name_their_file(tmp_path):
    _review(tmp_path, "2026-11-01-monthly.json", "2026-11-01", "monthly", [{"id": "m", "status": "open"}])
    _review(tmp_path, "2026-11-01-quarterly.json", "2026-11-01", "quarterly", [{"id": "q", "status": "open"}])
    status = journal_status(tmp_path, _date(2026, 11, 10))
    assert {s["id"]: s["review_file"] for s in status["open_suggestions"]} == {
        "m": "2026-11-01-monthly.json", "q": "2026-11-01-quarterly.json"}
