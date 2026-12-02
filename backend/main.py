from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session

from portfolyzer import report
from portfolyzer.db import create_db_and_tables, get_session

CLIENT_DIST = Path(__file__).resolve().parent.parent / "frontend" / "client" / "dist"
NO_DATA = "No snapshots yet. Run `make refresh` first."


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_db_and_tables()
    yield


# Read-only, local-only API (uvicorn binds 127.0.0.1). Snapshots are written by the CLI.
app = FastAPI(title="Portfolyzer", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")

api = APIRouter(prefix="/api")


@api.get("/health")
def health_check():
    return {"status": "ok"}


@api.get("/snapshots")
def list_snapshots(session: Session = Depends(get_session)):
    return report.snapshots(session)


@api.get("/portfolio")
def get_portfolio(as_of: Optional[date] = None, session: Session = Depends(get_session)):
    data = report.portfolio(session, as_of)
    if data is None:
        raise HTTPException(status_code=404, detail=NO_DATA if as_of is None else f"No snapshot for {as_of}.")
    return data


app.include_router(api)

# Serve the built React app (`make build`) from the same process.
# In development, Vite serves the UI on :5173 and proxies /api here instead.
if CLIENT_DIST.is_dir():
    app.mount("/", StaticFiles(directory=CLIENT_DIST, html=True), name="client")
