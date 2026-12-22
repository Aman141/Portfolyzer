"""Refresh from the browser (plan.md M9).

Runs the *same* `portfolyzer.refresh.refresh()` as `make refresh`, so the same guarantees
hold: everything is fetched and validated in memory first, and nothing is written if any
step fails. Writes are protected by the app-level guard in main.py (same-machine Origin +
X-Portfolyzer header) and by a one-at-a-time lock here.
"""

import shutil
import tempfile
import threading
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlmodel import Session, select

from portfolyzer.config import INBOX_DIR, RAW_DIR, ConfigError, require
from portfolyzer.db import engine, get_session
from portfolyzer.benchmark import fetch_benchmark
from portfolyzer.fx import FxError, fetch_ecb_csv, fetch_ecb_history
from portfolyzer.etf import fetch_etf_file
from portfolyzer.markets import fetch_market
from portfolyzer.tags import etf_sources
from portfolyzer import versions
from portfolyzer.models import Snapshot
from portfolyzer.refresh import (
    RefreshError,
    latest_ledger_files,
    latest_usable_ledger_archive,
    latest_zerodha_export,
    refresh,
)
from portfolyzer.sources.trading212 import Trading212Client, Trading212Error, Trading212ParseError
from portfolyzer.sources.zerodha import ZerodhaParseError

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_LEDGER_BYTES = 1024 * 1024
_lock = threading.Lock()

router = APIRouter(prefix="/api/refresh", tags=["Refresh"])


@dataclass
class RefreshDeps:
    """Everything refresh touches outside the DB; tests override this dependency."""

    raw_root: Path
    inbox: Path
    t212_client: Callable[[], Trading212Client]
    fetch_ecb: Callable
    today: Callable[[], date]
    now: Callable[[], datetime]
    fetch_markets: Optional[Callable] = None  # soft: failures become notes
    fetch_etf: Optional[Callable] = None  # soft too
    etf_sources: Optional[Callable[[], dict]] = None
    fetch_ecb_history: Optional[Callable] = None  # soft: failures become notes
    fetch_benchmark: Optional[Callable] = None  # soft too: ETF comparison prices


def _t212_client() -> Trading212Client:
    credentials = require("T212_API_KEY", "T212_API_SECRET")
    return Trading212Client(credentials["T212_API_KEY"], credentials["T212_API_SECRET"])


def refresh_deps() -> RefreshDeps:
    return RefreshDeps(
        raw_root=RAW_DIR,
        inbox=INBOX_DIR,
        t212_client=_t212_client,
        fetch_ecb=fetch_ecb_csv,
        fetch_markets=fetch_market,
        fetch_etf=fetch_etf_file,
        etf_sources=etf_sources,
        fetch_ecb_history=fetch_ecb_history,
        fetch_benchmark=fetch_benchmark,
        today=date.today,
        now=lambda: datetime.now(timezone.utc),
    )


@router.get("/info")
def refresh_info(deps: RefreshDeps = Depends(refresh_deps), session: Session = Depends(get_session)):
    inbox_file = latest_zerodha_export(deps.inbox) if deps.inbox.is_dir() else None
    last = session.exec(select(Snapshot).order_by(Snapshot.as_of.desc())).first()
    try:
        require("T212_API_KEY", "T212_API_SECRET")
        t212_configured = True
    except ConfigError:
        t212_configured = False
    ledgers = latest_ledger_files(deps.inbox) if deps.inbox.is_dir() else []
    return {
        "ledger_files": [
            {"name": p.name, "modified": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat()} for p in ledgers
        ],
        "ledger_archived_from": _ledger_archived_from(deps.raw_root, deps.today()),
        "inbox_file": inbox_file.name if inbox_file else None,
        "inbox_file_modified": (
            datetime.fromtimestamp(inbox_file.stat().st_mtime, timezone.utc).isoformat() if inbox_file else None
        ),
        "t212_configured": t212_configured,
        "last_snapshot": last.as_of.isoformat() if last else None,
        "last_version": versions.label(last) if last else None,
        "today": deps.today().isoformat(),
        "running": _lock.locked(),
        "max_upload_mb": MAX_UPLOAD_BYTES // (1024 * 1024),
    }


def _ledger_archived_from(raw_root: Path, today: date) -> Optional[str]:
    """Date of the archive a refresh today would carry the Zerodha ledger set from (the newest usable one)."""
    archive = latest_usable_ledger_archive(raw_root, today)
    return archive.name if archive else None


@router.post("")
def run_refresh(
    request: Request,
    zerodha: Optional[UploadFile] = File(None, description="Zerodha Console holdings .xlsx (optional)"),
    ledger: Optional[UploadFile] = File(None, description="Zerodha Console ledger .csv (optional)"),
    skip_zerodha: bool = Form(False),
    deps: RefreshDeps = Depends(refresh_deps),
):
    # Plain `def`: FastAPI runs it in a worker thread, so the network calls inside refresh()
    # don't block the server. The DB session is opened here, in that same thread (SQLite).
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_UPLOAD_BYTES + MAX_LEDGER_BYTES + 64 * 1024:
        raise HTTPException(413, f"Upload too large (max {MAX_UPLOAD_BYTES // (1024 * 1024)} MB).")
    if not _lock.acquire(blocking=False):
        raise HTTPException(409, "A refresh is already running.")
    workdir = Path(tempfile.mkdtemp(prefix="portfolyzer-upload-"))
    try:
        uploaded_ledger = _ledger_upload(ledger, workdir)  # checked first: a bad ledger fails before anything else
        zerodha_file, zerodha_label = _zerodha_input(zerodha, skip_zerodha, deps, workdir)
        ledger_files = _ledger_inputs(uploaded_ledger, zerodha_file is None, deps)
        try:
            client = deps.t212_client()
            with Session(engine) as session:
                result = refresh(
                    session, raw_root=deps.raw_root, as_of=deps.today(), now=deps.now(),
                    t212_client=client, zerodha_file=zerodha_file, fetch_ecb=deps.fetch_ecb,
                    fetch_markets=deps.fetch_markets,
                    fetch_etf=deps.fetch_etf,
                    etf_sources=deps.etf_sources() if deps.etf_sources else None,
                    ledger_files=ledger_files, fetch_ecb_history=deps.fetch_ecb_history,
                    fetch_benchmark=deps.fetch_benchmark,
                )
        except ZerodhaParseError as exc:
            _fail("zerodha", "The Zerodha file was rejected; nothing was saved.", exc.problems)
        except (ConfigError, Trading212Error) as exc:
            _fail("trading212", f"Trading 212: {exc}. Nothing was saved.")
        except Trading212ParseError as exc:
            _fail("trading212", "The Trading 212 response was rejected; nothing was saved.", exc.problems)
        except FxError as exc:
            _fail("fx", f"ECB exchange rates: {exc}. Nothing was saved.")
        except RefreshError as exc:
            _fail("refresh", f"{exc}. Nothing was saved.")
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        _lock.release()

    valuation = result.valuation
    by_account = {name: totals for name, totals in valuation.accounts.items()}
    counts: dict[str, int] = {}
    for v in valuation.holdings:
        counts[v.holding.account] = counts.get(v.holding.account, 0) + 1
    steps = []
    if zerodha_file is not None:
        steps.append({"step": "zerodha", "status": "ok", "detail": f"{zerodha_label}: {counts.get('Zerodha', 0)} holdings"})
    elif "zerodha" in result.carried:
        steps.append({"step": "zerodha", "status": "skipped",
                      "detail": f"Zerodha skipped; holdings carried forward from the snapshot of {result.carried['zerodha']}"})
    else:
        steps.append({"step": "zerodha", "status": "skipped", "detail": "Zerodha skipped; no earlier Zerodha data, so not in this snapshot"})
    steps.append({"step": "trading212", "status": "ok", "detail": f"{counts.get('Trading 212', 0)} positions fetched"})
    steps.append({"step": "fx", "status": "ok", "detail": f"ECB reference rates of {valuation.fx.date.isoformat()}"})
    if result.cashflows:
        steps.append({
            "step": "cashflows",
            "status": "ok" if all(result.cashflows_complete.get(name, False) for name in result.cashflows) else "warning",
            "detail": "; ".join(f"{name}: {status}" for name, status in sorted(result.cashflows.items())),
        })
    version = versions.label(result.snapshot)
    kind = "major version: every account refreshed" if result.snapshot.version_minor == 0 else "minor version: not every account refreshed"
    steps.append({"step": "saved", "status": "ok",
                  "detail": f"Snapshot {result.snapshot.as_of.isoformat()} saved and archived as version {version} ({kind})"})
    return {
        "as_of": result.snapshot.as_of.isoformat(),
        "version": version,
        "total_eur": format(valuation.total_eur, "f"),
        "accounts": {name: format(t.eur_total, "f") for name, t in sorted(by_account.items())},
        "steps": steps,
        "notes": result.notes,
    }


def _zerodha_input(upload: Optional[UploadFile], skip: bool, deps: RefreshDeps, workdir: Path):
    """Returns (path or None, label). An upload wins; otherwise the newest inbox export, like the CLI."""
    if upload is not None and upload.filename:
        if not upload.filename.lower().endswith(".xlsx"):
            _fail("zerodha", "Expected the Zerodha Console holdings export (.xlsx).", status=415)
        data = upload.file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            _fail("zerodha", f"Upload too large (max {MAX_UPLOAD_BYTES // (1024 * 1024)} MB).", status=413)
        path = workdir / "holdings-upload.xlsx"
        path.write_bytes(data)
        return path, f"uploaded {Path(upload.filename).name}"
    if skip:
        return None, None
    inbox_file = latest_zerodha_export(deps.inbox) if deps.inbox.is_dir() else None
    if inbox_file is None:
        _fail("zerodha", "No Zerodha file: drop the Console holdings export here, put it in data/inbox/, or skip Zerodha.")
    return inbox_file, f"{inbox_file.name} from data/inbox"


def _ledger_upload(upload: Optional[UploadFile], workdir: Path) -> Optional[Path]:
    """Validate and save an uploaded ledger as `ledger-upload.csv` (that name marks its origin as an upload)."""
    if upload is None or not upload.filename:
        return None
    if not upload.filename.lower().endswith(".csv"):
        _fail("ledger", "Expected the Zerodha Console ledger export (.csv).", status=415)
    data = upload.file.read(MAX_LEDGER_BYTES + 1)
    if len(data) > MAX_LEDGER_BYTES:
        _fail("ledger", f"Ledger upload too large (max {MAX_LEDGER_BYTES // (1024 * 1024)} MB).", status=413)
    path = workdir / "ledger-upload.csv"
    path.write_bytes(data)
    return path


def _ledger_inputs(uploaded: Optional[Path], zerodha_skipped: bool, deps: RefreshDeps) -> list[Path]:
    """The inbox ledgers plus the upload; none when Zerodha is skipped (the upload is then ignored)."""
    if zerodha_skipped:
        return []
    files = latest_ledger_files(deps.inbox) if deps.inbox.is_dir() else []
    return files + ([uploaded] if uploaded else [])


def _fail(step: str, detail: str, problems: Optional[list[str]] = None, status: int = 422):
    raise HTTPException(status, {"step": step, "message": detail, "problems": problems or []})
