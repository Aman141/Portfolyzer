"""The user's own investment strategy from config/strategy.yaml (private, gitignored).

The file is written by the user in percent; everything here is a ratio. Portfolyzer only
compares the portfolio with it, it never invents targets. Problems are reported, not
guessed: a bad target dimension is dropped as a whole, a bad limit falls back to its default.
"""

import json
import os
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Iterable, Optional

import yaml

from portfolyzer import tags
from portfolyzer.config import REPO_ROOT
from portfolyzer.numbers import NotANumber, round_to_total, to_decimal, to_str

# Override with PORTFOLYZER_STRATEGY / PORTFOLYZER_JOURNAL (tests point them at temp paths).
DEFAULT_PATH = Path(os.environ.get("PORTFOLYZER_STRATEGY", REPO_ROOT / "config" / "strategy.yaml"))
JOURNAL_DIR = Path(os.environ.get("PORTFOLYZER_JOURNAL", REPO_ROOT / "data" / "strategy" / "reviews"))

TARGET_DIMENSIONS = ("asset_class", "region", "exposure_currency", "sector")
TOP_LEVEL = ("profile", "targets", "limits", "new_money", "theses", "watchlist", "changes")
DEFAULT_BAND = Decimal(5)
DEFAULT_SELL_MARGIN = Decimal("1.25")
HUNDRED = Decimal(100)


@dataclass(frozen=True)
class Target:
    weight: Decimal  # ratio
    band: Decimal  # ratio


@dataclass(frozen=True)
class Strategy:
    profile: dict[str, str]
    targets: dict[str, dict[str, Target]]
    max_company: Optional[Decimal]
    max_sector: Optional[Decimal]
    sell_margin: Decimal
    primary_dimension: str
    cash_buffer_eur: Decimal
    zerodha_buckets: tuple[str, ...]
    theses: dict[str, str]
    watchlist: list[dict]
    changes: list[dict]
    trading212_buckets: Optional[tuple[str, ...]] = None  # None = every targeted bucket


def _plain(value):
    """JSON-safe copy of YAML data: dates become ISO strings and every mapping key becomes a string."""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(_plain(k)): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _bucket_error(dimension: str, bucket) -> Optional[str]:
    if dimension == "asset_class":
        ok = bucket in tags.ASSET_CLASSES
    elif dimension == "region":
        ok = bucket in tags.REGIONS
    elif dimension == "exposure_currency":
        ok = isinstance(bucket, str) and bool(tags.CURRENCY_RE.match(bucket))
    else:
        ok = bucket in tags.SECTORS
    return None if ok else f"bucket {bucket!r} is not in the {dimension} vocabulary"


def _number(value, label: str) -> Decimal:
    """A non-negative number, or ValueError naming the label."""
    try:
        number = to_decimal(value)
    except NotANumber:
        raise ValueError(f"{label} {value!r} is not a number") from None
    if number < 0:
        raise ValueError(f"{label} {value!r} is negative")
    return number


def _parse_dimension(dimension: str, buckets) -> dict[str, Target]:
    """Percent -> ratios for one dimension; raises ValueError with the reason to drop it."""
    if not isinstance(buckets, dict) or not buckets:
        raise ValueError("expected a mapping of bucket: {weight, band}")
    result, total = {}, Decimal(0)
    for bucket, spec in buckets.items():
        error = _bucket_error(dimension, bucket)
        if error:
            raise ValueError(error)
        if not isinstance(spec, dict) or "weight" not in spec:
            raise ValueError(f"{bucket}: expected {{weight: <percent>, band: <percent>}}")
        weight = _number(spec["weight"], f"{bucket} weight")
        band = _number(spec["band"], f"{bucket} band") if "band" in spec else DEFAULT_BAND
        total += weight
        result[bucket] = Target(weight / HUNDRED, band / HUNDRED)
    if total != HUNDRED:
        raise ValueError(f"weights add up to {total}, not 100 (the file uses percent: 30 means 30%)")
    return result


def _limit(limits: dict, key: str, problems: list[str], name: str) -> Optional[Decimal]:
    if limits.get(key) is None:
        return None
    try:
        value = _number(limits[key], key)
        if value == 0 or value > HUNDRED:
            raise ValueError(f"{key} {limits[key]!r} must be above 0 and at most 100 (percent)")
    except ValueError as exc:
        problems.append(f"{name} limits: {exc}; no limit applied")
        return None
    return value / HUNDRED


def document_primary(document: dict) -> str:
    new_money = document.get("new_money")
    primary = new_money.get("primary_dimension", "region") if isinstance(new_money, dict) else "region"
    return primary if isinstance(primary, str) else "region"


def load_strategy(path: Path = DEFAULT_PATH) -> tuple[Optional[Strategy], list[str]]:
    """Returns (strategy, problems). A missing file is (None, []); a broken one is (None, [why])."""
    if not path.is_file():
        return None, []
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        return None, [f"{path.name} is not valid YAML: {exc}"]
    except (OSError, UnicodeDecodeError) as exc:
        return None, [f"{path.name} cannot be read as UTF-8 text: {exc}"]
    if not isinstance(document, dict):
        return None, [f"{path.name}: expected a mapping at the top level"]

    name, problems = path.name, []
    unknown = sorted(str(k) for k in set(document) - set(TOP_LEVEL))
    if unknown:
        problems.append(f"{name}: unknown keys {', '.join(unknown)} (known: {', '.join(TOP_LEVEL)})")

    def section(key: str, kind: type):
        value = document.get(key)
        if value is None:
            return kind()
        if not isinstance(value, kind):
            problems.append(f"{name} {key}: expected a {'mapping' if kind is dict else 'list'}; ignored")
            return kind()
        return value

    profile = {str(k): str(v) for k, v in _plain(section("profile", dict)).items() if v is not None}

    targets = {}
    raw_targets = section("targets", dict)
    for dimension, buckets in raw_targets.items():
        if dimension not in TARGET_DIMENSIONS:
            problems.append(f"{name} targets: unknown dimension {dimension!r} (known: {', '.join(TARGET_DIMENSIONS)})")
            continue
        try:
            targets[dimension] = _parse_dimension(dimension, buckets)
        except ValueError as exc:
            problems.append(f"{name} targets {dimension}: {exc}; this dimension is ignored")

    if not raw_targets:
        problems.append(f"{name}: no targets defined: add targets for {document_primary(document)}")

    limits = section("limits", dict)
    max_company = _limit(limits, "max_company", problems, name)
    max_sector = _limit(limits, "max_sector", problems, name)
    sell_margin = DEFAULT_SELL_MARGIN
    if limits.get("sell_margin") is not None:
        try:
            sell_margin = to_decimal(limits["sell_margin"])
            if sell_margin < 1:
                raise ValueError("below 1")
        except (NotANumber, ValueError):
            sell_margin = DEFAULT_SELL_MARGIN
            problems.append(f"{name} limits: sell_margin {limits['sell_margin']!r} must be a number of at least 1; using {DEFAULT_SELL_MARGIN}")

    new_money = section("new_money", dict)
    primary = new_money.get("primary_dimension", "region")
    if not isinstance(primary, str):
        problems.append(f"{name} new_money: primary_dimension {primary!r} must be a dimension name; using region")
        primary = "region"
    if targets and primary not in targets:
        problems.append(f"{name} new_money: primary_dimension {primary!r} has no valid targets, so new money gets no guidance")
    cash_buffer = Decimal(0)
    if new_money.get("cash_buffer_eur") is not None:
        try:
            cash_buffer = _number(new_money["cash_buffer_eur"], "cash_buffer_eur")
        except ValueError as exc:
            problems.append(f"{name} new_money: {exc}; using 0")
    buckets = new_money.get("zerodha_buckets", ["india"])
    if not isinstance(buckets, list):
        problems.append(f"{name} new_money: zerodha_buckets must be a list; ignored")
        buckets = []
    t212_buckets = new_money.get("trading212_buckets")
    if t212_buckets is not None and not isinstance(t212_buckets, list):
        problems.append(f"{name} new_money: trading212_buckets must be a list; ignored")
        t212_buckets = None

    theses = {}
    for isin, text in section("theses", dict).items():
        if not isinstance(isin, str) or not tags.ISIN_RE.match(isin):
            problems.append(f"{name} theses {isin}: key is not a valid ISIN")
        else:
            theses[isin] = "" if text is None else str(text)

    lists = {}
    for key in ("watchlist", "changes"):
        items = section(key, list)
        lists[key] = [_plain(i) for i in items if isinstance(i, dict)]
        if len(lists[key]) != len(items):
            problems.append(f"{name} {key}: entries must be mappings; others skipped")

    return Strategy(
        profile, targets, max_company, max_sector, sell_margin, str(primary), cash_buffer,
        tuple(str(b) for b in buckets), theses, lists["watchlist"], lists["changes"],
        None if t212_buckets is None else tuple(str(b) for b in t212_buckets),
    ), problems


CENT = Decimal("0.01")


def _eur_str(value: Decimal) -> str:
    """EUR amounts to cents, half up, like the rest of the report."""
    return to_str(value.quantize(CENT, rounding=ROUND_HALF_UP))


RATIO_STEP = Decimal("0.000001")  # same precision as report._ratio


@dataclass(frozen=True)
class Inputs:
    buckets: dict[str, dict[str, Decimal]]  # dimension -> bucket -> EUR, base only
    base_eur: Decimal
    sectors: dict[str, Decimal]  # sector -> EUR with look-through, placeholders included
    companies: dict[str, tuple[str, Decimal]]  # ISIN (or symbol) or company group name -> (name, EUR); no funds
    excluded: list[dict]
    t212_cash_eur: Optional[Decimal]
    cash_data_as_of: Optional[str]
    cash_refreshed: Optional[bool]
    inr_per_eur: Optional[Decimal]
    held: dict[str, str]  # ISIN -> name


def _ratio_str(value: Decimal) -> str:
    """A ratio at the same precision as report weights (6 places)."""
    return to_str(value.quantize(RATIO_STEP))


def drift(targets: dict[str, Target], values: dict[str, Decimal], base: Decimal) -> list[dict]:
    """Weight vs target per bucket, most underweight first. Bands are inclusive. No base -> []."""
    if not base:
        return []
    rows = []
    for key in sorted(set(targets) | set(values)):
        eur = values.get(key, Decimal(0))
        weight = eur / base
        target = targets.get(key)
        if target is None:
            rows.append({"key": key, "eur_value": _eur_str(eur), "weight": _ratio_str(weight), "target": None,
                         "band": None, "gap": None, "gap_eur": None, "status": "untargeted", "_sort": None})
            continue
        gap = weight - target.weight
        if weight < target.weight - target.band:
            status = "under"
        elif weight > target.weight + target.band:
            status = "over"
        else:
            status = "ok"
        rows.append({"key": key, "eur_value": _eur_str(eur), "weight": _ratio_str(weight),
                     "target": _ratio_str(target.weight), "band": _ratio_str(target.band),
                     "gap": _ratio_str(gap), "gap_eur": _eur_str(eur - target.weight * base),
                     "status": status, "_sort": gap})
    # Untargeted rows have no gap: they go last.
    rows.sort(key=lambda r: (r["_sort"] is None, r["_sort"] if r["_sort"] is not None else 0))
    for row in rows:
        del row["_sort"]
    return rows


def sector_drift(targets: dict[str, Target], sectors: dict[str, Decimal]) -> dict:
    """Drift over the known GICS sectors only; placeholders are reported as unknown_weight."""
    known = {k: v for k, v in sectors.items() if k in tags.SECTORS}
    total = sum(sectors.values(), Decimal(0))
    unknown = total - sum(known.values(), Decimal(0))
    return {
        "rows": drift(targets, known, sum(known.values(), Decimal(0))),
        "unknown_weight": _ratio_str(unknown / total) if total else None,
    }


def breaches(strategy: Strategy, inputs: Inputs) -> list[dict]:
    """Companies/sectors above their limit. Over the limit: stop adding; over limit x margin: sell flag."""
    base = inputs.base_eur
    if not base:
        return []
    found = []

    def check(kind: str, key: str, name: str, eur: Decimal, limit: Optional[Decimal]) -> None:
        if limit is None:
            return
        weight = eur / base
        if weight <= limit:
            return
        action = "sell_flag" if weight > limit * strategy.sell_margin else "stop_adding"
        found.append({"kind": kind, "key": key, "name": name, "weight": _ratio_str(weight),
                      "limit": _ratio_str(limit), "excess_eur": _eur_str(eur - limit * base),
                      "action": action, "_weight": weight})

    for key, (name, eur) in inputs.companies.items():
        check("company", key, name, eur, strategy.max_company)
    for key, eur in inputs.sectors.items():
        if key in tags.SECTORS:
            check("sector", key, key, eur, strategy.max_sector)
    found.sort(key=lambda b: b["_weight"], reverse=True)
    for item in found:
        del item["_weight"]
    return found


def split_new_money(amount: Decimal, targets: dict[str, Target], values: dict[str, Decimal],
                    base: Decimal, eligible: Iterable[str]) -> Optional[dict[str, Decimal]]:
    """Split `amount` over eligible buckets that have a target, filling the biggest gaps first.

    `base` is the whole base (untargeted buckets included). Returns unrounded EUR per bucket, or
    None if no eligible bucket has a target above 0. Buckets without a target never get money.
    """
    chosen = [k for k in dict.fromkeys(eligible) if k in targets and targets[k].weight > 0]
    if not chosen:
        return None
    after = base + amount
    deficit = {k: max(Decimal(0), targets[k].weight * after - values.get(k, Decimal(0))) for k in chosen}
    total_deficit = sum(deficit.values(), Decimal(0))
    total_weight = sum((targets[k].weight for k in chosen), Decimal(0))
    if total_deficit == 0:
        return {k: amount * targets[k].weight / total_weight for k in chosen}
    if total_deficit >= amount:
        return {k: amount * deficit[k] / total_deficit for k in chosen}
    rest = amount - total_deficit
    return {k: deficit[k] + rest * targets[k].weight / total_weight for k in chosen}


REVIEW_KINDS = ("monthly", "quarterly")
QUARTERLY_DUE_DAYS = 95


def journal_status(journal_dir: Path, today: date) -> dict:
    """Read-only summary of the decision journal; unreadable files are reported, not guessed."""
    problems: list[str] = []
    reviews: list[tuple[date, str, str, list]] = []  # (date, kind, file name, suggestions)
    files = sorted(journal_dir.glob("*.json")) if journal_dir.is_dir() else []
    for path in files:
        if not path.is_file():
            continue
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems.append(f"{path.name}: cannot be read as JSON ({exc}); skipped")
            continue
        if not isinstance(document, dict) or "date" not in document or "kind" not in document:
            problems.append(f"{path.name}: needs a date and a kind; skipped")
            continue
        if document["kind"] not in REVIEW_KINDS:
            problems.append(f"{path.name}: kind {document['kind']!r} must be monthly or quarterly; skipped")
            continue
        try:
            review_date = date.fromisoformat(document["date"])
        except (TypeError, ValueError):
            problems.append(f"{path.name}: date {document['date']!r} is not an ISO date; skipped")
            continue
        suggestions = document.get("suggestions") or []
        if not isinstance(suggestions, list):
            problems.append(f"{path.name}: suggestions must be a list; ignored")
            suggestions = []
        reviews.append((review_date, document["kind"], path.name, suggestions))

    open_suggestions = []
    for review_date, _kind, name, suggestions in reviews:
        for suggestion in suggestions:
            if not isinstance(suggestion, dict):
                problems.append(f"{name}: a suggestion is not a mapping; skipped")
            elif suggestion.get("status") == "open":
                open_suggestions.append({**suggestion, "review_date": review_date.isoformat(), "review_file": name})

    last = reviews[-1] if reviews else None
    quarterlies = [r[0] for r in reviews if r[1] == "quarterly"]
    last_quarterly = max(quarterlies) if quarterlies else None
    days = (today - last_quarterly).days if last_quarterly else None
    return {
        "reviews": len(reviews),
        "last_review": {"date": last[0].isoformat(), "kind": last[1]} if last else None,
        "last_quarterly": last_quarterly.isoformat() if last_quarterly else None,
        "days_since_quarterly": days,
        "quarterly_due": days is None or days > QUARTERLY_DUE_DAYS,
        "open_suggestions": open_suggestions,
        "problems": problems,
    }


def _primary_values(strategy: Strategy, inputs: Inputs) -> tuple[Optional[dict[str, Decimal]], Decimal]:
    """Values and base of the new-money dimension, or (None, 0) if it has no targets."""
    if strategy.primary_dimension not in strategy.targets:
        return None, Decimal(0)
    if strategy.primary_dimension == "sector":
        known = {k: v for k, v in inputs.sectors.items() if k in tags.SECTORS}
        return known, sum(known.values(), Decimal(0))
    return dict(inputs.buckets.get(strategy.primary_dimension, {})), inputs.base_eur


def _split_rows(parts: dict[str, Decimal], unit: str) -> list[dict]:
    return [{"key": k, unit: to_str(parts[k])} for k in sorted(parts, key=lambda k: (-parts[k], k)) if parts[k]]


def _new_money(strategy: Strategy, inputs: Inputs, zerodha_inr: Optional[Decimal]) -> dict:
    values, base = _primary_values(strategy, inputs)
    dimension = strategy.primary_dimension
    targets = strategy.targets.get(dimension, {})
    trading212: dict
    t212_split: dict[str, Decimal] = {}
    if inputs.t212_cash_eur is None:
        trading212 = {"reason": "no Trading 212 account in this snapshot"}
    elif values is None:
        trading212 = {"reason": f"primary dimension {dimension!r} has no valid targets"}
    elif not base:
        trading212 = {"reason": "no valued, classified holdings to measure against"}
    else:
        available = inputs.t212_cash_eur - strategy.cash_buffer_eur
        if available <= 0:
            trading212 = {"reason": "Trading 212 cash does not exceed the cash buffer; nothing available"}
        else:
            eligible = targets.keys() if strategy.trading212_buckets is None else strategy.trading212_buckets
            raw = split_new_money(available, targets, values, base, eligible)
            if raw is None:
                trading212 = {"reason": "no Trading 212 bucket has a target above 0"}
            else:
                t212_split = round_to_total(raw, available.quantize(CENT))
                trading212 = {
                    "cash_eur": to_str(inputs.t212_cash_eur), "buffer_eur": to_str(strategy.cash_buffer_eur),
                    "available_eur": to_str(available.quantize(CENT)),
                    "cash_data_as_of": inputs.cash_data_as_of, "cash_refreshed": inputs.cash_refreshed,
                    "dimension": dimension, "split": _split_rows(t212_split, "eur"),
                }
    zerodha = None
    if zerodha_inr is not None:
        amount_inr = zerodha_inr.quantize(CENT)
        if values is None:
            zerodha = {"reason": f"primary dimension {dimension!r} has no valid targets"}
        elif not base:
            zerodha = {"reason": "no valued, classified holdings to measure against"}
        elif not inputs.inr_per_eur:
            zerodha = {"reason": "no INR exchange rate in this snapshot"}
        elif amount_inr <= 0:
            zerodha = {"reason": "the amount must be above 0"}
        else:
            after = dict(values)
            for key, eur in t212_split.items():
                after[key] = after.get(key, Decimal(0)) + eur
            raw = split_new_money(amount_inr / inputs.inr_per_eur, targets, after,
                                  base + sum(t212_split.values(), Decimal(0)), strategy.zerodha_buckets)
            if raw is None:
                zerodha = {"reason": "no Zerodha bucket has a target above 0"}
            else:
                total_eur = sum(raw.values(), Decimal(0))
                inr = round_to_total({k: v / total_eur * amount_inr for k, v in raw.items()}, amount_inr, CENT)
                zerodha = {"amount_inr": to_str(amount_inr), "dimension": dimension, "split": _split_rows(inr, "inr")}
    return {"trading212": trading212, "zerodha": zerodha}


def evaluate(strategy: Optional[Strategy], problems: list[str], inputs: Inputs, journal: dict,
             zerodha_new_money_inr: Optional[Decimal] = None) -> Optional[dict]:
    """The report's strategy section. None when there is no strategy file and nothing to report."""
    if strategy is None and not problems:
        return None
    excluded = [{**e} for e in inputs.excluded]
    if strategy is None:
        return {"problems": list(problems), "profile": {}, "base_eur": to_str(inputs.base_eur), "drift": None,
                "drift_reason": "the strategy file could not be used", "breaches": [], "new_money": None,
                "excluded": excluded, "theses": [], "watchlist": [], "changes": [], "journal": journal}
    drifts, reason = None, None
    if inputs.base_eur:
        drifts = {}
        for dimension, targets in strategy.targets.items():
            drifts[dimension] = (sector_drift(targets, inputs.sectors) if dimension == "sector"
                                 else drift(targets, inputs.buckets.get(dimension, {}), inputs.base_eur))
    else:
        reason = "no valued, classified holdings to measure against"
    return {
        "problems": list(problems),
        "profile": strategy.profile,
        "base_eur": to_str(inputs.base_eur),
        "drift": drifts,
        "drift_reason": reason,
        "breaches": breaches(strategy, inputs),
        "new_money": _new_money(strategy, inputs, zerodha_new_money_inr),
        "excluded": excluded,
        "theses": [{"isin": isin, "name": inputs.held.get(isin), "held": isin in inputs.held, "thesis": text}
                   for isin, text in strategy.theses.items()],
        "watchlist": strategy.watchlist,
        "changes": strategy.changes,
        "journal": journal,
    }
