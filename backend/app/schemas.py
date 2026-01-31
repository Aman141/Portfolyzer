from datetime import date
from typing import List, Optional
from pydantic import BaseModel
from app.models import AssetClass

class TransactionCreate(BaseModel):
    date: date
    asset_name: str
    amount: float
    category: str  # "Buy", "Sell", "Dividend"
    asset_class: AssetClass = AssetClass.EQUITY  # Default to Equity if missing

class AssetPerformance(BaseModel):
    asset_name: str
    asset_class: AssetClass
    current_value: float
    invested_value: float
    xirr: Optional[float] = None
    absolute_return: float

class PortfolioSummary(BaseModel):
    total_value: float
    total_invested: float
    portfolio_xirr: Optional[float] = None
    assets: List[AssetPerformance]
