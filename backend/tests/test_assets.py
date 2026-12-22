from datetime import date
from decimal import Decimal
from pathlib import Path

from portfolyzer.assets import load_assets, parse_assets
from portfolyzer.config import REPO_ROOT


def test_missing_file_is_no_assets(tmp_path):
    assert load_assets(tmp_path / "none.yaml") == (None, [])


def test_loads_example_file():
    book, problems = load_assets(REPO_ROOT / "config" / "assets.example.yaml")
    assert problems == []
    assert any(a.kind == "immovable" for a in book.assets)
    assert book.liabilities


def test_unquoted_and_quoted_dates():
    for as_of in ("2026-12-10", '"2026-12-10"'):
        book, problems = parse_assets(
            f"assets:\n  - {{name: A, kind: cash, currency: EUR, value: 10, as_of: {as_of}}}\n"
        )
        assert problems == []
        assert book.assets[0].as_of == date(2026, 12, 10)


def test_bad_entries_are_rejected_not_defaulted():
    good = "name: Good, kind: cash, currency: EUR, value: 5, as_of: 2026-12-10"
    bad = [
        "value: 0",
        'value: "abc"',
        "kind: house",
        "currency: euro",
        "region: mars",
        "colour: red",
    ]
    base = {"name": "name: X", "kind": "kind: cash", "currency": "currency: EUR",
            "value": "value: 5", "as_of": "as_of: 2026-12-10"}
    lines = [f"  - {{{good}}}"]
    for defect in bad:
        key = defect.split(":")[0]
        fields = dict(base)
        fields[key] = defect
        lines.append("  - {" + ", ".join(fields.values()) + "}")
    book, problems = parse_assets("assets:\n" + "\n".join(lines) + "\n")
    assert len(book.assets) == 1
    assert len(book.rejected) == 6
    assert len(problems) == 6
    for i, problem in enumerate(problems, start=1):
        assert f"assets[{i}] X: " in problem


def test_liability_needs_no_kind():
    ok = "liabilities:\n  - {name: Loan, currency: EUR, value: 100, as_of: 2026-12-10, secured_by: Home}\n"
    book, problems = parse_assets(ok)
    assert problems == [] and book.liabilities[0].kind is None
    assert book.liabilities[0].secured_by == "Home"
    bad = "liabilities:\n  - {name: Loan, kind: cash, currency: EUR, value: 100, as_of: 2026-12-10}\n"
    book, problems = parse_assets(bad)
    assert book.liabilities == [] and len(book.rejected) == 1
    assert "kind" in problems[0] and "liabilities[0] Loan: " in problems[0]


def test_invalid_yaml_and_non_utf8(tmp_path):
    book, problems = parse_assets(": :")
    assert book is None and len(problems) == 1
    path = tmp_path / "assets.yaml"
    path.write_bytes(b"\xff\xfe")
    book, problems = load_assets(path)
    assert book is None and len(problems) == 1


def test_values_are_decimal():
    book, _ = parse_assets("assets:\n  - {name: A, kind: other, currency: INR, value: 1234567.50, as_of: 2026-12-10}\n")
    value = book.assets[0].value
    assert isinstance(value, Decimal) and value == Decimal("1234567.5")


def test_unhashable_values_are_rejected_not_crashing():
    text = (
        "assets:\n"
        "  - {name: Good, kind: cash, currency: EUR, value: 5, as_of: 2026-12-10}\n"
        "  - {name: R, kind: cash, region: [x], currency: EUR, value: 5, as_of: 2026-12-10}\n"
        "  - {name: K, kind: {a: 1}, currency: EUR, value: 5, as_of: 2026-12-10}\n"
        "  - {name: C, kind: cash, currency: [EUR], value: 5, as_of: 2026-12-10}\n"
    )
    book, problems = parse_assets(text)
    assert len(book.assets) == 1 and len(book.rejected) == 3 and len(problems) == 3


def test_messages_never_echo_value_or_rate():
    text = (
        "assets:\n"
        '  - {name: A, kind: cash, currency: EUR, value: "12,34,567", as_of: 2026-12-10}\n'
        "  - {name: B, kind: cash, currency: EUR, value: -987654, as_of: 2026-12-10}\n"
        '  - {name: C, kind: cash, currency: EUR, value: 5, rate: "-3,141", as_of: 2026-12-10}\n'
    )
    book, problems = parse_assets(text)
    assert len(problems) == 3 and len(book.rejected) == 3
    for message in problems + [r.message for r in book.rejected]:
        assert not any(digits in message for digits in ("12,34,567", "987654", "3,141", "34,567"))
    assert "value" in problems[0] and "rate" in problems[2]


def test_yaml_error_does_not_quote_the_file():
    book, problems = parse_assets("assets:\n  - {name: A, value: 123456789\n  bad: [1, 2\n")
    assert book is None and len(problems) == 1
    assert "123456789" not in problems[0] and "not valid YAML" in problems[0]


def test_rejected_currency_only_when_well_formed():
    text = (
        "assets:\n"
        '  - {name: A, kind: nonsense, currency: "€", value: 5, as_of: 2026-12-10}\n'
        "  - {name: B, kind: nonsense, currency: Indian Rupee, value: 5, as_of: 2026-12-10}\n"
        "  - {name: C, kind: nonsense, currency: JPY, value: 5, as_of: 2026-12-10}\n"
    )
    book, _ = parse_assets(text)
    assert [r.currency for r in book.rejected] == [None, None, "JPY"]


def _emergency_book(flag: str, section: str = "assets"):
    kind = "    kind: cash\n" if section == "assets" else ""
    return parse_assets(f"{section}:\n  - name: Rainy day\n{kind}    currency: EUR\n    value: 1000\n"
                        f"    as_of: 2026-12-01\n{flag}")


def test_emergency_flag():
    book, problems = _emergency_book("    emergency: true\n")
    assert problems == [] and book.assets[0].emergency is True
    book, _ = _emergency_book("")
    assert book.assets[0].emergency is False


def test_emergency_must_be_true_or_false():
    for flag in ('    emergency: "yes"\n', "    emergency: 1\n"):
        book, problems = _emergency_book(flag)
        assert book.assets == [] and any("emergency must be true or false" in p for p in problems), flag


def test_liabilities_cannot_be_marked():
    book, problems = _emergency_book("    emergency: true\n", section="liabilities")
    assert book.liabilities == [] and any("unknown keys emergency" in p for p in problems)
