"""M14: snapshot versions, carry-forward of skipped accounts, and the comparison baseline."""

import json
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlmodel import Session, create_engine, select

from portfolyzer import report
from portfolyzer.db import create_db_and_tables
from portfolyzer.models import Position, Snapshot
from portfolyzer.refresh import rebuild, refresh
from portfolyzer.versions import assign
from tests.ecb_fixture import ecb_csv
from tests.test_refresh import t212_client
from tests.zerodha_console_fixture import build_workbook

T, Z = "Trading 212", "Zerodha"
D1 = date(2026, 11, 30)


def test_assign_rules():
    history = [
        {T: 1, Z: 1},  # first snapshot
        {T: 2, Z: 1},  # only Trading 212 fresh
        {T: 3, Z: 1},
        {T: 4, Z: 2},  # both fresh again
        {T: 4, Z: 3},  # only Zerodha fresh
        {T: 5, Z: 3},  # Trading 212 now too: both fresh since version 2, even though not in one refresh
        {T: 5, Z: 3},  # nothing fresh at all
    ]
    assert assign(history) == [(1, 0), (1, 1), (1, 2), (2, 0), (2, 1), (3, 0), (3, 1)]


def test_assign_single_account_and_new_account():
    assert assign([{T: 1}, {T: 2}, {T: 3}]) == [(1, 0), (2, 0), (3, 0)]
    # Zerodha appearing for the first time counts as fresh; a stale older export does not.
    assert assign([{T: 1}, {T: 1, Z: 5}, {T: 2, Z: 4}]) == [(1, 0), (1, 1), (2, 0)]
    assert assign([]) == []


@pytest.fixture
def session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    create_db_and_tables(engine)
    with Session(engine) as s:
        yield s


def _day(session, tmp_path, n, *, statement=None, skip_t212=False, skip_zerodha=False):
    """Refresh on day D1+n. `statement`: Zerodha export date (a new file), else the inbox file is reused."""
    as_of = D1 + timedelta(days=n)
    inbox = tmp_path / "holdings-ZZ9999.xlsx"
    if statement is not None:
        build_workbook(inbox, title=f"Equity Holdings Statement as on {statement}")
    return refresh(
        session, raw_root=tmp_path / "raw", as_of=as_of,
        now=datetime(as_of.year, as_of.month, as_of.day, 15, tzinfo=timezone.utc),
        t212_client=None if skip_t212 else t212_client(),
        zerodha_file=None if skip_zerodha else inbox,
        fetch_ecb=lambda d, needed: ecb_csv(),
    )


def _history(session, tmp_path):
    _day(session, tmp_path, 0, statement=D1 - timedelta(days=1))  # 1: both fresh
    _day(session, tmp_path, 1)  # 1.1: same Zerodha export reused
    third = _day(session, tmp_path, 2, skip_zerodha=True)  # 1.2: Zerodha carried forward
    _day(session, tmp_path, 3, skip_t212=True)  # 1.3: Trading 212 carried forward too
    _day(session, tmp_path, 4, statement=D1 + timedelta(days=3))  # 2: new export + fresh fetch
    return third


def test_versions_follow_fresh_data(session, tmp_path):
    third = _history(session, tmp_path)
    series = report.snapshots(session)
    assert [(s["as_of"], s["version"], s["major"]) for s in series] == [
        ("2026-11-30", "1", True), ("2026-12-01", "1.1", False), ("2026-12-02", "1.2", False),
        ("2026-12-03", "1.3", False), ("2026-12-04", "2", True),
    ]
    # The carried account is kept, never dropped, and the archive says where it came from.
    manifest = json.loads((third.raw_dir / "manifest.json").read_text())
    assert manifest["carried_forward"] == {"zerodha": "2026-12-01"}
    assert (third.raw_dir / "zerodha" / "holdings.xlsx").is_file()
    assert set(third.valuation.accounts) == {T, Z}
    assert "Zerodha: not refreshed; carried forward from the snapshot of 2026-12-01" in third.notes


def test_carried_trading212_keeps_its_fetch_time(session, tmp_path):
    _history(session, tmp_path)
    manifest = json.loads((tmp_path / "raw" / "2026-12-03" / "manifest.json").read_text())
    assert manifest["carried_forward"] == {"trading212": "2026-12-02"}
    assert manifest["trading212_fetched_at"] == "2026-12-02T15:00:00+00:00"
    snap = session.exec(select(Snapshot).where(Snapshot.as_of == date(2026, 12, 3))).one()
    prices = {p.price_as_of for p in session.exec(select(Position).where(Position.snapshot_id == snap.id))}
    assert date(2026, 12, 2) in prices  # Trading 212 prices keep their real date


def test_portfolio_sources_say_what_is_fresh(session, tmp_path):
    _history(session, tmp_path)
    minor = report.portfolio(session, date(2026, 12, 2))
    assert minor["version"] == "1.2" and minor["major"] is False
    sources = {s["account"]: s for s in minor["sources"]}
    assert sources[T]["refreshed"] is True and sources[T]["data_as_of"] == "2026-12-02"
    assert sources[Z]["refreshed"] is False
    assert (sources[Z]["since_version"], sources[Z]["since_as_of"], sources[Z]["data_as_of"]) == (
        "1", "2026-11-30", "2026-11-29")
    latest = report.portfolio(session)
    assert latest["version"] == "2" and all(s["refreshed"] for s in latest["sources"])


def test_changes_baseline_major_and_minor(session, tmp_path):
    _history(session, tmp_path)
    # A minor version is compared with the start of its version and shows only refreshed accounts.
    minor = report.changes(session, date(2026, 12, 2))
    assert (minor["from"], minor["from_version"], minor["to_version"]) == ("2026-11-30", "1", "1.2")
    assert minor["compared_with"] == "start of this version"
    assert {h["account"] for h in minor["holdings"]} == {T}
    assert {a["name"]: a["refreshed"] for a in minor["accounts"]} == {T: True, Z: False}
    # A major version is compared with the previous major version, skipping the minors.
    major = report.changes(session)
    assert (major["from"], major["from_version"], major["to_version"]) == ("2026-11-30", "1", "2")
    assert major["compared_with"] == "previous major version"
    assert {h["account"] for h in major["holdings"]} == {T, Z}
    # Market context uses the same baseline.
    assert report.portfolio(session)["markets"]["from"] == "2026-11-30"
    # The first version has nothing to compare with.
    assert report.changes(session, D1) is None


def test_rebuild_reproduces_versions(session, tmp_path):
    _history(session, tmp_path)
    before = [(s["as_of"], s["version"], s["total_eur"]) for s in report.snapshots(session)]
    rebuild(session, tmp_path / "raw")
    assert [(s["as_of"], s["version"], s["total_eur"]) for s in report.snapshots(session)] == before
