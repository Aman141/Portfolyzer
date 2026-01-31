from datetime import date
from enum import Enum
from typing import Optional, List
from sqlmodel import SQLModel, Field, Relationship

class AssetClass(str, Enum):
    EQUITY = "Equity"
    DEBT = "Debt"
    GOLD = "Gold"
    CASH = "Cash"

class Benchmark(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True)
    symbol: str  # e.g., ^NSEI for Nifty 50

    assets: List["Asset"] = Relationship(back_populates="benchmark")

class Asset(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    class_type: AssetClass
    benchmark_id: Optional[int] = Field(default=None, foreign_key="benchmark.id")

    benchmark: Optional[Benchmark] = Relationship(back_populates="assets")
    transactions: List["Transaction"] = Relationship(back_populates="asset")

class Transaction(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    asset_id: int = Field(foreign_key="asset.id")
    date: date
    amount: float # Negative for outflow (buy), positive for inflow (sell/dividend)
    category: str # "Buy", "Sell", "Dividend"
    
    asset: Asset = Relationship(back_populates="transactions")
