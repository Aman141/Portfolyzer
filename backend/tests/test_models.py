from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError, StatementError
from sqlmodel import Session, create_engine, select

from portfolyzer.db import create_db_and_tables
from portfolyzer.models import Account, Broker, FxRate, Instrument, Position, Snapshot


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    create_db_and_tables(engine)
    with Session(engine) as s:
        yield s


def _graph(session):
    account = Account(broker=Broker.ZERODHA, name="Zerodha", base_currency="INR")
    instrument = Instrument(isin="INETEST00011", symbol="ALPHAIND", sector="ETF")
    snapshot = Snapshot(as_of=date(2026, 11, 30), raw_dir="data/raw/2026-11-30")
    session.add_all([account, instrument, snapshot])
    session.flush()
    return account, instrument, snapshot


def test_decimal_round_trip_is_exact(session):
    account, instrument, snapshot = _graph(session)
    session.add(
        Position(
            snapshot_id=snapshot.id, account_id=account.id, instrument_id=instrument.id, listing_symbol="ALPHAIND",
            quantity=Decimal("0.123456789012345678"), avg_cost=Decimal("61.2347"), avg_cost_currency="INR",
            price=Decimal("1E+2"), price_currency="INR", price_as_of=date(2026, 11, 28),
            price_source="zerodha_console_prev_close",
        )
    )
    session.commit()
    session.expire_all()

    position = session.exec(select(Position)).one()
    assert isinstance(position.quantity, Decimal)
    assert position.quantity == Decimal("0.123456789012345678")
    assert position.avg_cost == Decimal("61.2347")
    assert str(position.price) == "100"  # stored in plain notation, not "1E+2"


def test_missing_price_stays_none(session):
    account, instrument, snapshot = _graph(session)
    session.add(
        Position(
            snapshot_id=snapshot.id, account_id=account.id, instrument_id=instrument.id, listing_symbol="ALPHAIND",
            quantity=Decimal("1"), avg_cost=Decimal("1"), avg_cost_currency="INR", price_currency="INR",
        )
    )
    session.commit()
    assert session.exec(select(Position)).one().price is None


def test_float_money_is_refused(session):
    account, instrument, snapshot = _graph(session)
    session.add(
        Position(
            snapshot_id=snapshot.id, account_id=account.id, instrument_id=instrument.id, listing_symbol="ALPHAIND",
            quantity=1.5, avg_cost=Decimal("1"), avg_cost_currency="INR", price_currency="INR",
        )
    )
    with pytest.raises(StatementError, match="requires Decimal"):
        session.flush()


def test_isin_is_unique(session):
    session.add(Instrument(isin="INETEST00011", symbol="A"))
    session.add(Instrument(isin="INETEST00011", symbol="A-E"))
    with pytest.raises(IntegrityError):
        session.flush()


def test_fx_rate_unique_per_day_and_pair(session):
    rate = dict(date=date(2026, 11, 30), base="EUR", quote="INR", source="ecb")
    session.add(FxRate(rate=Decimal("97.1234"), **rate))
    session.add(FxRate(rate=Decimal("97.2"), **rate))
    with pytest.raises(IntegrityError):
        session.flush()


def test_same_isin_through_two_listings_in_one_account(session):
    account, instrument, snapshot = _graph(session)
    common = dict(
        snapshot_id=snapshot.id, account_id=account.id, instrument_id=instrument.id,
        quantity=Decimal("1"), avg_cost=Decimal("1"), avg_cost_currency="EUR",
    )
    session.add(Position(listing_symbol="ABC_US_EQ", price_currency="USD", **common))
    session.add(Position(listing_symbol="ABCd_EQ", price_currency="EUR", **common))
    session.flush()  # allowed: different listings of the same security
    session.add(Position(listing_symbol="ABCd_EQ", price_currency="EUR", **common))
    with pytest.raises(IntegrityError):
        session.flush()
