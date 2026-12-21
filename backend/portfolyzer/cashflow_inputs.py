"""Cash-flow inputs of a refresh: Trading 212 transaction pages, the Zerodha ledger set and ECB history.

``refresh()`` gathers them in memory and writes them into the archive; ``build_from_archive()`` turns the
archived files into one ``FlowHistory`` per account plus the Zerodha cash balance. Problems never block a
refresh: they become notes, and holdings stay strict.

Archive layout (inside ``data/raw/<as_of>/``)::

    trading212/transactions/page-NNN.json   API pages, byte-exact
    zerodha/ledger/NN.csv                   the whole ledger set, ordered by first entry date
    fx/ecb-history.csv                      ECB rates from the earliest flow to the snapshot date

Manifest keys: ``ledger`` ([{file, saved_at, origin}]), ``cashflow_notes``, ``transactions``
({"from": <date>}, only when the pages come from an earlier archive) and ``ledger_unchanged_since``.
"""

import csv
import io
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Iterable, Optional, Sequence

from portfolyzer.cashflows import Flow, FlowHistory
from portfolyzer.fx import EcbHistoryFetcher, FxError, parse_ecb_history
from portfolyzer.sources.t212_transactions import (
    TransactionsParseError,
    fetch_transaction_pages,
    load_transactions,
    parse_transactions,
)
from portfolyzer.sources.trading212 import Trading212Client, Trading212Error, Trading212Snapshot
from portfolyzer.sources.zerodha import ZerodhaHoldings
from portfolyzer.sources.zerodha_ledger import CURRENCY as LEDGER_CURRENCY, LedgerError, join_ledgers, parse_ledger
from portfolyzer.store import T212_ACCOUNT, ZERODHA_ACCOUNT

TRANSACTIONS_DIR = Path("trading212") / "transactions"
LEDGER_DIR = Path("zerodha") / "ledger"
ECB_HISTORY_FILE = Path("fx") / "ecb-history.csv"
UPLOAD_LEDGER_NAME = "ledger-upload.csv"  # the name the browser upload is saved under; anything else is "inbox"
NOT_TRACKED_NOTE = "Zerodha cash is not tracked (not in the holdings export)"


# --- refresh: gather in memory ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LedgerInput:
    name: str  # original file name (orders unparsable files)
    body: bytes
    saved_at: Optional[str]  # ISO time the file was saved (modification time or upload time)
    origin: str  # "inbox" | "upload" | "archive:<date>"
    first_on: Optional[date]  # earliest entry date from a lenient read; None if unreadable


def fetch_transactions(client: Trading212Client, account_currency: str) -> tuple[Optional[list[bytes]], list[Flow], list[str]]:
    """(pages, flows, notes). On any problem: no pages, and a note saying why."""
    try:
        pages = fetch_transaction_pages(client)
        flows, _ = parse_transactions(pages, account_currency)
    except (Trading212Error, TransactionsParseError) as exc:
        return None, [], [f"Trading 212 deposits not fetched: {exc}"]
    return pages, flows, []


def gather_ledgers(
    archive: Optional[Path], archive_entries: list[dict], files: Sequence[Path]
) -> tuple[list[LedgerInput], list[str]]:
    """The ledger set: an earlier archive's ledgers plus `files`, identical bytes once, by first entry date."""
    found, notes = [], []
    if archive is not None:
        saved = {e.get("file"): e.get("saved_at") for e in archive_entries}
        for path in sorted((archive / LEDGER_DIR).glob("*.csv")):
            found.append(_ledger_input(path.name, path.read_bytes(), saved.get(path.name), f"archive:{archive.name}"))
    for path in files:
        try:
            body, mtime = path.read_bytes(), path.stat().st_mtime
        except OSError as exc:
            notes.append(f"Zerodha ledger {path.name} could not be read ({type(exc).__name__})")
            continue
        saved_at = datetime.fromtimestamp(mtime).astimezone().isoformat(timespec="seconds")
        found.append(_ledger_input(path.name, body, saved_at, "upload" if path.name == UPLOAD_LEDGER_NAME else "inbox"))
    unique, seen = [], set()
    for ledger in found:
        if ledger.body not in seen:
            seen.add(ledger.body)
            unique.append(ledger)
    return sorted(unique, key=lambda l: (l.first_on is None, l.first_on or date.min, l.name)), notes


def _ledger_input(name: str, body: bytes, saved_at: Optional[str], origin: str) -> LedgerInput:
    return LedgerInput(name, body, saved_at, origin, _first_entry(body))


def _first_entry(body: bytes) -> Optional[date]:
    """Earliest posting date, read leniently (no integrity checks): only used for ordering and the ECB range."""
    try:
        rows = list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"), newline="")))
    except (UnicodeDecodeError, csv.Error):
        return None
    dates = []
    for row in rows:
        cells = {(k or "").strip(): (v or "") for k, v in row.items() if isinstance(v, str)}
        try:
            dates.append(date.fromisoformat(cells.get("posting_date", "").strip()))
        except ValueError:
            continue
    return min(dates, default=None)


def earliest_flow(flows: Iterable[Flow], ledgers: Iterable[LedgerInput]) -> Optional[date]:
    days = [f.on for f in flows] + [l.first_on for l in ledgers if l.first_on is not None]
    return min(days, default=None)


def fetch_history(
    fetch: Optional[EcbHistoryFetcher], earliest: Optional[date], as_of: date, currencies: Iterable[str]
) -> tuple[Optional[bytes], list[str]]:
    if fetch is None or earliest is None:
        return None, []
    try:
        body = fetch(min(earliest, as_of), as_of, sorted(currencies))
        parse_ecb_history(body)  # validate before archiving
    except FxError as exc:
        return None, [f"ECB history not available ({exc})"]
    return body, []


def archive_ledgers(ledgers: Sequence[LedgerInput], directory: Path) -> list[dict]:
    """Write the set as 01.csv, 02.csv, ...; returns the manifest entries."""
    directory.mkdir(parents=True, exist_ok=True)
    entries = []
    for number, ledger in enumerate(ledgers, start=1):
        name = f"{number:02d}.csv"
        (directory / name).write_bytes(ledger.body)
        entry = {"file": name, "saved_at": ledger.saved_at, "origin": ledger.origin}
        entries.append({k: v for k, v in entry.items() if v is not None})
    return entries


# --- build: archive -> histories ----------------------------------------------------------------------


@dataclass(frozen=True)
class CashFlows:
    histories: list[FlowHistory]
    zerodha_cash: Optional[Decimal]  # balance at the holdings statement date; None = not tracked
    notes: list[str]  # for the snapshot, each prefixed with its account
    statuses: dict[str, str]  # account name -> one-line status (never amounts)


def build(
    raw_dir: Path, manifest: dict, t212: Optional[Trading212Snapshot], zerodha: Optional[ZerodhaHoldings]
) -> CashFlows:
    as_of = date.fromisoformat(manifest["as_of"])
    histories, notes, statuses = [], [], {}
    zerodha_cash = None
    fetch_notes = manifest.get("cashflow_notes", [])
    for account, present in ((T212_ACCOUNT, t212 is not None), (ZERODHA_ACCOUNT, zerodha is not None)):
        if not present:
            continue
        if account == T212_ACCOUNT:
            history, problems = _t212_history(raw_dir, manifest, as_of, t212)
        else:
            history, zerodha_cash, problems = _zerodha_history(raw_dir, manifest, as_of, zerodha)
        account_notes = [n for n in fetch_notes if n.startswith(account)] + problems
        if history is not None:
            histories.append(history)
            account_notes += history.notes
        notes += [_prefixed(account, n) for n in account_notes]
        statuses[account] = _status(account, history, account_notes)
    notes += [n for n in fetch_notes if not n.startswith((T212_ACCOUNT, ZERODHA_ACCOUNT))]
    return CashFlows(histories, zerodha_cash, notes, statuses)


def _t212_history(raw_dir: Path, manifest: dict, as_of: date, t212: Trading212Snapshot):
    directory = raw_dir / TRANSACTIONS_DIR
    if not directory.is_dir():
        return None, []
    try:
        flows, notes = parse_transactions(load_transactions(directory), t212.account_currency)
    except TransactionsParseError as exc:
        return None, [f"archived transactions unreadable ({exc})"]
    complete = True
    opened = [p.opened_at.astimezone(timezone.utc).date() for p in t212.positions if p.opened_at]
    if opened:
        first_in = min((f.on for f in flows if f.direction == "in"), default=None)
        if first_in is None or first_in > min(opened):
            complete = False
            notes.append(
                f"Trading 212 lists no deposit before {first_in or as_of}, "
                f"but you hold a position opened on {min(opened)}"
            )
    archive_date = date.fromisoformat(manifest.get("transactions", {}).get("from", as_of.isoformat()))
    return FlowHistory(T212_ACCOUNT, t212.account_currency, flows, archive_date, complete, notes), []


def _zerodha_history(raw_dir: Path, manifest: dict, as_of: date, zerodha: ZerodhaHoldings):
    directory = raw_dir / LEDGER_DIR
    if not directory.is_dir():
        return None, None, []
    saved = [datetime.fromisoformat(e["saved_at"]).date() for e in manifest.get("ledger", []) if e.get("saved_at")]
    newest_saved = max(saved, default=None)
    # Rows after an older archive's date are legitimate once a newer ledger is added to it, so "future"
    # means after the newest file was saved.
    today = newest_saved or as_of
    ledgers, problems = [], []
    for path in sorted(directory.glob("*.csv")):
        try:
            ledgers.append(parse_ledger(path.read_bytes(), path.name, today=today))
        except LedgerError as exc:
            problems += exc.problems
    if not problems:
        try:
            joined = join_ledgers(ledgers)
        except LedgerError as exc:
            problems += exc.problems
    if problems:
        return None, None, [f"Zerodha ledger ignored: {p}" for p in problems]

    statement = zerodha.as_of
    notes = list(joined.notes)
    complete = joined.opening == 0
    if not complete and not joined.rows:
        notes.append(
            "the Zerodha ledger starts with money already in the account; download it from the day you opened the account"
        )
    if newest_saved is None:
        complete = False
        notes.append(f"Zerodha ledger has no saved date, so it may not cover the holdings statement of {statement}")
    elif newest_saved < statement:
        complete = False
        notes.append(
            f"Zerodha ledger saved on {newest_saved}, before the holdings statement of {statement}; "
            "deposits and cash after that are missing"
        )
    if since := manifest.get("ledger_unchanged_since"):
        complete = False
        notes.append(
            f"Zerodha ledger unchanged since the snapshot of {since}, but the holdings statement of {statement} "
            "is newer; deposits and cash after that may be missing"
        )
    history = FlowHistory(ZERODHA_ACCOUNT, LEDGER_CURRENCY, joined.flows_until(statement), as_of, complete, notes)
    return history, joined.balance_at(statement), []


def _prefixed(account: str, note: str) -> str:
    return note if note.startswith(account) else f"{account}: {note}"


def _status(account: str, history: Optional[FlowHistory], notes: list[str]) -> str:
    if history is None:
        if notes:
            return notes[0]
        return "no ledger; Zerodha cash is not tracked" if account == ZERODHA_ACCOUNT else "no deposit/withdrawal data"
    state = "complete" if history.complete else "partial"
    if not history.flows:
        return f"no deposits/withdrawals, {state}"
    return f"{len(history.flows)} deposits/withdrawals from {history.first_on} to {history.last_on}, {state}"
