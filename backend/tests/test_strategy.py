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
    assert len(problems) == 2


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
    # no targets at all stays silent
    assert problems_for(tmp_path, "limits: {max_company: 10}\n")[1] == []


def test_bad_new_money_values(tmp_path):
    s, problems = problems_for(tmp_path, "new_money: {cash_buffer_eur: -3, zerodha_buckets: india}\n")
    assert s.cash_buffer_eur == 0 and s.zerodha_buckets == ()
    assert len(problems) == 2
    s, problems = problems_for(tmp_path, "new_money: {cash_buffer_eur: abc}\n")
    assert s.cash_buffer_eur == 0 and len(problems) == 1


def test_non_mapping_entries_and_top_level(tmp_path):
    s, problems = problems_for(tmp_path, "watchlist: [a, {name: x}]\nchanges: [1]\n")
    assert s.watchlist == [{"name": "x"}] and s.changes == []
    assert len(problems) == 2
    s, problems = problems_for(tmp_path, "- a\n- b\n")
    assert s is None and len(problems) == 1
