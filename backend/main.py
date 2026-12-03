import re
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware

from portfolyzer import report
from refresh_api import router as refresh_router
from portfolyzer.db import create_db_and_tables, get_session

CLIENT_DIST = Path(__file__).resolve().parent.parent / "frontend" / "client" / "dist"
NO_DATA = "No snapshots yet. Run `make refresh` first."

# Local-only safety (plan.md M7):
# - Host check: a web page using DNS rebinding reaches us with its own hostname in
#   the Host header; anything but localhost/127.0.0.1 is refused (400).
# - Writes (any non-GET) need a same-machine Origin (or none) AND the custom header
#   below. A cross-site page cannot send a custom header without a CORS preflight,
#   which this app never approves (no CORS middleware).
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
LOCAL_ORIGIN = re.compile(r"^http://(localhost|127\.0\.0\.1)(:\d+)?$")
WRITE_HEADER = "x-portfolyzer"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_db_and_tables()
    yield


# Local-only API (uvicorn binds 127.0.0.1). Snapshots are written by the CLI.
app = FastAPI(title="Portfolyzer", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")


@app.middleware("http")
async def guard_writes(request: Request, call_next):
    if request.method not in SAFE_METHODS:
        origin = request.headers.get("origin")
        if origin is not None and not LOCAL_ORIGIN.match(origin):
            return JSONResponse({"detail": "Cross-origin write refused."}, status_code=403)
        if request.headers.get(WRITE_HEADER) != "1":
            return JSONResponse({"detail": "Write refused: missing X-Portfolyzer header."}, status_code=403)
    return await call_next(request)


app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)  # outermost: runs first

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
app.include_router(refresh_router)  # POST /api/refresh (write: guarded above)

# Serve the built React app (`make build`) from the same process.
# In development, Vite serves the UI on :5173 and proxies /api here instead.
if CLIENT_DIST.is_dir():
    app.mount("/", StaticFiles(directory=CLIENT_DIST, html=True), name="client")
