"""Cash-flow inputs of a refresh: Trading 212 transaction pages, the Zerodha ledger set and ECB history.

``refresh()`` gathers them in memory and writes them into the archive; ``build_from_archive()`` turns the
archived files into one ``FlowHistory`` per account plus the Zerodha cash balance. Problems never block a
refresh: they become notes, and holdings stay strict.

Archive layout (inside ``data/raw/<as_of>/``)::

    trading212/transactions/page-NNN.json   API pages, byte-exact
    zerodha/ledger/NN.csv                   the whole ledger set, ordered by first entry date
    fx/ecb-history.csv                      ECB rates from the earliest flow to the snapshot date

Manifest keys: ``ledger`` ([{file, name, saved_at, origin}]; ``name`` is the original file name),
``ledger_usable`` (whether the set parsed and joined; only a usable set is carried forward),
``cashflow_notes``, ``transactions`` ({"from": <date>}, only when the pages come from an earlier archive)
and ``ledger_unchanged_since``.
"""

import csv
import io
import os
import tempfile
from dataclasses import dataclass, field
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
from portfolyzer.sources.zerodha_ledger import (
    CURRENCY as LEDGER_CURRENCY,
    JoinedLedger,
    LedgerError,
    join_ledgers,
    parse_ledger,
)
from portfolyzer.store import T212_ACCOUNT, ZERODHA_ACCOUNT

TRANSACTIONS_DIR = Path("trading212") / "transactions"
LEDGER_DIR = Path("zerodha") / "ledger"
ECB_HISTORY_FILE = Path("fx") / "ecb-history.csv"
UPLOAD_LEDGER_NAME = "ledger-upload.csv"  # the name the browser upload is saved under; anything else is "inbox"
NOT_TRACKED_NOTE = "Zerodha cash is not tracked (not in the holdings export)"
LATE_LEDGER_NOTE = "the Zerodha ledger starts after this snapshot's statement date"


# --- refresh: gather in memory ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LedgerInput:
    name: str  # original file name (orders unparsable files)
    body: bytes
    saved_at: Optional[str]  # ISO time the file was saved (modification time or upload time)
    origin: str  # "inbox" | "upload" | "archive:<date>"
    first_on: Optional[date]  # earliest entry date from a lenient read; None if unreadable


@dataclass(frozen=True)
class Transactions:
    pages: Optional[list[bytes]]  # None: no Trading 212 history in this snapshot
    flows: list[Flow]
    since: Optional[str]  # date of the archive the pages come from; None when fetched now
    notes: list[str]


def gather_transactions(
    client: Optional[Trading212Client], account_currency: str, archive: Optional[Path], archive_manifest: dict
) -> Transactions:
    """Pages fetched now; when Trading 212 is skipped (no client) or the fetch fails, the pages of `archive`.

    `archive` is the carried archive for a skipped account, else the newest earlier archive with pages.
    """
    reason = None
    if client is not None:
        try:
            pages = fetch_transaction_pages(client)
            return Transactions(pages, parse_transactions(pages, account_currency)[0], None, [])
        except (Trading212Error, TransactionsParseError) as exc:
            reason = str(exc)
    if archive is None or not (archive / TRANSACTIONS_DIR).is_dir():
        return Transactions(None, [], None, [f"Trading 212 deposits not fetched: {reason}"] if reason else [])
    since = archive_manifest.get("transactions", {}).get("from", archive.name)
    pages = load_transactions(archive / TRANSACTIONS_DIR)
    try:
        flows = parse_transactions(pages, account_currency)[0]
    except TransactionsParseError:
        flows = []  # the build notes it; here the flows only size the ECB history request
    return Transactions(pages, flows, since, [f"Trading 212 deposits as of {since}: {reason}"] if reason else [])


def gather_ledgers(
    archive: Optional[Path], archive_entries: list[dict], files: Sequence[Path]
) -> tuple[list[LedgerInput], list[str]]:
    """The ledger set: an earlier archive's ledgers plus `files`, identical bytes once, by first entry date."""
    found, notes = [], []
    if archive is not None:
        entries = {e.get("file"): e for e in archive_entries}
        for path in sorted((archive / LEDGER_DIR).glob("*.csv")):
            entry = entries.get(path.name, {})
            found.append(_ledger_input(
                entry.get("name", path.name), path.read_bytes(), entry.get("saved_at"), f"archive:{archive.name}"
            ))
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


def newest_saved(saved_at: Iterable[Optional[str]]) -> Optional[date]:
    return max((datetime.fromisoformat(s).date() for s in saved_at if s), default=None)


def read_ledgers(
    named: Iterable[tuple[str, bytes]], saved: Optional[date], as_of: date
) -> tuple[Optional[JoinedLedger], list[str]]:
    """Parse each (original name, body) and join them; (None, problems) if any of it fails.

    Rows after an older archive's date are legitimate once a newer ledger is added to it, so "future"
    means after the newest file was saved (`saved`), or after `as_of` when no file has a saved date.
    """
    ledgers, problems = [], []
    for name, body in named:
        try:
            ledgers.append(parse_ledger(body, name, today=saved or as_of))
        except LedgerError as exc:
            problems += exc.problems
    if not problems:
        try:
            return join_ledgers(ledgers), []
        except LedgerError as exc:
            problems += exc.problems
    return None, problems


def ledger_problems(ledgers: Sequence[LedgerInput], as_of: date) -> list[str]:
    """Why the set can't be used (empty if it can); the same checks the build runs on the archived set."""
    named = [(l.name, l.body) for l in ledgers]
    return read_ledgers(named, newest_saved(l.saved_at for l in ledgers), as_of)[1]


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


def write_atomic(path: Path, data: bytes) -> None:
    """Write through a temporary file in the same folder and a rename: an interruption never leaves half a file."""
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def archive_ledgers(ledgers: Sequence[LedgerInput], directory: Path) -> list[dict]:
    """Write the set as 01.csv, 02.csv, ...; returns the manifest entries."""
    directory.mkdir(parents=True, exist_ok=True)
    entries = []
    for number, ledger in enumerate(ledgers, start=1):
        name = f"{number:02d}.csv"
        write_atomic(directory / name, ledger.body)
        entry = {"file": name, "name": ledger.name, "saved_at": ledger.saved_at, "origin": ledger.origin}
        entries.append({k: v for k, v in entry.items() if v is not None})
    return entries


# --- build: archive -> histories ----------------------------------------------------------------------


@dataclass(frozen=True)
class CashFlows:
    histories: list[FlowHistory]
    zerodha_cash: Optional[Decimal]  # balance at the holdings statement date; None = not tracked
    notes: list[str]  # for the snapshot, each prefixed with its account
    statuses: dict[str, str]  # account name -> one-line status (never amounts)
    complete: dict[str, bool] = field(default_factory=dict)  # account name -> history present and complete


def build(
    raw_dir: Path, manifest: dict, t212: Optional[Trading212Snapshot], zerodha: Optional[ZerodhaHoldings]
) -> CashFlows:
    as_of = date.fromisoformat(manifest["as_of"])
    histories, notes, statuses, complete = [], [], {}, {}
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
        complete[account] = history is not None and history.complete
    notes += [n for n in fetch_notes if not n.startswith((T212_ACCOUNT, ZERODHA_ACCOUNT))]
    return CashFlows(histories, zerodha_cash, notes, statuses, complete)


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
    positions_date = date.fromisoformat(manifest.get("carried_forward", {}).get("trading212", as_of.isoformat()))
    if archive_date != positions_date:  # fresh positions, but the deposits fell back to an older archive
        complete = False
        notes.append(f"Trading 212 deposits after {archive_date} may be missing")
    return FlowHistory(T212_ACCOUNT, t212.account_currency, flows, archive_date, complete, notes), []


def _zerodha_history(raw_dir: Path, manifest: dict, as_of: date, zerodha: ZerodhaHoldings):
    directory = raw_dir / LEDGER_DIR
    if not directory.is_dir():
        return None, None, []
    entries = manifest.get("ledger", [])
    names = {e["file"]: e.get("name", e["file"]) for e in entries}  # problems name the owner's file
    saved = newest_saved(e.get("saved_at") for e in entries)
    named = [(names.get(path.name, path.name), path.read_bytes()) for path in sorted(directory.glob("*.csv"))]
    joined, problems = read_ledgers(named, saved, as_of)
    if joined is None:
        return None, None, [f"Zerodha ledger ignored: {p}" for p in problems]

    statement = zerodha.as_of
    if starts_after(joined, statement):
        return None, None, [LATE_LEDGER_NOTE]
    notes = list(joined.notes)
    complete = joined.opening == 0
    if not complete and not joined.rows:
        notes.append(
            "the Zerodha ledger starts with money already in the account; download it from the day you opened the account"
        )
    if saved is None:
        complete = False
        notes.append(f"Zerodha ledger has no saved date, so it may not cover the holdings statement of {statement}")
    elif saved < statement:
        complete = False
        notes.append(
            f"Zerodha ledger saved on {saved}, before the holdings statement of {statement}; "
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


def starts_after(joined: JoinedLedger, statement: date) -> bool:
    """The ledger starts after `statement` with money already in the account: its balance on that date is unknown."""
    return joined.opening != 0 and joined.first_on is not None and statement < joined.first_on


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

