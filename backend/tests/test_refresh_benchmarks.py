"""ETF comparison: benchmark prices fetched and archived with a refresh (synthetic prices only)."""

import json
from datetime import date

import pytest
from sqlmodel import Session

from portfolyzer import store
from portfolyzer.benchmark import BenchmarkError
from portfolyzer.db import engine
from portfolyzer.refresh import backfill_benchmarks
from tests.benchmark_fixture import yahoo_body
from tests.test_refresh_cashflows import run_cashflows
from tests.zerodha_console_fixture import build_workbook


def fake_fetch(calls, fail=()):
    def fetch(b, earliest, as_of):
        calls.append((b.key, earliest, as_of))
        if b.key in fail:
            raise BenchmarkError("HTTP 503")
        return yahoo_body([(date(2025, 12, 1), 100.0), (date(2026, 11, 27), 110.0)])
    return fetch


@pytest.fixture
def session(tmp_path):
    build_workbook(tmp_path / "holdings-ZZ9999.xlsx")
    with Session(engine) as s:
        store.reset(s)
        yield s


def manifest(tmp_path):
    raw = sorted((tmp_path / "raw").iterdir())[-1]
    return raw, json.loads((raw / "manifest.json").read_text())


def test_refresh_archives_benchmarks(session, tmp_path):
    calls = []
    run_cashflows(session, tmp_path, fetch_benchmark=fake_fetch(calls))
    raw, m = manifest(tmp_path)
    assert sorted(p.name for p in (raw / "benchmarks").iterdir()) == ["nifty50.json", "sp500.json", "world.json"]
    assert m["benchmark_notes"] == []
    assert {key for key, _, _ in calls} == {"world", "sp500", "nifty50"}
    assert all(earliest == date(2026, 1, 5) for _, earliest, _ in calls)  # the earliest synthetic flow


def test_refresh_one_benchmark_failing_is_a_note(session, tmp_path):
    result = run_cashflows(session, tmp_path, fetch_benchmark=fake_fetch([], fail={"sp500"}))
    raw, m = manifest(tmp_path)
    assert sorted(p.name for p in (raw / "benchmarks").iterdir()) == ["nifty50.json", "world.json"]
    assert len(m["benchmark_notes"]) == 1 and "S&P 500 ETF" in m["benchmark_notes"][0]
    assert result is not None  # the snapshot is saved


def test_refresh_without_cash_flows_fetches_no_benchmarks(session, tmp_path):
    calls = []
    run_cashflows(session, tmp_path, transactions=[], ledger_rows=None, fetch_benchmark=fake_fetch(calls))
    raw, m = manifest(tmp_path)
    assert calls == [] and not (raw / "benchmarks").exists() and "benchmark_notes" not in m


def test_backfill_benchmarks_adds_folder_once(session, tmp_path):
    run_cashflows(session, tmp_path)  # an archive made before this feature
    raw, _ = manifest(tmp_path)
    assert not (raw / "benchmarks").exists()
    done = backfill_benchmarks(tmp_path / "raw", fake_fetch([]))
    assert [(name, count) for name, count, _ in done] == [(raw.name, 3)]
    assert (raw / "benchmarks" / "world.json").is_file()
    assert manifest(tmp_path)[1]["benchmark_notes"] == []
    assert backfill_benchmarks(tmp_path / "raw", fake_fetch([])) == []
