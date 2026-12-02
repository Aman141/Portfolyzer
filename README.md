# Portfolyzer

A personal, local-only portfolio tracker for Trading 212 (EUR) and Zerodha (INR) stock/ETF holdings, consolidated in EUR. See [plan.md](plan.md) for scope, decisions and milestones.

> **Status:** M0 (cleanup), M1 (schema + Zerodha Console parser) and M2 (Trading 212 API) are done. There is no dashboard yet (M5) and no `refresh` command yet (M3); the UI is a placeholder.

## Privacy

Real portfolio data stays on this machine. The following are gitignored and must never be committed: `*.db`, `data/` (raw broker exports and API responses), `config/*.yaml` (your instrument tags and targets; only `*.example.yaml` is committed), and `.env` in the repo root (the Trading 212 API key and secret; keep it `chmod 600`). Run `git status` before committing.

**Privacy check (automatic).** `make install` enables Git hooks in `.githooks/`:
- `pre-commit` blocks a commit that adds a real value (ISIN, symbol, client ID, quantity, price, bank reference or company name taken from your files in `data/`) or an `.env` secret anywhere in the diff, or that force-adds a private file.
- `pre-push` checks every commit being pushed, because a later fix does not remove a leak from history.

The forbidden values are derived from `data/` and `.env` at run time, so the list is never stored in the repo. Run it by hand with `make privacy-check`. If you hit a genuine false positive, bypass it once with `--no-verify`.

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
| `make t212` | Fetches Trading 212 positions + cash via the API, archives the raw JSON in `data/raw/<date>/trading212/`, and prints a summary. `cd backend && venv/bin/python -m portfolyzer t212-fetch --from-archive <dir>` re-parses an archive offline. |

All API routes live under `/api`, e.g. `GET /api/health`. Interactive API docs are at http://127.0.0.1:8000/docs.

### Configuration (environment variables)

| Variable | Default | Purpose |
|---|---|---|
| `PORTFOLYZER_DB` | `backend/portfolio.db` | SQLite database file. Tests point this at a temp file. |
| `PORTFOLYZER_SQL_ECHO` | off | Set to `1` to log SQL. Local debugging only, because it prints financial rows. |
| `T212_API_KEY`, `T212_API_SECRET` | (none) | Trading 212 read-only API credentials (scopes: account, portfolio). Read from the repo-root `.env`; the environment takes precedence. |

## Layout

```
backend/
  main.py              FastAPI app: /api routes + serves frontend/client/dist when built
  portfolyzer/         domain core, no FastAPI dependency
    models.py          schema: Account, Instrument, Snapshot, Position, CashBalance, FxRate
    db.py              engine/session (PORTFOLYZER_DB)
    numbers.py         exact float/str → Decimal conversion
    config.py          repo paths + .env loading
    sources/zerodha.py Zerodha Console holdings XLSX parser with integrity checks
    sources/trading212.py  Trading 212 API client, raw archiving, parser
    __main__.py        CLI (python -m portfolyzer ...)
  tests/               pytest; synthetic broker fixtures, throwaway DB
frontend/client/       React + Vite UI
plan.md                current plan (plan.v1.md = original draft)
```

## Monthly routine (target, from M3)

1. Download the Zerodha Console holdings export (Portfolio → Holdings → Download) into `data/inbox/`.
2. `make refresh`: fetch Trading 212 via API, parse Zerodha, apply ECB FX rates, save a snapshot.
3. `make dev` and review. Optionally ask Claude Code to "review my portfolio".

## Supported import formats

| Source | File | Notes |
|---|---|---|
| Zerodha | Console → Portfolio → Holdings → Download (`holdings-<id>.xlsx`) | Reads the `Equity` sheet. The price is the previous trading day's close. Rejects the file if the rows don't add up to the file's own summary, or if any quantity is pledged/discrepant. Mutual fund rows trigger a warning; they are never silently dropped. |
| Trading 212 | API: `/equity/account/summary` + `/equity/positions` | Prices are live at fetch time, in the instrument currency; GBX is converted to GBP. The response is rejected if the positions don't reconcile with the account summary (beyond Trading 212's ~0.15% FX fee) or if any position sits in a pie. |

## Known limitations

- No dashboard, `refresh` command or FX conversion yet (M3–M5); parsed broker data is not yet stored in the DB.
- Trading 212 pies are not supported.
- Zerodha mutual funds, and pledged or discrepant quantities, are not supported.
- No XIRR / money-weighted return (deliberately out of scope for v1).
- A `backend/portfolio.db` from the old prototype holds unused tables. The DB is a rebuildable cache, so it is safe to delete.
