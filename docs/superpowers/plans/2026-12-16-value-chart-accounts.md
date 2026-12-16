# M18 Total Value Over Time, Split by Account — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show one line per account next to the total on the Overview "Total value over time" chart, with per-series change since the previous snapshot on hover, and move the chart up to right after Accounts.

**Architecture:** `report.snapshots` adds a per-account EUR map to each snapshot (already computed there). `ValueChart.jsx` draws the total plus one line per account when `series="total_eur"`; net-worth mode is untouched. `Overview.jsx` reorders sections.

**Tech Stack:** Python 3.11, SQLModel, pytest; React 19 + Vite (no frontend test runner: lint, build and a browser check).

**Spec:** `docs/superpowers/specs/2026-12-16-value-chart-accounts-design.md`

## Global Constraints

- Privacy: no real figures in committed files; tests use the existing made-up seed. Never `--no-verify`.
- Money crosses the API as decimal strings (`report._s`), like `total_eur`.
- "Hide amounts": every value and change goes through `useFormat().money`.
- Colours follow the account, not its rank: total `--series-1`; accounts `--cat-2`, `--cat-3`, … in order of first appearance (oldest snapshot first, ties by name).
- Each commit keeps `cd backend && venv/bin/python -m pytest -q` green; frontend commits also pass `cd frontend/client && npm run lint && npm run build`.
- Commit messages start with `M18: ` and end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **An account missing from some snapshots** (e.g. added later) → its line has a gap there, no zero point, no crash; its tooltip row shows no change at the first snapshot it appears in. (Task 2 one-off node check of `chartSeries`.)
2. **Only one snapshot** → the existing "line appears after your next refresh" message, unchanged. (Task 2 check.)
3. **End labels of two lines close together** → nudged apart, readable. (Task 2 check.)
4. **Hide amounts on** → tooltip values/changes and axis labels masked. (Task 2 check.)
5. **Net worth tab** → its chart looks and behaves exactly as before. (Task 2 check.)

---

### Task 1: Per-account totals in the snapshot series

**Files:**
- Modify: `backend/portfolyzer/report.py` (`snapshots`)
- Test: `backend/tests/test_report_and_api.py` (`test_snapshots_series`)

**Interfaces:**
- Produces: each item of `report.snapshots(session)` / `GET /api/snapshots` gains `"accounts": {name: str}` — account name → `_s(valuation.accounts[name].eur_total)`, keys sorted.

- [ ] **Step 1:** Extend `test_snapshots_series`: the expected dict gains `"accounts": {name: str(acc.eur_total) for name, acc in sorted(first.valuation.accounts.items())}`, and assert it has two accounts.
- [ ] **Step 2:** Run `cd backend && venv/bin/python -m pytest tests/test_report_and_api.py::test_snapshots_series -q` → FAIL (missing key).
- [ ] **Step 3:** Add the field in `report.snapshots`.
- [ ] **Step 4:** Run the full backend suite → all pass.
- [ ] **Step 5:** Commit `M18: per-account EUR totals in the snapshot series`.

### Task 2: Account lines on the chart; chart moves up

**Files:**
- Create: `frontend/client/src/chartSeries.js` (pure: series, gaps, changes)
- Modify: `frontend/client/src/ValueChart.jsx`, `frontend/client/src/Overview.jsx`, `frontend/client/src/App.css`, `README.md` (Overview description)

**Interfaces:**
- Consumes: `snapshot.accounts` from Task 1 (absent on old responses → treat as `{}`).
- Produces: `chartSeries(points, series) -> [{ key, name, colour, values: (string|null)[], changes: (string|null)[] }]` in `chartSeries.js`; `values[i]`/`changes[i]` line up with `points[i]`; changes come from the backend (`total_change_eur`, `account_changes`, added in Task 1 — ruling: the frontend does no arithmetic on amounts). Total first, then accounts in order of first appearance; net-worth mode returns the one series only.

- [ ] **Step 1:** `Overview.jsx`: move the "Total value over time" section to directly after Accounts.
- [ ] **Step 2:** `ValueChart.jsx`, total mode only: series = Total + one per account name (sorted, from all snapshots); colour vars as in Global Constraints (set via `style={{ '--line': … }}` or per-series class). Y-range over all series' values. Account lines: 2px, small plain dots; total keeps filled/hollow dots. A point with no value breaks the line (separate `M` segments).
- [ ] **Step 3:** End labels: series name at the last point of each line, `text-anchor: start`, right padding widened to fit; sort by y and push labels apart to ≥ 13px.
- [ ] **Step 4:** Tooltip: date + version line as now, then per series: swatch, name, `money(value)`, and signed change vs the previous snapshot that has that series (`+`/`−`, omitted when none). Wider tooltip clamps inside the chart.
- [ ] **Step 5:** Table view: one EUR column per account after Total. `aria-label` unchanged in meaning (total from → to).
- [ ] **Step 6:** `npm run lint && npm run build` pass. One-off node script (scratchpad, not committed) on made-up points where an account is missing from the first and a middle snapshot: its `values` has `null` there and its `changes` skip the gap. Browser check of Review Focus items 2–5 in light and dark mode.
- [ ] **Step 7:** README: Overview mentions the chart after Accounts with one line per account and per-account changes on hover. Commit `M18: value chart split by account, moved up under Accounts`.
