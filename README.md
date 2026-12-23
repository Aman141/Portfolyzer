# Portfolyzer

A personal, local-only portfolio tracker for Trading 212 (EUR) and Zerodha (INR) stock/ETF holdings, consolidated in EUR. Scope, decisions and milestones live in a local `plan.md` (deliberately not committed).

> **Status:** v1 dashboard works. Both brokers are imported, valued in EUR with ECB rates, and saved as dated snapshots (`make refresh`); `make dev` shows Overview, Holdings, Exposure, Companies, Net worth and Returns. The Returns tab shows what you put in and took out of each broker, the gain against what it is worth now, and a yearly return (XIRR) once an account has a year of history; the rest of the dashboard is descriptive only. A written strategy, a monthly check against it and quarterly research live in the Claude Code skill `portfolio-strategy` (see [Strategy with Claude Code](#strategy-with-claude-code)).

## Privacy

Real portfolio data stays on this machine. The following are gitignored and must never be committed: `*.db`, `data/` (raw broker exports and API responses), `config/*.yaml` (your instrument tags and your strategy, `config/strategy.yaml`; only `*.example.yaml` is committed), `data/assets.yaml` (your assets and liabilities outside the brokerage), `data/strategy/` (the strategy skill's decision journal and `plan.yaml`, inside `data/`), and `.env` in the repo root (the Trading 212 API key and secret; keep it `chmod 600`). Run `git status` before committing.

**Privacy check (automatic).** `make install` enables Git hooks in `.githooks/`:
- `pre-commit` blocks a commit that adds a real value (ISIN, symbol, client ID, quantity, price, bank reference or company name taken from your files in `data/`, plus asset names, notes and large amounts from `data/assets.yaml`, and instrument names, symbols and ISINs from `config/strategy.yaml` and `data/strategy/`, including `plan.yaml`) or an `.env` secret anywhere in the diff, or that force-adds a private file.
- `pre-push` checks every commit being pushed, because a later fix does not remove a leak from history.

**ETF comparison prices** (the Returns tab's "Same money in an ETF" card) come from Yahoo Finance. The requests name three fixed ETFs (EUNL, SXR8, NIFTYBEES), a start date of 15 December of the year before your first deposit, and today as the end: nothing about what you hold, and only roughly the year you started. Each account's ETF is priced on the date its own value refers to (the Zerodha statement date, the Trading 212 fetch date), so an older statement is never compared with a later ETF price.

The forbidden values are derived from `data/`, `config/strategy.yaml` and `.env` at run time, so the list is never stored in the repo. Run it by hand with `make privacy-check`. If you hit a genuine false positive, bypass it once with `--no-verify`.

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
| `make refresh` | The monthly command. Fetches Trading 212 (positions and transactions), reads the newest `data/inbox/holdings-*.xlsx` and every `data/inbox/ledger-*.csv`, gets ECB rates (today's and the history of the deposit dates), archives all raw inputs in `data/raw/<today>/`, saves the snapshot and prints EUR totals per account, plus net invested and gain. Options (via `cd backend && venv/bin/python -m portfolyzer refresh …`): `--zerodha FILE`, `--ledger FILE` (repeatable; the default is every inbox ledger plus the ledgers of the newest earlier archive), `--no-zerodha`, `--no-t212` (a skipped account's last data is carried forward). Prints the snapshot's [version](#snapshot-versions). |
| `make rebuild` | Drops and recreates the DB from every `data/raw/<date>/` archive (after schema changes, or to verify). |
| `make report` | Prints the latest snapshot, exposure and changes since its baseline (see [versions](#snapshot-versions)) as JSON (read-only). Used by the review and strategy skills. Options via `cd backend && venv/bin/python -m portfolyzer report …`: `--as-of YYYY-MM-DD`, `--zerodha-new-money INR` (also split this much new Zerodha money over the strategy's buckets) and `--all-companies` (the `portfolio.companies` section lists only the top 25 rows by default). |
| `make t212` | Fetches Trading 212 positions + cash via the API, archives the raw JSON in `data/raw/<date>/trading212/`, and prints a summary, including how many transactions it found and their date range. `cd backend && venv/bin/python -m portfolyzer t212-fetch --from-archive <dir>` re-parses an archive offline. |
| `make benchmark-backfill` | Adds the ETF comparison prices that archives with cash flows are missing, then rebuilds. Run it once after upgrading, so the "Same money in an ETF" card works on earlier snapshots too; if Yahoo failed, run it again and only the missing prices are fetched. |
| `make ledger-backfill` | Adds the Zerodha ledger from `data/inbox/` to older archives it covers, fetches the ECB rate history there, then rebuilds. Run it once, after you download your first ledger, so earlier snapshots get their Returns too. An archive whose holdings statement is older than a ledger that starts with money already in the account is skipped (with a note). |

All API routes live under `/api`, e.g. `GET /api/health`. The server only answers to `localhost`/`127.0.0.1` (a `Host` check that blocks DNS-rebinding pages from reading your data), and refuses any write that comes from another origin or lacks the `X-Portfolyzer: 1` header. Interactive API docs are at http://127.0.0.1:8000/api/docs.

### Configuration (environment variables)

| Variable | Default | Purpose |
|---|---|---|
| `PORTFOLYZER_DB` | `backend/portfolio.db` | SQLite database file. Tests point this at a temp file. |
| `PORTFOLYZER_SQL_ECHO` | off | Set to `1` to log SQL. Local debugging only, because it prints financial rows. |
| `PORTFOLYZER_TAGS` | `config/instruments.yaml` | Instrument tags file. Tests point it at a temp file. |
| `PORTFOLYZER_STRATEGY` | `config/strategy.yaml` | Strategy file. Tests point it at a temp file. |
| `PORTFOLYZER_ASSETS` | `data/assets.yaml` | Assets and liabilities outside the brokerage (net worth). Tests point it at a temp file. |
| `PORTFOLYZER_JOURNAL` | `data/strategy/reviews` | Decision journal folder. Tests point it at a temp folder. |
| `PORTFOLYZER_PLAN` | `data/strategy/plan.yaml` | Contribution plan read by the Contributions card. Tests point it at a temp file. |
| `T212_API_KEY`, `T212_API_SECRET` | (none) | Trading 212 read-only API credentials (permissions: account, portfolio and `history:transactions`; add `history:dividends` too, for the later dividends step). Read from the repo-root `.env`; the environment takes precedence. |

## Layout

```
backend/
  main.py              FastAPI app: /api routes + serves frontend/client/dist when built
  portfolyzer/         domain core, no FastAPI dependency
    models.py          schema: Account, Instrument, Snapshot, Position, CashBalance, CashFlow, CashFlowSource, FxRate
    db.py              engine/session (PORTFOLYZER_DB)
    numbers.py         exact float/str → Decimal conversion
    config.py          repo paths + .env loading
    sources/zerodha.py Zerodha Console holdings XLSX parser with integrity checks
    sources/trading212.py  Trading 212 API client, raw archiving, parser
    sources/t212_transactions.py  Trading 212 transactions (deposits, withdrawals, transfers), paged and rate-limited
    sources/zerodha_ledger.py     Zerodha Console ledger CSV parser; joins several files into one history
    cashflows.py       cash-flow types (Flow, FlowHistory)
    cashflow_inputs.py gathers and archives the cash-flow inputs for a refresh (T212 transactions, ledgers, ECB history)
                       and builds each account's history with the completeness rules (what makes a history partial)
    returns.py         net invested, value now, gain and gain % per account and in EUR, and XIRR (pure)
    xirr.py            the XIRR solver (Excel convention; pure)
    benchmark.py       ETF comparison: the fixed ETF list, Yahoo adjusted-close prices (kept in benchmarks/<key>.json)
    comparison.py      replays each account's deposits and withdrawals into its ETFs, per account and in total (pure)
    fx.py              ECB reference rates (fetch + parse, today's and history; history is kept in fx/ecb-history.csv)
    valuation.py       EUR valuation, rounding and unvalued rules (pure)
    etf.py             ETF look-through: fetches and parses issuers' public holdings files
    companies.py       one row per company across direct holdings and looked-through ETFs, and ETF overlap (pure)
    diversification.py effective number of companies, sectors and countries (pure)
    fund_costs.py      yearly fund fees (TER) per fund and blended (pure)
    contributions.py   reads data/strategy/plan.yaml; money in per month against the plan (pure)
    markets.py         a few index levels at each snapshot, for context
    versions.py        snapshot versions: major once every account is fresh, minor when some are carried forward
    refresh.py         refresh / rebuild orchestration and raw archive layout
    tags.py            loads and validates config/instruments.yaml
    report.py          read model for the dashboard and `make report` (incl. changes since previous snapshot)
    strategy.py        loads config/strategy.yaml; drift, limit breaches, new-money split, journal status
    assets.py          loads and validates data/assets.yaml (PORTFOLYZER_ASSETS)
    networth.py        net worth: brokerage + outside assets - liabilities, in EUR (pure)
    store.py           snapshot persistence
    __main__.py        CLI (python -m portfolyzer ...)
  tests/               pytest; synthetic broker fixtures, throwaway DB
frontend/client/       React + Vite UI
config/*.example.yaml  made-up format references for instruments.yaml, strategy.yaml and assets.yaml
tools/privacy_check.py blocks real data / secrets from commits and pushes (.githooks/)
.claude/skills/portfolio-review/    Claude Code skill: "review my portfolio" (descriptive)
.claude/skills/portfolio-strategy/  Claude Code skill: "strategy review", "set up my strategy"
data/strategy/reviews/ decision journal, one JSON file per review (private, gitignored)
data/strategy/plan.yaml contribution plan kept by the strategy skill (private, gitignored)
data/assets.yaml       assets and liabilities outside the brokerage (private, gitignored)
```

## Dashboard

`make dev` → http://localhost:5173 (or `make serve` → http://localhost:8000). It is read-only and makes no external requests.

- **Overview:** total in EUR (holdings + cash) with the snapshot version, one card per account in its own currencies (marked "Not refreshed" if its data was carried forward), then **value over time** (the total plus one line per account, in EUR, one point per snapshot, minor versions hollow; hover a point for each line's value and its change since the previous snapshot), a **holdings map**, **diversification**, **fund costs**, and the ECB rates used.
  - **Holdings map** (treemap): one tile per security, area = EUR value (listings of the same ISIN merged, cash as a dashed tile). Colour = unrealised P&L in the holding's own currency: green = gain, red = loss, gray = within ±1%; the bigger the move, the stronger the colour, and the sign is printed on the tile. The smallest holdings are drawn at a minimum size so every one stays visible (exact shares in the table view). Group by account, asset class or currency exposure. Click a tile to jump to its row in Holdings. Tooltip and table view included.
  - **Diversification:** the effective number of companies, sectors and countries, looking through the ETFs: how many equal-sized holdings would spread the money the same way (1 ÷ the sum of squared weights). Each line shows how many there are, the three biggest and how much of the portfolio it is based on: cash, gold and silver, funds that cannot be looked into and "Other inside ETFs" are left out, sectors leave out holdings with no sector, and countries use the issuers' files (Xtrackers' German names translated) and the `us`, `india` and `taiwan` region tags, which also place funds that cannot be looked into (`europe` and `global` are not one country). Descriptive only.
  - **Fund costs:** each fund's yearly fee (`ter:` in `config/instruments.yaml`) applied to today's EUR value, the total a year, and the blended fee on the money in funds and on the whole portfolio (shares held directly and cash count as 0%). A fund held in several places is one line. Funds without a `ter` (tagged `fund: true`, with a look-through source, or gold/silver) are listed as "Fee not set"; write `ter: 0` for one with no fee. An estimate: the fee is taken out of the fund's price, and trading costs and Trading 212's FX fee are not included.
  - **Currency effect (Trading 212):** your T212 P&L in EUR as reported by Trading 212, split into price moves and currency moves (`walletImpact.fxImpact`). Holdings bought in EUR whose value moves with another currency (e.g. a US stock on Xetra) are named, because their currency effect sits inside the price change and isn't measured. Zerodha isn't included, since it has no purchase dates.
  - **Markets (context):** the MSCI World (via the URTH ETF), S&P 500, Nasdaq 100, Nifty 50, gold, and USD/INR against the euro, at the baseline and current snapshot (each with the date of the close used). It's a fixed list, never derived from your holdings, and never compared with your portfolio. Sources: FRED (S&P 500, Nasdaq 100), Yahoo Finance (the rest; unofficial), ECB (FX). Fetched during refresh; a failed source is noted and never blocks the snapshot. For archives made before this feature, run `cd backend && venv/bin/python -m portfolyzer markets-backfill`.
- **Holdings:** every position with quantity, price (source and date on hover), local value and P&L in the listing's own currency, ECB rate, EUR value and weight. Under the account it shows holding age: "since <date>" for Trading 212, and Zerodha's long-term share count. Sortable, with an account filter.
- **Exposure:** what the total is made of by asset class, currency exposure, region and account. No targets.
  - **Sectors with ETF look-through:** a sector breakdown, direct only or **with ETF look-through** (ETFs split by the issuer's weights). ETFs that cannot be split show as "Funds (not split)" with the reason. For the underlying companies, see the Companies tab. For archives made before this feature: `cd backend && venv/bin/python -m portfolyzer etf-backfill` (adds today's file for every ETF an archive holds but has no file for, including ETFs whose `lookthrough` tag was added later; its holdings date is shown).
  - **What if currencies move?** One slider per non-EUR exposure currency (±10%) shows roughly how the EUR total would change, assuming everything else stays the same. It uses your exposure tags, is approximate, and is not a forecast.
- **Companies:** every underlying company in one table (a stock held directly and inside ETFs is merged by ISIN, with "Your direct shares" and each ETF as its own part; groups from `companies:` are one line), plus blocks that cannot be split (cash, commodities, funds without a source). A panel shows **ETF overlap**: for each pair of look-through ETFs, how much of their weight is in shared companies, the largest shared companies and the sector difference. Descriptive only. ETFs are split from the issuer's public holdings file (`lookthrough` in `config/instruments.yaml`): **State Street SPDR** and **Xtrackers** files are supported (gate-free XLSX). iShares is not supported (its holdings sit behind a terms dialog), so tag such ETFs `fund: true`. The file must be for the expected fund (an SPDR file names its ISIN inside; an Xtrackers file has none, so the ISIN at the end of its URL is checked instead) and its weights must add up to ~100%, otherwise it is ignored with a note.
- **Net worth:** brokerage accounts plus the assets and liabilities in `data/assets.yaml` (cash, deposits, property, other, loans), in EUR, with the total by kind and by currency. Weights are shares of gross assets; liabilities are subtracted only in the total. Entries that cannot be valued are listed and the total is marked partial; stale values are flagged (cash, deposits and loans after 90 days, property and other after a year). Without the file it shows how to create one. An **Emergency fund** card adds up the assets marked `emergency: true` (at the snapshot's ECB rates) and compares them with `contributions.emergency_fund_eur` in `data/strategy/plan.yaml`: covered, short by how much, no target set, or nothing marked yet, with each counted asset's date and a stale flag.
- **Returns:** what you put in and took out of each broker, and what it is worth now. Per account: **net invested** (money in minus money out), **value now**, **gain** (value now minus net invested) and **gain %** (gain divided by net invested). Zerodha has a second line in EUR, because its deposits were made in rupees and each is converted at the ECB rate of its day, so the EUR figure (and its own gain %) includes currency moves. A line under it splits that EUR gain exactly into **stock moves** (the gain in rupees, at today's rate) and **rupee moves** (the rupees paid in, valued at today's rate instead of the rate on each deposit day); it is marked partial with the account and left out when a figure is missing. The total is in EUR, and is marked partial when any account is. Under each account, the history it covers ("since" and "up to" dates) is marked **complete** or **partial**, with the reasons. Below that, a caveat and the **money in/out list**, filtered by account. Hide amounts masks the amounts and leaves percentages and dates. The numbers come from Trading 212's transactions and your Zerodha ledger (see [Supported import formats](#supported-import-formats)). **The gain is not yearly.** The **yearly return (XIRR)** column weighs each deposit by how long it has been invested; it appears once an account has a year of history (365 days from its first deposit), in the account's currency and, on the EUR line, in EUR. Before that the cell says "under a year (since …): see Gain %", because a few weeks of data turned into a yearly rate exaggerates. The total gets a yearly return only once every account has one (until then it says which account is under a year and when it gets there). A yearly figure gets a **mostly recent** mark when over half of the money paid in went in during the last year: the rate then leans on a short period, so read it next to Gain %. Below it, the **Same money in an ETF** card replays every deposit and withdrawal into an ETF on the same day (Trading 212 against a world ETF and an S&P 500 ETF, both accumulating and in EUR; Zerodha against a Nifty 50 ETF in INR) and shows what that money would be worth now next to your value, with the difference. The totals in EUR add Zerodha's ETF value at the snapshot's rate. Under a year of history the difference is marked as mostly short-term noise; a partial account is marked partial. Then the **Contributions** card compares the money put into Trading 212 each month with the plan in `data/strategy/plan.yaml` (only each month's `month`, `to_trading212_eur` and `status` are read; text amounts are shown, not counted): planned, deposited (net of withdrawals), the difference, and how far ahead or behind the plan you are so far. Zerodha deposits are shown per month in rupees, without a target. Without a plan file it lists deposits only; a broken one is a config problem. A partial history is shown as partial, never as a full one. A history is partial when:
  - Trading 212 lists no deposit before your oldest position, so older money in may be missing;
  - the Trading 212 transactions could not be fetched and come from an older snapshot, so later deposits may be missing;
  - the Zerodha ledger starts with a balance other than zero;
  - the ledger was saved before the holdings statement date;
  - the ledger is the same as last time while the holdings are newer.

  If an account's history is missing altogether, its gain and the total show "—" with the reason. A Zerodha ledger that starts after a snapshot's holdings statement date with money already in the account gives that snapshot no Zerodha cash and no history (its balance on that date is unknown). `make report` carries the same numbers in `returns` (and `returns_note` when there are none).

Missing values show "—" with the reason, never `0`. Unvalued or unclassified holdings and data notes are listed above the tabs.

**↻ Refresh** opens a panel: drop the Zerodha Console export (.xlsx, ≤ 5 MB), or let it use the newest `data/inbox/holdings-*.xlsx`, or skip Zerodha (its last holdings are carried forward). It lists the ledger files it will use (`data/inbox/ledger-*.csv`) and also accepts a dropped ledger CSV (≤ 1 MB). It shows each step's outcome, or exactly which step and file rows failed. One refresh at a time; it shares the code path, archive and all-or-nothing guarantee with `make refresh`. Writes require the `X-Portfolyzer` header and a same-machine origin.

**Hide amounts** (header button, or press `h`; open `…/?private=1` to start hidden) masks every amount you own and every quantity (`€•••`), while prices, FX rates, percentages and weights stay visible. Use it before screen-sharing. The choice is remembered per browser.

### Assets and liabilities (`data/assets.yaml`, private)

Net worth covers what sits outside the brokerage: cash, deposits, property, other assets and loans. Copy `config/assets.example.yaml` to `data/assets.yaml` and edit it. Each asset has `name`, `kind` (`cash | deposit | immovable | other`), `currency`, `value` and `as_of` (the date the value was last true); `region`, `rate`, `maturity`, `note` and `emergency` (`true` for money that counts toward your emergency fund) are optional. Liabilities have `name`, `currency`, `value`, `as_of` and optionally `rate`, `note` and `secured_by`. A bad entry is listed as unvalued and never blocks a refresh. Each snapshot archives the file, so `make rebuild` reproduces net worth; after editing it, run `make refresh` for the dashboard to pick it up.

### Instrument tags (`config/instruments.yaml`, private)

Exposure uses hand-kept tags per ISIN: `asset_class`, `region`, `exposure_currency` (the currency the value *moves with*: a US stock bought on Xetra in EUR is USD exposure). See `config/instruments.example.yaml` for the format. Optional keys: `sector` (a GICS sector, for stocks you hold directly), `lookthrough: {issuer: ssga, url: https://www.ssga.com/…}` for SPDR ETFs, `lookthrough: {issuer: xtrackers, url: https://etf.dws.com/…}` for Xtrackers ETFs, `fund: true` for other ETFs, and `ter: 0.07` for a fund's yearly fee in percent (0 to 3; see Fund costs). **Quote names that contain commas.** Unknown values are reported, never guessed, and untagged holdings appear as "Unclassified".

**Proxy look-through.** If an ETF has no holdings file of its own, `lookthrough` may point at the file of a different fund that tracks the same index, with `file_isin: <that fund's ISIN>` (an SPDR file must name it; an Xtrackers URL must end with it) and an optional `label`. Use this only when that fund is **physically replicated**: a swap-based fund's holdings are not what the index holds. You check this yourself; the dashboard marks such an ETF as split by a proxy file.

**Company groups.** An optional top-level `companies:` section (outside `instruments:`) maps a group name to a list of ISINs, e.g. two share classes of one company: `companies: {Acme Group: [US0000TEST01, US0000TEST02]}`. Each group is one line in the Companies tab, and the strategy's `max_company` limit applies to it as a whole. An ISIN may be in one group only; a bad group is reported in the config problems and ignored.

## Review with Claude Code

In Claude Code, in this repo, say **"review my portfolio"**. The project skill `.claude/skills/portfolio-review/` runs `make report` and explains the snapshot: the total and accounts, what changed since its baseline (your buys and sells, price moves in each listing's own currency, and currency moves), your exposure, and data-quality notes.

- **Your data leaves the machine only inside that Claude conversation.** The skill is told never to publish or upload it, or to write it to files or memory.
- **It's descriptive.** For suggestions, use the strategy skill below. It reports the Returns tab's gain with its caveat and whether the history is complete, but a change between two snapshots is never presented as a return.
- **It doesn't run `make refresh`** unless you ask.

## Strategy with Claude Code

Say **"set up my strategy"**, **"strategy review"** (monthly) or **"quarterly review"**. The project skill `.claude/skills/portfolio-strategy/`:

- **Set up / change:** interviews you, drafts `config/strategy.yaml` (format: `config/strategy.example.yaml`) and writes it only after you approve, with a dated entry in its change log.
- **Monthly check:** also checks `data/strategy/plan.yaml` against the Trading 212 cash and asks whether an asset value changed. Drift outside your bands, limit breaches, where this month's new money (Trading 212 cash minus your buffer) goes, and urgent sell flags. Mention new Zerodha money and it passes `--zerodha-new-money`. Local only, unless something specific needs a web search.
- **Quarterly research:** web research on what you hold and on candidates for your gaps (buyable on Trading 212 or Zerodha), plus diversification. It suggests a quarterly round when the last one is more than ~95 days old.
- **Review my plan:** in a new session, it reads the plan, strategy and net worth and proposes changes, writing them only after you approve.
- Drift, breaches and new-money splits are computed in tested code (`make report`'s `strategy` section), not by Claude. Each review is logged in `data/strategy/reviews/`, and the next one starts by asking what you did with the open suggestions.
- **Web searches may name instruments, never amounts, quantities, weights or accounts.** Nothing else leaves the machine. Tax is not considered. It is Claude's research, not licensed financial advice.

## Snapshot versions

Every refresh saves a dated snapshot with a version:

- **Major version (1, 2, 3…):** every account has fresh data since the last major version: a new Trading 212 fetch *and* a Zerodha export with a newer statement date. This is the normal monthly refresh.
- **Minor version (1.1, 1.2…):** not every account is fresh, e.g. a Trading 212 refresh that reuses the same Zerodha export, or one with Zerodha skipped. A skipped account is never dropped: its last data is carried forward (and archived again) with its original date, and the account card says since which version it is unchanged.

"What changed" (the review skill and the markets card) compares a major version with the previous major version, and a minor version x.k with x. For a minor version, only the refreshed accounts' holdings are listed. Versions are derived from the archives, so `make rebuild` reproduces them.

## Monthly routine

1. Download the Zerodha Console holdings export (Portfolio → Holdings → Download), and the **ledger** (Funds → Statements → Ledger, segment Equity) from the day the account opened to today. Save the ledger as `data/inbox/ledger-<anything>.csv`. A later ledger can start where the last one ended; overlaps are counted once, but a gap between files is refused.
2. In the dashboard, click **↻ Refresh** and drop the holdings file (and the ledger) onto the panel, then click **Refresh now**. Or put the files in `data/inbox/` and run `make refresh`. Both run the same refresh: fetch Trading 212 via API (positions and transactions), parse Zerodha (holdings and ledger), apply ECB FX rates, archive the inputs, save a snapshot. Nothing is saved if any step fails.
3. When an asset or loan value changes, edit `data/assets.yaml`, then run `make refresh`. Between broker refreshes, `cd backend && venv/bin/python -m portfolyzer refresh --no-zerodha --no-t212` updates only the asset values (both broker accounts are carried forward).
4. The first time after you add a ledger, run `make ledger-backfill` once, so older snapshots get Returns too. After upgrading to the ETF comparison, run `make benchmark-backfill` once.
5. `make dev` and review (the Returns tab too). Tag any new ISIN that shows up as "Unclassified". Optionally ask Claude Code to "review my portfolio" or for a "strategy review".

**If the ledger keeps being ignored** because an archived ledger conflicts with a fresh full download (the join keeps failing), remove the offending file from the newest archive's `data/raw/<date>/zerodha/ledger/` folder and its entry from that archive's `manifest.json` (`ledger` list), then refresh. Or ask Claude Code to do it.

## Supported import formats

| Source | File | Notes |
|---|---|---|
| Zerodha | Console → Portfolio → Holdings → Download (`holdings-<id>.xlsx`) | Reads the `Equity` sheet. The price is the previous trading day's close. Rejects the file if the rows don't add up to the file's own summary, or if any quantity is pledged/discrepant. Mutual fund rows trigger a warning; they are never silently dropped. |
| Zerodha | Console → Funds → Statements → Ledger, segment Equity (`ledger-<id>.csv`, saved in `data/inbox/`; several files are joined into one history) | Gives money in and out (`Bank Receipts` in, `Bank Payments` out; a debit on a receipt is a reversed deposit, so money out, and a credit on a payment is a bounced payout, so money in; book vouchers and journal entries are not flows) and Zerodha's cash: the running balance on the holdings statement date. Excel's BOM and Windows line endings are fine. A file is rejected if its balance does not add up, a column is missing, or it has a future date. A gap between joined files is refused. A bad ledger is not carried into later snapshots and keeps failing while it stays in the inbox. Archived under `data/raw/<date>/zerodha/ledger/`. |
| Trading 212 | API: `/equity/account/summary` + `/equity/positions` | Prices are live at fetch time, in the instrument currency; GBX is converted to GBP. The response is rejected if the positions don't reconcile with the account summary (beyond Trading 212's ~0.15% FX fee) or if any position sits in a pie. |
| Trading 212 | API: transactions (needs the read-only `history:transactions` permission on the key) | Deposits and withdrawals, plus transfers by sign. Fees are not money in or out. Any other type is noted, not counted. Paged, with a 300 s wait budget for rate limits. Archived under `data/raw/<date>/trading212/transactions/`. A failure (such as a missing permission) becomes a note and never blocks the refresh. |
| ECB | Historical reference rates | Used to convert deposits at the rate of their day. Saved as `fx/ecb-history.csv` in each archive. |

## Known limitations

- The dashboard is descriptive only; targets, drift and suggestions live in the strategy skill and `make report` (decision reversed 2026-12-10).
- The value-over-time line needs at least two snapshots (one per refresh day).
- Zerodha cash comes from the ledger (its running balance on the holdings statement date). Without a usable ledger it is untracked.
- EUR values use ECB reference rates. Trading 212's own EUR figures use its rate including a ~0.15% FX fee, so they differ slightly.
- One snapshot per day: a second refresh on the same day replaces the first (inputs and snapshot). An account skipped in the second one is carried forward from the first.
- Trading 212 pies are not supported.
- Zerodha mutual funds, and pledged or discrepant quantities, are not supported.
- XIRR needs a year of history per account, and the total waits for every account; no time-weighted return yet (step 7).
- A `backend/portfolio.db` from the old prototype holds unused tables. The DB is a rebuildable cache, so it is safe to delete.
