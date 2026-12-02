from contextlib import asynccontextmanager
from fastapi import FastAPI
from app.database import create_db_and_tables

@asynccontextmanager
async def lifespan(app: FastAPI):
    create_db_and_tables()
    yield

app = FastAPI(lifespan=lifespan)

from app.api.endpoints import router as portfolio_router
app.include_router(portfolio_router, tags=["Portfolio"])

@app.get("/")
def read_root():
    return {"message": "Welcome to Portfolyzer"}

@app.get("/health")
def health_check():
    return {"status": "ok"}