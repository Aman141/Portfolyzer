"""Database schema (plan.md §4).

The DB is a rebuildable cache of the raw broker inputs archived under
``data/raw/``; schema changes are handled by rebuilding, not migrating.

Conventions:
- Money, prices and quantities are ``Decimal`` stored as TEXT (``DecimalText``).
  SQLite has no decimal type and SQLAlchemy's ``Numeric`` would store REAL.
- Currencies are ISO 4217 codes.
- ``created_at`` timestamps are UTC.
- Classification tags (asset class, region, exposure currency) are *not*
  stored here: they live in ``config/instruments.yaml``, the single source of
  truth, and are applied at calculation time.
"""

from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Optional

from sqlalchemy import String, TypeDecorator, UniqueConstraint
from sqlmodel import Field, SQLModel


class DecimalText(TypeDecorator):
    """Stores Decimal as its exact plain-notation string. Refuses floats."""

    impl = String
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if not isinstance(value, Decimal):
            raise TypeError(f"DecimalText column requires Decimal, got {type(value).__name__}")
        return format(value, "f")

    def process_result_value(self, value, dialect):
        return None if value is None else Decimal(value)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _currency_field(**kwargs):
    # Note: SQLModel table models do not run validation on assignment; parsers
    # are responsible for supplying valid ISO 4217 codes.
    return Field(max_length=3, **kwargs)


class Broker(str, Enum):
    TRADING212 = "trading212"
    ZERODHA = "zerodha"


class Account(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("broker", "name"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    broker: Broker
    name: str
    base_currency: str = _currency_field()
    # Never store credentials or API keys here; they belong in .env.


class Instrument(SQLModel, table=True):
    """A security, identified by ISIN. Listing details (price currency,
    exchange) belong to the Position, because one ISIN can trade on several
    exchanges in different currencies."""

    id: Optional[int] = Field(default=None, primary_key=True)
    isin: Optional[str] = Field(default=None, unique=True, index=True, max_length=12)
    symbol: str  # display only; broker-specific (e.g. Zerodha appends "-E" to ETF symbols)
    name: Optional[str] = None
    sector: Optional[str] = None


class Snapshot(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    as_of: date = Field(unique=True)  # one snapshot per day; a same-day refresh replaces it
    fx_date: Optional[date] = None  # ECB reference date of the FxRate rows used to value it
    created_at: datetime = Field(default_factory=_utcnow)
    raw_dir: str  # e.g. "data/raw/2026-12-02"; the inputs this snapshot was built from
    notes: Optional[str] = None  # warnings shown with the snapshot (e.g. "MF holdings ignored")
    # M14: which data each account is based on, and the derived version (see portfolyzer/versions.py).
    t212_fetched_at: Optional[datetime] = None  # naive UTC; same value = same (carried) Trading 212 data
    zerodha_as_of: Optional[date] = None  # Console statement date; same value = same Zerodha data
    version_major: int = 0
    version_minor: int = 0


class Position(SQLModel, table=True):
    # One ISIN can be held through several listings in the same account
    # (e.g. Trading 212's ABC_US_EQ in USD and ABCd_EQ in EUR), so the
    # listing is part of the identity.
    __table_args__ = (UniqueConstraint("snapshot_id", "account_id", "instrument_id", "listing_symbol"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    snapshot_id: int = Field(foreign_key="snapshot.id", index=True)
    account_id: int = Field(foreign_key="account.id")
    instrument_id: int = Field(foreign_key="instrument.id")
    listing_symbol: str  # broker's symbol for this listing, e.g. "ABCd_EQ" or "XYZETF-E"
    exchange: Optional[str] = None
    quantity: Decimal = Field(sa_type=DecimalText)
    avg_cost: Decimal = Field(sa_type=DecimalText)
    avg_cost_currency: str = _currency_field()
    # A missing price means "unvalued", never zero.
    price: Optional[Decimal] = Field(default=None, sa_type=DecimalText)
    price_currency: str = _currency_field()
    price_as_of: Optional[date] = None
    price_source: Optional[str] = None  # e.g. "zerodha_console_prev_close", "trading212_api"
    # Broker-reported extras (M7). Missing = the broker doesn't provide it, never zero.
    opened_at: Optional[datetime] = None  # T212 `createdAt` (UTC)
    long_term_quantity: Optional[Decimal] = Field(default=None, sa_type=DecimalText)  # Zerodha
    # T212 `walletImpact`, in the account's base currency, cost at historical FX:
    broker_value: Optional[Decimal] = Field(default=None, sa_type=DecimalText)
    broker_cost: Optional[Decimal] = Field(default=None, sa_type=DecimalText)
    broker_fx_impact: Optional[Decimal] = Field(default=None, sa_type=DecimalText)


class CashBalance(SQLModel, table=True):
    __tablename__ = "cash_balance"
    __table_args__ = (UniqueConstraint("snapshot_id", "account_id", "currency"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    snapshot_id: int = Field(foreign_key="snapshot.id", index=True)
    account_id: int = Field(foreign_key="account.id")
    currency: str = _currency_field()
    amount: Decimal = Field(sa_type=DecimalText)


class CashFlow(SQLModel, table=True):
    """A deposit or withdrawal, stored per snapshot (rebuilt from the archive). No references or free text."""

    __tablename__ = "cash_flow"

    id: Optional[int] = Field(default=None, primary_key=True)
    snapshot_id: int = Field(foreign_key="snapshot.id", index=True)
    account_id: int = Field(foreign_key="account.id")
    on: date
    direction: str  # "in" | "out"
    amount: Decimal = Field(sa_type=DecimalText)  # > 0
    currency: str = _currency_field()
    source: str  # "trading212_api" | "zerodha_ledger"


class CashFlowSource(SQLModel, table=True):
    """Where an account's cash flows in a snapshot came from, and whether they are complete."""

    __tablename__ = "cash_flow_source"
    __table_args__ = (UniqueConstraint("snapshot_id", "account_id"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    snapshot_id: int = Field(foreign_key="snapshot.id", index=True)
    account_id: int = Field(foreign_key="account.id")
    archive_date: date  # the archive the flows were read from
    first_on: Optional[date] = None
    last_on: Optional[date] = None
    complete: bool
    notes: Optional[str] = None  # partial/stale reasons, newline-joined


class MarketLevel(SQLModel, table=True):
    """Index level at a snapshot date: market context only, never compared with the portfolio."""

    __tablename__ = "market_level"
    __table_args__ = (UniqueConstraint("snapshot_id", "key"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    snapshot_id: int = Field(foreign_key="snapshot.id", index=True)
    key: str  # e.g. "sp500"
    name: str
    currency: str = _currency_field()
    source: str  # "fred" | "yahoo"
    close_on: date  # date of the close used ("on" is a reserved word in SQL)
    close: Decimal = Field(sa_type=DecimalText)


class EtfSource(SQLModel, table=True):
    """An ETF holdings file used for look-through in a snapshot."""

    __tablename__ = "etf_source"
    __table_args__ = (UniqueConstraint("snapshot_id", "etf_isin"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    snapshot_id: int = Field(foreign_key="snapshot.id", index=True)
    etf_isin: str
    issuer: str
    holdings_as_of: date
    file_isin: Optional[str] = None  # the fund the file describes, when it is a proxy for the held ETF


class EtfConstituent(SQLModel, table=True):
    __tablename__ = "etf_constituent"

    id: Optional[int] = Field(default=None, primary_key=True)
    source_id: int = Field(foreign_key="etf_source.id", index=True)
    isin: str
    name: str
    sector: Optional[str] = None
    country: Optional[str] = None
    weight: Decimal = Field(sa_type=DecimalText)  # % of the fund


class FxRate(SQLModel, table=True):
    """1 unit of ``base`` = ``rate`` units of ``quote`` on ``date``."""

    __tablename__ = "fx_rate"
    __table_args__ = (UniqueConstraint("date", "base", "quote"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    date: date
    base: str = _currency_field()
    quote: str = _currency_field()
    rate: Decimal = Field(sa_type=DecimalText)
    source: str  # e.g. "ecb"
