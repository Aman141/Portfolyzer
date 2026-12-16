"""Synthetic issuer files shared by the ETF tests (made-up names and ISINs only)."""

import io
import re
import zipfile

import openpyxl

XTRACKERS_ROWS = [
    ("US0000TEST01", "ACME CORP", "Technologie", 0.6),
    ("US0000TEST19", "BOLT INDUSTRIES", "Industrieunternehmen", 0.25),
    ("CH0000TEST07", "DELTA PHARMA", "unbekannt", 0.095),
    ("DE0000TEST03", "ECHO MEDIA", "Sonstiges", 0.05),
]


def xtrackers_xlsx(as_of="2026-11-27", rows=None, cash=0.005):
    """Synthetic file in the Xtrackers layout: sheet title = date, disclaimer, header on row 4,
    one row per holding with the weight as a fraction, plus a cash row. A row may name its
    Type of Security as a fifth item (default "Aktien")."""
    rows = rows if rows is not None else XTRACKERS_ROWS
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = as_of
    ws.append([])
    ws.append(["Synthetic disclaimer text for a made-up fund"])
    ws.append([])
    ws.append([None, "Name", "ISIN", "Country", "Currency", "Exchange", "Type of Security", "Rating",
               "Primary Listing", "Industry Classification", "Weighting"])
    for n, (isin, name, category, weight, *kind) in enumerate(rows, start=1):  # kind: Type of Security
        ws.append([n, name, isin, "Land", "USD", "Exchange", kind[0] if kind else "Aktien", "-", "-", category, weight])
    if cash:
        ws.append([len(rows) + 1, "Cash", "-", "-", "EUR", "-", "Cash", "-", "-", "-", cash])
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def without_default_style(body: bytes) -> bytes:
    """The same XLSX with no named cell styles, as some issuer exports are (openpyxl warns on it)."""
    src = zipfile.ZipFile(io.BytesIO(body))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == "xl/styles.xml":
                data = re.sub(rb"<cellStyles .*?</cellStyles>", b"", data)
            dst.writestr(name, data)
    return out.getvalue()
