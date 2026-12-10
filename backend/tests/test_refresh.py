import json
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlmodel import Session, create_engine, select

from portfolyzer.db import create_db_and_tables
from portfolyzer.models import CashBalance, FxRate, Instrument, Position, Snapshot
from portfolyzer.refresh import RefreshError, rebuild, refresh
from portfolyzer.sources.trading212 import Trading212Client, Trading212Error
from portfolyzer.sources.zerodha import ZerodhaParseError
from tests.ecb_fixture import ecb_csv
from tests.trading212_fixture import raw as t212_raw
from tests.zerodha_console_fixture import build_workbook, default_rows

AS_OF = date(2026, 11, 30)
NOW = datetime(2026, 11, 30, 15, 0, tzinfo=timezone.utc)


@pytest.fixture
def session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    create_db_and_tables(engine)
    with Session(engine) as s:
        yield s


@pytest.fixture
def zerodha_file(tmp_path):
    return build_workbook(tmp_path / "holdings-ZZ9999.xlsx")


def t212_client(responses=None):
    responses = responses or t212_raw()

    def transport(request, timeout):
        name = "positions" if request.full_url.endswith("/positions") else "account_summary"
        return 200, {}, responses[name]

    return Trading212Client("k", "s", transport=transport)


def fake_ecb(as_of, needed):
    return ecb_csv()


def run(session, tmp_path, **overrides):
    kwargs = dict(
        raw_root=tmp_path / "raw", as_of=AS_OF, now=NOW, t212_client=t212_client(),
        zerodha_file=tmp_path / "holdings-ZZ9999.xlsx", fetch_ecb=fake_ecb,
    )
    kwargs.update(overrides)
    return refresh(session, **kwargs)


def snapshot_rows(session):
    """Everything a snapshot consists of, in a comparable form (ids excluded)."""
    snap = session.exec(select(Snapshot)).one()
    positions = sorted(
        (p.listing_symbol, session.get(Instrument, p.instrument_id).isin, p.quantity, p.avg_cost, p.price,
         p.price_currency, p.price_as_of, p.price_source)
        for p in session.exec(select(Position))
    )
    cash = sorted((c.currency, c.amount) for c in session.exec(select(CashBalance)))
    fx = sorted((f.date, f.quote, f.rate) for f in session.exec(select(FxRate)))
    return snap.as_of, snap.fx_date, snap.notes, positions, cash, fx


def test_refresh_archives_inputs_and_saves_snapshot(session, tmp_path, zerodha_file):
    result = run(session, tmp_path)

    raw_dir = tmp_path / "raw" / "2026-11-30"
    assert result.raw_dir == raw_dir
    manifest = json.loads((raw_dir / "manifest.json").read_text())
    assert manifest == {"as_of": "2026-11-30", "sources": ["trading212", "zerodha"], "trading212_fetched_at": NOW.isoformat()}
    assert (raw_dir / "trading212" / "positions.json").read_bytes() == t212_raw()["positions"]
    assert (raw_dir / "zerodha" / "holdings.xlsx").read_bytes() == zerodha_file.read_bytes()
    assert (raw_dir / "fx" / "ecb.csv").read_bytes() == ecb_csv()

    snap = result.snapshot
    assert snap.as_of == AS_OF and snap.fx_date == AS_OF
    positions = session.exec(select(Position)).all()
    assert len(positions) == 4 + 3  # T212 fixture + Zerodha fixture
    assert all(isinstance(p.quantity, Decimal) for p in positions)
    cash = session.exec(select(CashBalance)).one()
    assert (cash.currency, cash.amount) == ("EUR", Decimal("2500"))
    # The same ISIN through two T212 listings is one instrument, two positions.
    acme = session.exec(select(Instrument).where(Instrument.isin == "US0000TEST01")).one()
    assert {p.listing_symbol for p in positions if p.instrument_id == acme.id} == {"ACME_US_EQ", "ACMEd_EQ"}
    # Valuation: total equals the sum of account totals, every position valued.
    v = result.valuation
    assert v.unvalued == []
    assert v.total_eur == sum(a.eur_total for a in v.accounts.values())
    assert set(v.accounts) == {"Trading 212", "Zerodha"}
    assert "Zerodha cash is not tracked (not in the holdings export)" in result.notes


def test_rebuild_reproduces_refresh_exactly(session, tmp_path, zerodha_file):
    first = run(session, tmp_path)
    before = snapshot_rows(session)

    built, skipped = rebuild(session, tmp_path / "raw")

    assert skipped == []
    assert [r.snapshot.as_of for r in built] == [AS_OF]
    assert snapshot_rows(session) == before
    assert built[0].valuation.total_eur == first.valuation.total_eur


def test_rebuild_skips_folders_without_manifest(session, tmp_path, zerodha_file):
    run(session, tmp_path)
    (tmp_path / "raw" / "2026-11-01" / "trading212").mkdir(parents=True)
    built, skipped = rebuild(session, tmp_path / "raw")
    assert len(built) == 1 and [p.name for p in skipped] == ["2026-11-01"]


def test_same_day_refresh_replaces_snapshot(session, tmp_path, zerodha_file):
    run(session, tmp_path)
    run(session, tmp_path, t212_client=None)
    assert len(session.exec(select(Snapshot)).all()) == 1
    # Trading 212 was skipped, so this morning's fetch is carried into the replacement, not lost.
    assert {p.price_source for p in session.exec(select(Position))} == {"trading212_api", "zerodha_console_prev_close"}
    manifest = json.loads((tmp_path / "raw" / "2026-11-30" / "manifest.json").read_text())
    assert manifest["carried_forward"] == {"trading212": "2026-11-30"}


def test_skipped_account_without_earlier_data_is_left_out(session, tmp_path, zerodha_file):
    result = run(session, tmp_path, t212_client=None)  # no earlier archive to carry Trading 212 from
    assert {p.price_source for p in session.exec(select(Position))} == {"zerodha_console_prev_close"}
    assert not (tmp_path / "raw" / "2026-11-30" / "trading212").exists()
    assert result.carried == {} and "Trading 212 not included in this snapshot" in result.notes


def test_invalid_zerodha_file_writes_nothing(session, tmp_path):
    rows = default_rows()
    rows[0]["Quantity Pledged (Margin)"] = 1
    bad = build_workbook(tmp_path / "holdings-ZZ9999.xlsx", rows)
    with pytest.raises(ZerodhaParseError):
        run(session, tmp_path, zerodha_file=bad)
    assert not (tmp_path / "raw").exists()
    assert session.exec(select(Snapshot)).all() == []


def test_t212_failure_writes_nothing(session, tmp_path, zerodha_file):
    failing = Trading212Client("k", "s", transport=lambda request, timeout: (401, {}, b"Bad API key"))
    with pytest.raises(Trading212Error):
        run(session, tmp_path, t212_client=failing)
    assert not (tmp_path / "raw").exists()


def test_existing_archive_survives_a_failed_refresh(session, tmp_path, zerodha_file):
    run(session, tmp_path)
    failing = Trading212Client("k", "s", transport=lambda request, timeout: (500, {}, b""))
    with pytest.raises(Trading212Error):
        run(session, tmp_path, t212_client=failing)
    assert (tmp_path / "raw" / "2026-11-30" / "manifest.json").is_file()
    assert len(session.exec(select(Snapshot)).all()) == 1


def test_weekend_snapshot_uses_friday_fx_and_records_it(session, tmp_path, zerodha_file):
    result = run(session, tmp_path, as_of=date(2026, 11, 29))
    assert result.snapshot.fx_date == date(2026, 11, 27)


def test_stale_zerodha_export_is_noted(session, tmp_path, zerodha_file):
    result = run(session, tmp_path, as_of=date(2026, 12, 7))
    assert any("Zerodha export is from 2026-11-30, 7 days before" in n for n in result.notes)


def test_nothing_to_refresh(session, tmp_path):
    with pytest.raises(RefreshError):
        run(session, tmp_path, t212_client=None, zerodha_file=None)
