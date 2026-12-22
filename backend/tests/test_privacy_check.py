import importlib.util
import json
from pathlib import Path

import openpyxl
import pytest

_spec = importlib.util.spec_from_file_location(
    "privacy_check", Path(__file__).resolve().parents[2] / "tools" / "privacy_check.py"
)
pc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pc)


@pytest.fixture
def private(tmp_path, monkeypatch):
    """A fake data/ folder and .env with made-up private values."""
    data = tmp_path / "data"
    (data / "inbox").mkdir(parents=True)
    (data / "raw" / "trading212").mkdir(parents=True)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Client ID", "QQ1234"])
    ws.append(["Symbol", "ISIN", "Sector", "Quantity Available", "Average Price"])
    ws.append(["FAKEBANK", "INEQQQ000017", "FINANCIAL SERVICES", 52.0, 777.4321])
    wb.save(data / "inbox" / "holdings-QQ1234.xlsx")

    (data / "inbox" / "ledger-QQ1234.csv").write_text(
        "particulars,posting_date,debit\n"
        "Funds added using UPI with reference number 998877665544,2025-01-02,0\n"
    )
    (data / "raw" / "trading212" / "positions.json").write_text(json.dumps(
        [{"instrument": {"ticker": "QQQX_US_EQ", "isin": "US00QQQX0019", "name": "Quuxly Holdings Inc", "currency": "USD"},
          "quantity": 3.14159265, "createdAt": "2026-12-02T10:00:00Z"}]
    ))
    (data / "raw" / "fx").mkdir()
    (data / "raw" / "fx" / "ecb.csv").write_text(
        "KEY,CURRENCY,TIME_PERIOD,OBS_VALUE\nEXR.D.USD.EUR.SP00.A,USD,2026-11-30,1.08561\n"
    )
    reviews = data / "strategy" / "reviews"
    reviews.mkdir(parents=True)
    (reviews / "2026-12-15-quarterly.json").write_text(json.dumps({
        "date": "2026-12-15", "kind": "quarterly", "summary": "Trim concentrated positions gradually",
        "suggestions": [{"instrument": "Zyxel Widgets Corp", "symbol": "ZYXW", "action": "hold",
                         "reason": "Stop adding new money here"}],
    }))
    (data / "assets.yaml").write_text(
        'assets:\n  - name: "Quornfield Plot"\n    value: 2614377\n    as_of: 2026-12-10\n'
    )
    (data / "strategy" / "plan.yaml").write_text(
        'name: "Quillmark Holdings"\nnote: "Repay the loan at maturity"\n'
    )
    strategy = tmp_path / "strategy.yaml"
    strategy.write_text(
        "profile: Long horizon investor with irregular income\n"
        "watchlist:\n  - name: Quornia Holdings\n    isin: US00QUOR0012\n"
        "theses:\n  US00QUOR0012: Compounder with durable margins\n"
    )
    env = tmp_path / ".env"
    env.write_text("T212_API_KEY=key-abcdefgh-123\nSHORT=abc\n")

    monkeypatch.setattr(pc, "DATA", data)
    monkeypatch.setattr(pc, "ENV_FILE", env)
    monkeypatch.setattr(pc, "STRATEGY_FILE", strategy)
    return pc.private_tokens()


def patch(path, *lines):
    body = "\n".join(f"+{line}" for line in lines)
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +1,{len(lines)} @@\n{body}\n"


def test_tokens_are_derived_from_private_files(private):
    for token in ("QQ1234", "FAKEBANK", "INEQQQ000017", "777.4321", "998877665544",
                  "QQQX_US_EQ", "US00QQQX0019", "Quuxly Holdings Inc", "3.14159265", "key-abcdefgh-123"):
        assert token in private, token
    # Generic labels, headers, dates, short/round numbers and short .env values are not tokens.
    # Public reference data (ECB rates under data/**/fx/) is not private either.
    for generic in ("Symbol", "FINANCIAL SERVICES", "52", "particulars", "2026-12-02T10:00:00Z", "abc",
                    "EXR.D.USD.EUR.SP00.A", "1.08561"):
        assert generic not in private, generic


def test_strategy_identifiers_are_tokens(private):
    for token in ("Zyxel Widgets Corp", "ZYXW", "Quornia Holdings", "US00QUOR0012"):
        assert token in private, token


def test_strategy_free_text_is_not_a_token(private):
    for text in ("Stop adding new money here", "Trim concentrated positions gradually",
                 "Compounder with durable margins", "Long horizon investor with irregular income"):
        assert text not in private, text
    assert pc.check(patch("docs/notes.md", "Stop adding new money here"), private) == []


def test_env_secrets_are_masked_in_findings(private):
    findings = pc.check(patch("backend/app.py", 'KEY = "key-abcdefgh-123"'), private)
    assert findings == ["backend/app.py:1: contains '<value of T212_API_KEY from .env>'"]


@pytest.mark.parametrize("line", [
    "# e.g. FAKEBANK", 'isin = "INEQQQ000017"', "avg = Decimal('777.4321')", "ref 998877665544", "QQQX_US_EQ",
])
def test_real_values_in_added_lines_are_blocked(private, line):
    assert len(pc.check(patch("backend/tests/test_x.py", "ok", line), private)) == 1


def test_synthetic_values_pass(private):
    assert pc.check(patch("backend/tests/test_x.py", 'holding("ALPHAIND", "INETEST00011", 7, "1234.5678")'), private) == []


@pytest.mark.parametrize("path", [".env", "backend/.env", "data/inbox/x.csv", "backend/portfolio.db",
                                  "config/targets.yaml", "holdings-ZZ1.xlsx", "exports/ledger-ZZ1.csv"])
def test_private_paths_are_blocked(path):
    assert pc.check(patch(path, "x"), {}) == [f"{path}: private file must not be committed"]


@pytest.mark.parametrize("path", [".env.example", "config/targets.example.yaml", "backend/tests/test_data.py"])
def test_safe_paths_pass(path):
    assert pc.check(patch(path, "x"), {}) == []


def test_line_numbers_and_commits_in_log_output(private):
    log = "commit:0123456789abcdef\n" + patch("plan.md", "fine", "fine", "see FAKEBANK")
    assert pc.check(log, private) == ["01234567 plan.md:3: contains 'FAKEBANK'"]


def test_removed_lines_are_not_findings(private):
    diff = "--- a/plan.md\n+++ b/plan.md\n@@ -1 +1 @@\n-see FAKEBANK\n+see XYZETF-E\n"
    assert pc.check(diff, private) == []


def test_asset_yaml_values_are_tokens(private):
    for token in ("Quornfield Plot", "2614377"):
        assert token in private, token


def test_archived_asset_yaml_is_covered(private):
    archive = pc.DATA / "raw" / "2026-12-10" / "assets"
    archive.mkdir(parents=True)
    (archive / "assets.yaml").write_text('assets:\n  - name: "Brindlemoor Barn"\n    value: 7351982\n    as_of: 2026-12-10\n')
    tokens = pc.private_tokens()
    assert "Brindlemoor Barn" in tokens
    assert "7351982" in tokens


def test_plan_yaml_identifiers_only(private):
    assert "Quillmark Holdings" in private
    assert "Repay the loan at maturity" not in private


def test_unparsable_yaml_exits(private):
    (pc.DATA / "assets.yaml").write_text("assets: [unclosed\n  - : :\n")
    with pytest.raises(SystemExit):
        pc.private_tokens()


def test_archived_ledger_values_are_tokens(private):
    archive = pc.DATA / "raw" / "2026-12-21" / "zerodha" / "ledger"
    archive.mkdir(parents=True)
    (archive / "01.csv").write_text(
        "particulars,reference,posting_date,voucher_type,debit,credit,net_balance\n"
        "Funds added via bank transfer 554433221100,REF0000000009,2025-01-02,Bank Receipts,0,100.5,100.5\n"
    )
    tokens = pc.private_tokens()
    assert "REF0000000009" in tokens
    assert "554433221100" in tokens  # a long number inside free-text particulars is caught too


def test_archived_transactions_values_are_tokens(private):
    archive = pc.DATA / "raw" / "2026-12-21" / "trading212" / "transactions"
    archive.mkdir(parents=True)
    (archive / "page-001.json").write_text(json.dumps(
        {"items": [{"type": "DEPOSIT", "reference": "REF0000000008", "amount": 50,
                    "dateTime": "2026-01-05T09:00:00Z"}], "nextPagePath": None}
    ))
    assert "REF0000000008" in pc.private_tokens()


def test_trading212_transaction_type_names_are_not_tokens(private):
    archive = pc.DATA / "raw" / "2026-12-21" / "trading212" / "transactions"
    archive.mkdir(parents=True)
    kinds = ["DEPOSIT", "WITHDRAW", "TRANSFER", "INTEREST_ON_FREE_CASH"]
    (archive / "page-001.json").write_text(json.dumps(
        {"items": [{"type": kind, "reference": "REF0000000007", "amount": 1} for kind in kinds], "nextPagePath": None}
    ))
    tokens = pc.private_tokens()
    assert "REF0000000007" in tokens
    assert not set(kinds) & set(tokens)


def test_benchmarks_folder_is_public_data(private):
    folder = pc.DATA / "raw" / "2026-12-21" / "benchmarks"
    folder.mkdir(parents=True)
    (folder / "world.json").write_text(json.dumps({"chart": {"result": [{"price": 123.456789}]}}))
    assert "123.456789" not in pc.private_tokens()


def test_generic_asset_name_emergency_fund_is_not_a_token(private):
    # A heading the app itself uses: an asset of that name is not private, other names still are.
    archive = pc.DATA / "raw" / "2026-12-22" / "assets"
    archive.mkdir(parents=True)
    (archive / "assets.yaml").write_text('assets:\n  - name: "Emergency fund"\n  - name: "Brindlemoor Barn"\n')
    tokens = pc.private_tokens()
    assert "Emergency fund" not in tokens and "Brindlemoor Barn" in tokens
