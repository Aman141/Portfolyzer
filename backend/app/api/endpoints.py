from fastapi import APIRouter, UploadFile, File, Depends
from sqlmodel import Session
from app.database import get_session
from app.services.portfolio_service import PortfolioService
from app.schemas import PortfolioSummary

router = APIRouter()

@router.post("/upload")
async def upload_portfolio(
    file: UploadFile = File(...),
    session: Session = Depends(get_session)
):
    service = PortfolioService(session)
    return await service.process_csv_upload(file)

@router.get("/portfolio", response_model=PortfolioSummary)
def get_portfolio_summary(session: Session = Depends(get_session)):
    service = PortfolioService(session)
    return service.calculate_portfolio_metrics()
