"""Write a parsed snapshot to the database (the DB is a rebuildable cache)."""

from datetime import date, timezone
from decimal import Decimal
from typing import Optional, Sequence

from sqlmodel import Session, SQLModel, delete, select

from portfolyzer.cashflows import FlowHistory
from portfolyzer.fx import FxRates
from portfolyzer.models import (
    Account, Broker, CashBalance, CashFlow, CashFlowSource, EtfConstituent, EtfSource, FxRate, Instrument, MarketLevel,
    Position, Snapshot,
)
from portfolyzer.sources.trading212 import Trading212Snapshot
from portfolyzer.sources.zerodha import ZerodhaHoldings

T212_ACCOUNT = "Trading 212"
ZERODHA_ACCOUNT = "Zerodha"


def replace_snapshot(
    session: Session,
    *,
    as_of: date,
    raw_dir: str,
    fx: FxRates,
    t212: Optional[Trading212Snapshot],
    zerodha: Optional[ZerodhaHoldings],
    notes: list[str],
    market_levels=(),
    etf_holdings=(),
    cash_flows: Sequence[FlowHistory] = (),
    zerodha_cash: Optional[Decimal] = None,
) -> Snapshot:
    """Insert the snapshot for `as_of`, replacing an existing one. Caller commits."""
    old = session.exec(select(Snapshot).where(Snapshot.as_of == as_of)).first()
    if old is not None:
        session.exec(delete(Position).where(Position.snapshot_id == old.id))
        session.exec(delete(CashBalance).where(CashBalance.snapshot_id == old.id))
        session.exec(delete(MarketLevel).where(MarketLevel.snapshot_id == old.id))
        session.exec(delete(CashFlow).where(CashFlow.snapshot_id == old.id))
        session.exec(delete(CashFlowSource).where(CashFlowSource.snapshot_id == old.id))
        for source in session.exec(select(EtfSource).where(EtfSource.snapshot_id == old.id)).all():
            session.exec(delete(EtfConstituent).where(EtfConstituent.source_id == source.id))
            session.delete(source)
        session.delete(old)
        session.flush()

    snapshot = Snapshot(
        as_of=as_of, fx_date=fx.date, raw_dir=raw_dir, notes="\n".join(notes) or None,
        # Data markers for versioning (M14). Naive UTC, as SQLite returns it, so values compare.
        t212_fetched_at=t212.fetched_at.astimezone(timezone.utc).replace(tzinfo=None) if t212 else None,
        zerodha_as_of=zerodha.as_of if zerodha else None,
    )
    session.add(snapshot)
    _store_fx(session, fx)
    session.flush()

    if t212 is not None:
        account = _account(session, Broker.TRADING212, T212_ACCOUNT, t212.account_currency)
        for p in t212.positions:
            instrument = _instrument(session, p.isin, p.ticker, name=p.name)
            session.add(Position(
                snapshot_id=snapshot.id, account_id=account.id, instrument_id=instrument.id,
                listing_symbol=p.ticker, quantity=p.quantity, avg_cost=p.avg_price, avg_cost_currency=p.currency,
                price=p.current_price, price_currency=p.currency, price_as_of=t212.fetched_at.date(),
                price_source=t212.price_source,
                opened_at=p.opened_at.astimezone(timezone.utc) if p.opened_at else None,
                broker_value=p.value_in_account_currency, broker_cost=p.cost_in_account_currency,
                broker_fx_impact=p.fx_impact,
            ))
        session.add(CashBalance(
            snapshot_id=snapshot.id, account_id=account.id, currency=t212.account_currency, amount=t212.cash
        ))

    if zerodha is not None:
        account = _account(session, Broker.ZERODHA, ZERODHA_ACCOUNT, zerodha.currency)
        for p in zerodha.positions:
            instrument = _instrument(session, p.isin, p.symbol, sector=p.sector)
            session.add(Position(
                snapshot_id=snapshot.id, account_id=account.id, instrument_id=instrument.id,
                listing_symbol=p.symbol, quantity=p.quantity, avg_cost=p.avg_price, avg_cost_currency=zerodha.currency,
                price=p.close_price, price_currency=zerodha.currency, price_as_of=zerodha.as_of,
                price_source=zerodha.price_source, long_term_quantity=p.long_term_quantity,
            ))
        if zerodha_cash is not None:  # from the funds ledger, at the holdings statement date
            session.add(CashBalance(
                snapshot_id=snapshot.id, account_id=account.id, currency=zerodha.currency, amount=zerodha_cash
            ))

    for history in cash_flows:
        account = session.exec(select(Account).where(Account.name == history.account)).one()
        session.add(CashFlowSource(
            snapshot_id=snapshot.id, account_id=account.id, archive_date=history.archive_date,
            first_on=history.first_on, last_on=history.last_on, complete=history.complete,
            notes="\n".join(history.notes) or None,
        ))
        session.add_all(
            CashFlow(
                snapshot_id=snapshot.id, account_id=account.id, on=f.on, direction=f.direction, amount=f.amount,
                currency=f.currency, source=f.source,
            )
            for f in history.flows
        )

    for holdings in etf_holdings:
        source = EtfSource(
            snapshot_id=snapshot.id, etf_isin=holdings.etf_isin, issuer=holdings.issuer,
            holdings_as_of=holdings.as_of, file_isin=holdings.file_isin,
        )
        session.add(source)
        session.flush()
        session.add_all(
            EtfConstituent(
                source_id=source.id, isin=c.isin, name=c.name, sector=c.sector, country=c.country, weight=c.weight,
            )
            for c in holdings.constituents
        )

    for level in market_levels:
        session.add(MarketLevel(
            snapshot_id=snapshot.id, key=level.key, name=level.name, currency=level.currency,
            source=level.source, close_on=level.on, close=level.close,
        ))

    session.flush()
    return snapshot


def reset(session: Session) -> None:
    """Drop and recreate all Portfolyzer tables (used by rebuild)."""
    bind = session.get_bind()
    session.close()
    SQLModel.metadata.drop_all(bind)
    SQLModel.metadata.create_all(bind)


def _account(session, broker: Broker, name: str, currency: str) -> Account:
    account = session.exec(select(Account).where(Account.broker == broker, Account.name == name)).first()
    if account is None:
        account = Account(broker=broker, name=name, base_currency=currency)
        session.add(account)
        session.flush()
    return account


def _instrument(session, isin: str, symbol: str, *, name=None, sector=None) -> Instrument:
    instrument = session.exec(select(Instrument).where(Instrument.isin == isin)).first()
    if instrument is None:
        instrument = Instrument(isin=isin, symbol=symbol)
        session.add(instrument)
    instrument.symbol = instrument.symbol or symbol
    if name:
        instrument.name = name
    if sector:
        instrument.sector = sector
    session.flush()
    return instrument


def _store_fx(session, fx: FxRates) -> None:
    for currency, rate in fx.rates.items():
        existing = session.exec(
            select(FxRate).where(FxRate.date == fx.date, FxRate.base == "EUR", FxRate.quote == currency)
        ).first()
        if existing is None:
            session.add(FxRate(date=fx.date, base="EUR", quote=currency, rate=rate, source=fx.source))
        elif existing.rate != rate:
            existing.rate, existing.source = rate, fx.source
