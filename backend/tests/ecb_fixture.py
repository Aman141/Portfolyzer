"""Synthetic ECB SDMX CSV (same columns/semantics as the real API: units of CURRENCY per 1 EUR)."""

from datetime import date

HEADER = "KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE,UNIT,UNIT_MULT"

# Made-up rates. Weekend 2026-11-28/29 absent, as in the real feed.
DEFAULT = {
    date(2026, 11, 26): {"USD": "1.10", "GBP": "0.85", "INR": "95.0", "CHF": "0.93", "CAD": "1.52"},
    date(2026, 11, 27): {"USD": "1.09", "GBP": "0.84", "INR": "96.0", "CHF": "0.92", "CAD": "1.51"},
    date(2026, 11, 30): {"USD": "1.08", "GBP": "0.86", "INR": "100.0", "CHF": "0.94", "CAD": "1.50"},
}


def ecb_csv(rates=None) -> bytes:
    rates = DEFAULT if rates is None else rates
    lines = [HEADER]
    for currency in sorted({c for day in rates.values() for c in day}):
        for day in sorted(rates):
            if currency in rates[day]:
                value = rates[day][currency]
                lines.append(f"EXR.D.{currency}.EUR.SP00.A,D,{currency},EUR,SP00,A,{day.isoformat()},{value},{currency},0")
    return ("\n".join(lines) + "\n").encode()
