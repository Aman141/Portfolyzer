"""Command line: ``python -m portfolyzer <command>`` (run from backend/)."""

import argparse
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from portfolyzer.config import RAW_DIR, ConfigError, require
from portfolyzer.sources.trading212 import (
    Trading212Client,
    Trading212Error,
    Trading212ParseError,
    archive_raw,
    load_archive,
    parse_trading212,
)


def t212_fetch(args) -> int:
    """Fetch Trading 212 positions + cash, archive the raw JSON, parse and summarise."""
    if args.from_archive:
        directory = Path(args.from_archive)
        raw = load_archive(directory)
    else:
        credentials = require("T212_API_KEY", "T212_API_SECRET")
        client = Trading212Client(credentials["T212_API_KEY"], credentials["T212_API_SECRET"])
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
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="portfolyzer")
    commands = parser.add_subparsers(dest="command", required=True)
    fetch = commands.add_parser("t212-fetch", help=t212_fetch.__doc__)
    fetch.add_argument("--from-archive", metavar="DIR", help="re-parse an archived data/raw/<date>/trading212 folder instead of calling the API")
    fetch.set_defaults(handler=t212_fetch)

    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except (ConfigError, Trading212Error, Trading212ParseError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
