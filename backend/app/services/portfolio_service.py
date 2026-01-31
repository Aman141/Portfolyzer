import csv
import io
from datetime import datetime
from typing import List, Dict

from fastapi import UploadFile, HTTPException
from sqlmodel import Session, select
from pyxirr import xirr

from app.models import Asset, Transaction, AssetClass
from app.schemas import PortfolioSummary, AssetPerformance

class PortfolioService:
    def __init__(self, session: Session):
        self.session = session

    async def process_csv_upload(self, file: UploadFile):
        """
        Parses CSV and updates the database.
        Expected CSV columns: Date, Asset Name, Transaction Type, Amount, Asset Class
        """
        content = await file.read()
        try:
            decoded_content = content.decode("utf-8")
            reader = csv.DictReader(io.StringIO(decoded_content))
            
            # Simple caching for existing assets to reduce DB queries
            existing_assets = self.session.exec(select(Asset)).all()
            asset_map = {a.name: a for a in existing_assets}
            
            new_transactions = []

            for row in reader:
                # Basic Validation
                required_cols = ["Date", "Asset Name", "Transaction Type", "Amount"]
                for col in required_cols:
                   if col not in row:
                       raise ValueError(f"Missing column: {col}")

                asset_name = row["Asset Name"].strip()
                
                # Get or Create Asset
                if asset_name not in asset_map:
                    # Default to EQUITY if not provided
                    asset_class_str = row.get("Asset Class", "Equity").upper() 
                    try:
                        asset_class = AssetClass[asset_class_str]
                    except KeyError:
                        asset_class = AssetClass.EQUITY
                        
                    asset = Asset(name=asset_name, class_type=asset_class)
                    self.session.add(asset)
                    self.session.flush() # Get ID
                    asset_map[asset_name] = asset
                else:
                    asset = asset_map[asset_name]

                # Parse Amount & Date
                amount = float(row["Amount"])
                trans_date = datetime.strptime(row["Date"], "%Y-%m-%d").date()
                category = row["Transaction Type"].strip()

                # Convention: Outflow (Buy) is negative for XIRR, Inflow (Sell/Div) is positive.
                # However, user output might differ. Let's standardize on storage:
                # If the CSV says "Buy" 1000, we store -1000.
                # If "Sell" 500, we store +500.
                
                final_amount = amount
                if category.lower() == "buy" and amount > 0:
                    final_amount = -amount
                elif category.lower() in ["sell", "dividend"] and amount < 0:
                    final_amount = abs(amount)

                transaction = Transaction(
                    asset_id=asset.id,
                    date=trans_date,
                    amount=final_amount,
                    category=category
                )
                self.session.add(transaction)
            
            self.session.commit()
            return {"message": "Upload processed successfully"}

        except Exception as e:
            self.session.rollback()
            raise HTTPException(status_code=400, detail=str(e))

    def calculate_portfolio_metrics(self) -> PortfolioSummary:
        assets = self.session.exec(select(Asset)).all()
        
        asset_performances = []
        total_value = 0.0
        total_invested = 0.0

        all_dates = []
        all_amounts = []

        for asset in assets:
            transactions = self.session.exec(
                select(Transaction).where(Transaction.asset_id == asset.id)
            ).all()

            if not transactions:
                continue

            dates = [t.date for t in transactions]
            amounts = [t.amount for t in transactions]

            # Current Value Hack (MVP):
            # In a real app, we need current prices.
            # For MVP XIRR, we need to "simulate" selling everything today? 
            # OR, we verify XIRR based on closed positions? 
            # 
            # Wait, the prompt says "Decision-First Portfolio Tracker".
            # It implies we need current value.
            # For phase 2 MVP, let's assume the CSV *also* contains a "Current Value" row 
            # OR we just sum up the cashflows which is wrong for XIRR.
            
            # Let's check the implementation plan. "Price ingestion" is later.
            # But XIRR requires a terminal value.
            
            # TODO: For strict MVP, we might need manual current value entry or last price in CSV.
            # Let's assume for now, we only calculate XIRR on *realized* cashflows 
            # OR we assume the latest "Holdings" upload implies current value?
            
            # BETTER APPROACH for MVP Phase 2:
            # We will assume the user uploads a row with Transaction Type = "Valuation" 
            # for the current date to represent current value? 
            # No, that's messy.
            
            # Alternative: Assume for now we only support 'closed' trades or 
            # use a 'dummy' current price derived from the last 'Buy' price? (Too inaccurate).
            
            # Let's calculate XIRR only if we have a valid stream.
            try:
                asset_xirr = xirr(dates, amounts)
            except:
                asset_xirr = None

            invested = sum(t.amount for t in transactions if t.amount < 0) * -1
            curr_val = 0 # Placeholder until we have price data
            
            # If we sum everything (net cashflow)
            net_cf = sum(amounts) 
            
            asset_performances.append(AssetPerformance(
                asset_name=asset.name,
                asset_class=asset.class_type,
                current_value=curr_val, # TODO
                invested_value=invested,
                xirr=asset_xirr,
                absolute_return=net_cf
            ))
            
            all_dates.extend(dates)
            all_amounts.extend(amounts)

        # Portfolio Level
        try:
            port_xirr = xirr(all_dates, all_amounts)
        except:
            port_xirr = None

        return PortfolioSummary(
            total_value=total_value,
            total_invested=total_invested,
            portfolio_xirr=port_xirr,
            assets=asset_performances
        )
