"""Parser for the Zerodha Console holdings export (Portfolio → Holdings → Download).

Format facts (confirmed against a real export on 2026-12-02, see plan.md M1):
- XLSX with sheets ``Equity``, ``Mutual Funds`` and ``Combined``; only ``Equity``
  is read. ``Combined`` duplicates it.
- Content starts in column B. A header block holds the Client ID (never read),
  the title ``Equity Holdings Statement as on YYYY-MM-DD`` and a summary
  (Invested Value, Present Value, Unrealized P&L).
- The price is the *previous trading day's close*. Everything is INR.
- ``Average Price`` has 4 dp; ``Quantity Long Term`` is a subset of
  ``Quantity Available``.

The parser is strict: any unexpected layout, value or inconsistency is an
error, and all problems in a file are reported together with Excel row numbers.
"""

import re
import zipfile
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Optional

import openpyxl
from openpyxl.utils.exceptions import InvalidFileException

from portfolyzer.numbers import NotANumber, to_decimal

CURRENCY = "INR"
PRICE_SOURCE = "zerodha_console_prev_close"

EQUITY_SHEET = "Equity"
MF_SHEET = "Mutual Funds"

COLUMNS = (
    "Symbol",
    "ISIN",
    "Sector",
    "Quantity Available",
    "Quantity Discrepant",
    "Quantity Long Term",
    "Quantity Pledged (Margin)",
    "Quantity Pledged (Loan)",
    "Average Price",
    "Previous Closing Price",
    "Unrealized P&L",
    "Unrealized P&L Pct.",
)
# Quantities we have never seen non-zero; how they combine with "Available" is
# unknown, so a non-zero value is an error rather than a guess.
MUST_BE_ZERO = ("Quantity Discrepant", "Quantity Pledged (Margin)", "Quantity Pledged (Loan)")

SUMMARY_LABELS = ("Invested Value", "Present Value", "Unrealized P&L")
TITLE_RE = re.compile(r"^Equity Holdings Statement as on (\d{4}-\d{2}-\d{2})$")
ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")

# Tolerances. "Average Price" is rounded to 4 dp, so qty × avg can differ from
# Zerodha's internal figure by up to qty × 0.00005; displayed money is 2 dp.
AVG_PRICE_ROUNDING = Decimal("0.00005")
MONEY_ROUNDING = Decimal("0.01")


@dataclass(frozen=True)
class ZerodhaPosition:
    row: int  # Excel row number in the Equity sheet, for messages
    isin: str
    symbol: str
    sector: Optional[str]
    quantity: Decimal
    avg_price: Decimal
    close_price: Optional[Decimal]  # None = no price in the file (position is unvalued)
    long_term_quantity: Optional[Decimal] = None  # subset of quantity held long term (Zerodha's definition)


@dataclass(frozen=True)
class ZerodhaHoldings:
    as_of: date
    positions: list[ZerodhaPosition]
    warnings: list[str] = field(default_factory=list)
    currency: str = CURRENCY
    price_source: str = PRICE_SOURCE


class ZerodhaParseError(ValueError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("Zerodha holdings export rejected:\n- " + "\n- ".join(problems))


def parse_console_holdings(path: Path | str) -> ZerodhaHoldings:
    try:
        workbook = openpyxl.load_workbook(path, data_only=True)
    except (InvalidFileException, zipfile.BadZipFile, KeyError, OSError) as exc:
        raise ZerodhaParseError([f"not a readable .xlsx file ({type(exc).__name__})"]) from None

    if EQUITY_SHEET not in workbook.sheetnames:
        raise ZerodhaParseError([f"sheet {EQUITY_SHEET!r} not found (sheets: {workbook.sheetnames})"])

    problems: list[str] = []
    warnings: list[str] = []
    rows = _rows(workbook[EQUITY_SHEET])

    header_index = _find_header(rows)
    if header_index is None:
        raise ZerodhaParseError([f"no table header row (a 'Symbol' cell) in sheet {EQUITY_SHEET!r}"])
    header_row_number, header_cells = rows[header_index]

    as_of = _parse_title(rows[:header_index], problems)
    summary = _parse_summary(rows[:header_index], problems)
    columns = _parse_header(header_row_number, header_cells, problems)
    if columns is None:
        raise ZerodhaParseError(problems)

    positions = [
        position
        for row_number, cells in rows[header_index + 1 :]
        if (position := _parse_row(row_number, cells, columns, problems, warnings)) is not None
    ]
    _check_duplicates(positions, problems)
    if not problems:
        _check_totals(positions, summary, problems, warnings)
    if problems:
        raise ZerodhaParseError(problems)

    warnings.extend(_mutual_fund_warnings(workbook))
    return ZerodhaHoldings(as_of=as_of, positions=positions, warnings=warnings)


# --- layout -----------------------------------------------------------------


def _rows(sheet) -> list[tuple[int, dict[int, object]]]:
    """Non-empty rows as (excel_row_number, {column_index: value})."""
    result = []
    for row_number, values in enumerate(sheet.iter_rows(min_row=1, min_col=1, values_only=True), start=1):
        cells = {i: v for i, v in enumerate(values) if not _blank(v)}
        if cells:
            result.append((row_number, cells))
    return result


def _blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _find_header(rows) -> Optional[int]:
    for index, (_, cells) in enumerate(rows):
        if any(isinstance(v, str) and v.strip() == "Symbol" for v in cells.values()):
            return index
    return None


def _parse_title(block, problems) -> Optional[date]:
    for _, cells in block:
        for value in cells.values():
            if isinstance(value, str) and (match := TITLE_RE.match(value.strip())):
                try:
                    return date.fromisoformat(match.group(1))
                except ValueError:
                    problems.append(f"statement date {match.group(1)!r} is not a valid date")
                    return None
    problems.append("title 'Equity Holdings Statement as on YYYY-MM-DD' not found; cannot date the snapshot")
    return None


def _parse_summary(block, problems) -> dict[str, Decimal]:
    summary = {}
    for row_number, cells in block:
        ordered = [cells[i] for i in sorted(cells)]
        label = ordered[0].strip() if isinstance(ordered[0], str) else None
        if label in SUMMARY_LABELS:
            if len(ordered) < 2:
                problems.append(f"row {row_number}: summary {label!r} has no value")
                continue
            try:
                summary[label] = to_decimal(ordered[1])
            except NotANumber as exc:
                problems.append(f"row {row_number}: summary {label!r}: {exc}")
    for label in SUMMARY_LABELS:
        if label not in summary and not any(label in p for p in problems):
            problems.append(f"summary value {label!r} not found")
    return summary


def _parse_header(row_number, cells, problems) -> Optional[dict[str, int]]:
    names = [str(v).strip() for v in cells.values()]
    duplicated = sorted({n for n in names if names.count(n) > 1})
    missing = [c for c in COLUMNS if c not in names]
    unexpected = [n for n in names if n not in COLUMNS]
    if duplicated:
        problems.append(f"row {row_number}: duplicate columns {duplicated}")
    if missing:
        problems.append(f"row {row_number}: missing columns {missing}")
    if unexpected:
        problems.append(f"row {row_number}: unexpected columns {unexpected} (export format changed?)")
    if duplicated or missing or unexpected:
        return None
    return {str(v).strip(): i for i, v in cells.items()}


# --- rows -------------------------------------------------------------------


def _parse_row(row_number, cells, columns, problems, warnings) -> Optional[ZerodhaPosition]:
    extra = set(cells) - set(columns.values())
    raw = {name: cells.get(index) for name, index in columns.items()}
    symbol = raw["Symbol"].strip() if isinstance(raw["Symbol"], str) else None
    where = f"row {row_number} ({symbol})" if symbol else f"row {row_number}"
    count_before = len(problems)

    if extra:
        problems.append(f"{where}: values outside the table columns")
    if not symbol:
        problems.append(f"{where}: missing Symbol")

    isin = raw["ISIN"].strip() if isinstance(raw["ISIN"], str) else None
    if not isin or not ISIN_RE.match(isin):
        problems.append(f"{where}: invalid ISIN {raw['ISIN']!r}")

    def number(column, *, required=True) -> Optional[Decimal]:
        if raw[column] is None and not required:
            return None
        try:
            return to_decimal(raw[column])
        except NotANumber as exc:
            problems.append(f"{where}: {column}: {exc}")
            return None

    quantity = number("Quantity Available")
    long_term = number("Quantity Long Term")
    avg_price = number("Average Price")
    close_price = number("Previous Closing Price", required=False)
    pnl = number("Unrealized P&L", required=False)
    number("Unrealized P&L Pct.", required=False)  # validated only; derived from the others
    held_elsewhere = {c: number(c) for c in MUST_BE_ZERO}

    if quantity is not None and quantity <= 0:
        problems.append(f"{where}: Quantity Available must be positive, got {quantity}")
    if long_term is not None and quantity is not None and not (0 <= long_term <= quantity):
        problems.append(f"{where}: Quantity Long Term {long_term} is not within 0..Quantity Available {quantity}")
    for column, value in held_elsewhere.items():
        if value is not None and value != 0:
            problems.append(
                f"{where}: {column} is {value}; non-zero values are not supported yet "
                "(unclear how they add to the holding, so the file is rejected rather than guessed)"
            )
    if avg_price is not None and avg_price < 0:
        problems.append(f"{where}: Average Price is negative ({avg_price})")
    if close_price is not None and close_price <= 0:
        problems.append(f"{where}: Previous Closing Price must be positive, got {close_price}")

    if len(problems) > count_before:
        return None

    if close_price is None:
        warnings.append(f"{where}: no Previous Closing Price; position is unvalued")
    elif pnl is None:
        problems.append(f"{where}: Unrealized P&L is empty although a price is present")
        return None
    else:
        expected = quantity * (close_price - avg_price)
        tolerance = quantity * AVG_PRICE_ROUNDING + MONEY_ROUNDING / 2
        if abs(expected - pnl) > tolerance:
            problems.append(
                f"{where}: Unrealized P&L {pnl} does not match qty × (close − avg) = {expected:.4f}"
            )
            return None

    sector = raw["Sector"].strip() if isinstance(raw["Sector"], str) and raw["Sector"].strip() not in ("", "-") else None
    return ZerodhaPosition(
        row=row_number,
        isin=isin,
        symbol=symbol,
        sector=sector,
        quantity=quantity,
        avg_price=avg_price,
        close_price=close_price,
        long_term_quantity=long_term,
    )


# --- file-level checks ------------------------------------------------------


def _check_duplicates(positions, problems):
    seen: dict[str, int] = {}
    for p in positions:
        if p.isin in seen:
            problems.append(f"row {p.row} ({p.symbol}): ISIN {p.isin} already appears in row {seen[p.isin]}")
        seen.setdefault(p.isin, p.row)


def _check_totals(positions, summary, problems, warnings):
    """Row totals must reproduce the export's own summary block."""
    if len(summary) < len(SUMMARY_LABELS):
        return  # already reported as missing
    invested = sum((p.quantity * p.avg_price for p in positions), Decimal(0))
    invested_tolerance = sum((p.quantity for p in positions), Decimal(0)) * AVG_PRICE_ROUNDING + MONEY_ROUNDING
    _compare("Invested Value", invested, summary["Invested Value"], invested_tolerance, problems)

    if any(p.close_price is None for p in positions):
        warnings.append("Present Value / Unrealized P&L not cross-checked because some positions have no price")
        return
    present = sum((p.quantity * p.close_price for p in positions), Decimal(0))
    _compare("Present Value", present, summary["Present Value"], MONEY_ROUNDING, problems)
    _compare(
        "Unrealized P&L", present - invested, summary["Unrealized P&L"], invested_tolerance + MONEY_ROUNDING, problems
    )


def _compare(label, computed, reported, tolerance, problems):
    if abs(computed - reported) > tolerance:
        problems.append(
            f"summary {label} is {reported} but the rows add up to {computed:.4f} "
            "(missing or edited rows?)"
        )


def _mutual_fund_warnings(workbook) -> list[str]:
    """Mutual funds are out of scope, but must never be dropped silently."""
    if MF_SHEET not in workbook.sheetnames:
        return []
    rows = _rows(workbook[MF_SHEET])
    header_index = _find_header(rows)
    if header_index is None:
        return [f"could not read sheet {MF_SHEET!r}; any mutual fund holdings are NOT included"]
    count = len(rows) - header_index - 1
    if count:
        return [f"{count} mutual fund holding(s) in {MF_SHEET!r} are NOT included (out of scope); totals are incomplete"]
    return []
