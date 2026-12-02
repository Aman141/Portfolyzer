"""Builds synthetic Zerodha Console holdings workbooks for tests.

Mirrors the layout of a real export (confirmed 2026-12-02): content starts in
column B, a header block with Client ID / dated title / summary, the table
header further down, values written as Excel floats, ETF symbols with a "-E"
suffix, plus "Mutual Funds" and "Combined" sheets. All identifiers and amounts
are made up.
"""

from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import openpyxl

FAKE_CLIENT_ID = "ZZ9999"
AS_OF = "2026-11-30"

COLUMNS = [
    "Symbol", "ISIN", "Sector", "Quantity Available", "Quantity Discrepant", "Quantity Long Term",
    "Quantity Pledged (Margin)", "Quantity Pledged (Loan)", "Average Price", "Previous Closing Price",
    "Unrealized P&L", "Unrealized P&L Pct.",
]
MF_COLUMNS = [
    "Symbol", "ISIN", "Instrument Type", "Quantity Available", "Quantity Discrepant",
    "Quantity Pledged (Margin)", "Quantity Pledged (Loan)", "Average Price", "Previous Closing Price",
    "Unrealized P&L", "Unrealized P&L Pct.",
]


def holding(symbol, isin, sector, qty, avg, close, long_term=0, **overrides):
    row = {
        "Symbol": symbol, "ISIN": isin, "Sector": sector,
        "Quantity Available": qty, "Quantity Discrepant": 0, "Quantity Long Term": long_term,
        "Quantity Pledged (Margin)": 0, "Quantity Pledged (Loan)": 0,
        "Average Price": avg, "Previous Closing Price": close,
    }
    q, a, c = Decimal(str(qty)), Decimal(avg), Decimal(close)
    pnl = _round(q * (c - a), "0.01")
    row["Unrealized P&L"] = pnl
    row["Unrealized P&L Pct."] = _round(pnl / (q * a) * 100, "0.0001") if q and a else Decimal(0)
    row.update(overrides)
    return row


def default_rows():
    return [
        holding("ALPHAIND", "INETEST00011", "BUILDING MATERIALS", 7, "1234.5678", "1300.25", long_term=7),
        holding("BETAFIN", "INETEST00029", "FINANCIAL SERVICES", 120, "98.7654", "75.10", long_term=20),
        holding("GOLDETF-E", "INFTEST00037", "ETF", 850, "61.2347", "64.01"),
    ]


def summary_for(rows):
    invested = sum(Decimal(str(r["Quantity Available"])) * Decimal(str(r["Average Price"])) for r in rows)
    present = sum(Decimal(str(r["Quantity Available"])) * Decimal(str(r["Previous Closing Price"])) for r in rows)
    invested, present = _round(invested, "0.01"), _round(present, "0.01")
    return {"Invested Value": invested, "Present Value": present, "Unrealized P&L": present - invested}


def build_workbook(
    path: Path,
    rows=None,
    *,
    summary=None,
    title=f"Equity Holdings Statement as on {AS_OF}",
    columns=None,
    mf_rows=(),
    sheet_name="Equity",
) -> Path:
    rows = default_rows() if rows is None else rows
    columns = COLUMNS if columns is None else columns
    summary = summary_for(rows) if summary is None else summary

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    _write_sheet(wb.create_sheet(sheet_name), title, summary, columns, rows)
    _write_sheet(
        wb.create_sheet("Mutual Funds"),
        f"Mutual Funds Holdings Statement as on {AS_OF}",
        {"Invested Value": 0, "Present Value": 0, "Unrealized P&L": 0},
        MF_COLUMNS,
        list(mf_rows),
    )
    combined_cols = COLUMNS[:3] + ["Instrument Type"] + COLUMNS[3:-1] + ["Unrealize P&L Pct."]  # real typo
    combined = [dict(r, **{"Instrument Type": "-", "Unrealize P&L Pct.": r.get("Unrealized P&L Pct.")}) for r in rows]
    _write_sheet(wb.create_sheet("Combined"), f"Combined Holdings Statement as on {AS_OF}", summary, combined_cols, combined)
    wb.save(path)
    return path


def _write_sheet(ws, title, summary, columns, rows):
    ws["B7"], ws["C7"] = "Client ID", FAKE_CLIENT_ID
    if title is not None:
        ws["B11"] = title
    ws["B13"] = "Summary"
    for offset, (label, value) in enumerate(summary.items()):
        ws.cell(row=15 + offset, column=2, value=label)
        ws.cell(row=15 + offset, column=3, value=_excel(value))
    if summary.get("Invested Value"):
        pct = Decimal(str(summary["Unrealized P&L"])) / Decimal(str(summary["Invested Value"])) * 100
        ws["B18"], ws["C18"] = "Unrealized P&L Pct.", float(_round(pct, "0.0001"))
    ws["B19"] = ""
    header_row = 23
    for col, name in enumerate(columns, start=2):
        ws.cell(row=header_row, column=col, value=name)
    for r, row in enumerate(rows, start=header_row + 1):
        for col, name in enumerate(columns, start=2):
            ws.cell(row=r, column=col, value=_excel(row.get(name)))


def _excel(value):
    """Excel stores every number as a binary float (a real export reads back 5.0 for a quantity of 5)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, Decimal)) or (isinstance(value, str) and _numeric(value)):
        return float(value)
    return value


def _numeric(text):
    try:
        Decimal(text)
        return True
    except ArithmeticError:
        return False


def _round(value: Decimal, quantum: str) -> Decimal:
    return value.quantize(Decimal(quantum), rounding=ROUND_HALF_UP)
