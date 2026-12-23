"""Hand-kept instrument tags from config/instruments.yaml (private, gitignored).

Tags are descriptive only (what a holding *is*), never targets or advice.
Unknown values are reported, not guessed; a holding without tags is
"unclassified".
"""

import os
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Optional

import yaml

from portfolyzer.config import REPO_ROOT

# Override with PORTFOLYZER_TAGS (tests point it at a temp file so they never read the real one).
DEFAULT_PATH = Path(os.environ.get("PORTFOLYZER_TAGS", REPO_ROOT / "config" / "instruments.yaml"))

ASSET_CLASSES = {"equity", "gold", "silver", "bond", "cash"}
REGIONS = {"india", "us", "europe", "taiwan", "global"}
DIMENSIONS = ("asset_class", "region", "exposure_currency")
OPTIONAL = ("name", "sector", "lookthrough", "fund", "ter")
MAX_TER = Decimal(3)  # percent a year
# GICS sectors: the same names issuers use in their holdings files.
SECTORS = {
    "Communication Services", "Consumer Discretionary", "Consumer Staples", "Energy", "Financials",
    "Health Care", "Industrials", "Information Technology", "Materials", "Real Estate", "Utilities",
}
ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
LOOKTHROUGH_KEYS = {"issuer", "url", "file_isin", "label"}


@dataclass(frozen=True)
class Tags:
    asset_class: str
    region: str
    exposure_currency: str
    name: Optional[str] = None
    sector: Optional[str] = None  # GICS sector, for direct stocks
    lookthrough: Optional[dict] = None  # {"issuer": "ssga", "url": "https://www.ssga.com/..."} for ETFs
    fund: bool = False  # an ETF/fund: split by look-through when a source exists, else one block
    ter: Optional[Decimal] = None  # yearly fund fee in percent (0.07 = 0.07% a year)


def etf_sources(path: Optional[Path] = None) -> dict[str, dict]:
    """ISIN -> {"issuer", "url", optional "file_isin", "label"} for every tagged ETF with an automatic look-through source."""
    tags, _ = load_tags(path or DEFAULT_PATH)
    return {isin: tag.lookthrough for isin, tag in tags.items() if tag.lookthrough}


def load_tags(path: Path = DEFAULT_PATH) -> tuple[dict[str, Tags], list[str]]:
    """Returns (tags by ISIN, problems). Invalid entries are skipped and reported."""
    if not path.is_file():
        return {}, [f"{path.name} not found: every holding is unclassified (see config/instruments.example.yaml)"]
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        return {}, [f"{path.name} is not valid YAML: {exc}"]
    entries = document.get("instruments") if isinstance(document, dict) else None
    if not isinstance(entries, dict):
        return {}, [f"{path.name}: expected a top-level 'instruments:' mapping"]

    tags, problems = {}, []
    for isin, entry in entries.items():
        where = f"{path.name} {isin}"
        if not isinstance(isin, str) or not ISIN_RE.match(isin):
            problems.append(f"{where}: key is not a valid ISIN")
            continue
        if not isinstance(entry, dict):
            problems.append(f"{where}: expected a mapping")
            continue
        missing = [d for d in DIMENSIONS if not entry.get(d)]
        unknown = sorted(set(entry) - set(DIMENSIONS) - set(OPTIONAL))
        errors = []
        if missing:
            errors.append(f"missing {', '.join(missing)}")
        if unknown:
            errors.append(f"unknown keys {', '.join(unknown)}")
        if entry.get("asset_class") and entry["asset_class"] not in ASSET_CLASSES:
            errors.append(f"asset_class {entry['asset_class']!r} not one of {sorted(ASSET_CLASSES)}")
        if entry.get("region") and entry["region"] not in REGIONS:
            errors.append(f"region {entry['region']!r} not one of {sorted(REGIONS)}")
        if entry.get("exposure_currency") and not CURRENCY_RE.match(str(entry["exposure_currency"])):
            errors.append(f"exposure_currency {entry['exposure_currency']!r} is not an ISO 4217 code")
        if "fund" in entry and not isinstance(entry["fund"], bool):
            errors.append("fund must be true or false")
        ter = _ter(entry["ter"]) if entry.get("ter") is not None else None  # an empty `ter:` is a fee not set
        if entry.get("ter") is not None and ter is None:
            errors.append("ter must be a number from 0 to 3 (percent a year)")
        if entry.get("sector") is not None and entry["sector"] not in SECTORS:
            errors.append(f"sector {entry['sector']!r} is not a GICS sector ({', '.join(sorted(SECTORS))})")
        lookthrough = entry.get("lookthrough")
        if lookthrough is not None:
            from portfolyzer.etf import ISSUERS

            if not isinstance(lookthrough, dict) or lookthrough.get("issuer") not in ISSUERS:
                errors.append(f"lookthrough.issuer must be one of {sorted(ISSUERS)}")
            else:
                if not str(lookthrough.get("url", "")).startswith(ISSUERS[lookthrough["issuer"]]):
                    errors.append(f"lookthrough.url must start with {ISSUERS[lookthrough['issuer']]}")
                extra = sorted(set(lookthrough) - LOOKTHROUGH_KEYS)
                if extra:
                    errors.append(f"lookthrough has unknown keys {', '.join(map(str, extra))}")
                file_isin = lookthrough.get("file_isin")
                if file_isin is not None and not (isinstance(file_isin, str) and ISIN_RE.match(file_isin)):
                    errors.append("lookthrough.file_isin is not a valid ISIN")
                label = lookthrough.get("label")
                if label is not None and not (isinstance(label, str) and label.strip()):
                    errors.append("lookthrough.label must be a non-empty string")
        if errors:
            problems.append(f"{where}: {'; '.join(errors)}")
            continue
        tags[isin] = Tags(
            entry["asset_class"], entry["region"], entry["exposure_currency"], entry.get("name"),
            entry.get("sector"), lookthrough, bool(entry.get("fund")) or lookthrough is not None, ter,
        )
    return tags, problems


def _ter(value) -> Optional[Decimal]:
    """The fee as a Decimal, or None when it is not a number from 0 to MAX_TER (booleans, NaN and infinity are not)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    ter = Decimal(str(value))
    return ter if ter.is_finite() and 0 <= ter <= MAX_TER else None


def load_company_groups(path: Path = DEFAULT_PATH) -> tuple[dict[str, str], list[str]]:
    """Returns (ISIN -> company group name, problems) from the optional top-level 'companies:' mapping.

    A missing file or section gives ({}, []); a missing file is already reported by load_tags.
    """
    if not path.is_file():
        return {}, []
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return {}, []  # load_tags reports invalid YAML
    section = document.get("companies") if isinstance(document, dict) else None
    if section is None:
        return {}, []
    if not isinstance(section, dict):
        return {}, [f"{path.name}: 'companies:' must be a mapping of group name to a list of ISINs"]

    groups, problems = {}, []
    for name, isins in section.items():
        where = f"{path.name} companies {name}"
        if not isinstance(name, str) or not name.strip():
            problems.append(f"{path.name} companies: group name {name!r} is not a non-empty string")
            continue
        if not isinstance(isins, list) or not isins:
            problems.append(f"{where}: expected a non-empty list of ISINs")
            continue
        # All members must be valid, or the whole group is skipped: a half-applied group would
        # silently merge some companies.
        errors = []
        for isin in isins:
            if not isinstance(isin, str) or not ISIN_RE.match(isin):
                errors.append(f"{isin!r} is not a valid ISIN")
            elif isin in groups:
                errors.append(f"{isin} is in more than one company group (already in {groups[isin]!r})")
        if errors:
            problems.append(f"{where}: {'; '.join(errors)}; group skipped")
            continue
        for isin in isins:
            groups[isin] = name
    return groups, problems
