"""Synthetic Trading 212 transaction pages for tests."""

import json
from typing import Optional


def item(type, amount, when="2026-01-05T10:00:00Z", reference="REF0000000001") -> dict:
    return {"type": type, "amount": amount, "dateTime": when, "reference": reference, "currency": "EUR"}


def page(items, next_path: Optional[str] = None) -> bytes:
    return json.dumps({"items": items, "nextPagePath": next_path}).encode()
