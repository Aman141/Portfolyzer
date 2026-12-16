"""ETF look-through: what an ETF holds, from the issuer's public holdings file (plan.md M12).

Only issuers with a gate-free, direct file download are supported. Verified 2026-12-04:
- **SSGA (SPDR)**: daily XLSX, e.g. .../holdings-daily-emea-en-<ticker>-gy.xlsx, with a header block
  (Fund Name, ISIN, Holdings As Of), then one row per holding with ISIN, name, weight
  ("Percent of Fund"), GICS sector and country; cash lines are "Unassigned".
- **Xtrackers (DWS)**: XLSX export, sheet title = holdings date, header row with Name, ISIN,
  Type of Security, Industry Classification (German categories), Weighting (a fraction), plus a
  cash row. Verified 2026-12-16. Used as a *proxy*: the file of a same-index fund (physical
  replication only), checked by whoever tags it; `EtfHoldings.proxy` says the file is not the
  held fund's own.
- iShares is NOT supported: its holdings sit behind a terms dialog and are rendered by
  JavaScript; tag such ETFs `fund: true` and they are shown "not looked through".

Downloads are soft (a failure becomes a note) and validated: the file's own ISIN must match
the fund the file is expected to describe (the held ETF, or its proxy), and the weights must add up to ~100%. Files are archived under
data/raw/<date>/etf/<ISIN>.xlsx (public data).
"""

import io
import re
import urllib.error
import urllib.request
import warnings
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Callable

import openpyxl

from portfolyzer.numbers import NotANumber, to_decimal

ISSUERS = {"ssga": "https://www.ssga.com/", "xtrackers": "https://etf.dws.com/"}
ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
WEIGHT_RANGE = (Decimal("99.0"), Decimal("100.5"))  # tolerate rounding and small cash lines
EQUITY_TYPES = {"Aktien", "Equity"}  # Xtrackers "Type of Security" values that are companies
# Xtrackers' German categories -> GICS names (tags.SECTORS); "unbekannt" is a known unknown.
XTRACKERS_SECTORS: dict[str, str | None] = {
    "Technologie": "Information Technology",
    "Telekommunikation": "Communication Services",
    "Verbrauchsgüter": "Consumer Discretionary",
    "Basiskonsumgüter": "Consumer Staples",
    "Gesundheitswesen": "Health Care",
    "Finanzdienstleister": "Financials",
    "Industrieunternehmen": "Industrials",
    "Grundstoffe": "Materials",
    "Energie": "Energy",
    "Versorgungsunternehmen": "Utilities",
    "Immobilien": "Real Estate",
    "unbekannt": None,
    # Xtrackers sector funds use industry names instead of sector names.
    "Biotechnologie": "Health Care",
    "Biowissenschaften: Hilfsmittel & Dienstleistungen": "Health Care",
    "Gesundheitswesen: Ausstattung": "Health Care",
    "Gesundheitswesen: Dienstleister": "Health Care",
    "Gesundheitswesen: Einrichtungen": "Health Care",
    "Gesundheitswesen: Produkte": "Health Care",
    "Gesundheitswesen: Technologie": "Health Care",
    "Gesundheitswesen: Vertriebshändler": "Health Care",
    "Managed Health Care": "Health Care",
    "Pharmazeutika": "Health Care",
}


class EtfError(ValueError):
    pass


@dataclass(frozen=True)
class Constituent:
    isin: str
    name: str
    sector: str | None
    country: str | None
    currency: str | None
    weight: Decimal  # % of the fund


@dataclass(frozen=True)
class EtfHoldings:
    etf_isin: str  # the fund that is held
    issuer: str
    as_of: date
    constituents: list[Constituent]
    file_isin: str  # the fund the file describes; equals etf_isin for an own file
    unmapped_sectors: tuple[str, ...] = ()
    skipped_types: tuple[str, ...] = ()  # Type of Security of weighted rows not counted (cash aside)

    @property
    def proxy(self) -> bool:
        return self.file_isin != self.etf_isin

    @property
    def other_weight(self) -> Decimal:
        """Weight not assigned to a constituent (cash, rounding), in %."""
        return Decimal(100) - sum((c.weight for c in self.constituents), Decimal(0))


EtfFetcher = Callable[[str], bytes]  # url -> bytes


def fetch_etf_file(url: str, *, timeout: float = 30) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "portfolyzer"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        raise EtfError(f"HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise EtfError(type(exc).__name__) from None


def parse(issuer: str, body: bytes, held_isin: str, *, file_isin: str | None = None, url: str | None = None) -> EtfHoldings:
    expected = file_isin or held_isin
    if issuer == "ssga":
        return _parse_ssga(body, held_isin, expected)
    if issuer == "xtrackers":
        return _parse_xtrackers(body, held_isin, expected, url)
    raise EtfError(f"unsupported issuer {issuer!r}")


def _check_total(constituents_total: Decimal) -> None:
    if not (WEIGHT_RANGE[0] <= constituents_total <= WEIGHT_RANGE[1]):
        raise EtfError(f"weights add up to {constituents_total}%, expected about 100%")


def _parse_ssga(body: bytes, held_isin: str, expected_isin: str) -> EtfHoldings:
    try:
        workbook = openpyxl.load_workbook(io.BytesIO(body), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001 - any unreadable download is just "not an SSGA file"
        raise EtfError("not a readable XLSX file") from None
    rows = [r for r in workbook.worksheets[0].iter_rows(values_only=True) if any(c is not None for c in r)]

    meta = {str(r[0]).strip(): r[1] for r in rows[:10] if r and isinstance(r[0], str) and str(r[0]).endswith(":")}
    found_isin = str(meta.get("ISIN:", "")).strip()
    if found_isin != expected_isin:
        raise EtfError(f"file is for ISIN {found_isin or '?'}, expected {expected_isin}")
    try:
        as_of = datetime.strptime(str(meta.get("Holdings As Of:", "")).strip(), "%d-%b-%Y").date()
    except ValueError:
        raise EtfError("missing or unreadable 'Holdings As Of' date") from None

    header_index = next((i for i, r in enumerate(rows) if r and r[0] == "ISIN"), None)
    if header_index is None:
        raise EtfError("holdings table header not found")
    header = [str(c).strip() if c is not None else "" for c in rows[header_index]]
    needed = ["ISIN", "Security Name", "Currency", "Percent of Fund", "Trade Country Name", "Sector Classification"]
    missing = [c for c in needed if c not in header]
    if missing:
        raise EtfError(f"missing columns {missing}")
    col = {name: header.index(name) for name in needed}

    constituents = []
    for row in rows[header_index + 1 :]:
        isin = str(row[col["ISIN"]] or "").strip()
        if not ISIN_RE.match(isin):
            continue  # "Unassigned" cash lines, disclaimer text
        try:
            weight = to_decimal(row[col["Percent of Fund"]])
        except NotANumber:
            raise EtfError(f"{isin}: weight {row[col['Percent of Fund']]!r} is not a number") from None
        sector = row[col["Sector Classification"]]
        constituents.append(Constituent(
            isin=isin,
            name=str(row[col["Security Name"]] or isin).strip(),
            sector=None if sector in (None, "", "Unassigned") else str(sector).strip(),
            country=(str(row[col["Trade Country Name"]]).strip() or None) if row[col["Trade Country Name"]] else None,
            currency=(str(row[col["Currency"]]).strip() or None) if row[col["Currency"]] else None,
            weight=weight,
        ))
    if not constituents:
        raise EtfError("no holdings rows")
    _check_total(sum((c.weight for c in constituents), Decimal(0)))
    return EtfHoldings(etf_isin=held_isin, issuer="ssga", as_of=as_of, constituents=constituents, file_isin=expected_isin)


def _parse_xtrackers(body: bytes, held_isin: str, expected_isin: str, url: str | None) -> EtfHoldings:
    if not url:
        raise EtfError("URL needed to check an Xtrackers file")
    segment = next((p for p in reversed(url.split("?")[0].split("/")) if p), "")
    if segment != expected_isin:
        raise EtfError(f"URL is for {segment}, expected {expected_isin}")
    try:
        with warnings.catch_warnings():  # Xtrackers files have no default cell style; harmless
            warnings.filterwarnings("ignore", "Workbook contains no default style", UserWarning)
            workbook = openpyxl.load_workbook(io.BytesIO(body), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001 - any unreadable download is just "not an XLSX file"
        raise EtfError("not a readable XLSX file") from None
    sheet = workbook.worksheets[0]
    try:
        as_of = datetime.strptime(sheet.title, "%Y-%m-%d").date()
    except ValueError:
        raise EtfError("sheet title is not a holdings date") from None

    rows = [r for r in sheet.iter_rows(values_only=True) if any(c is not None for c in r)]
    header_index = next((i for i, r in enumerate(rows) if len(r) > 1 and r[1] == "Name"), None)
    if header_index is None:
        raise EtfError("holdings table header not found")
    header = [str(c).strip() if c is not None else "" for c in rows[header_index]]
    needed = ["Name", "ISIN", "Type of Security", "Industry Classification", "Weighting", "Country", "Currency"]
    missing = [c for c in needed if c not in header]
    if missing:
        raise EtfError(f"missing columns {missing}")
    col = {name: header.index(name) for name in needed}

    constituents, unmapped, skipped, file_total = [], set(), set(), Decimal(0)
    for row in rows[header_index + 1 :]:
        row = list(row) + [None] * (len(header) - len(row))
        try:
            weight = to_decimal(row[col["Weighting"]]) * 100
        except NotANumber:
            continue  # not a holdings row (e.g. footer text)
        file_total += weight  # cash included: the file as a whole adds up to ~100%
        isin = str(row[col["ISIN"]] or "").strip()
        kind = str(row[col["Type of Security"]] or "").strip()
        if kind not in EQUITY_TYPES:
            if weight and kind not in ("Cash", ""):
                skipped.add(kind)
            continue
        if not ISIN_RE.match(isin):
            continue
        category = str(row[col["Industry Classification"]] or "").strip()
        if category in XTRACKERS_SECTORS:
            sector = XTRACKERS_SECTORS[category]
        else:
            sector = None
            if category:
                unmapped.add(category)
        constituents.append(Constituent(
            isin=isin,
            name=str(row[col["Name"]] or isin).strip(),
            sector=sector,
            country=str(row[col["Country"]]).strip() or None if row[col["Country"]] else None,
            currency=str(row[col["Currency"]]).strip() or None if row[col["Currency"]] else None,
            weight=weight,
        ))
    if not constituents:
        raise EtfError("no holdings rows")
    _check_total(file_total)
    return EtfHoldings(
        etf_isin=held_isin, issuer="xtrackers", as_of=as_of, constituents=constituents,
        file_isin=expected_isin, unmapped_sectors=tuple(sorted(unmapped)), skipped_types=tuple(sorted(skipped)),
    )
