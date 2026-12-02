# Portfolyzer

A personal, local-only portfolio tracker for Trading 212 (EUR) and Zerodha (INR) stock/ETF holdings, consolidated in EUR. See [plan.md](plan.md) for scope, decisions and milestones.

> **Status:** milestone M0 (cleanup) is done. The current data model and CSV upload are the old prototype and get replaced in M1–M3. Valuations shown today are placeholders (current value is always 0).

## Privacy

Real portfolio data stays on this machine. The following are gitignored and must never be committed: `*.db`, `data/` (raw broker exports and API responses), `config/*.yaml` (your instrument tags and targets; only `*.example.yaml` is committed), and `.env` (the Trading 212 API key from M2 onward). Run `git status` before committing.

## Requirements

- Python 3.11+
- Node.js 20+ and npm
- `make`

## Setup

```sh
make install      # creates backend/venv if missing, installs Python + npm dependencies
```

If `backend/venv` was copied or moved from another folder, its scripts point at the old path. Delete it and run `make install` again. (The Makefile always calls `venv/bin/python -m …`, so it keeps working either way.)

## Run

| Command | What it does |
|---|---|
| `make dev` | API on http://127.0.0.1:8000 (auto-reload) and the Vite UI on **http://localhost:5173**, which proxies `/api` to the API. Ctrl-C stops both. |
| `make serve` | Builds the UI and serves UI and API from a single process on **http://localhost:8000**. |
| `make test` | Runs the backend test suite (pytest). |

All API routes live under `/api`, e.g. `GET /api/health`. Interactive API docs are at http://127.0.0.1:8000/docs.

### Configuration (environment variables)

| Variable | Default | Purpose |
|---|---|---|
| `PORTFOLYZER_DB` | `backend/portfolio.db` | SQLite database file. Tests point this at a temp file. |
| `PORTFOLYZER_SQL_ECHO` | off | Set to `1` to log SQL. Local debugging only, because it prints financial rows. |

## Layout

```
backend/
  main.py              FastAPI app: /api routes + serves frontend/client/dist when built
  app/                 models, services, endpoints (prototype; rewritten in M1)
  tests/               pytest; conftest uses a throwaway DB
frontend/client/       React + Vite UI
plan.md                current plan (plan.v1.md = original draft)
```

## Monthly routine (target, from M3)

1. Download the Zerodha Console holdings export (Portfolio → Holdings → Download) into `data/inbox/`.
2. `make refresh`: fetch Trading 212 via API, parse Zerodha, apply ECB FX rates, save a snapshot.
3. `make dev` and review. Optionally ask Claude Code to "review my portfolio".

## Known limitations (current prototype)

- No real valuation: `current_value` and `total_value` are placeholders.
- Amounts are floats in a single currency. Decimal and multi-currency handling arrive in M1/M3.
- Re-uploading a CSV duplicates transactions.
- XIRR ignores the value of still-open positions.
