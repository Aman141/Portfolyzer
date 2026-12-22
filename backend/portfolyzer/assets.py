"""Hand-kept assets and liabilities outside the brokerage (private data/assets.yaml, gitignored).

Descriptive only: what is owned and owed, with a value and the date it was last true.
A bad entry is skipped and reported, never defaulted: missing is not zero.
"""

import os
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Optional

import yaml

from portfolyzer.config import REPO_ROOT
from portfolyzer.tags import CURRENCY_RE, REGIONS

# Override with PORTFOLYZER_ASSETS (tests point it at a temp file so they never read the real one).
DEFAULT_PATH = Path(os.environ.get("PORTFOLYZER_ASSETS", REPO_ROOT / "data" / "assets.yaml"))
# Where refresh archives a copy, relative to a snapshot's raw directory.
ASSETS_FILE = Path("assets") / "assets.yaml"

KINDS = ("cash", "deposit", "immovable", "other")
TOP_LEVEL = ("assets", "liabilities")
ASSET_REQUIRED = ("name", "kind", "currency", "value", "as_of")
ASSET_OPTIONAL = ("region", "rate", "maturity", "note", "emergency")
LIABILITY_REQUIRED = ("name", "currency", "value", "as_of")
LIABILITY_OPTIONAL = ("rate", "note", "secured_by")
# Fields whose contents are amounts: messages name the field, never echo what was typed.
AMOUNT_FIELDS = ("value", "rate")
# A problem about one entry reads "<file> <section>[<index>] <name>: ..."; the others are file or section level.
_ENTRY_PROBLEM = re.compile(r" (assets|liabilities)\[\d+\] ")


def is_entry_problem(problem: str) -> bool:
    return _ENTRY_PROBLEM.search(problem) is not None


@dataclass(frozen=True)
class Entry:
    name: str
    kind: Optional[str]  # None for liabilities
    region: Optional[str]
    currency: str
    value: Decimal
    as_of: date
    rate: Optional[Decimal] = None
    maturity: Optional[date] = None
    note: Optional[str] = None
    secured_by: Optional[str] = None
    emergency: bool = False  # counts toward the emergency fund (assets only)


@dataclass(frozen=True)
class Rejected:
    name: Optional[str]
    message: str
    currency: Optional[str]


@dataclass(frozen=True)
class AssetBook:
    assets: list[Entry]
    liabilities: list[Entry]
    rejected: list[Rejected]


def _number(value) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal, str)):
        raise ValueError("not a number")
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("not a number") from None
    if not number.is_finite():
        raise ValueError("not a number")
    return number


def _date(value) -> date:
    if isinstance(value, date) and not hasattr(value, "hour"):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise ValueError("not a date (use YYYY-MM-DD)")


def _entry(raw: dict, is_asset: bool) -> Entry:
    """Builds an Entry or raises ValueError listing every defect."""
    required = ASSET_REQUIRED if is_asset else LIABILITY_REQUIRED
    optional = ASSET_OPTIONAL if is_asset else LIABILITY_OPTIONAL
    errors = []
    missing = [k for k in required if raw.get(k) is None]
    if missing:
        errors.append(f"missing {', '.join(missing)}")
    unknown = sorted(str(k) for k in set(raw) - set(required) - set(optional))
    if unknown:
        errors.append(f"unknown keys {', '.join(unknown)}")

    fields: dict = {}

    def check(key, convert, ok=None, hint=""):
        if raw.get(key) is None:
            return
        shown = key if key in AMOUNT_FIELDS else f"{key} {raw[key]!r}"
        try:
            fields[key] = convert(raw[key])
        except ValueError as exc:
            errors.append(f"{shown}: {exc}")
            return
        if ok is not None and not ok(fields[key]):
            errors.append(f"{shown} {hint}")

    check("name", lambda v: str(v) if isinstance(v, str) and v.strip() else _bad("must be text"))
    if is_asset:
        check("kind", lambda v: v, lambda v: isinstance(v, str) and v in KINDS, f"not one of {list(KINDS)}")
        check("region", lambda v: v, lambda v: isinstance(v, str) and v in REGIONS, f"not one of {sorted(REGIONS)}")
    check("currency", lambda v: v, lambda v: isinstance(v, str) and CURRENCY_RE.match(v), "is not an ISO 4217 code")
    check("value", _number, lambda v: v > 0, "must be above 0")
    check("rate", _number, lambda v: v >= 0, "must be 0 or more")
    check("as_of", _date)
    check("maturity", _date)
    for key in ("note", "secured_by"):
        check(key, lambda v: str(v) if isinstance(v, str) else _bad("must be text"))
    if is_asset and "emergency" in raw and not isinstance(raw["emergency"], bool):
        errors.append("emergency must be true or false")
    if errors:
        raise ValueError("; ".join(errors))
    return Entry(
        name=fields["name"], kind=fields.get("kind"), region=fields.get("region"),
        currency=fields["currency"], value=fields["value"], as_of=fields["as_of"],
        rate=fields.get("rate"), maturity=fields.get("maturity"),
        note=fields.get("note"), secured_by=fields.get("secured_by"),
        emergency=raw.get("emergency") is True,
    )


def _bad(message: str):
    raise ValueError(message)


def parse_assets(text: str, source: str = "assets.yaml") -> tuple[Optional[AssetBook], list[str]]:
    """Returns (book, problems). Invalid entries are skipped, recorded in book.rejected and reported."""
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        # Not str(exc): it quotes a line of the file, which may hold amounts.
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}" if mark is not None else ""
        return None, [f"{source} is not valid YAML ({getattr(exc, 'problem', None) or 'parse error'}{where})"]
    if document is None:
        document = {}
    if not isinstance(document, dict):
        return None, [f"{source}: expected a mapping at the top level"]

    problems = []
    unknown = sorted(str(k) for k in set(document) - set(TOP_LEVEL))
    if unknown:
        problems.append(f"{source}: unknown keys {', '.join(unknown)} (known: {', '.join(TOP_LEVEL)})")

    book = AssetBook([], [], [])
    for section in TOP_LEVEL:
        items = document.get(section)
        if items is None:
            continue
        if not isinstance(items, list):
            problems.append(f"{source} {section}: expected a list; ignored")
            continue
        target = book.assets if section == "assets" else book.liabilities
        for index, raw in enumerate(items):
            name = raw.get("name") if isinstance(raw, dict) and isinstance(raw.get("name"), str) else None
            currency = raw.get("currency") if isinstance(raw, dict) and isinstance(raw.get("currency"), str) else None
            if currency is not None and not CURRENCY_RE.fullmatch(currency):
                currency = None  # whatever was typed must never reach the rate fetcher
            where = f"{source} {section}[{index}] {name or '?'}: "
            try:
                if not isinstance(raw, dict):
                    raise ValueError("expected a mapping")
                target.append(_entry(raw, section == "assets"))
            except ValueError as exc:
                problems.append(where + str(exc))
                book.rejected.append(Rejected(name, str(exc), currency))
    return book, problems


def load_assets(path: Path = DEFAULT_PATH) -> tuple[Optional[AssetBook], list[str]]:
    """A missing file is (None, []); an unreadable or broken one is (None, [why])."""
    if not path.is_file():
        return None, []
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return None, [f"{path.name} cannot be read as UTF-8 text: {exc}"]
    return parse_assets(text, path.name)
