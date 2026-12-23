"""Money put into Trading 212 each month, against the plan in data/strategy/plan.yaml.

Pure apart from reading the plan file. Only `months[].month`, `months[].to_trading212_eur` and `months[].status`
are read; the strategy skill owns the rest of the file. Rules: docs/superpowers/specs/2026-12-22-contributions-design.md.
"""

import os
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Optional

import yaml

from portfolyzer.cashflows import Flow
from portfolyzer.config import REPO_ROOT

# Override with PORTFOLYZER_PLAN (tests point it at a temp file so they never read the real one).
DEFAULT_PATH = Path(os.environ.get("PORTFOLYZER_PLAN", REPO_ROOT / "data" / "strategy" / "plan.yaml"))
MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
ZERO = Decimal(0)


@dataclass(frozen=True)
class PlanMonth:
    month: str  # "YYYY-MM"
    planned: Optional[Decimal]  # EUR to Trading 212, when the plan gives a number
    text: Optional[str]  # the plan's words when it gives no number (e.g. "1000 + bonus")
    status: Optional[str]


@dataclass(frozen=True)
class Plan:
    months: list[PlanMonth]
    emergency_fund_eur: Optional[Decimal]  # contributions.emergency_fund_eur, for the emergency fund check


@dataclass(frozen=True)
class MonthRow:
    month: str
    planned: Optional[Decimal]
    text: Optional[str]
    status: Optional[str]
    in_eur: Optional[Decimal]  # None: not known yet (after the flow history was fetched)
    out_eur: Optional[Decimal]
    diff: Optional[Decimal]  # in - out - planned, for a numeric plan in a known month
    so_far: bool  # the month the flow history was fetched in
    zerodha_in_inr: Optional[Decimal]


@dataclass(frozen=True)
class Table:
    rows: tuple[MonthRow, ...]
    planned_total: Decimal
    net_total: Decimal
    diff_total: Decimal
    notes: tuple[str, ...]


def _month_of(value) -> Optional[str]:
    if isinstance(value, date):
        return f"{value.year:04d}-{value.month:02d}"
    if isinstance(value, str) and MONTH_RE.match(value.strip()):
        return value.strip()
    return None


MAX_AMOUNT = Decimal(10) ** 15  # a quoted figure beyond this is not money: kept as text


def _number(text: str) -> Optional[Decimal]:
    try:
        value = Decimal(text.strip())
    except ArithmeticError:
        return None
    return value if value.is_finite() and abs(value) < MAX_AMOUNT else None


def _target(document: dict, name: str, problems: list[str]) -> Optional[Decimal]:
    section = document.get("contributions")
    value = section.get("emergency_fund_eur") if isinstance(section, dict) else None
    if value is None:
        return None
    number = Decimal(str(value)) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
    if number is None or not number.is_finite() or number < 0:
        problems.append(f"{name}: contributions.emergency_fund_eur must be a number of 0 or more; ignored")
        return None
    return number


def load_plan(path: Path = DEFAULT_PATH) -> tuple[Optional[Plan], list[str]]:
    """The plan's months and emergency fund target, or None when there is no plan file. Bad entries are skipped
    and reported."""
    if not path.is_file():
        return None, []
    name = path.name
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        return Plan([], None), [f"{name} is not valid YAML, so contributions are shown without a plan: {exc}"]
    except (OSError, UnicodeDecodeError) as exc:
        return Plan([], None), [f"{name} could not be read as UTF-8 text, so contributions are shown without a plan: {exc}"]
    problems: list[str] = []
    target = _target(document, name, problems) if isinstance(document, dict) else None
    months = document.get("months") if isinstance(document, dict) else None
    if not isinstance(months, list):
        return Plan([], target), problems + [f"{name}: expected a 'months:' list, so contributions are shown without a plan"]
    plan, seen = [], set()
    for i, entry in enumerate(months, start=1):
        month = _month_of(entry.get("month")) if isinstance(entry, dict) else None
        if month is None:
            problems.append(f"{name}: months entry {i} has no month as YYYY-MM; skipped")
            continue
        if month in seen:
            problems.append(f"{name}: {month} appears more than once; the first entry is used")
            continue
        amount, status = entry.get("to_trading212_eur"), entry.get("status")
        if isinstance(amount, str) and _number(amount) is not None:
            amount = _number(amount)  # a quoted number is still a number
        if isinstance(amount, bool) or not (amount is None or isinstance(amount, (int, float, str, Decimal))) or (
                isinstance(amount, (float, Decimal)) and not Decimal(str(amount)).is_finite()):
            problems.append(f"{name}: {month} to_trading212_eur must be a number or text; skipped")
            continue
        seen.add(month)
        number = Decimal(str(amount)) if isinstance(amount, (int, float, Decimal)) else None
        text = (amount.strip() or None) if isinstance(amount, str) else None
        plan.append(PlanMonth(month, number, text, status if isinstance(status, str) else None))
    return Plan(plan, target), problems


def _months_back(month: str, count: int) -> str:
    year, m = map(int, month.split("-"))
    index = year * 12 + (m - 1) - (count - 1)
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def build(plan: list[PlanMonth], t212: list[Flow], zerodha: list[Flow], known: Optional[date],
          recent: int = 12) -> Table:
    """One row per plan month and per recent month with a flow, oldest first, with the totals so far (finished
    months, plus the running month once its plan is met)."""
    known_month = _month_of(known) if known else None
    notes: list[str] = []
    ins: dict[str, Decimal] = defaultdict(Decimal)
    outs: dict[str, Decimal] = defaultdict(Decimal)
    other: dict[str, int] = defaultdict(int)
    for f in t212:
        if f.currency != "EUR":
            other[f.currency] += 1
            continue
        (ins if f.direction == "in" else outs)[_month_of(f.on)] += f.amount
    for currency, n in sorted(other.items()):
        notes.append(f"{n} Trading 212 cash flow(s) in {currency} left out (only EUR is compared with the plan)")
    zerodha_in: dict[str, Decimal] = defaultdict(Decimal)
    for f in zerodha:
        if f.direction == "in":
            zerodha_in[_month_of(f.on)] += f.amount

    by_month = {p.month: p for p in plan}
    end = known_month or max([*ins, *outs, *zerodha_in], default=None)
    start = _months_back(end, recent) if end else None
    flow_months = {m for m in (*ins, *outs, *zerodha_in) if start and start <= m <= end}
    rows, planned_total, net_total = [], ZERO, ZERO
    for month in sorted(set(by_month) | flow_months):
        p = by_month.get(month)
        known_here = known_month is not None and month <= known_month
        in_eur = ins.get(month, ZERO) if known_here else None
        out_eur = outs.get(month, ZERO) if known_here else None
        diff = None
        if known_here and p is not None and p.planned is not None:
            diff = in_eur - out_eur - p.planned
            # The running month counts in the totals once its plan is met, so an early refresh does not
            # call the plan missed before the month's transfer has arrived.
            if month != known_month or diff >= 0:
                planned_total += p.planned
                net_total += in_eur - out_eur
        rows.append(MonthRow(month, p.planned if p else None, p.text if p else None, p.status if p else None,
                             in_eur, out_eur, diff, month == known_month, zerodha_in.get(month)))
    return Table(tuple(rows), planned_total, net_total, net_total - planned_total, tuple(notes))
