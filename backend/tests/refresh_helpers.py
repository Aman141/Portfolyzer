"""Shared refresh test helpers: fake Trading 212 / ECB sources, fixtures and `run()`.

Import the fixtures into a test module to use them (``from tests.refresh_helpers import session, ...``).
"""

from datetime import date, datetime, timezone

import pytest
from sqlmodel import Session, create_engine, select

from portfolyzer.db import create_db_and_tables
from portfolyzer.models import CashBalance, FxRate, Instrument, Position, Snapshot
from portfolyzer.refresh import refresh
from portfolyzer.sources.trading212 import Trading212Client
from tests.ecb_fixture import ecb_csv
from tests.trading212_fixture import raw as t212_raw
from tests.zerodha_console_fixture import build_workbook

AS_OF = date(2026, 11, 30)
NOW = datetime(2026, 11, 30, 15, 0, tzinfo=timezone.utc)
EMPTY_TRANSACTIONS_PAGE = b'{"items": [], "nextPagePath": null}'


@pytest.fixture
def session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    create_db_and_tables(engine)
    with Session(engine) as s:
        yield s


@pytest.fixture
def zerodha_file(tmp_path):
    return build_workbook(tmp_path / "holdings-ZZ9999.xlsx")


def t212_client(responses=None, transactions=None, transactions_status=200):
    """`transactions`: the transaction pages, served in order (default: one empty page)."""
    responses = responses or t212_raw()
    pages = list(transactions or [EMPTY_TRANSACTIONS_PAGE])

    def transport(request, timeout):
        if "/equity/history/transactions" in request.full_url:
            if transactions_status != 200:
                return transactions_status, {}, b"missing scope"
            return 200, {}, pages.pop(0)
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
