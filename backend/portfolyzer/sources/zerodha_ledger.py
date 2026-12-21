"""Parser and joiner for the Zerodha Console ledger (Funds -> Statements -> Ledger, CSV).

Layout: a header line ``particulars,posting_date,cost_center,voucher_type,debit,credit,net_balance``,
then an ``Opening Balance`` row and a ``Closing Balance`` row (both without a date) around the dated
entries. ``Bank Receipts`` (credit) are money in, ``Bank Payments`` (debit) are money out; a debit on a receipt
(a reversed deposit) is money out and a credit on a payment (a bounced payout) is money in. ``Book Voucher``
and ``Journal Entry`` rows are trades and charges, not cash flows.

Every integrity problem in a file is collected and reported together in ``LedgerError.problems``.
Particulars text (bank references) is parsed but never leaves this module's rows.
"""

import csv
import io
from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional

from portfolyzer.cashflows import Flow
from portfolyzer.numbers import NotANumber, to_decimal

LEDGER_COLUMNS = ("particulars", "posting_date", "cost_center", "voucher_type", "debit", "credit", "net_balance")
CURRENCY = "INR"
SOURCE = "zerodha_ledger"
VOUCHER_IN = "Bank Receipts"
VOUCHER_OUT = "Bank Payments"
NOT_FLOWS = ("Book Voucher", "Journal Entry")
OPENING = "Opening Balance"
CLOSING = "Closing Balance"


class LedgerError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class LedgerRow:
    on: date
    voucher_type: str
    particulars: str
    debit: Decimal
    credit: Decimal
    balance: Decimal


@dataclass(frozen=True)
class Ledger:
    name: str
    opening: Decimal
    closing: Decimal
    rows: list[LedgerRow]


def _amount(text: str, label: str, problems: list[str], *, blank_is_zero: bool) -> Optional[Decimal]:
    if blank_is_zero and not (text or "").strip():
        return Decimal(0)
    try:
        return to_decimal(text)
    except NotANumber:
        problems.append(f"{label} is not a number: {text!r}")
        return None


def parse_ledger(body: bytes, name: str, *, today: date) -> Ledger:
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise LedgerError([f"{name}: not a UTF-8 text file"]) from None
    try:
        records = list(csv.reader(io.StringIO(text, newline="")))
    except csv.Error:  # e.g. an unbalanced quote that runs past the field size limit; never quote the content
        raise LedgerError([f"{name}: not a readable CSV (csv.Error)"]) from None
    records = [r for r in records if any(c.strip() for c in r)]
    if not records:
        raise LedgerError([f"{name}: the file is empty"])
    header = [c.strip() for c in records[0]]
    missing = [c for c in LEDGER_COLUMNS if c not in header]
    if missing:
        raise LedgerError([f"{name}: missing column(s): {', '.join(missing)}"])
    index = {c: header.index(c) for c in LEDGER_COLUMNS}
    data = [{c: (r[i] if i < len(r) else "") for c, i in index.items()} for r in records[1:]]

    problems: list[str] = []
    if len(data) < 2 or data[0]["particulars"].strip() != OPENING or data[0]["posting_date"].strip():
        problems.append(f"{name}: the first row must be '{OPENING}' with no date")
    if len(data) < 2 or data[-1]["particulars"].strip() != CLOSING or data[-1]["posting_date"].strip():
        problems.append(f"{name}: the last row must be '{CLOSING}' with no date")
    if problems:
        raise LedgerError(problems)

    opening = _amount(data[0]["net_balance"], f"{name}: opening balance", problems, blank_is_zero=False)
    closing = _amount(data[-1]["net_balance"], f"{name}: closing balance", problems, blank_is_zero=False)
    rows: list[LedgerRow] = []
    for record in data[1:-1]:
        label = f"{name}: row"
        raw_date = record["posting_date"].strip()
        try:
            on = date.fromisoformat(raw_date)
        except ValueError:
            problems.append(f"{label} has an invalid date {raw_date!r}")
            continue
        label = f"{name}: row dated {on}"
        if on > today:
            problems.append(f"{label} is in the future")
        debit = _amount(record["debit"], f"{label}: debit", problems, blank_is_zero=True)
        credit = _amount(record["credit"], f"{label}: credit", problems, blank_is_zero=True)
        balance = _amount(record["net_balance"], f"{label}: net_balance", problems, blank_is_zero=False)
        if None in (debit, credit, balance):
            continue
        if debit < 0 or credit < 0:
            problems.append(f"{label} has a negative debit or credit")
            continue
        rows.append(LedgerRow(on, record["voucher_type"].strip(), record["particulars"].strip(), debit, credit, balance))

    if opening is not None:
        running = opening
        for row in rows:
            running += row.credit - row.debit
            if row.balance != running:
                problems.append(f"{name}: running balance breaks at the row dated {row.on}")
                running = row.balance  # report each break once, not every row after it
        if closing is not None and opening + sum((r.credit - r.debit for r in rows), Decimal(0)) != closing:
            problems.append(f"{name}: opening balance plus credits minus debits does not equal the closing balance")
    if problems:
        raise LedgerError(problems)
    return Ledger(name, opening, closing, rows)


@dataclass(frozen=True)
class JoinedLedger:
    opening: Decimal
    rows: list[LedgerRow]
    notes: list[str]

    @property
    def first_on(self) -> Optional[date]:
        return self.rows[0].on if self.rows else None

    @property
    def last_on(self) -> Optional[date]:
        return self.rows[-1].on if self.rows else None

    def balance_at(self, day: date) -> Decimal:
        balance = self.opening
        for row in self.rows:
            if row.on > day:
                break
            balance = row.balance
        return balance

    def flows_until(self, day: date) -> list[Flow]:
        flows = []
        for row in self.rows:
            if row.on > day:
                break
            if row.voucher_type not in (VOUCHER_IN, VOUCHER_OUT):
                continue
            # On either flow voucher a credit is money in and a debit money out: a debit on a receipt is a
            # deposit reversed, a credit on a payment a payout bounced back. A row with both is two flows.
            if row.credit > 0:
                flows.append(Flow(row.on, "in", row.credit, CURRENCY, SOURCE))
            if row.debit > 0:
                flows.append(Flow(row.on, "out", row.debit, CURRENCY, SOURCE))
        return flows


def join_ledgers(ledgers: list[Ledger]) -> JoinedLedger:
    if not ledgers:
        raise LedgerError(["no Zerodha ledger to join"])
    dated = [l for l in ledgers if l.rows]
    if not dated:
        # No dated rows anywhere: no flows, and every file must say the same thing about the balance.
        balances = {l.opening for l in ledgers} | {l.closing for l in ledgers}
        if len(balances) != 1:
            raise LedgerError(["the empty Zerodha ledgers disagree on the balance"])
        return JoinedLedger(ledgers[0].opening, [], [])
    # A ledger with no dated rows has no flows, no balance change and no date to place it by.
    ordered = sorted(dated, key=lambda l: (l.rows[0].on, l.name))
    opening = ordered[0].opening
    rows = list(ordered[0].rows)
    for ledger in ordered[1:]:
        present = Counter(rows)
        for row in ledger.rows:
            if present[row] > 0:
                present[row] -= 1
            else:
                rows.append(row)
    rows.sort(key=lambda r: r.on)  # stable: keeps each file's own order within a day

    balance = opening
    prev_date = rows[0].on if rows else None
    for row in rows:
        balance += row.credit - row.debit
        if row.balance != balance:
            raise LedgerError([f"gap in the Zerodha ledgers between {prev_date} and {row.on}"])
        prev_date = row.on

    notes = []
    if opening != 0 and rows:
        notes.append(
            f"the Zerodha ledger starts on {rows[0].on} with money already in the account; "
            "download it from the day you opened the account"
        )
    unknown = sorted({r.voucher_type for r in rows} - {VOUCHER_IN, VOUCHER_OUT, *NOT_FLOWS})
    notes += [f"Zerodha ledger has an unknown voucher type {t!r}; it is left out of the cash flows" for t in unknown]
    return JoinedLedger(opening, rows, notes)
