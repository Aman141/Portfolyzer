"""How spread out the money is: the effective number of companies, sectors or countries.

Pure, descriptive, no DB and no I/O. The effective number is 1 / sum of squared weights: how many
equal-sized holdings would spread the money the same way. Rules:
docs/superpowers/specs/2026-12-22-diversification-design.md.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable

ZERO = Decimal(0)
ONE_DECIMAL = Decimal("0.1")

# Region tags that are one country. "europe" and "global" are not, so they are left out of countries.
REGION_COUNTRY = {"us": "United States", "india": "India", "taiwan": "Taiwan"}

# Xtrackers writes country names in German; SSGA in English. Names not listed here are kept as written.
COUNTRY_NAMES = {
    "Vereinigte Staaten von Amerika": "United States",
    "Großbritannien (UK)": "United Kingdom",
    "Großbritannien": "United Kingdom",
    "Frankreich": "France",
    "Schweiz": "Switzerland",
    "Deutschland": "Germany",
    "Schweden": "Sweden",
    "Niederlande": "Netherlands",
    "Italien": "Italy",
    "Spanien": "Spain",
    "Dänemark": "Denmark",
    "Finnland": "Finland",
    "Polen": "Poland",
    "Norwegen": "Norway",
    "Belgien": "Belgium",
    "Griechenland": "Greece",
    "Österreich": "Austria",
    "Irland": "Ireland",
    "Luxemburg": "Luxembourg",
    "Australien": "Australia",
    "Vereinigte Arabische Emirate": "United Arab Emirates",
    "Kanada": "Canada",
    "Brasilien": "Brazil",
    "Bermudas": "Bermuda",
    "Singapur": "Singapore",
    "Neuseeland": "New Zealand",
    "Jordanien": "Jordan",
    "Georgien": "Georgia",
    "Südkorea": "South Korea",
    "Indien": "India",
    "Mexiko": "Mexico",
    "Südafrika": "South Africa",
    "Tschechien": "Czech Republic",
    "Tschechische Republik": "Czech Republic",
    "Ungarn": "Hungary",
    "Türkei": "Turkey",
    "Kaimaninseln": "Cayman Islands",
    "Färöer": "Faroe Islands",
    "Island": "Iceland",
    "Russland": "Russia",
    "Saudi-Arabien": "Saudi Arabia",
    "Katar": "Qatar",
    "Kolumbien": "Colombia",
    "Indonesien": "Indonesia",
    "Malaysia": "Malaysia",
    "Thailand": "Thailand",
    "Philippinen": "Philippines",
    "Zypern": "Cyprus",
    "Curaçao": "Curacao",
    "Liberia": "Liberia",
    "Panama": "Panama",
    "Macau": "Macao",
    "Hongkong": "Hong Kong",
}


@dataclass(frozen=True)
class Measure:
    effective: Decimal | None  # 1 decimal; None when nothing is counted
    count: int
    covered: Decimal  # the amount counted
    top: tuple[tuple[str, Decimal], ...]  # (label, share of covered), biggest first


def effective_number(amounts: Iterable[Decimal]) -> Decimal | None:
    """(sum of amounts)² / sum of squared amounts, over positive amounts; None when there are none."""
    positive = [a for a in amounts if a > 0]
    if not positive:
        return None
    total = sum(positive, ZERO)
    squares = sum((a * a for a in positive), ZERO)
    return (total * total / squares).quantize(ONE_DECIMAL, rounding=ROUND_HALF_UP)


def measure(amounts: dict[str, Decimal], labels: dict[str, str] | None = None, top: int = 3) -> Measure:
    """The effective number, the count and the `top` biggest of the positive amounts (ties by label)."""
    labels = labels or {}
    items = [(labels.get(k, k), a) for k, a in amounts.items() if a > 0]
    covered = sum((a for _, a in items), ZERO)
    biggest = sorted(items, key=lambda la: (-la[1], la[0]))[:top]
    return Measure(effective_number(a for _, a in items), len(items), covered,
                   tuple((label, a / covered) for label, a in biggest))


def country_name(raw: str | None) -> str | None:
    """English name for an issuer's country; unknown names kept as written; blank is None."""
    name = (raw or "").strip()
    if not name:
        return None
    return COUNTRY_NAMES.get(name, name)
