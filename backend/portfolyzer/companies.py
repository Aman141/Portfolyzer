"""Companies and ETF overlap: pure, descriptive, no DB and no I/O.

Merges directly held equities and the constituents of looked-through ETFs into one row per
company, and measures how much the held ETFs (and the direct holdings) hold in common.
Rules: docs/superpowers/specs/2026-12-16-companies-and-overlap-design.md (5.2-5.4).
Weights in Side/Pair are fractions (0.4 = 40%); Constituent weights are percent.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from portfolyzer.etf import Constituent

GICS_ISSUERS = {"ssga"}  # sector precedence: tag > GICS issuer > mapped proxy > None
NO_SECTOR = "No sector"
DIRECT = "direct"
HUNDRED = Decimal(100)
ZERO = Decimal(0)


@dataclass(frozen=True)
class Direct:
    isin: str  # ISIN, or listing symbol when the broker gave none
    name: str
    sector: str | None  # the owner's tag
    eur: Decimal
    classified: bool  # has tags -> counts for the strategy
    country: str | None = None  # from the region tag, when it is one country


@dataclass(frozen=True)
class Split:
    isin: str
    name: str
    eur: Decimal
    issuer: str
    file_isin: str
    classified: bool
    constituents: tuple[Constituent, ...]  # weights in percent


@dataclass(frozen=True)
class Row:
    key: str
    name: str
    isins: tuple[str, ...]
    sector: str | None
    direct: Decimal
    via: dict[str, Decimal]  # ETF ISIN -> EUR

    @property
    def total(self) -> Decimal:
        return self.direct + sum(self.via.values(), ZERO)


@dataclass(frozen=True)
class Side:
    key: str  # "direct" or the ETF's ISIN
    name: str
    weights: dict[str, Decimal]  # company key -> fraction
    sectors: dict[str, Decimal]  # sector (or "No sector") -> fraction


@dataclass(frozen=True)
class Pair:
    a: str
    b: str
    overlap: Decimal
    shared: int
    a_also: Decimal
    b_also: Decimal
    sector_diff: dict[str, Decimal]  # a minus b, every sector in either side
    top_shared: tuple[tuple[str, str, Decimal, Decimal], ...]  # (key, name, weight a, weight b)
    same_file: bool


@dataclass(frozen=True)
class View:
    rows: list[Row]
    sides: list[Side]
    pairs: list[Pair]
    multi_way_eur: Decimal
    strategy_companies: dict[str, tuple[str, Decimal]]
    sector_eur: dict[str | None, Decimal]
    strategy_sector_eur: dict[str | None, Decimal]
    etf_other_eur: Decimal
    strategy_etf_other_eur: Decimal
    country_eur: dict[str | None, Decimal] = field(default_factory=dict)  # raw country names, None = unknown


def _add(d: dict, k, v: Decimal) -> None:
    d[k] = d.get(k, ZERO) + v


def build(direct: list[Direct], splits: list[Split], groups: dict[str, str]) -> View:
    def key_of(isin: str) -> str:
        return groups.get(isin, isin)

    names: dict[str, str] = {}  # key -> first name seen (direct names first)
    tags: dict[str, str] = {}
    gics: dict[str, str] = {}
    mapped: dict[str, str] = {}
    isins: dict[str, dict[str, None]] = {}
    direct_eur: dict[str, Decimal] = {}
    via: dict[str, dict[str, Decimal]] = {}
    present: dict[str, set[str]] = {}  # key -> side keys holding it
    strategy: dict[str, Decimal] = {}
    direct_side: dict[str, Decimal] = {}  # classified only: an untagged holding may be an ETF
    country_eur: dict[str | None, Decimal] = {}

    for d in direct:
        k = key_of(d.isin)
        isins.setdefault(k, {})[d.isin] = None
        names.setdefault(k, d.name)
        if d.sector is not None:
            tags.setdefault(k, d.sector)
        _add(direct_eur, k, d.eur)
        _add(country_eur, d.country, d.eur)
        if d.eur > 0:
            present.setdefault(k, set()).add(DIRECT)
        if d.classified:
            _add(strategy, k, d.eur)
            _add(direct_side, k, d.eur)
    etf_weights: dict[str, dict[str, Decimal]] = {}
    etf_other = ZERO
    strategy_etf_other = ZERO
    for s in splits:
        w: dict[str, Decimal] = {}
        assigned = ZERO
        held = [c for c in s.constituents if c.weight > 0]  # a line with no weight is not held
        # Issuer files may add up to slightly more than 100% (rounded line weights; the parser
        # accepts up to etf.WEIGHT_RANGE). Scale such files down to 100% so no remainder is negative.
        total_weight = sum((c.weight for c in held), ZERO)
        scale = HUNDRED / total_weight if total_weight > HUNDRED else Decimal(1)
        for c in held:
            k = key_of(c.isin)
            isins.setdefault(k, {})[c.isin] = None
            names.setdefault(k, c.name)
            if c.sector is not None:
                (gics if s.issuer in GICS_ISSUERS else mapped).setdefault(k, c.sector)
            weight = c.weight * scale
            eur = s.eur * weight / HUNDRED
            _add(via.setdefault(k, {}), s.isin, eur)
            present.setdefault(k, set()).add(s.isin)
            _add(w, k, weight / HUNDRED)
            _add(country_eur, c.country, eur)
            assigned += eur
            if s.classified:
                _add(strategy, k, eur)
        etf_weights[s.isin] = w
        remainder = max(s.eur - assigned, ZERO)  # never negative, even with Decimal division residue
        etf_other += remainder
        if s.classified:
            strategy_etf_other += remainder

    group_names = set(groups.values())
    rows: list[Row] = []
    sector_of: dict[str, str | None] = {}
    for k in isins:
        sec = tags.get(k) or gics.get(k) or mapped.get(k)
        sector_of[k] = sec
        rows.append(Row(k, k if k in group_names else names[k], tuple(isins[k]), sec,
                        direct_eur.get(k, ZERO), via.get(k, {})))
    rows.sort(key=lambda r: (-r.total, r.name))

    sector_eur: dict[str | None, Decimal] = {}
    for r in rows:
        _add(sector_eur, r.sector, r.total)
    strategy_sector_eur: dict[str | None, Decimal] = {}
    for k, eur in strategy.items():
        _add(strategy_sector_eur, sector_of[k], eur)
    strategy_companies = {k: (k if k in group_names else names[k], eur)
                          for k, eur in strategy.items()}
    multi = sum((r.total for r in rows if len(present.get(r.key, ())) >= 2), ZERO)

    def side_sectors(weights: dict[str, Decimal]) -> dict[str, Decimal]:
        out: dict[str, Decimal] = {}
        for k, w in weights.items():
            _add(out, sector_of[k] or NO_SECTOR, w)
        return out

    sides: list[Side] = []
    direct_total = sum(direct_side.values(), ZERO)
    if direct_total != 0:
        dw = {k: e / direct_total for k, e in direct_side.items() if e != 0}
        sides.append(Side(DIRECT, "Your direct shares", dw, side_sectors(dw)))
    file_of: dict[str, str] = {}
    for s in splits:
        sides.append(Side(s.isin, s.name, etf_weights[s.isin], side_sectors(etf_weights[s.isin])))
        file_of[s.isin] = s.file_isin

    pairs: list[Pair] = []
    for i, a in enumerate(sides):
        for b in sides[i + 1:]:
            both = [k for k in a.weights if k in b.weights]
            mins = {k: min(a.weights[k], b.weights[k]) for k in both}
            top = sorted(both, key=lambda k: (-mins[k], names[k]))[:10]
            secs = set(a.sectors) | set(b.sectors)
            pairs.append(Pair(
                a.key, b.key, sum(mins.values(), ZERO), len(both),
                sum((a.weights[k] for k in both), ZERO), sum((b.weights[k] for k in both), ZERO),
                {x: a.sectors.get(x, ZERO) - b.sectors.get(x, ZERO) for x in secs},
                tuple((k, k if k in group_names else names[k], a.weights[k], b.weights[k]) for k in top),
                a.key in file_of and b.key in file_of and file_of[a.key] == file_of[b.key]))
    pairs.sort(key=lambda p: -p.overlap)

    return View(rows, sides, pairs, multi, strategy_companies, sector_eur,
                strategy_sector_eur, etf_other, strategy_etf_other, country_eur)
