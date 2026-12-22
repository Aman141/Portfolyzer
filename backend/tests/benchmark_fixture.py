"""Synthetic Yahoo chart bodies for the ETF comparison (made-up prices)."""

import json
from datetime import date, datetime, time, timezone


def yahoo_body(points, gmtoffset=3600, close_offset=0.0) -> bytes:
    """points: [(date, adjclose or None)]; close differs from adjclose by close_offset."""
    stamps = [int(datetime.combine(d, time(8, 0), timezone.utc).timestamp()) for d, _ in points]
    adj = [v for _, v in points]
    close = [None if v is None else v + close_offset for v in adj]
    return json.dumps({"chart": {"result": [{
        "meta": {"currency": "EUR", "gmtoffset": gmtoffset},
        "timestamp": stamps,
        "indicators": {"quote": [{"close": close}], "adjclose": [{"adjclose": adj}]},
    }], "error": None}}).encode()
