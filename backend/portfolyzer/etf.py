"""ETF look-through: what an ETF holds, from the issuer's public holdings file (plan.md M12).

Only issuers with a gate-free, direct file download are supported. Verified 2026-12-04:
- **SSGA (SPDR)**: daily XLSX, e.g. .../holdings-daily-emea-en-<ticker>-gy.xlsx, with a header block
  (Fund Name, ISIN, Holdings As Of), then one row per holding with ISIN, name, weight
  ("Percent of Fund"), GICS sector and country; cash lines are "Unassigned".
- iShares is NOT supported: its holdings sit behind a terms dialog and are rendered by
  JavaScript; tag such ETFs `fund: true` and they are shown "not looked through".

Downloads are soft (a failure becomes a note) and validated: the file's own ISIN must match
the ETF you hold, and the weights must add up to ~100%. Files are archived under
data/raw/<date>/etf/<ISIN>.xlsx (public data).
"""

import io
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Callable

import openpyxl

from portfolyzer.numbers import NotANumber, to_decimal

ISSUERS = {"ssga": "https://www.ssga.com/"}
ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
WEIGHT_RANGE = (Decimal("99.0"), Decimal("100.5"))  # tolerate rounding and small cash lines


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
    etf_isin: str
    issuer: str
    as_of: date
    constituents: list[Constituent]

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


def parse(issuer: str, body: bytes, expected_isin: str) -> EtfHoldings:
    if issuer != "ssga":
        raise EtfError(f"unsupported issuer {issuer!r}")
    return _parse_ssga(body, expected_isin)


def _parse_ssga(body: bytes, expected_isin: str) -> EtfHoldings:
    try:
        workbook = openpyxl.load_workbook(io.BytesIO(body), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001 - any unreadable download is just "not an SSGA file"
        raise EtfError("not a readable XLSX file") from None
    rows = [r for r in workbook.worksheets[0].iter_rows(values_only=True) if any(c is not None for c in r)]

    meta = {str(r[0]).strip(): r[1] for r in rows[:10] if r and isinstance(r[0], str) and str(r[0]).endswith(":")}
    file_isin = str(meta.get("ISIN:", "")).strip()
    if file_isin != expected_isin:
        raise EtfError(f"file is for ISIN {file_isin or '?'}, expected {expected_isin}")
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
    total = sum((c.weight for c in constituents), Decimal(0))
    if not (WEIGHT_RANGE[0] <= total <= WEIGHT_RANGE[1]):
        raise EtfError(f"weights add up to {total}%, expected about 100%")
    return EtfHoldings(etf_isin=expected_isin, issuer="ssga", as_of=as_of, constituents=constituents)
