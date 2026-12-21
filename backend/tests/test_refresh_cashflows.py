"""M19: cash flows (Trading 212 transactions, Zerodha ledger) archived with each refresh and stored per snapshot."""

import json
import os
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlmodel import select

from portfolyzer.fx import HISTORY_LOOKBACK_DAYS, FxError, parse_ecb_history
from portfolyzer.cashflow_inputs import write_atomic
from portfolyzer.models import Account, CashBalance, CashFlow, CashFlowSource, Snapshot
from portfolyzer.refresh import backfill_ledgers, latest_ledger_files, rebuild
from tests.ecb_fixture import DEFAULT as ECB_DEFAULT, HEADER as ECB_HEADER, ecb_csv
from tests.refresh_helpers import AS_OF, run, session, snapshot_rows, t212_client, zerodha_file  # noqa: F401
from tests.t212_transactions_fixture import item, page
from tests.zerodha_console_fixture import build_workbook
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


def _of(model, snapshot_id):
    """All rows of `model`, or only those of one snapshot."""
    query = select(model)
    return query if snapshot_id is None else query.where(model.snapshot_id == snapshot_id)


def flow_rows(session, snapshot_id=None):
    return sorted(
        (account_name(session, f.account_id), f.on, f.direction, f.amount, f.currency, f.source)
        for f in session.exec(_of(CashFlow, snapshot_id))
    )


def source_rows(session, snapshot_id=None):
    return {
        account_name(session, s.account_id): (s.archive_date, s.first_on, s.last_on, s.complete, s.notes)
        for s in session.exec(_of(CashFlowSource, snapshot_id))
    }


def cash_rows(session, snapshot_id=None):
    return sorted(
        (account_name(session, c.account_id), c.currency, c.amount) for c in session.exec(_of(CashBalance, snapshot_id))
    )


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


# --- soft failures, carry-forward and ledger backfill ----------------------------------------------------

def ecb_on(as_of, needed):
    """ECB fetcher with a rate on any snapshot date (the shared fixture only covers late November)."""
    return ecb_csv({as_of: ECB_DEFAULT[date(2026, 11, 30)]})


def holdings_as_of(tmp_path, statement):
    return build_workbook(tmp_path / f"holdings-{statement}.xlsx", title=f"Equity Holdings Statement as on {statement}")


def manifest_of(tmp_path, day):
    return json.loads((tmp_path / "raw" / day.isoformat() / "manifest.json").read_text())


def snapshot_id(session, day):
    return session.exec(select(Snapshot).where(Snapshot.as_of == day)).one().id


def test_transactions_403_still_saves_snapshot(session, tmp_path):
    earlier = date(2026, 11, 26)
    run_cashflows(session, tmp_path, as_of=earlier)
    result = run_cashflows(session, tmp_path, t212_client=t212_client(transactions_status=403))

    assert result.snapshot.as_of == AS_OF
    assert any(
        n.startswith("Trading 212 deposits as of 2026-11-26: ") and "history:transactions" in n for n in result.notes
    )
    raw_dir = tmp_path / "raw" / AS_OF.isoformat()
    assert (raw_dir / "trading212" / "transactions" / "page-001.json").read_bytes() == TRANSACTIONS[0]
    assert manifest_of(tmp_path, AS_OF)["transactions"] == {"from": "2026-11-26"}
    archive_date, first_on, last_on, complete, notes = source_rows(session, result.snapshot.id)[T212]
    assert (archive_date, first_on, last_on) == (earlier, date(2026, 1, 5), date(2026, 6, 1))
    assert complete is False  # fresh positions, older deposits
    assert "Trading 212 deposits after 2026-11-26 may be missing" in notes
    assert result.cashflows[T212].endswith("partial")
    assert [r for r in flow_rows(session, result.snapshot.id) if r[0] == T212] == [
        (T212, date(2026, 1, 5), "in", Decimal("1000"), "EUR", "trading212_api"),
        (T212, date(2026, 6, 1), "out", Decimal("200"), "EUR", "trading212_api"),
    ]


def test_no_t212_carries_transactions(session, tmp_path):
    earlier = date(2026, 11, 26)
    run_cashflows(session, tmp_path, as_of=earlier)
    result = run_cashflows(session, tmp_path, t212_client=None)

    raw_dir = tmp_path / "raw" / AS_OF.isoformat()
    assert (raw_dir / "trading212" / "transactions" / "page-001.json").read_bytes() == TRANSACTIONS[0]
    assert source_rows(session, result.snapshot.id)[T212][0] == earlier
    assert source_rows(session, result.snapshot.id)[T212][3] is True  # positions and deposits from the same archive
    assert len([r for r in flow_rows(session, result.snapshot.id) if r[0] == T212]) == 2


def test_no_zerodha_carries_ledger(session, tmp_path):
    run_cashflows(session, tmp_path)
    later = date(2026, 12, 7)
    other = write_ledger(tmp_path / "ledger-other.csv", LEDGER_ROWS[:2])  # in the inbox, but Zerodha is skipped
    result = run_cashflows(session, tmp_path, as_of=later, zerodha_file=None, ledger_files=[other])

    ledger_dir = tmp_path / "raw" / later.isoformat() / "zerodha" / "ledger"
    assert sorted(p.name for p in ledger_dir.iterdir()) == ["01.csv"]
    assert (ledger_dir / "01.csv").read_bytes() == (tmp_path / "ledger-ZZ9999.csv").read_bytes()
    assert (ZERODHA, "INR", Decimal("2900.00")) in cash_rows(session, result.snapshot.id)


def test_same_day_refresh_keeps_ledger_after_inbox_emptied(session, tmp_path):
    run_cashflows(session, tmp_path)
    before = flow_rows(session)
    run_cashflows(session, tmp_path, ledger_rows=None)

    ledger = tmp_path / "raw" / AS_OF.isoformat() / "zerodha" / "ledger" / "01.csv"
    assert ledger.read_bytes() == (tmp_path / "ledger-ZZ9999.csv").read_bytes()
    assert flow_rows(session) == before


def test_unchanged_ledger_with_newer_holdings_marks_partial(session, tmp_path):
    run_cashflows(session, tmp_path)
    later = date(2026, 12, 31)
    result = run_cashflows(
        session, tmp_path, as_of=later, zerodha_file=holdings_as_of(tmp_path, later), fetch_ecb=ecb_on,
    )  # the same ledger file is still in the inbox

    assert manifest_of(tmp_path, later)["ledger_unchanged_since"] == "2026-11-30"
    _, _, _, complete, notes = source_rows(session, result.snapshot.id)[ZERODHA]
    assert complete is False and "unchanged since the snapshot of 2026-11-30" in notes


def test_new_ledger_with_newer_holdings_is_not_marked_unchanged(session, tmp_path):
    run_cashflows(session, tmp_path)
    later = date(2026, 12, 31)
    rows = LEDGER_ROWS + [receipt(date(2026, 12, 20), "100.00", "8000.00", ref="REF0000000004")]
    run_cashflows(
        session, tmp_path, as_of=later, zerodha_file=holdings_as_of(tmp_path, later), fetch_ecb=ecb_on,
        ledger_rows=rows, saved=datetime(2027, 1, 2, 12, 0),
    )

    assert "ledger_unchanged_since" not in manifest_of(tmp_path, later)


def test_bad_ledger_is_not_carried_forward(session, tmp_path):
    run_cashflows(session, tmp_path)
    good = tmp_path / "ledger-ZZ9999.csv"
    bad = tmp_path / "ledger-broken.csv"
    bad.write_bytes(b"not,a,ledger\n")
    second, third = date(2026, 12, 7), date(2026, 12, 14)

    result = run_cashflows(session, tmp_path, as_of=second, ledger_rows=None, ledger_files=[good, bad])
    assert manifest_of(tmp_path, second)["ledger_usable"] is False
    assert [(e["file"], e["name"]) for e in manifest_of(tmp_path, second)["ledger"]] == [
        ("01.csv", "ledger-ZZ9999.csv"), ("02.csv", "ledger-broken.csv"),
    ]
    assert any(n.startswith("Zerodha ledger ignored: ledger-broken.csv: ") for n in result.notes)
    assert not any("02.csv" in n for n in result.notes)
    assert ZERODHA not in {a for a, _, _ in cash_rows(session, result.snapshot.id)}

    result = run_cashflows(session, tmp_path, as_of=third, ledger_rows=None, ledger_files=[good])  # bad one removed
    manifest = manifest_of(tmp_path, third)
    assert manifest["ledger_usable"] is True
    assert [(e["file"], e["name"], e["origin"]) for e in manifest["ledger"]] == [
        ("01.csv", "ledger-ZZ9999.csv", "archive:2026-11-30"),
    ]
    assert (ZERODHA, "INR", Decimal("2900.00")) in cash_rows(session, result.snapshot.id)


def test_ecb_history_failure_is_soft(session, tmp_path):
    def failing(start, end, needed):
        raise FxError("ECB returned HTTP 503")

    result = run_cashflows(session, tmp_path, fetch_ecb_history=failing)

    assert result.snapshot.as_of == AS_OF
    assert "ECB history not available (ECB returned HTTP 503)" in result.notes
    assert not (tmp_path / "raw" / AS_OF.isoformat() / "fx" / "ecb-history.csv").exists()
    assert (ZERODHA, "INR", Decimal("2900.00")) in cash_rows(session)


def _files(directory):
    return {p.relative_to(directory): p.read_bytes() for p in sorted(directory.rglob("*")) if p.is_file()}


def test_ledger_backfill_adds_to_older_archives(session, tmp_path):
    first, second = date(2026, 9, 30), AS_OF
    run_cashflows(session, tmp_path, as_of=first, zerodha_file=holdings_as_of(tmp_path, first), fetch_ecb=ecb_on,
                  ledger_rows=None, fetch_ecb_history=None)
    run_cashflows(session, tmp_path, ledger_rows=None, fetch_ecb_history=None)
    raw = tmp_path / "raw"
    t212_before = {day: _files(raw / day.isoformat() / "trading212") for day in (first, second)}

    calls = []
    done = backfill_ledgers(raw, [write_ledger(tmp_path / "ledger-ZZ9999.csv")], fake_history(calls))
    rebuild(session, raw)

    assert [name for name, _ in done] == ["2026-09-30", "2026-11-30"]
    for day in (first, second):
        archive = raw / day.isoformat()
        assert (archive / "zerodha" / "ledger" / "01.csv").read_bytes() == (tmp_path / "ledger-ZZ9999.csv").read_bytes()
        assert (archive / "fx" / "ecb-history.csv").is_file()
        assert manifest_of(tmp_path, day)["ledger"][0]["name"] == "ledger-ZZ9999.csv"
        assert _files(archive / "trading212") == t212_before[day]
    assert [end for _, end, _ in calls] == [first, second]
    assert (ZERODHA, "INR", Decimal("3000.00")) in cash_rows(session, snapshot_id(session, first))
    assert (ZERODHA, "INR", Decimal("2900.00")) in cash_rows(session, snapshot_id(session, second))


def test_ledger_backfill_skips_archives_it_cannot_cover(session, tmp_path):
    first = date(2026, 9, 30)
    run_cashflows(session, tmp_path, as_of=first, zerodha_file=holdings_as_of(tmp_path, first), fetch_ecb=ecb_on,
                  ledger_rows=None, fetch_ecb_history=None)
    run_cashflows(session, tmp_path, ledger_rows=None, fetch_ecb_history=None)
    raw = tmp_path / "raw"
    untouched = _files(raw / AS_OF.isoformat())

    ledger = write_ledger(tmp_path / "ledger-ZZ9999.csv", LEDGER_ROWS[:4], saved=datetime(2026, 10, 15, 12, 0))
    done = backfill_ledgers(raw, [ledger], None)

    assert [name for name, _ in done] == ["2026-09-30"]
    assert (raw / first.isoformat() / "zerodha" / "ledger" / "01.csv").is_file()
    assert _files(raw / AS_OF.isoformat()) == untouched  # saved before its statement date (2026-11-30)


def test_ledger_backfill_extends_ecb_history(session, tmp_path):
    calls = []
    late = [page([item("DEPOSIT", 1000, "2026-06-01T10:00:00Z")])]
    run_cashflows(session, tmp_path, transactions=late, ledger_rows=None, fetch_ecb_history=fake_history(calls))
    raw = tmp_path / "raw"
    history_file = raw / AS_OF.isoformat() / "fx" / "ecb-history.csv"
    assert [start for start, _, _ in calls] == [date(2026, 6, 1)]
    assert parse_ecb_history(history_file.read_bytes()).rate_on("INR", date(2026, 3, 2)) is None

    backfill_ledgers(raw, [write_ledger(tmp_path / "ledger-ZZ9999.csv")], fake_history(calls))

    assert [start for start, _, _ in calls] == [date(2026, 6, 1), date(2026, 3, 2)]  # the ledger's first entry
    assert parse_ecb_history(history_file.read_bytes()).rate_on("INR", date(2026, 3, 2)) is not None


def test_unreadable_old_holdings_does_not_block_refresh(session, tmp_path):
    run_cashflows(session, tmp_path)
    raw = tmp_path / "raw"
    (raw / AS_OF.isoformat() / "zerodha" / "holdings.xlsx").write_bytes(b"not a workbook")
    later = date(2026, 12, 31)

    result = run_cashflows(  # the unchanged-ledger check reads the older archive's holdings
        session, tmp_path, as_of=later, zerodha_file=holdings_as_of(tmp_path, later), fetch_ecb=ecb_on,
    )

    assert result.snapshot.as_of == later
    assert "ledger_unchanged_since" not in manifest_of(tmp_path, later)
    assert backfill_ledgers(raw, [], None) == [("2026-11-30", ["skipped: archive unreadable (ZerodhaParseError)"])]


def test_unreadable_csv_ledger_is_ignored_with_a_note(session, tmp_path):
    broken = tmp_path / "ledger-broken.csv"  # an unbalanced quote that runs past the csv field size limit
    broken.write_bytes(b'particulars,posting_date,cost_center,voucher_type,debit,credit,net_balance\n"' + b"x" * 140_000)
    result = run_cashflows(session, tmp_path, ledger_rows=None, ledger_files=[broken])

    assert result.snapshot.as_of == AS_OF
    assert "Zerodha ledger ignored: ledger-broken.csv: not a readable CSV (csv.Error)" in result.notes
    assert "Zerodha cash is not tracked (not in the holdings export)" in result.notes
    assert ZERODHA not in source_rows(session)


@pytest.mark.parametrize("bad_page", [
    b'{"items": [], "nextPagePath": 123}',
    b'{"items": [], "nextPagePath": "/api/v0/equity/history/transactions?limit=50"}',
], ids=["non-string", "repeating"])
def test_bad_transactions_cursor_still_saves_snapshot(session, tmp_path, bad_page):
    result = run_cashflows(session, tmp_path, transactions=[bad_page] * 3)

    assert result.snapshot.as_of == AS_OF
    assert any(n.startswith("Trading 212 deposits not fetched: ") for n in result.notes)
    assert T212 not in source_rows(session)

    good, later = date(2026, 12, 7), date(2026, 12, 14)  # with an earlier archive, its pages are used instead
    run_cashflows(session, tmp_path, as_of=good)
    result = run_cashflows(session, tmp_path, as_of=later, transactions=[bad_page] * 3)
    assert result.snapshot.as_of == later
    assert any(n.startswith("Trading 212 deposits as of 2026-12-07: ") for n in result.notes)


LATE_LEDGER = [  # starts after the 2026-11-30 holdings statement, with money already in the account
    receipt(date(2026, 12, 2), "1000.00", "1500.00"),
    payment(date(2026, 12, 4), "200.00", "1300.00"),
]


def test_ledger_starting_after_statement_with_opening_gives_no_cash(session, tmp_path):
    result = run_cashflows(session, tmp_path, ledger_rows=None,
                           ledger_files=[write_ledger(tmp_path / "ledger-late.csv", LATE_LEDGER, opening="500.00")])

    assert "Zerodha cash is not tracked (not in the holdings export)" in result.notes
    assert "Zerodha: the Zerodha ledger starts after this snapshot's statement date" in result.notes
    assert ZERODHA not in {a for a, _, _ in cash_rows(session)}
    assert ZERODHA not in source_rows(session)


def test_ledger_backfill_skips_archives_before_a_late_ledger(session, tmp_path):
    first = date(2026, 9, 30)
    run_cashflows(session, tmp_path, as_of=first, zerodha_file=holdings_as_of(tmp_path, first), fetch_ecb=ecb_on,
                  ledger_rows=None, fetch_ecb_history=None)
    run_cashflows(session, tmp_path, ledger_rows=None, fetch_ecb_history=None)
    raw = tmp_path / "raw"
    untouched = _files(raw / first.isoformat())

    rows = [receipt(date(2026, 10, 5), "1000.00", "1500.00")]  # after the first statement, before the second
    done = backfill_ledgers(raw, [write_ledger(tmp_path / "ledger-late.csv", rows, opening="500.00")], None)

    assert done == [
        ("2026-09-30", ["skipped: the Zerodha ledger starts after this archive's statement date (2026-09-30)"]),
        ("2026-11-30", []),
    ]
    assert _files(raw / first.isoformat()) == untouched
    assert (raw / AS_OF.isoformat() / "zerodha" / "ledger" / "01.csv").is_file()


def test_write_atomic_replaces_target(tmp_path):
    folder = tmp_path / "archive"
    folder.mkdir()
    target = folder / "manifest.json"
    target.write_bytes(b"old")

    write_atomic(target, b"new")

    assert target.read_bytes() == b"new"
    assert [p.name for p in folder.iterdir()] == ["manifest.json"]  # no temporary file left behind
