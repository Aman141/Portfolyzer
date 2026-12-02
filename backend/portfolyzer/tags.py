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
ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


@dataclass(frozen=True)
class Tags:
    asset_class: str
    region: str
    exposure_currency: str
    name: Optional[str] = None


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
        unknown = sorted(set(entry) - set(DIMENSIONS) - {"name"})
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
        if errors:
            problems.append(f"{where}: {'; '.join(errors)}")
            continue
        tags[isin] = Tags(entry["asset_class"], entry["region"], entry["exposure_currency"], entry.get("name"))
    return tags, problems
