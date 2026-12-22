VENV   := backend/venv
PY     := $(VENV)/bin/python
CLIENT := frontend/client

.PHONY: help install dev api web build serve test t212 refresh rebuild report ledger-backfill benchmark-backfill privacy-check

help:
	@echo "make install  - create the Python venv and install backend + frontend deps"
	@echo "make dev      - run API (:8000) and Vite UI (:5173) together; open http://localhost:5173"
	@echo "make build    - build the React app into $(CLIENT)/dist"
	@echo "make serve    - serve API + built UI from one process on http://localhost:8000"
	@echo "make test     - run backend tests"
	@echo "make t212     - fetch Trading 212 positions + cash via API, archive raw JSON, print a summary"
	@echo "make refresh  - fetch Trading 212 + newest Zerodha export in data/inbox, apply ECB FX, archive, save snapshot"
	@echo "make rebuild  - drop and recreate the DB from every data/raw/<date>/ archive"
	@echo "make report   - print latest snapshot + changes since the previous one as JSON (used by the review skill)"
	@echo "make ledger-backfill - add the inbox Zerodha ledger (and ECB history) to older archives it covers, then rebuild"
	@echo "make benchmark-backfill - add ETF comparison prices to older archives with cash flows, then rebuild"
	@echo "make privacy-check - scan staged changes and unpushed commits for real portfolio data/secrets"

$(PY):
	python3 -m venv $(VENV)

install: $(PY)
	$(PY) -m pip install -r backend/requirements-dev.txt
	cd $(CLIENT) && npm install
	git config core.hooksPath .githooks   # pre-commit / pre-push privacy check

# Runs both servers; Ctrl-C stops both.
dev:
	@$(MAKE) -j2 api web

api:
	cd backend && venv/bin/python -m uvicorn main:app --reload --host 127.0.0.1 --port 8000

web:
	cd $(CLIENT) && npm run dev

build:
	cd $(CLIENT) && npm run build

serve: build
	cd backend && venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8000

test:
	cd backend && venv/bin/python -m pytest

t212:
	cd backend && venv/bin/python -m portfolyzer t212-fetch

refresh:
	cd backend && venv/bin/python -m portfolyzer refresh

rebuild:
	cd backend && venv/bin/python -m portfolyzer rebuild

report:
	@cd backend && venv/bin/python -m portfolyzer report

ledger-backfill:
	cd backend && venv/bin/python -m portfolyzer ledger-backfill

benchmark-backfill:
	cd backend && venv/bin/python -m portfolyzer benchmark-backfill

privacy-check:
	$(PY) tools/privacy_check.py --staged
	$(PY) tools/privacy_check.py --unpushed
