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
