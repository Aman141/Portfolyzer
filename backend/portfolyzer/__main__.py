"""Command line: ``python -m portfolyzer <command>`` (run from backend/)."""

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional

from sqlmodel import Session

from portfolyzer.config import INBOX_DIR, RAW_DIR, ConfigError, require
from portfolyzer import benchmark, fx
from portfolyzer.fx import FxError, fetch_ecb_csv
from portfolyzer.markets import fetch_market
from portfolyzer.numbers import NotANumber, to_decimal
from portfolyzer.etf import fetch_etf_file
from portfolyzer import versions
from portfolyzer.refresh import (
    RefreshError,
    backfill_benchmarks,
    backfill_etfs,
    backfill_ledgers,
    backfill_markets,
    latest_ledger_files,
    latest_zerodha_export,
    rebuild,
    refresh,
)
from portfolyzer.tags import etf_sources
from portfolyzer.sources.trading212 import (
    Trading212Client,
    Trading212Error,
    Trading212ParseError,
    archive_raw,
    load_archive,
    parse_trading212,
)
from portfolyzer.sources.t212_transactions import TransactionsParseError, fetch_transaction_pages, parse_transactions
from portfolyzer.sources.zerodha import ZerodhaParseError
from portfolyzer.valuation import Valuation

INBOX = INBOX_DIR


def _t212_client() -> Trading212Client:
    credentials = require("T212_API_KEY", "T212_API_SECRET")
    return Trading212Client(credentials["T212_API_KEY"], credentials["T212_API_SECRET"])


def _session() -> Session:
    from portfolyzer.db import create_db_and_tables, engine

    create_db_and_tables()
    return Session(engine)


def t212_fetch(args) -> int:
    """Fetch Trading 212 positions + cash, archive the raw JSON, parse and summarise (no DB write)."""
    if args.from_archive:
        directory = Path(args.from_archive)
        raw = load_archive(directory)
    else:
        client = _t212_client()
        raw = client.fetch_raw()
        directory = archive_raw(raw, RAW_DIR / date.today().isoformat() / "trading212")
    snapshot = parse_trading212(raw, fetched_at=datetime.now(timezone.utc))

    ccy = snapshot.account_currency
    value = sum(p.value_in_account_currency for p in snapshot.positions)
    print(f"Trading 212 ({ccy} account): {len(snapshot.positions)} positions, cash {snapshot.cash} {ccy}")
    print(f"  positions value as reported by Trading 212: {value} {ccy}")
    print(f"  raw responses: {directory}")
    for warning in snapshot.warnings:
        print(f"  WARNING: {warning}")
    if not args.from_archive:
        _print_transactions(client, ccy)
    return 0


def _print_transactions(client: Trading212Client, currency: str) -> None:
    """Fetch and count the deposit/withdrawal history: count and date range only, never amounts.

    A failure here (e.g. a key without history:transactions) is printed, not an error: positions were fetched.
    """
    try:
        flows, notes = parse_transactions(fetch_transaction_pages(client), currency)
    except (Trading212Error, TransactionsParseError) as exc:
        print(f"  transactions: not fetched ({exc})")
        return
    if flows:
        days = sorted(f.on for f in flows)
        print(f"  transactions: {len(flows)} transaction(s) from {days[0]} to {days[-1]}")
    else:
        print("  transactions: none found")
    for note in notes:
        print(f"  WARNING: {note}")


def refresh_cmd(args) -> int:
    """Fetch Trading 212, read the newest Zerodha export, apply ECB FX, archive and save a snapshot."""
    zerodha_file = None
    if not args.no_zerodha:
        zerodha_file = Path(args.zerodha) if args.zerodha else latest_zerodha_export(INBOX)
        if zerodha_file is None:
            raise RefreshError(f"no holdings-*.xlsx in {INBOX}; download the Console export or pass --no-zerodha")
        print(f"Zerodha export: {zerodha_file.name}")
    if args.no_zerodha:
        ledger_files = ()
    elif args.ledger:
        ledger_files = [Path(f) for f in args.ledger]
    else:
        ledger_files = latest_ledger_files(INBOX) if INBOX.is_dir() else []
    with _session() as session:
        result = refresh(
            session,
            raw_root=RAW_DIR,
            as_of=date.today(),
            now=datetime.now(timezone.utc),
            t212_client=None if args.no_t212 else _t212_client(),
            zerodha_file=zerodha_file,
            fetch_ecb=fetch_ecb_csv,
            fetch_markets=fetch_market,
            fetch_etf=fetch_etf_file,
            etf_sources=etf_sources(),
            ledger_files=ledger_files,
            fetch_ecb_history=fx.fetch_ecb_history,
            fetch_benchmark=benchmark.fetch_benchmark,
        )
        _print_summary(result.snapshot.as_of, result.valuation, result.notes, versions.label(result.snapshot))
        _print_returns_safely(session, result.snapshot.as_of)
        print(f"Raw inputs archived in {result.raw_dir}")
    return 0


def ledger_backfill_cmd(args) -> int:
    """Add the Zerodha ledger (data/inbox/ledger-*.csv) to archives that have holdings but no ledger, then rebuild."""
    done = backfill_ledgers(RAW_DIR, latest_ledger_files(INBOX) if INBOX.is_dir() else [], fx.fetch_ecb_history)
    for name, notes in done:
        print(f"{name}: ledger backfilled" if not any(n.startswith("skipped") for n in notes) else f"{name}:")
        for note in notes:
            print(f"  - {note}")
    if not done:
        print("nothing to backfill (no archive needs a ledger or exchange-rate history)")
        return 0
    return rebuild_cmd(args)


def etf_backfill_cmd(args) -> int:
    """Add today's ETF holdings files (look-through) (only held ETFs an archive is missing) to archives, then rebuild."""
    done = backfill_etfs(RAW_DIR, fetch_etf_file, etf_sources())
    for name, count, notes in done:
        print(f"{name}: {count} ETF file(s) archived")
        for note in notes:
            print(f"  - {note}")
    if not done:
        print("nothing to backfill (every archive already has ETF data)")
        return 0
    return rebuild_cmd(args)


def benchmark_backfill_cmd(args) -> int:
    """Add ETF comparison prices (fixed public ETF list) to archives that have cash flows but none yet, then rebuild."""
    done = backfill_benchmarks(RAW_DIR, benchmark.fetch_benchmark)
    for name, count, notes in done:
        print(f"{name}: {count} ETF price file(s) archived")
        for note in notes:
            print(f"  - {note}")
    if not done:
        print("nothing to backfill (every archive with cash flows already has ETF prices)")
        return 0
    return rebuild_cmd(args)


def markets_backfill_cmd(args) -> int:
    """Add market context to archives made before M13 (fixed public index list), then rebuild."""
    done = backfill_markets(RAW_DIR, fetch_market)
    for name, count, notes in done:
        print(f"{name}: {count} market level(s) archived")
        for note in notes:
            print(f"  - {note}")
    if not done:
        print("nothing to backfill (every archive already has market data)")
        return 0
    return rebuild_cmd(args)


def rebuild_cmd(args) -> int:
    """Drop and recreate the DB from every data/raw/<date>/ archive."""
    with _session() as session:
        built, skipped = rebuild(session, RAW_DIR)
        # Print while the session is open: each later commit expires earlier snapshot objects.
        for result in built:
            print(f"rebuilt {result.snapshot.as_of}: total {result.valuation.total_eur} EUR")
        # Versions are final only once every archive is in (each build renumbers them all).
        for s in sorted((r.snapshot for r in built), key=lambda s: s.as_of):
            session.refresh(s)
            print(f"  {s.as_of}: version {versions.label(s)}")
    for path in skipped:
        print(f"skipped {path.name} (no manifest.json; not created by refresh)")
    print(f"{len(built)} snapshot(s) rebuilt")
    return 0


def report_cmd(args) -> int:
    """Print the snapshot, exposure and changes since the previous snapshot as JSON (read-only, local)."""
    from portfolyzer import report

    as_of = date.fromisoformat(args.as_of) if args.as_of else None
    zerodha_inr = None
    if args.zerodha_new_money is not None:
        try:
            zerodha_inr = to_decimal(args.zerodha_new_money)
        except NotANumber as exc:
            raise ValueError(f"--zerodha-new-money: {exc}") from None
        if zerodha_inr < 0:
            raise ValueError("--zerodha-new-money must not be negative")
    with _session() as session:
        portfolio = report.portfolio(session, as_of, zerodha_new_money_inr=zerodha_inr)
        if portfolio is None:
            raise RefreshError("no snapshot found; run `make refresh` first" if as_of is None else f"no snapshot for {as_of}")
        if not args.all_companies:
            portfolio["companies"] = report.trim_companies(portfolio["companies"])
        today = date.today()
        output = {
            "today": today.isoformat(),
            "snapshot_age_days": (today - date.fromisoformat(portfolio["as_of"])).days,
            "portfolio": portfolio,
            "changes_since_previous": report.changes(session, as_of),
            "snapshot_totals": report.snapshots(session),
        }
    json.dump(output, sys.stdout, indent=2, ensure_ascii=False)
    print()
    return 0


def _print_returns_safely(session: Session, as_of: date) -> None:
    """The snapshot is already saved: a problem building the returns summary must not fail the refresh."""
    from portfolyzer import report

    try:
        _print_returns(report.portfolio(session, as_of))
    except Exception as exc:  # noqa: BLE001 - type only; the message could contain values
        print(f"  returns not available ({type(exc).__name__})")


def _print_returns(portfolio: Optional[dict]) -> None:
    """One line per account: net invested and gain (amounts are the user's own, on their own screen)."""
    if portfolio is None:
        return
    section = portfolio.get("returns")
    if section is None:
        print(f"  Returns: {portfolio.get('returns_note') or 'not available'}")
        return
    for account in section["accounts"]:
        name, ccy = account["name"], account["currency"]
        if account["gain"] is None and account["net_invested"] is not None:
            print(f"  {name}: net invested {account['net_invested']} {ccy}, gain not available (value not comparable or incomplete)")
        elif account["gain"] is None or account["net_invested"] is None:
            notes = account.get("notes") or (account.get("history") or {}).get("notes") or []
            reason = (notes if isinstance(notes, str) else "; ".join(notes)) or "no cash-flow data"
            print(f"  {name}: not available ({reason})")
        else:
            pct = f" ({account['gain_pct']}%)" if account["gain_pct"] is not None else ""
            print(f"  {name}: net invested {account['net_invested']} {ccy}, gain {account['gain']} {ccy}{pct}")


def _print_summary(as_of, valuation: Valuation, notes: list[str], version: str) -> None:
    print(f"\nSnapshot {as_of}, version {version}  (FX: ECB reference rates of {valuation.fx.date})")
    for name, account in sorted(valuation.accounts.items()):
        local = ", ".join(f"{amount:,.2f} {ccy}" for ccy, amount in sorted(account.local_holdings.items()))
        cash = f" + cash {account.eur_cash:,.2f} EUR" if account.eur_cash else ""
        print(f"  {name:<12} holdings {local or '-'}  =  {account.eur_holdings:,.2f} EUR{cash}  ->  {account.eur_total:,.2f} EUR")
    print(f"  {'Total':<12} {valuation.total_eur:,.2f} EUR")
    if valuation.unvalued:
        print(f"  NOTE: total excludes {len(valuation.unvalued)} unvalued position(s)")
    for note in notes:
        print(f"  - {note}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="portfolyzer")
    commands = parser.add_subparsers(dest="command", required=True)

    fetch = commands.add_parser("t212-fetch", help=t212_fetch.__doc__)
    fetch.add_argument("--from-archive", metavar="DIR", help="re-parse an archived data/raw/<date>/trading212 folder instead of calling the API")
    fetch.set_defaults(handler=t212_fetch)

    ref = commands.add_parser("refresh", help=refresh_cmd.__doc__)
    ref.add_argument("--zerodha", metavar="FILE", help="Console holdings export (default: newest data/inbox/holdings-*.xlsx)")
    ref.add_argument("--ledger", metavar="FILE", action="append", help="Zerodha ledger CSV, repeatable (default: every data/inbox/ledger-*.csv)")
    ref.add_argument("--no-zerodha", action="store_true", help="skip Zerodha (its last data is carried forward)")
    ref.add_argument("--no-t212", action="store_true", help="skip Trading 212 (its last data is carried forward)")
    ref.set_defaults(handler=refresh_cmd)

    etfb = commands.add_parser("etf-backfill", help=etf_backfill_cmd.__doc__)
    etfb.set_defaults(handler=etf_backfill_cmd)

    ledb = commands.add_parser("ledger-backfill", help=ledger_backfill_cmd.__doc__)
    ledb.set_defaults(handler=ledger_backfill_cmd)

    bmk = commands.add_parser("benchmark-backfill", help=benchmark_backfill_cmd.__doc__)
    bmk.set_defaults(handler=benchmark_backfill_cmd)

    mkt = commands.add_parser("markets-backfill", help=markets_backfill_cmd.__doc__)
    mkt.set_defaults(handler=markets_backfill_cmd)

    reb = commands.add_parser("rebuild", help=rebuild_cmd.__doc__)
    reb.set_defaults(handler=rebuild_cmd)

    rep = commands.add_parser("report", help=report_cmd.__doc__)
    rep.add_argument("--as-of", metavar="YYYY-MM-DD", help="snapshot date (default: latest)")
    rep.add_argument("--zerodha-new-money", metavar="INR", help="also split this amount of new Zerodha money (INR) over the strategy's buckets")
    rep.add_argument("--all-companies", action="store_true", help="print every company row (default: top 25)")
    rep.set_defaults(handler=report_cmd)

    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except (ConfigError, Trading212Error, Trading212ParseError, ZerodhaParseError, FxError, RefreshError, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
