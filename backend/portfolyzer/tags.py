"""Hand-kept instrument tags from config/instruments.yaml (private, gitignored).

Tags are descriptive only (what a holding *is*), never targets or advice.
Unknown values are reported, not guessed; a holding without tags is
"unclassified".
"""

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import yaml

from portfolyzer.config import REPO_ROOT

# Override with PORTFOLYZER_TAGS (tests point it at a temp file so they never read the real one).
DEFAULT_PATH = Path(os.environ.get("PORTFOLYZER_TAGS", REPO_ROOT / "config" / "instruments.yaml"))

ASSET_CLASSES = {"equity", "gold", "silver", "bond", "cash"}
REGIONS = {"india", "us", "europe", "taiwan", "global"}
DIMENSIONS = ("asset_class", "region", "exposure_currency")
OPTIONAL = ("name", "sector", "lookthrough", "fund")
# GICS sectors: the same names issuers use in their holdings files.
SECTORS = {
    "Communication Services", "Consumer Discretionary", "Consumer Staples", "Energy", "Financials",
    "Health Care", "Industrials", "Information Technology", "Materials", "Real Estate", "Utilities",
}
ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


@dataclass(frozen=True)
class Tags:
    asset_class: str
    region: str
    exposure_currency: str
    name: Optional[str] = None
    sector: Optional[str] = None  # GICS sector, for direct stocks
    lookthrough: Optional[dict] = None  # {"issuer": "ssga", "url": "https://www.ssga.com/..."} for ETFs
    fund: bool = False  # an ETF/fund: split by look-through when a source exists, else one block


def etf_sources(path: Optional[Path] = None) -> dict[str, dict]:
    """ISIN -> {"issuer", "url"} for every tagged ETF with an automatic look-through source."""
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
        if entry.get("sector") is not None and entry["sector"] not in SECTORS:
            errors.append(f"sector {entry['sector']!r} is not a GICS sector ({', '.join(sorted(SECTORS))})")
        lookthrough = entry.get("lookthrough")
        if lookthrough is not None:
            from portfolyzer.etf import ISSUERS

            if not isinstance(lookthrough, dict) or lookthrough.get("issuer") not in ISSUERS:
                errors.append(f"lookthrough.issuer must be one of {sorted(ISSUERS)}")
            elif not str(lookthrough.get("url", "")).startswith(ISSUERS[lookthrough["issuer"]]):
                errors.append(f"lookthrough.url must start with {ISSUERS[lookthrough['issuer']]}")
        if errors:
            problems.append(f"{where}: {'; '.join(errors)}")
            continue
        tags[isin] = Tags(
            entry["asset_class"], entry["region"], entry["exposure_currency"], entry.get("name"),
            entry.get("sector"), lookthrough, bool(entry.get("fund")) or lookthrough is not None,
        )
    return tags, problems
