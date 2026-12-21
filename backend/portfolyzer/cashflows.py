"""Money in and out of an account: the shared shape both brokers' flows are parsed into."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional


@dataclass(frozen=True)
class Flow:
    on: date
    direction: str  # "in" | "out"
    amount: Decimal  # > 0
    currency: str
    source: str  # "trading212_api" | "zerodha_ledger"


@dataclass(frozen=True)
class FlowHistory:
    account: str  # store.T212_ACCOUNT / store.ZERODHA_ACCOUNT
    currency: str
    flows: list[Flow]  # sorted by date
    archive_date: date  # archive the inputs came from
    complete: bool
    notes: list[str]

    @property
    def first_on(self) -> Optional[date]:
        return self.flows[0].on if self.flows else None

    @property
    def last_on(self) -> Optional[date]:
        return self.flows[-1].on if self.flows else None
