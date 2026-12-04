"""Monthly refresh and rebuild.

refresh: fetch/parse everything in memory (Zerodha file, Trading 212 API, ECB
rates). Only if all of it is valid does it write the raw archive
``data/raw/<as_of>/`` and then build the snapshot *from that archive*.

rebuild: wipe the DB and build every snapshot from its archive with the same
function, so a rebuild reproduces refresh exactly.

Archive layout::

    data/raw/<as_of>/manifest.json            sources + Trading 212 fetch time
    data/raw/<as_of>/trading212/*.json        API responses, byte-exact
    data/raw/<as_of>/zerodha/holdings.xlsx    Console export, copied unchanged
    data/raw/<as_of>/fx/ecb.csv               ECB response, byte-exact
"""

import json
import shutil
import tempfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from sqlmodel import Session

from portfolyzer import markets, store
from portfolyzer.fx import EcbFetcher, parse_ecb_csv
from portfolyzer.models import Snapshot
from portfolyzer.sources.trading212 import (
    Trading212Client,
    Trading212Snapshot,
    archive_raw,
    load_archive,
    parse_trading212,
)
from portfolyzer.sources.zerodha import ZerodhaHoldings, parse_console_holdings
from portfolyzer.valuation import Cash, Holding, Valuation, value_portfolio

MANIFEST = "manifest.json"
ZERODHA_STALE_DAYS = 3


class RefreshError(RuntimeError):
    pass


@dataclass(frozen=True)
class Result:
    snapshot: Snapshot
    valuation: Valuation
    notes: list[str]
    raw_dir: Path


def refresh(
    session: Session,
    *,
    raw_root: Path,
    as_of: date,
    now: datetime,
    t212_client: Optional[Trading212Client],
    zerodha_file: Optional[Path],
    fetch_ecb: EcbFetcher,
    fetch_markets: Optional[markets.MarketFetcher] = None,
) -> Result:
    if t212_client is None and zerodha_file is None:
        raise RefreshError("nothing to refresh: both Trading 212 and Zerodha are skipped")

    # 1. Fetch and validate everything in memory; nothing is written yet.
    t212_raw = t212 = zerodha = None
    if zerodha_file is not None:
        zerodha = parse_console_holdings(zerodha_file)
    if t212_client is not None:
        t212_raw = t212_client.fetch_raw()
        t212 = parse_trading212(t212_raw, now)
    ecb_raw = fetch_ecb(as_of, _currencies(t212, zerodha))
    parse_ecb_csv(ecb_raw, as_of, _currencies(t212, zerodha))
    # Market context is optional and soft: failures become notes, never block the snapshot.
    market_raw, market_notes = markets.fetch_all(as_of, fetch_markets) if fetch_markets else ({}, [])

    # 2. Write the archive atomically (replacing a same-day archive).
    raw_dir = raw_root / as_of.isoformat()
    raw_root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{as_of.isoformat()}-", dir=raw_root))
    try:
        manifest = {"as_of": as_of.isoformat(), "sources": []}
        if t212_raw is not None:
            archive_raw(t212_raw, staging / "trading212")
            manifest["sources"].append("trading212")
            manifest["trading212_fetched_at"] = now.isoformat()
        if zerodha_file is not None:
            (staging / "zerodha").mkdir()
            shutil.copyfile(zerodha_file, staging / "zerodha" / "holdings.xlsx")
            manifest["sources"].append("zerodha")
        (staging / "fx").mkdir()
        (staging / "fx" / "ecb.csv").write_bytes(ecb_raw)
        if fetch_markets:
            _archive_markets(staging, market_raw, market_notes, manifest)
        (staging / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n")
        if raw_dir.exists():
            shutil.rmtree(raw_dir)
        staging.rename(raw_dir)
    finally:
        if staging.exists():
            shutil.rmtree(staging)

    # 3. Build the snapshot from the archive (same path as rebuild).
    return build_from_archive(session, raw_dir)


def build_from_archive(session: Session, raw_dir: Path) -> Result:
    manifest = json.loads((raw_dir / MANIFEST).read_text())
    as_of = date.fromisoformat(manifest["as_of"])
    notes: list[str] = []

    t212: Optional[Trading212Snapshot] = None
    if "trading212" in manifest["sources"]:
        fetched_at = datetime.fromisoformat(manifest["trading212_fetched_at"])
        t212 = parse_trading212(load_archive(raw_dir / "trading212"), fetched_at)
        notes += [f"Trading 212: {w}" for w in t212.warnings]
    else:
        notes.append("Trading 212 not included in this snapshot")

    zerodha: Optional[ZerodhaHoldings] = None
    if "zerodha" in manifest["sources"]:
        zerodha = parse_console_holdings(raw_dir / "zerodha" / "holdings.xlsx")
        notes += [f"Zerodha: {w}" for w in zerodha.warnings]
        age = (as_of - zerodha.as_of).days
        if age > ZERODHA_STALE_DAYS:
            notes.append(f"Zerodha export is from {zerodha.as_of}, {age} days before this snapshot")
        notes.append("Zerodha cash is not tracked (not in the holdings export)")
    else:
        notes.append("Zerodha not included in this snapshot")

    fx = parse_ecb_csv((raw_dir / "fx" / "ecb.csv").read_bytes(), as_of, _currencies(t212, zerodha))
    levels, level_notes = markets.load_levels(raw_dir / "markets", as_of)
    notes += manifest.get("market_notes", []) + level_notes
    valuation = value_portfolio(*_holdings_and_cash(t212, zerodha), fx)
    notes += [w for w in valuation.warnings if w not in notes]

    snapshot = store.replace_snapshot(
        session, as_of=as_of, raw_dir=str(raw_dir), fx=fx, t212=t212, zerodha=zerodha, notes=notes,
        market_levels=levels,
    )
    session.commit()
    session.refresh(snapshot)
    return Result(snapshot, valuation, notes, raw_dir)


def _archive_markets(directory: Path, raw: dict[str, bytes], notes: list[str], manifest: dict) -> None:
    (directory / "markets").mkdir(exist_ok=True)
    for market in markets.MARKETS:
        if market.key in raw:
            (directory / "markets" / market.filename).write_bytes(raw[market.key])
    manifest["market_notes"] = notes


def backfill_markets(raw_root: Path, fetch: markets.MarketFetcher) -> list[tuple[str, int, list[str]]]:
    """Add market context to archives made before M13 (past closes don't change).

    Only archives with a manifest and without a markets/ folder are touched; their broker,
    FX and manifest data are left as they are apart from the added `market_notes`.
    Returns (archive name, levels fetched, notes). Run `rebuild` afterwards.
    """
    done = []
    for raw_dir in sorted(p for p in raw_root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        manifest_path = raw_dir / MANIFEST
        if not manifest_path.is_file() or (raw_dir / "markets").exists():
            continue
        manifest = json.loads(manifest_path.read_text())
        raw, notes = markets.fetch_all(date.fromisoformat(manifest["as_of"]), fetch)
        _archive_markets(raw_dir, raw, notes, manifest)
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
        done.append((raw_dir.name, len(raw), notes))
    return done


def rebuild(session: Session, raw_root: Path) -> tuple[list[Result], list[Path]]:
    """Recreate the DB from every archive. Returns (built, skipped_without_manifest)."""
    store.reset(session)
    built, skipped = [], []
    for raw_dir in sorted(p for p in raw_root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        if (raw_dir / MANIFEST).is_file():
            built.append(build_from_archive(session, raw_dir))
        else:
            skipped.append(raw_dir)
    return built, skipped


def _currencies(t212, zerodha) -> set[str]:
    currencies = set()
    if t212 is not None:
        currencies |= {p.currency for p in t212.positions} | {t212.account_currency}
    if zerodha is not None:
        currencies.add(zerodha.currency)
    return currencies


def _holdings_and_cash(t212, zerodha) -> tuple[list[Holding], list[Cash]]:
    holdings, cash = [], []
    if t212 is not None:
        holdings += [
            Holding(store.T212_ACCOUNT, p.ticker, p.isin, p.name, p.currency, p.quantity, p.avg_price, p.current_price)
            for p in t212.positions
        ]
        cash.append(Cash(store.T212_ACCOUNT, t212.account_currency, t212.cash))
    if zerodha is not None:
        holdings += [
            Holding(store.ZERODHA_ACCOUNT, p.symbol, p.isin, p.symbol, zerodha.currency, p.quantity, p.avg_price, p.close_price)
            for p in zerodha.positions
        ]
    return holdings, cash


def latest_zerodha_export(inbox: Path) -> Optional[Path]:
    files = sorted(inbox.glob("holdings-*.xlsx"), key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None

