import pytest

from portfolyzer import __main__ as cli
from portfolyzer.config import ConfigError, read_env_file, require
from portfolyzer.sources.trading212 import archive_raw
from tests.trading212_fixture import raw


def test_env_file_parsing(tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        "# comment\n\nT212_API_KEY=abc123\nexport T212_API_SECRET='s3cr=et'\nQUOTED=\"x y\"\nnot a line\n",
        encoding="utf-8",
    )
    assert read_env_file(env) == {"T212_API_KEY": "abc123", "T212_API_SECRET": "s3cr=et", "QUOTED": "x y"}


def test_environment_overrides_file(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("T212_API_KEY=from-file\n")
    monkeypatch.setenv("T212_API_KEY", "from-env")
    assert require("T212_API_KEY", env_file=env) == {"T212_API_KEY": "from-env"}


def test_missing_values_are_named_not_shown(tmp_path, monkeypatch):
    monkeypatch.delenv("T212_API_KEY", raising=False)
    monkeypatch.delenv("T212_API_SECRET", raising=False)
    env = tmp_path / ".env"
    env.write_text("T21_API_KEY=typo-value\n")
    with pytest.raises(ConfigError) as info:
        require("T212_API_KEY", "T212_API_SECRET", env_file=env)
    assert "T212_API_KEY, T212_API_SECRET" in str(info.value)
    assert "typo-value" not in str(info.value)


def test_cli_parses_an_archive(tmp_path, capsys):
    directory = archive_raw(raw(), tmp_path / "trading212")
    assert cli.main(["t212-fetch", "--from-archive", str(directory)]) == 0
    out = capsys.readouterr().out
    assert "Trading 212 (EUR account): 4 positions, cash 2500 EUR" in out


def test_cli_reports_errors_without_traceback(tmp_path, capsys):
    assert cli.main(["t212-fetch", "--from-archive", str(tmp_path / "missing")]) == 1
    assert capsys.readouterr().err.startswith("error:")


def test_rebuild_cli_with_several_archives(client, tmp_path, monkeypatch, capsys):
    # Regression: printing after the session closed crashed with DetachedInstanceError (2+ archives).
    from datetime import date, datetime, timezone

    from sqlmodel import Session

    from portfolyzer.db import engine
    from portfolyzer.refresh import refresh
    from tests.ecb_fixture import ecb_csv
    from tests.zerodha_console_fixture import build_workbook

    for as_of in (date(2026, 11, 27), date(2026, 11, 30)):
        with Session(engine) as session:
            refresh(
                session, raw_root=tmp_path / "raw", as_of=as_of, now=datetime(2026, 12, 1, tzinfo=timezone.utc),
                t212_client=None, zerodha_file=build_workbook(tmp_path / "h.xlsx"), fetch_ecb=lambda d, n: ecb_csv(),
            )
    monkeypatch.setattr(cli, "RAW_DIR", tmp_path / "raw")
    assert cli.main(["rebuild"]) == 0
    out = capsys.readouterr().out
    assert "rebuilt 2026-11-27" in out and "rebuilt 2026-11-30" in out and "2 snapshot(s) rebuilt" in out


def _capture_refresh(monkeypatch, tmp_path):
    """Stub cli.refresh to record its keyword arguments, then stop with a clean RefreshError."""
    from portfolyzer.refresh import RefreshError

    seen = {}

    def fake(session, **kwargs):
        seen.update(kwargs)
        raise RefreshError("stopped for test")

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    monkeypatch.setattr(cli, "refresh", fake)
    monkeypatch.setattr(cli, "INBOX", inbox)
    return seen, inbox


def test_refresh_cli_passes_all_inbox_ledgers(tmp_path, monkeypatch, capsys):
    from tests.zerodha_console_fixture import build_workbook

    seen, inbox = _capture_refresh(monkeypatch, tmp_path)
    build_workbook(inbox / "holdings-ZZ9999.xlsx")
    for name in ("ledger-ZZ9999.csv", "ledger-ZZ9999-b.csv"):
        (inbox / name).write_text("x\n")
    assert cli.main(["refresh", "--no-t212"]) == 1
    assert sorted(p.name for p in seen["ledger_files"]) == ["ledger-ZZ9999-b.csv", "ledger-ZZ9999.csv"]
    assert seen["fetch_ecb_history"] is cli.fx.fetch_ecb_history
    assert seen["fetch_benchmark"] is cli.benchmark.fetch_benchmark
    assert "stopped for test" in capsys.readouterr().err


def test_refresh_cli_explicit_ledger_flags(tmp_path, monkeypatch):
    seen, inbox = _capture_refresh(monkeypatch, tmp_path)
    from tests.zerodha_console_fixture import build_workbook

    holdings = build_workbook(tmp_path / "h.xlsx")
    first, second = tmp_path / "a.csv", tmp_path / "b.csv"
    cli.main(["refresh", "--no-t212", "--zerodha", str(holdings), "--ledger", str(first), "--ledger", str(second)])
    assert seen["ledger_files"] == [first, second]


def test_refresh_cli_no_zerodha_passes_no_ledgers(tmp_path, monkeypatch):
    seen, inbox = _capture_refresh(monkeypatch, tmp_path)
    (inbox / "ledger-ZZ9999.csv").write_text("x\n")
    cli.main(["refresh", "--no-t212", "--no-zerodha"])
    assert tuple(seen["ledger_files"]) == ()


def test_ledger_backfill_cli_rebuilds(client, tmp_path, monkeypatch, capsys):
    from datetime import date, datetime, timezone

    from sqlmodel import Session

    from portfolyzer.db import engine
    from portfolyzer.refresh import refresh
    from tests.ecb_fixture import ecb_csv
    from tests.test_refresh_cashflows import fake_history, write_ledger
    from tests.zerodha_console_fixture import build_workbook

    with Session(engine) as session:
        refresh(
            session, raw_root=tmp_path / "raw", as_of=date(2026, 11, 30), now=datetime(2026, 12, 1, tzinfo=timezone.utc),
            t212_client=None, zerodha_file=build_workbook(tmp_path / "h.xlsx"), fetch_ecb=lambda d, n: ecb_csv(),
        )
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    write_ledger(inbox / "ledger-ZZ9999.csv")
    monkeypatch.setattr(cli, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(cli, "INBOX", inbox)
    monkeypatch.setattr(cli.fx, "fetch_ecb_history", fake_history([]))
    assert cli.main(["ledger-backfill"]) == 0
    out = capsys.readouterr().out
    assert "2026-11-30" in out and "1 snapshot(s) rebuilt" in out
    assert (tmp_path / "raw" / "2026-11-30" / "zerodha" / "ledger" / "01.csv").is_file()


def test_ledger_backfill_cli_unusable_ledger_is_a_clean_error(tmp_path, monkeypatch, capsys):
    (tmp_path / "raw").mkdir()
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "ledger-ZZ9999.csv").write_text("not a ledger\n")
    monkeypatch.setattr(cli, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(cli, "INBOX", inbox)
    assert cli.main(["ledger-backfill"]) == 1
    assert capsys.readouterr().err.startswith("error:")


def test_returns_summary_lines(capsys):
    portfolio = {"returns": {"accounts": [
        {"name": "Trading 212", "currency": "EUR", "net_invested": "800.00", "gain": "50.00", "gain_pct": "6.25", "notes": None},
        {"name": "Zerodha", "currency": "INR", "net_invested": None, "gain": None, "gain_pct": None,
         "history": {"notes": ["no ledger"]}},
    ]}, "returns_note": None}
    cli._print_returns(portfolio)
    out = capsys.readouterr().out
    assert "  Trading 212: net invested 800.00 EUR, gain 50.00 EUR (6.25%)" in out
    assert "  Zerodha: not available (no ledger)" in out
    cli._print_returns({"returns": None, "returns_note": "No cash flows stored."})
    assert "Returns: No cash flows stored." in capsys.readouterr().out


def test_t212_fetch_prints_transaction_count_and_dates_not_amounts(tmp_path, monkeypatch, capsys):
    from tests.t212_transactions_fixture import item, page

    pages = [page([item("DEPOSIT", 1234, "2026-01-05T10:00:00Z"), item("WITHDRAW", -200, "2026-06-01T10:00:00Z")])]
    monkeypatch.setattr(cli, "fetch_transaction_pages", lambda client: pages)
    monkeypatch.setattr(cli, "RAW_DIR", tmp_path / "raw")

    class Stub:
        def fetch_raw(self):
            return raw()

    monkeypatch.setattr(cli, "_t212_client", lambda: Stub())
    assert cli.main(["t212-fetch"]) == 0
    out = capsys.readouterr().out
    assert "2 transaction(s) from 2026-01-05 to 2026-06-01" in out
    assert "1234" not in out and "200" not in out


def test_t212_fetch_without_history_permission_still_succeeds(tmp_path, monkeypatch, capsys):
    from tests.refresh_helpers import t212_client

    monkeypatch.setattr(cli, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(cli, "_t212_client", lambda: t212_client(transactions_status=403))
    assert cli.main(["t212-fetch"]) == 0
    out = capsys.readouterr().out
    assert "positions, cash" in out
    assert "  transactions: not fetched (Trading 212 refused /equity/history/transactions?limit=50 (403)" in out
    assert "history:transactions" in out


def test_t212_fetch_with_unreadable_transactions_still_succeeds(tmp_path, monkeypatch, capsys):
    from portfolyzer.sources.t212_transactions import TransactionsParseError

    def unreadable(pages, currency):
        raise TransactionsParseError("transactions page 1 has no items list")

    monkeypatch.setattr(cli, "fetch_transaction_pages", lambda client: [b"{}"])
    monkeypatch.setattr(cli, "parse_transactions", unreadable)
    monkeypatch.setattr(cli, "RAW_DIR", tmp_path / "raw")

    class Stub:
        def fetch_raw(self):
            return raw()

    monkeypatch.setattr(cli, "_t212_client", lambda: Stub())
    assert cli.main(["t212-fetch"]) == 0
    assert "  transactions: not fetched (transactions page 1 has no items list)" in capsys.readouterr().out


def _real_refresh_cli(client, tmp_path, monkeypatch):
    """refresh_cmd end to end on synthetic data: only the network pieces are stubbed."""
    from datetime import date

    from portfolyzer.db import engine
    from portfolyzer.models import Snapshot  # noqa: F401
    from portfolyzer import store
    from sqlmodel import Session
    from tests.ecb_fixture import ecb_csv
    from tests.refresh_helpers import t212_client
    from tests.t212_transactions_fixture import item, page
    from tests.test_refresh_cashflows import fake_history, write_ledger
    from tests.zerodha_console_fixture import build_workbook

    with Session(engine) as session:
        store.reset(session)
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    build_workbook(inbox / "holdings-ZZ9999.xlsx")
    write_ledger(inbox / "ledger-ZZ9999.csv")
    monkeypatch.setattr(cli, "INBOX", inbox)
    monkeypatch.setattr(cli, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(cli, "_t212_client", lambda: t212_client(transactions=[page([item("DEPOSIT", 1000, "2026-01-05T10:00:00Z")])]))
    monkeypatch.setattr(cli, "fetch_ecb_csv", lambda d, n: ecb_csv())
    real = cli.refresh  # no network for markets or ETF holdings
    monkeypatch.setattr(cli, "refresh", lambda session, **kw: real(session, **{**kw, "fetch_markets": None, "fetch_etf": None, "etf_sources": None, "fetch_benchmark": None}))
    monkeypatch.setattr(cli.fx, "fetch_ecb_history", fake_history([]))


def test_refresh_cli_prints_returns_lines_from_real_report(client, tmp_path, monkeypatch, capsys):
    _real_refresh_cli(client, tmp_path, monkeypatch)
    assert cli.main(["refresh"]) == 0
    out = capsys.readouterr().out
    # Trading 212 holds GBP/USD positions, but it is a EUR account: its value is its EUR value, so a gain shows.
    assert "  Trading 212: net invested 1000.00 EUR, gain 2512.72 EUR (251.27%)" in out
    assert "  Zerodha: net invested " in out and " INR, gain " in out


def test_refresh_cli_survives_a_failing_returns_summary(client, tmp_path, monkeypatch, capsys):
    from portfolyzer import report

    _real_refresh_cli(client, tmp_path, monkeypatch)

    def boom(*a, **k):
        raise ValueError("secret 12345.67")

    monkeypatch.setattr(report, "portfolio", boom)
    assert cli.main(["refresh"]) == 0
    captured = capsys.readouterr()
    assert "returns not available (ValueError)" in captured.out
    assert "12345.67" not in captured.out + captured.err
