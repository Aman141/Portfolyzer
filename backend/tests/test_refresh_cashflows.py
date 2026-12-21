"""M19: cash flows (Trading 212 transactions, Zerodha ledger) archived with each refresh and stored per snapshot."""

import json
import os
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlmodel import select

from portfolyzer.fx import HISTORY_LOOKBACK_DAYS, parse_ecb_history
from portfolyzer.models import Account, CashBalance, CashFlow, CashFlowSource
from portfolyzer.refresh import latest_ledger_files, rebuild
from tests.ecb_fixture import HEADER as ECB_HEADER
from tests.refresh_helpers import AS_OF, run, session, snapshot_rows, t212_client, zerodha_file  # noqa: F401
from tests.t212_transactions_fixture import item, page
from tests.zerodha_ledger_fixture import charge, ledger_csv, payment, receipt, settlement

T212, ZERODHA = "Trading 212", "Zerodha"
SAVED = datetime(2026, 12, 10, 12, 0)  # local time; after the holdings statement date (2026-11-30)

LEDGER_ROWS = [
    receipt(date(2026, 3, 2), "10000.00", "10000.00"),
    settlement(date(2026, 3, 3), "6000.00", "4000.00"),
    payment(date(2026, 9, 30), "1000.00", "3000.00"),
    charge(date(2026, 10, 1), "100.00", "2900.00"),
    receipt(date(2026, 12, 5), "5000.00", "7900.00", ref="REF0000000003"),  # after the statement date
]
TRANSACTIONS = [page([
    item("DEPOSIT", 1000, "2026-01-05T10:00:00Z"),
    item("FEE", -1.5, "2026-02-01T10:00:00Z"),
    item("WITHDRAW", -200, "2026-06-01T10:00:00Z", reference="REF0000000002"),
])]


@pytest.fixture(autouse=True)
def _zerodha_export(zerodha_file):  # run() reads it from tmp_path
    return zerodha_file


def write_ledger(path, rows=LEDGER_ROWS, saved=SAVED, **kwargs):
    path.write_bytes(ledger_csv(rows, **kwargs))
    os.utime(path, (saved.timestamp(), saved.timestamp()))
    return path


def fake_history(calls):
    """ECB history fetcher that, like the real one, starts HISTORY_LOOKBACK_DAYS before `start`."""
    def fetch(start, end, needed):
        calls.append((start, end, set(needed)))
        lines, day = [ECB_HEADER], start - timedelta(days=HISTORY_LOOKBACK_DAYS)
        while day <= end:
            if day.weekday() < 5:
                for currency, rate in (("INR", "100.0"), ("USD", "1.10")):
                    lines.append(f"EXR.D.{currency}.EUR.SP00.A,D,{currency},EUR,SP00,A,{day},{rate},{currency},0")
            day += timedelta(days=1)
        return ("\n".join(lines) + "\n").encode()
    return fetch


def run_cashflows(session, tmp_path, *, transactions=TRANSACTIONS, ledger_rows=LEDGER_ROWS, saved=SAVED, **overrides):
    files = [write_ledger(tmp_path / "ledger-ZZ9999.csv", ledger_rows, saved)] if ledger_rows is not None else []
    kwargs = dict(
        t212_client=t212_client(transactions=transactions), ledger_files=files, fetch_ecb_history=fake_history([]),
    )
    kwargs.update(overrides)
    return run(session, tmp_path, **kwargs)


def account_name(session, account_id):
    return session.get(Account, account_id).name


def flow_rows(session):
    return sorted(
        (account_name(session, f.account_id), f.on, f.direction, f.amount, f.currency, f.source)
        for f in session.exec(select(CashFlow))
    )


def source_rows(session):
    return {
        account_name(session, s.account_id): (s.archive_date, s.first_on, s.last_on, s.complete, s.notes)
        for s in session.exec(select(CashFlowSource))
    }


def cash_rows(session):
    return sorted((account_name(session, c.account_id), c.currency, c.amount) for c in session.exec(select(CashBalance)))


def test_refresh_archives_cashflow_inputs(session, tmp_path):
    run_cashflows(session, tmp_path)

    raw_dir = tmp_path / "raw" / "2026-11-30"
    assert (raw_dir / "trading212" / "transactions" / "page-001.json").read_bytes() == TRANSACTIONS[0]
    assert (raw_dir / "zerodha" / "ledger" / "01.csv").read_bytes() == (tmp_path / "ledger-ZZ9999.csv").read_bytes()
    assert (raw_dir / "fx" / "ecb-history.csv").is_file()
    manifest = json.loads((raw_dir / "manifest.json").read_text())
    assert [(e["file"], e["origin"]) for e in manifest["ledger"]] == [("01.csv", "inbox")]
    assert datetime.fromisoformat(manifest["ledger"][0]["saved_at"]).date() == SAVED.date()


def test_build_stores_flows_and_sources(session, tmp_path):
    result = run_cashflows(session, tmp_path)

    assert flow_rows(session) == [
        (T212, date(2026, 1, 5), "in", Decimal("1000"), "EUR", "trading212_api"),
        (T212, date(2026, 6, 1), "out", Decimal("200"), "EUR", "trading212_api"),
        (ZERODHA, date(2026, 3, 2), "in", Decimal("10000.00"), "INR", "zerodha_ledger"),
        (ZERODHA, date(2026, 9, 30), "out", Decimal("1000.00"), "INR", "zerodha_ledger"),
    ]
    assert source_rows(session) == {
        T212: (AS_OF, date(2026, 1, 5), date(2026, 6, 1), True, None),
        ZERODHA: (AS_OF, date(2026, 3, 2), date(2026, 9, 30), True, None),
    }
    assert result.cashflows == {
        T212: "2 deposits/withdrawals from 2026-01-05 to 2026-06-01, complete",
        ZERODHA: "2 deposits/withdrawals from 2026-03-02 to 2026-09-30, complete",
    }


def test_zerodha_cash_is_balance_at_statement_date(session, tmp_path):
    result = run_cashflows(session, tmp_path)

    assert (ZERODHA, "INR", Decimal("2900.00")) in cash_rows(session)  # not the closing balance (7900.00)
    assert date(2026, 12, 5) not in {f.on for f in session.exec(select(CashFlow))}
    assert "Zerodha cash is not tracked (not in the holdings export)" not in result.notes
    assert result.valuation.accounts[ZERODHA].eur_total > 0
    zerodha_cash = [c for c in result.valuation.cash if c.cash.account == ZERODHA]
    assert [(c.cash.currency, c.cash.amount) for c in zerodha_cash] == [("INR", Decimal("2900.00"))]


def test_ledger_saved_before_statement_marks_partial(session, tmp_path):
    result = run_cashflows(session, tmp_path, ledger_rows=LEDGER_ROWS[:4], saved=datetime(2026, 11, 20, 12, 0))

    _, _, _, complete, notes = source_rows(session)[ZERODHA]
    assert complete is False
    assert "2026-11-20" in notes and "2026-11-30" in notes
    assert any(n.startswith("Zerodha") and "2026-11-20" in n for n in result.notes)
    assert result.cashflows[ZERODHA].endswith("partial")


def test_t212_position_older_than_first_deposit_marks_partial(session, tmp_path):
    late = [page([item("DEPOSIT", 1000, "2026-11-10T10:00:00Z")])]  # fixture positions were opened on 2026-11-02
    result = run_cashflows(session, tmp_path, transactions=late)

    _, _, _, complete, notes = source_rows(session)[T212]
    assert complete is False
    assert "2026-11-10" in notes and "2026-11-02" in notes
    assert any(n.startswith("Trading 212") and "2026-11-02" in n for n in result.notes)


def test_rebuild_reproduces_cashflows(session, tmp_path):
    run_cashflows(session, tmp_path)
    before = (snapshot_rows(session), flow_rows(session), source_rows(session), cash_rows(session))

    rebuild(session, tmp_path / "raw")

    assert (snapshot_rows(session), flow_rows(session), source_rows(session), cash_rows(session)) == before


def test_weekend_first_deposit_gets_a_rate(session, tmp_path):
    calls = []
    sunday = [page([item("DEPOSIT", 1000, "2026-01-04T10:00:00Z")])]
    assert date(2026, 1, 4).weekday() == 6
    run_cashflows(session, tmp_path, transactions=sunday, fetch_ecb_history=fake_history(calls))

    assert [start for start, _, _ in calls] == [date(2026, 1, 4)]
    assert calls[0][1] == AS_OF
    history = parse_ecb_history((tmp_path / "raw" / "2026-11-30" / "fx" / "ecb-history.csv").read_bytes())
    assert history.rate_on("INR", date(2026, 1, 4)) is not None


def test_no_ledger_keeps_not_tracked_note(session, tmp_path):
    result = run_cashflows(session, tmp_path, ledger_rows=None)

    assert "Zerodha cash is not tracked (not in the holdings export)" in result.notes
    assert ZERODHA not in {a for a, _, _ in cash_rows(session)}
    assert ZERODHA not in source_rows(session)
    assert not (tmp_path / "raw" / "2026-11-30" / "zerodha" / "ledger").exists()


def test_transactions_403_does_not_abort_refresh(session, tmp_path):
    result = run_cashflows(session, tmp_path, t212_client=t212_client(transactions_status=403))

    assert result.snapshot.as_of == AS_OF
    assert any("history:transactions" in n and n.startswith("Trading 212") for n in result.notes)
    assert T212 not in source_rows(session)
    assert not (tmp_path / "raw" / "2026-11-30" / "trading212" / "transactions").exists()
    assert "history:transactions" in result.cashflows[T212]


def test_invalid_ledger_is_ignored_with_a_note(session, tmp_path):
    broken = [receipt(date(2026, 3, 2), "10000.00", "9999.00")]  # running balance does not follow
    result = run_cashflows(session, tmp_path, ledger_rows=broken)

    assert any(n.startswith("Zerodha ledger ignored: ") for n in result.notes)
    assert "Zerodha cash is not tracked (not in the holdings export)" in result.notes
    assert ZERODHA not in source_rows(session)
    assert ZERODHA not in {a for a, _, _ in cash_rows(session)}


def test_earlier_archive_ledger_is_reused_and_counted_once(session, tmp_path):
    run_cashflows(session, tmp_path)
    later = date(2026, 12, 7)
    run_cashflows(session, tmp_path, as_of=later)  # the same file in the inbox again

    raw_dir = tmp_path / "raw" / later.isoformat()
    assert sorted(p.name for p in (raw_dir / "zerodha" / "ledger").iterdir()) == ["01.csv"]
    manifest = json.loads((raw_dir / "manifest.json").read_text())
    assert [e["origin"] for e in manifest["ledger"]] == ["archive:2026-11-30"]


def test_ledger_files_ordered_by_first_entry_date(session, tmp_path):
    newer = write_ledger(tmp_path / "ledger-a.csv", LEDGER_ROWS[2:4], opening="4000.00")
    older = write_ledger(tmp_path / "ledger-b.csv", LEDGER_ROWS[:2])
    run_cashflows(session, tmp_path, ledger_rows=None, ledger_files=[newer, older])

    ledger_dir = tmp_path / "raw" / "2026-11-30" / "zerodha" / "ledger"
    assert (ledger_dir / "01.csv").read_bytes() == older.read_bytes()
    assert (ledger_dir / "02.csv").read_bytes() == newer.read_bytes()
    assert (ZERODHA, "INR", Decimal("2900.00")) in cash_rows(session)


def test_latest_ledger_files_sorted_by_modification_time(tmp_path):
    second = write_ledger(tmp_path / "ledger-a.csv", saved=datetime(2026, 12, 2))
    first = write_ledger(tmp_path / "ledger-b.csv", saved=datetime(2026, 12, 1))
    (tmp_path / "holdings-ZZ9999.csv").write_text("not a ledger")
    assert latest_ledger_files(tmp_path) == [first, second]


def test_ledger_unchanged_since_marks_partial(session, tmp_path):
    run_cashflows(session, tmp_path)
    manifest_path = tmp_path / "raw" / "2026-11-30" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["ledger_unchanged_since"] = "2026-10-31"  # written by refresh in a later step; read here
    manifest_path.write_text(json.dumps(manifest))

    rebuild(session, tmp_path / "raw")

    _, _, _, complete, notes = source_rows(session)[ZERODHA]
    assert complete is False and "2026-10-31" in notes
