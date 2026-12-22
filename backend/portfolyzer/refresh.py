"""Monthly refresh and rebuild.

refresh: fetch/parse everything in memory (Zerodha file, Trading 212 API, ECB
rates). Only if all of it is valid does it write the raw archive
``data/raw/<as_of>/`` and then build the snapshot *from that archive*.

rebuild: wipe the DB and build every snapshot from its archive with the same
function, so a rebuild reproduces refresh exactly.

Carry-forward (M14): an account that is skipped is not dropped. Its raw inputs are
copied from the newest earlier archive that has them (Trading 212 keeps its original
fetch time), the manifest records where they came from, and the snapshot becomes a
minor version (see versions.py).

Cash flows (M19) follow the same rule: a skipped account carries its ``transactions/`` or
``ledger/`` folder from that archive, and a failed transactions fetch falls back to the
newest earlier archive that has pages. Only a usable ledger set is carried forward, so a
bad file shows in one snapshot's notes and is not kept.

Archive layout::

    data/raw/<as_of>/manifest.json            sources, Trading 212 fetch time, carried_forward
    data/raw/<as_of>/trading212/*.json        API responses, byte-exact
    data/raw/<as_of>/zerodha/holdings.xlsx    Console export, copied unchanged
    data/raw/<as_of>/fx/ecb.csv               ECB response, byte-exact
    data/raw/<as_of>/assets/assets.yaml       hand-kept assets file (M16), copied unchanged

plus the cash-flow inputs (M19; layout and manifest keys in cashflow_inputs.py).
"""

import json
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Optional, Sequence

from sqlmodel import Session

from portfolyzer import assets as assets_module
from portfolyzer import benchmark, cashflow_inputs, etf, markets, store, versions
from portfolyzer.assets import ASSETS_FILE, AssetBook, load_assets, parse_assets
from portfolyzer.fx import EcbFetcher, EcbHistoryFetcher, parse_ecb_csv
from portfolyzer.models import Snapshot
from portfolyzer.sources.trading212 import (
    Trading212Client,
    Trading212Snapshot,
    archive_raw,
    load_archive,
    parse_trading212,
)
from portfolyzer.sources.t212_transactions import archive_transactions
from portfolyzer.sources.zerodha import ZerodhaHoldings, ZerodhaParseError, parse_console_holdings
from portfolyzer.valuation import Cash, Holding, Valuation, value_portfolio

MANIFEST = "manifest.json"
BENCHMARK_DIR = "benchmarks"
ZERODHA_STALE_DAYS = 3


class RefreshError(RuntimeError):
    pass


@dataclass(frozen=True)
class Result:
    snapshot: Snapshot
    valuation: Valuation
    notes: list[str]
    raw_dir: Path
    carried: dict[str, str]  # source -> archive (date) its data was carried forward from
    cashflows: dict[str, str]  # account name -> one-line cash-flow status (never amounts)
    cashflows_complete: dict[str, bool] = field(default_factory=dict)  # account name -> history complete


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
    fetch_etf: Optional[etf.EtfFetcher] = None,
    etf_sources: Optional[dict[str, dict]] = None,
    assets_path: Optional[Path] = None,
    ledger_files: Sequence[Path] = (),
    fetch_ecb_history: Optional[EcbHistoryFetcher] = None,
    fetch_benchmark: Optional[benchmark.BenchmarkFetcher] = None,
) -> Result:
    # The asset file is read once: the bytes that are parsed are the bytes that get archived.
    assets_path = assets_module.DEFAULT_PATH if assets_path is None else assets_path
    assets_raw, assets_note = None, None
    if assets_path.is_file():
        try:
            assets_raw = assets_path.read_bytes()
        except OSError as exc:
            assets_note = f"{assets_path.name} could not be read ({type(exc).__name__}); assets not included in this snapshot"
    if t212_client is None and zerodha_file is None and assets_raw is None:
        raise RefreshError("nothing to refresh: both Trading 212 and Zerodha are skipped")

    # 1. Fetch and validate everything in memory; nothing is written yet.
    #    A skipped account is carried forward from the newest earlier archive that has it.
    t212_raw = t212 = zerodha = None
    t212_fetched_at = now
    carried: dict[str, str] = {}
    zerodha_skipped = zerodha_file is None
    if zerodha_file is None and (source := _latest_archive_with(raw_root, as_of, "zerodha")) is not None:
        zerodha_file = source / "zerodha" / "holdings.xlsx"
        carried["zerodha"] = source.name
    if zerodha_file is not None:
        zerodha = parse_console_holdings(zerodha_file)
    if t212_client is not None:
        t212_raw = t212_client.fetch_raw()
    elif (source := _latest_archive_with(raw_root, as_of, "trading212")) is not None:
        t212_raw = load_archive(source / "trading212")
        t212_fetched_at = datetime.fromisoformat(json.loads((source / MANIFEST).read_text())["trading212_fetched_at"])
        carried["trading212"] = source.name
    if t212_raw is not None:
        t212 = parse_trading212(t212_raw, t212_fetched_at)
    book = _parse_book(assets_raw, assets_path.name)  # problems never block a refresh
    ecb_raw = fetch_ecb(as_of, _currencies(t212, zerodha, book))
    parse_ecb_csv(ecb_raw, as_of, _currencies(t212, zerodha, book))
    # Market context is optional and soft: failures become notes, never block the snapshot.
    market_raw, market_notes = markets.fetch_all(as_of, fetch_markets) if fetch_markets else ({}, [])
    # ETF look-through files: soft too, and only for ETFs actually held in this snapshot.
    etf_wanted = set(etf_sources or {}) & _held_isins(t212, zerodha)
    etf_raw, etf_notes = _fetch_etfs(fetch_etf, etf_sources or {}, etf_wanted) if fetch_etf else ({}, [])
    # Cash flows: soft as well; problems become notes. A skipped account carries its cash-flow inputs from
    # the archive its holdings come from; a failed fetch falls back to the newest earlier archive.
    transactions = cashflow_inputs.Transactions(None, [], None, [])
    if t212 is not None:
        source = (raw_root / carried["trading212"] if "trading212" in carried
                  else _latest_archive(raw_root, as_of, _has_transactions))
        transactions = cashflow_inputs.gather_transactions(
            t212_client, t212.account_currency, source, _manifest(source) if source else {}
        )
    if zerodha_skipped:
        ledger_archive = raw_root / carried["zerodha"] if "zerodha" in carried else None
        ledger_files = ()
    else:
        ledger_archive = latest_usable_ledger_archive(raw_root, as_of)
    ledgers, ledger_notes = cashflow_inputs.gather_ledgers(
        ledger_archive, _manifest(ledger_archive).get("ledger", []) if ledger_archive else [], ledger_files
    )
    ledger_usable = not cashflow_inputs.ledger_problems(ledgers, as_of) if ledgers else None
    ledger_since = _ledger_unchanged_since(raw_root, as_of, ledger_archive, ledgers, zerodha) if ledgers else None
    flow_currencies = {f.currency for f in transactions.flows} | ({cashflow_inputs.LEDGER_CURRENCY} if ledgers else set())
    earliest = cashflow_inputs.earliest_flow(transactions.flows, ledgers)
    ecb_history_raw, history_notes = cashflow_inputs.fetch_history(
        fetch_ecb_history, earliest, as_of, _currencies(t212, zerodha, book) | flow_currencies,
    )
    cashflow_notes = transactions.notes + ledger_notes + history_notes
    # ETF comparison prices: soft, fixed list, and only when there are cash flows to replay.
    fetch_benchmarks = fetch_benchmark is not None and earliest is not None
    bench_raw, bench_notes = benchmark.fetch_all(earliest, as_of, fetch_benchmark) if fetch_benchmarks else ({}, [])

    # 2. Write the archive atomically (replacing a same-day archive).
    raw_dir = raw_root / as_of.isoformat()
    raw_root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{as_of.isoformat()}-", dir=raw_root))
    try:
        manifest = {"as_of": as_of.isoformat(), "sources": []}
        if t212_raw is not None:
            archive_raw(t212_raw, staging / "trading212")
            manifest["sources"].append("trading212")
            manifest["trading212_fetched_at"] = t212_fetched_at.isoformat()
        if transactions.pages is not None:
            archive_transactions(transactions.pages, staging / cashflow_inputs.TRANSACTIONS_DIR)
            if transactions.since is not None:
                manifest["transactions"] = {"from": transactions.since}
        if zerodha_file is not None:
            (staging / "zerodha").mkdir()
            shutil.copyfile(zerodha_file, staging / "zerodha" / "holdings.xlsx")
            manifest["sources"].append("zerodha")
        if ledgers:
            manifest["ledger"] = cashflow_inputs.archive_ledgers(ledgers, staging / cashflow_inputs.LEDGER_DIR)
            manifest["ledger_usable"] = ledger_usable
            if ledger_since is not None:
                manifest["ledger_unchanged_since"] = ledger_since
        if cashflow_notes:
            manifest["cashflow_notes"] = cashflow_notes
        if carried:
            manifest["carried_forward"] = carried
        if assets_note is not None:
            manifest["assets_note"] = assets_note
        if assets_raw is not None:
            (staging / ASSETS_FILE).parent.mkdir()
            (staging / ASSETS_FILE).write_bytes(assets_raw)
            manifest["assets"] = True
        (staging / "fx").mkdir()
        (staging / "fx" / "ecb.csv").write_bytes(ecb_raw)
        if ecb_history_raw is not None:
            (staging / cashflow_inputs.ECB_HISTORY_FILE).write_bytes(ecb_history_raw)
        if fetch_markets:
            _archive_markets(staging, market_raw, market_notes, manifest)
        if fetch_benchmarks:
            _archive_benchmarks(staging, bench_raw, bench_notes, manifest)
        if fetch_etf:
            _archive_etfs(staging, etf_raw, etf_notes, manifest, etf_wanted)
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
    carried: dict[str, str] = manifest.get("carried_forward", {})
    for source, label in (("trading212", "Trading 212"), ("zerodha", "Zerodha")):
        if source in carried:
            notes.append(f"{label}: not refreshed; carried forward from the snapshot of {carried[source]}")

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
    cashflows = cashflow_inputs.build(raw_dir, manifest, t212, zerodha)
    if zerodha is not None:
        notes += [f"Zerodha: {w}" for w in zerodha.warnings]
        age = (as_of - zerodha.as_of).days
        if age > ZERODHA_STALE_DAYS:
            notes.append(f"Zerodha export is from {zerodha.as_of}, {age} days before this snapshot")
        if cashflows.zerodha_cash is None:
            notes.append(cashflow_inputs.NOT_TRACKED_NOTE)
    else:
        notes.append("Zerodha not included in this snapshot")
    notes += cashflows.notes

    book, asset_problems = load_assets(raw_dir / ASSETS_FILE) if manifest.get("assets") else (None, [])
    notes += [f"Assets: {problem}" for problem in asset_problems]
    fx = parse_ecb_csv((raw_dir / "fx" / "ecb.csv").read_bytes(), as_of, _currencies(t212, zerodha, book))
    levels, level_notes = markets.load_levels(raw_dir / "markets", as_of)
    notes += manifest.get("market_notes", []) + level_notes
    etf_holdings, etf_load_notes = _load_etfs(raw_dir, manifest)
    notes += manifest.get("etf_notes", []) + etf_load_notes
    notes += [manifest["assets_note"]] if "assets_note" in manifest else []
    valuation = value_portfolio(*_holdings_and_cash(t212, zerodha, cashflows.zerodha_cash), fx)
    notes += [w for w in valuation.warnings if w not in notes]

    snapshot = store.replace_snapshot(
        session, as_of=as_of, raw_dir=str(raw_dir), fx=fx, t212=t212, zerodha=zerodha, notes=notes,
        market_levels=levels, etf_holdings=etf_holdings,
        cash_flows=cashflows.histories, zerodha_cash=cashflows.zerodha_cash,
    )
    versions.renumber(session)
    session.commit()
    session.refresh(snapshot)
    return Result(snapshot, valuation, notes, raw_dir, carried, cashflows.statuses, cashflows.complete)


def _latest_archive_with(raw_root: Path, as_of: date, source: str) -> Optional[Path]:
    """Newest archive dated on or before `as_of` whose manifest includes `source`."""
    return _latest_archive(raw_root, as_of, lambda _, manifest: source in manifest.get("sources", []))


def _has_transactions(raw_dir: Path, manifest: dict) -> bool:
    return (raw_dir / cashflow_inputs.TRANSACTIONS_DIR).is_dir()


def _has_usable_ledger(raw_dir: Path, manifest: dict) -> bool:
    """A ledger set that parsed and joined; archives from before `ledger_usable` existed count as usable."""
    return bool(manifest.get("ledger")) and manifest.get("ledger_usable", True)


def latest_usable_ledger_archive(raw_root: Path, as_of: date) -> Optional[Path]:
    """The archive a refresh on `as_of` carries the Zerodha ledger set from (the newest usable one)."""
    return _latest_archive(raw_root, as_of, _has_usable_ledger)


def _ledger_unchanged_since(
    raw_root: Path, as_of: date, source: Optional[Path], ledgers, zerodha: Optional[ZerodhaHoldings]
) -> Optional[str]:
    """The snapshot since which the ledger set hasn't changed, if the holdings statement is newer than its.

    Only when every file comes from `source` (nothing new was given). A same-day `source` is being replaced,
    so it is not a reference of its own; only the date it recorded carries over. An unreadable older export
    gives no reference (cash-flow problems never block a refresh).
    """
    if source is None or zerodha is None or not all(l.origin.startswith("archive:") for l in ledgers):
        return None
    recorded = _manifest(source).get("ledger_unchanged_since")
    since = recorded or (source.name if source.name != as_of.isoformat() else None)
    holdings = raw_root / since / "zerodha" / "holdings.xlsx" if since else None
    if holdings is None or not holdings.is_file():
        return None
    try:
        reference = parse_console_holdings(holdings).as_of
    except (ZerodhaParseError, OSError):
        return None
    return since if reference < zerodha.as_of else None


def _manifest(raw_dir: Path) -> dict:
    return json.loads((raw_dir / MANIFEST).read_text())


def _latest_archive(raw_root: Path, as_of: date, wanted: Callable[[Path, dict], bool]) -> Optional[Path]:
    """Newest archive dated on or before `as_of` for which `wanted(archive, manifest)` holds.

    A same-day archive counts: it is about to be replaced, and its data must not be lost.
    """
    if not raw_root.is_dir():
        return None
    for raw_dir in sorted(raw_root.iterdir(), reverse=True):
        try:
            if not raw_dir.is_dir() or date.fromisoformat(raw_dir.name) > as_of:
                continue
            manifest = _manifest(raw_dir)
        except (ValueError, OSError):
            continue  # not a dated archive, or no readable manifest
        if wanted(raw_dir, manifest):
            return raw_dir
    return None


def _archive_markets(directory: Path, raw: dict[str, bytes], notes: list[str], manifest: dict) -> None:
    (directory / "markets").mkdir(exist_ok=True)
    for market in markets.MARKETS:
        if market.key in raw:
            (directory / "markets" / market.filename).write_bytes(raw[market.key])
    manifest["market_notes"] = notes


def _archive_benchmarks(directory: Path, raw: dict[str, bytes], notes: list[str], manifest: dict) -> None:
    (directory / BENCHMARK_DIR).mkdir(exist_ok=True)
    for b in benchmark.BENCHMARKS:
        if b.key in raw:
            (directory / BENCHMARK_DIR / b.filename).write_bytes(raw[b.key])
    manifest["benchmark_notes"] = notes


def _held_isins(t212, zerodha) -> set[str]:
    isins = set()
    if t212 is not None:
        isins |= {p.isin for p in t212.positions}
    if zerodha is not None:
        isins |= {p.isin for p in zerodha.positions}
    return isins


def _fetch_etfs(fetch, sources: dict[str, dict], held: set[str]) -> tuple[dict[str, tuple[dict, bytes]], list[str]]:
    raw, notes = {}, []
    for isin, source in sorted(sources.items()):
        if isin not in held:
            continue
        try:
            body = fetch(source["url"])
            file_isin = source.get("file_isin") or isin
            etf.parse(source["issuer"], body, isin, file_isin=file_isin, url=source["url"])  # validate before archiving
            raw[isin] = ({"issuer": source["issuer"], "url": source["url"], "file_isin": file_isin}, body)
        except (etf.EtfError, KeyError) as exc:
            notes.append(f"ETF look-through: {isin} not available ({exc})")
    return raw, notes


def _archive_etfs(directory: Path, raw: dict, notes: list[str], manifest: dict, attempted: set[str]) -> None:
    """Write fetched files and merge notes; earlier notes about an ETF attempted again are replaced."""
    (directory / "etf").mkdir(exist_ok=True)
    for isin, (_, body) in raw.items():
        (directory / "etf" / f"{isin}.xlsx").write_bytes(body)
    manifest.setdefault("etf", {}).update({isin: entry for isin, (entry, _) in raw.items()})
    kept = [n for n in manifest.get("etf_notes", [])
            if not any(n.startswith(f"ETF look-through: {isin} ") for isin in attempted)]
    manifest["etf_notes"] = kept + [n for n in notes if n not in kept]


def _load_etfs(raw_dir: Path, manifest: dict):
    holdings, notes = [], []
    for isin, info in sorted(manifest.get("etf", {}).items()):
        try:
            h = etf.parse(
                info["issuer"], (raw_dir / "etf" / f"{isin}.xlsx").read_bytes(), isin,
                file_isin=info.get("file_isin"), url=info.get("url"),
            )
        except (etf.EtfError, OSError, KeyError) as exc:
            notes.append(f"ETF look-through: archived {isin} unreadable ({exc})")
            continue
        holdings.append(h)
        if h.unmapped_sectors:
            notes.append(f"ETF look-through: {isin} sector names not mapped: {', '.join(h.unmapped_sectors)}")
        if h.skipped_types:
            notes.append(f"ETF look-through: {isin} rows not counted as companies: {', '.join(h.skipped_types)}")
    return holdings, notes


def backfill_etfs(raw_root: Path, fetch, sources: dict[str, dict]) -> list[tuple[str, int, list[str]]]:
    """Add the *current* ETF holdings files to archives that lack them.

    Archives without an etf/ folder get every held ETF; archives that have one get only the
    held ETFs missing from their manifest (existing entries are left untouched). ETF holdings
    change slowly, but this is today's file, not the one from the archive date; the file's
    own "holdings as of" date is stored and shown, so nothing is hidden.
    """
    done = []
    for raw_dir in sorted(p for p in raw_root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        manifest_path = raw_dir / MANIFEST
        if not manifest_path.is_file():
            continue
        manifest = json.loads(manifest_path.read_text())
        try:
            held = _held_isins(*_archived_accounts(raw_dir, manifest))
        except Exception as exc:  # noqa: BLE001 - leave an unreadable archive untouched
            done.append((raw_dir.name, 0, [f"skipped: archive unreadable ({type(exc).__name__})"]))
            continue
        wanted = held - set(manifest.get("etf", {})) if (raw_dir / "etf").exists() else held
        if not wanted & set(sources):
            continue
        raw, notes = _fetch_etfs(fetch, sources, wanted)
        _archive_etfs(raw_dir, raw, notes, manifest, wanted & set(sources))
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
        done.append((raw_dir.name, len(raw), notes))
    return done


def _archived_accounts(raw_dir: Path, manifest: dict) -> tuple[Optional[Trading212Snapshot], Optional[ZerodhaHoldings]]:
    t212 = zerodha = None
    if "trading212" in manifest["sources"]:
        fetched_at = datetime.fromisoformat(manifest["trading212_fetched_at"])
        t212 = parse_trading212(load_archive(raw_dir / "trading212"), fetched_at)
    if "zerodha" in manifest["sources"]:
        zerodha = parse_console_holdings(raw_dir / "zerodha" / "holdings.xlsx")
    return t212, zerodha


def backfill_ledgers(
    raw_root: Path, ledger_files: Sequence[Path], fetch_ecb_history: Optional[EcbHistoryFetcher]
) -> list[tuple[str, list[str]]]:
    """Add the current Zerodha ledger set to archives that have Zerodha holdings but no ledger (M19).

    The set is built as in a refresh: the newest usable archived set plus `ledger_files`. An archive gets it
    only when the newest file was saved on or after that archive's holdings statement date, so its cash is
    exact at that date; archives the ledger can't cover are left alone, as are archives whose statement date
    is before a ledger that starts with money already in the account (noted). An archive that gets a ledger, or has
    cash flows and no ECB history, gets a fresh history from its earliest flow (past rates never change; a
    failed fetch is a note and keeps any old file). Nothing else is touched. Each file is replaced atomically,
    the manifest last, so an interruption never leaves a broken archive. Returns (archive name, notes) for
    each archive changed or skipped as unreadable. Run `rebuild` afterwards.
    """
    source = latest_usable_ledger_archive(raw_root, date.max)
    ledgers, problems = cashflow_inputs.gather_ledgers(
        source, _manifest(source).get("ledger", []) if source else [], ledger_files
    )
    saved = cashflow_inputs.newest_saved(l.saved_at for l in ledgers)
    joined = None
    if ledgers:
        joined, more = cashflow_inputs.read_ledgers([(l.name, l.body) for l in ledgers], saved, date.today())
        problems += more
    if problems:
        raise RefreshError(f"Zerodha ledger not usable: {'; '.join(problems)}")

    done = []
    for raw_dir in sorted(p for p in raw_root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        manifest_path = raw_dir / MANIFEST
        if not manifest_path.is_file():
            continue
        manifest = json.loads(manifest_path.read_text())
        try:
            t212, zerodha = _archived_accounts(raw_dir, manifest)
        except Exception as exc:  # noqa: BLE001 - leave an unreadable archive untouched
            done.append((raw_dir.name, [f"skipped: archive unreadable ({type(exc).__name__})"]))
            continue
        added = zerodha is not None and not manifest.get("ledger") and saved is not None and saved >= zerodha.as_of
        late = added and cashflow_inputs.starts_after(joined, zerodha.as_of)
        if late:  # its cash on the statement date is unknown; the archive keeps no ledger
            added = False
        if added:
            manifest["ledger"] = cashflow_inputs.archive_ledgers(ledgers, raw_dir / cashflow_inputs.LEDGER_DIR)
            manifest["ledger_usable"] = True
        history_file, notes, history_written = raw_dir / cashflow_inputs.ECB_HISTORY_FILE, [], False
        if late:
            notes.append(f"skipped: the Zerodha ledger starts after this archive's statement date ({zerodha.as_of})")
        if fetch_ecb_history is not None and (added or not history_file.exists()):
            body, history_notes = _archived_ecb_history(raw_dir, manifest, t212, zerodha, fetch_ecb_history)
            notes += history_notes
            if body is not None:
                history_file.parent.mkdir(exist_ok=True)
                cashflow_inputs.write_atomic(history_file, body)
                history_written = True
        if added:
            cashflow_inputs.write_atomic(manifest_path, (json.dumps(manifest, indent=2) + "\n").encode())
        if added or history_written or notes:
            done.append((raw_dir.name, notes))
    return done


def _archived_flows(raw_dir: Path, manifest: dict, t212, zerodha):
    """An archive's own Trading 212 flows and Zerodha ledgers."""
    flows = []
    if t212 is not None and (raw_dir / cashflow_inputs.TRANSACTIONS_DIR).is_dir():
        flows = cashflow_inputs.gather_transactions(None, t212.account_currency, raw_dir, manifest).flows
    ledgers = []
    if zerodha is not None and manifest.get("ledger"):
        ledgers, _ = cashflow_inputs.gather_ledgers(raw_dir, manifest["ledger"], ())
    return flows, ledgers


def _archived_earliest_flow(raw_dir: Path, manifest: dict, t212, zerodha) -> Optional[date]:
    return cashflow_inputs.earliest_flow(*_archived_flows(raw_dir, manifest, t212, zerodha))


def _archived_ecb_history(raw_dir: Path, manifest: dict, t212, zerodha, fetch: EcbHistoryFetcher):
    """ECB history for an archive's own cash flows: (body or None, notes); (None, []) when it has none."""
    flows, ledgers = _archived_flows(raw_dir, manifest, t212, zerodha)
    currencies = _currencies(t212, zerodha) | {f.currency for f in flows}
    currencies |= {cashflow_inputs.LEDGER_CURRENCY} if ledgers else set()
    return cashflow_inputs.fetch_history(
        fetch, cashflow_inputs.earliest_flow(flows, ledgers), date.fromisoformat(manifest["as_of"]), currencies
    )


def backfill_benchmarks(raw_root: Path, fetch: benchmark.BenchmarkFetcher,
                        today: Optional[date] = None) -> list[tuple[str, int, list[str]]]:
    """Add the ETF comparison prices an archive with cash flows is missing. Run `rebuild` afterwards.

    Only the missing price files are fetched, so a run after a failed one retries just those. Every request ends
    on `today` (not on the archive's date), so the requests never reveal when past snapshots were made.
    Returns (archive name, prices archived, notes). Files and the manifest are written atomically.
    """
    today = today or date.today()
    done = []
    for raw_dir in sorted(p for p in raw_root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        manifest_path = raw_dir / MANIFEST
        wanted = {b.key for b in benchmark.BENCHMARKS if not (raw_dir / BENCHMARK_DIR / b.filename).is_file()}
        if not manifest_path.is_file() or not wanted:
            continue
        manifest = json.loads(manifest_path.read_text())
        try:
            earliest = _archived_earliest_flow(raw_dir, manifest, *_archived_accounts(raw_dir, manifest))
        except Exception as exc:  # noqa: BLE001 - leave an unreadable archive untouched
            done.append((raw_dir.name, 0, [f"skipped: archive unreadable ({type(exc).__name__})"]))
            continue
        if earliest is None:
            continue
        raw, notes = benchmark.fetch_all(earliest, today, fetch, only=wanted)
        (raw_dir / BENCHMARK_DIR).mkdir(exist_ok=True)
        for b in benchmark.BENCHMARKS:
            if b.key in raw:
                cashflow_inputs.write_atomic(raw_dir / BENCHMARK_DIR / b.filename, raw[b.key])
        retried = [b.name for b in benchmark.BENCHMARKS if b.key in wanted]
        kept = [n for n in manifest.get("benchmark_notes", []) if not any(name in n for name in retried)]
        manifest["benchmark_notes"] = kept + notes
        cashflow_inputs.write_atomic(manifest_path, (json.dumps(manifest, indent=2) + "\n").encode())
        done.append((raw_dir.name, len(raw), notes))
    return done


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


def _parse_book(raw: Optional[bytes], name: str) -> Optional[AssetBook]:
    if raw is None:
        return None
    try:
        return parse_assets(raw.decode("utf-8"), name)[0]
    except UnicodeDecodeError:
        return None


def _currencies(t212, zerodha, book: Optional[AssetBook] = None) -> set[str]:
    currencies = set()
    if t212 is not None:
        currencies |= {p.currency for p in t212.positions} | {t212.account_currency}
    if zerodha is not None:
        currencies.add(zerodha.currency)
    if book is not None:
        currencies |= {e.currency for e in book.assets + book.liabilities}
        currencies |= {r.currency for r in book.rejected if r.currency}
    return currencies


def _holdings_and_cash(t212, zerodha, zerodha_cash=None) -> tuple[list[Holding], list[Cash]]:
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
        if zerodha_cash is not None:
            cash.append(Cash(store.ZERODHA_ACCOUNT, zerodha.currency, zerodha_cash))
    return holdings, cash


def latest_zerodha_export(inbox: Path) -> Optional[Path]:
    files = sorted(inbox.glob("holdings-*.xlsx"), key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


def latest_ledger_files(inbox: Path) -> list[Path]:
    """Every Zerodha ledger in the inbox, oldest first (all of them are joined into one history)."""
    return sorted(inbox.glob("ledger-*.csv"), key=lambda p: p.stat().st_mtime)
