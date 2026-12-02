from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, FastAPI
from fastapi.staticfiles import StaticFiles

from app.api.endpoints import router as portfolio_router
from app.database import create_db_and_tables

CLIENT_DIST = Path(__file__).resolve().parent.parent / "frontend" / "client" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_db_and_tables()
    yield


app = FastAPI(title="Portfolyzer", lifespan=lifespan)

api = APIRouter(prefix="/api")


@api.get("/health")
def health_check():
    return {"status": "ok"}


api.include_router(portfolio_router, tags=["Portfolio"])
app.include_router(api)

# Serve the built React app (`make build`) from the same process.
# In development, Vite serves the UI on :5173 and proxies /api here instead.
if CLIENT_DIST.is_dir():
    app.mount("/", StaticFiles(directory=CLIENT_DIST, html=True), name="client")
