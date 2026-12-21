"""Builds synthetic Zerodha Console ledger CSVs for tests.

Mirrors the layout of a real ledger: a header line, an "Opening Balance" row with no date,
dated rows, and a "Closing Balance" row with no date. All identifiers and amounts are made up.
"""

from datetime import date
from decimal import Decimal

FAKE_CLIENT_ID = "ZZ9999"
HEADER = "particulars,posting_date,cost_center,voucher_type,debit,credit,net_balance"

# A row is (on, voucher_type, particulars, debit, credit, balance); amounts are strings.


def receipt(on, amount, balance, ref="REF0000000001"):
    return (on, "Bank Receipts", f"Funds added using UPI from {FAKE_CLIENT_ID} with reference number {ref}", "0", amount, balance)


def payment(on, amount, balance, ref="REF0000000002"):
    return (on, "Bank Payments", f"Payout to bank account, reference number {ref}", amount, "0", balance)


def settlement(on, amount, balance, ref="SET0000000001"):
    return (on, "Book Voucher", f"Net obligation for settlement {ref}", amount, "0", balance)


def charge(on, amount, balance):
    return (on, "Journal Entry", "Annual maintenance charge", amount, "0", balance)


def _cost_center(voucher):
    return "NSE-EQ - Z" if voucher == "Book Voucher" else ""


def ledger_csv(rows, opening="0.00", closing=None, bom=False, crlf=False) -> bytes:
    """closing defaults to the last row's balance (or the opening when there are no rows)."""
    if closing is None:
        closing = rows[-1][5] if rows else opening
    lines = [HEADER, f"Opening Balance,,,,,,{opening}"]
    for on, voucher, particulars, debit, credit, balance in rows:
        d = on.isoformat() if isinstance(on, date) else on
        lines.append(f'"{particulars}",{d},{_cost_center(voucher)},{voucher},{debit},{credit},{balance}')
    lines.append(f"Closing Balance,,,,,,{closing}")
    text = ("\r\n" if crlf else "\n").join(lines) + ("\r\n" if crlf else "\n")
    return (b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8")
