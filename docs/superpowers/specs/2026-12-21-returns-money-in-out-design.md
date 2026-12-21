# Returns, step 1: money in and out, and net invested vs value — design

*2026-12-21. Project-sized. Agreed in conversation. Contains no real figures: every number below is made up.*

## Where this sits

This is the first of eight steps the owner agreed to build in order:

1. **This step:** money in and out, plus net invested vs value now.
2. XIRR.
3. The same deposits invested in an index instead.
4. Quick wins: fund costs, a diversification score, a contribution tracker and an emergency fund check.
5. Dividends and interest, plus income yield (the old M11).
6. The Zerodha return in EUR, split into the stocks' move and the rupee's move.
7. Time-weighted return, counted only from now on.
8. Drawdown and volatility.

Steps 2, 3 and 6 all reuse the cash flows built here, so the data model has to serve them. Each later step gets its own design.

## Intent

The owner wants to know whether their money is growing. The question is: "I put X into each account, it's worth Y now, so what's my gain?" Until now the app recorded only snapshots, so this could not be answered. Your plan ruled returns out on purpose ("no transaction ledger, no XIRR, no returns"; the dashboard "descriptive only: no returns or net-deposit line").

**This reverses that decision (2026-12-21):** returns go on the dashboard in a new **Returns** tab, and the same numbers go in `make report`.

## Goals, non-goals, anti-goals

**Goals**
- Read every deposit and withdrawal from both brokers:
  - **Trading 212** through the API, with each refresh.
  - **Zerodha** from the Console ledger CSV the owner drops into `data/inbox/`.
- Store both in each day's archive, so `make rebuild` recreates them.
- Show, per account in its own currency and as a total in EUR:
  - **net invested** (deposits minus withdrawals);
  - **value now**;
  - **gain** (value minus net invested);
  - **gain %** (gain divided by net invested).
- List every deposit and withdrawal, newest first.
- Show how complete the history is: where each account's deposits start and end, and anything that makes the numbers partial.
- **Zerodha cash:** take Zerodha's cash balance from the ledger's closing balance. Today Zerodha cash is not tracked at all. Without it, money waiting in the account uninvested would look like a loss.

**Non-goals (later steps or never)**
- No XIRR, time-weighted return or index comparison yet (steps 2, 3 and 7).
- No dividends or interest as separate income (step 5). They already sit inside the cash and so inside value. This tab doesn't break them out.
- No chart of returns over time, and no net-invested line on the value chart. A later step can add these.
- No tax.
- No Trading 212 CSV export import. It is the fallback if the completeness check fails, but is built only if that actually happens.

**Anti-goals (failures even if it technically works)**
- A missing deposit history counted as zero. Partial is always shown as partial, with the reason.
- Showing a gain % that means nothing: when net invested is zero or negative, show "—" with the reason.
- A cash-flow problem blocking a refresh. Holdings stay strict; cash flows fail softly, like markets and ETF files.
- Amounts visible while "Hide amounts" is on. Percentages and dates stay visible, as on the other tabs.
- Real figures, bank references, settlement numbers or client IDs in committed code, tests or docs.
- An external request that reveals holdings. The historical ECB request asks for the fixed currency list over a date range, like today's request.

## Approaches

- **A. Fetch and archive with every refresh. Chosen.**
  - Trading 212: the transactions endpoint, called by `make refresh` and the browser refresh.
  - Zerodha: the newest `data/inbox/ledger-*.csv`.
  - Both are stored in `data/raw/<date>/`, so `make rebuild` recreates everything and the app's rules stay the same: raw inputs are the source of truth.
  - **Cost:** one more Zerodha download each month, and a slower Trading 212 fetch (results come in pages, and the endpoint is rate-limited).
- **B. A hand-kept file like `data/assets.yaml`.** No new API permission and no extra download. Rejected: typing deposits by hand is easy to get wrong, and it breaks the rule that broker data is the truth.
- **C. Broker exports for both** (Trading 212's history CSV and the Zerodha ledger). Needs no API permission, and the Trading 212 export is the complete record. A forum user says the API left out some of their older transactions. Rejected as the main path because it means two manual downloads every month. It stays as the fallback (see non-goals).

## Design

### Sources

**Trading 212 transactions**
- **Endpoint:** `GET /api/v0/equity/history/transactions`. It returns pages with a `limit` of at most 50, and you follow `nextPagePath` until it is null.
  - The docs give two different rate limits (20 and 6 requests per minute), so the client must handle both.
  - It reuses `Trading212Client.get` and its 429 retry. If one wait isn't enough, it waits again, up to an overall limit of about 5 minutes. After that it gives up softly.
- **Permission:** the owner adds the read-only `history:transactions` scope to the API key. They may as well add `history:dividends` at the same time for step 5.
  - A 403 becomes a note: "Trading 212 deposits not fetched: the API key needs the history:transactions permission". The snapshot is still saved.
- **Archive:** every page is stored byte for byte under `data/raw/<date>/trading212/transactions/page-001.json`, `page-002.json` and so on. A refresh always fetches the whole history, so each archive is complete on its own.
- **Types:**
  - `DEPOSIT` is money in.
  - `WITHDRAW` is money out.
  - `TRANSFER` is money moving between your own Trading 212 accounts. It counts as in or out depending on its sign.
  - `FEE` is a cost, not a cash flow. It already lowers the cash, so it ends up in the gain.
  - Any other type becomes a note and is left out. It is never guessed.
- **Sign:** whether a withdrawal's `amount` is negative must be checked against the first real response. The parser takes the direction from `type` and uses the absolute amount. For `TRANSFER` it uses the sign.
- **Completeness check:** compare the earliest money-in date with the earliest `opened_at` among the Trading 212 positions in this snapshot.
  - If a position is older than the first deposit, the history is marked **partial**: "Trading 212 lists no deposit before <date>, but you hold a position opened on <date>".

**Zerodha ledger**
- **Files: one or more, joined into one history.** It is not confirmed whether Zerodha Console limits how many days one ledger download can cover. One third-party page says a financial year; Zerodha's own pages don't say. The owner's current file crosses 1 April, so there is at least no financial-year cap. Supporting several files costs little and has two benefits:
  - It works whatever the cap is.
  - The owner can download just the recent months each time, instead of the whole history.
- **Which files:**
  - The ledger set is every ledger already in the newest earlier archive, plus every `data/inbox/ledger-*.csv`, plus one dropped onto the browser panel.
  - The panel lists the files it will use.
  - Refresh archives the whole set as `data/raw/<date>/zerodha/ledger/01.csv`, `02.csv` and so on, ordered by first entry date. Each archive therefore holds the complete history on its own, and `make rebuild` needs nothing else.
- **Joining:**
  - Files are ordered by first entry date.
  - Rows that appear in two files are counted once. Two rows are the same when date, voucher type, particulars, debit, credit and running balance all match.
  - Each file's integrity checks (below) run on that file alone.
  - Across files, the joined running balance must be continuous: the balance before a file's first new row must equal the previous file's balance at that point.
  - **A gap between two files fails the join:** a file whose opening balance doesn't match the balance the earlier files reach on its start date. The ledger set is then ignored, with a note naming the gap's dates.
- **Columns** (check them; reject the file if any are missing): `particulars, posting_date, cost_center, voucher_type, debit, credit, net_balance`.
- **Rows:**
  - **Opening Balance:** first row, no date.
  - **Closing Balance:** last row, no date.
  - Dated entries in between.
- **Kinds:**
  - `Bank Receipts` (credit) are money in: "Funds added using UPI…".
  - `Bank Payments` (debit) are money out: Zerodha's quarterly settlement or a payout you asked for.
  - `Book Voucher` entries are trade settlements. `Journal Entry` rows are charges such as AMC and bank changes. Neither is a cash flow. Both are already inside cash and value.
  - An unknown voucher type becomes a note.
- **Integrity checks** (fail softly: on failure the ledger is ignored with a note):
  - Opening balance plus credits minus debits must equal the closing balance, to the paisa.
  - Each row's running `net_balance` must follow from the previous row's.
  - Dates must parse and must not be in the future.
- **Start of history:**
  - If the opening balance is not zero, the ledger doesn't start at account opening. The history is marked partial: "the Zerodha ledger starts on <date> with money already in the account; download it from the day you opened the account".
  - Otherwise the tab shows "Zerodha deposits since <first entry>", so the owner can see where the history starts.
- **Matching the holdings date.** The holdings export has a statement date (`zerodha_as_of`). Shares bought after the ledger ends, or cash spent after the statement date, would make value count the same money twice, or miss it. So everything on the Zerodha side is cut at the holdings statement date:
  - **Cash** is the running `net_balance` at the end of the statement date: the balance of the last row dated on or before it, or the opening balance if there is none. It is not the closing balance.
  - **Cash flows** dated after the statement date are left out of this snapshot. They belong to the next one.
- **Coverage.** The ledger covers the statement date when its newest file was saved on or after the statement date. Saved means the file's modification time when picked from the inbox, or the time of upload; it is recorded in the archive manifest.
  - **When it doesn't cover the date:** cash and flows are taken up to the ledger's last entry, and the Zerodha line is marked partial: "Zerodha ledger saved on <date>, before the holdings statement of <date>; deposits and cash after that are missing".
  - **The same applies** when the ledger set is identical to the one in the newest earlier archive while the holdings export is newer.
  - The tab always shows "up to <date>".
- **Zerodha cash:**
  - The balance above becomes the Zerodha INR `CashBalance` row of the snapshot.
  - Overview, Net worth, exposure and Returns then count it.
  - **The strategy section doesn't change:** its weights leave cash out, as today. New Zerodha money is still given by hand with `--zerodha-new-money`. Making Zerodha cash the automatic new-money amount would be a separate change.
  - Without a usable ledger there is no row, and the README's "Zerodha cash is not tracked" still applies to that snapshot.
  - A negative balance (money owed to Zerodha) is stored as negative.
- **Older snapshots (no jump in the history).** The first snapshot with a ledger would otherwise jump by the whole Zerodha cash balance in the value chart and in "changes since baseline".
  - A new `ledger-backfill` command, like `etf-backfill` and `markets-backfill`, adds the current ledger set to every older archive that has Zerodha holdings but no ledger.
  - It does this only when the ledger covers that archive's statement date. That is always true for older dates once a complete ledger exists.
  - `make rebuild` then gives every snapshot its exact cash on its own date, from the running balance.
  - Archives the ledger can't cover are left alone. Their snapshots keep no Zerodha cash, and the README says to run the backfill once after the first ledger.

**Historical ECB rates (for the EUR total)**
- One request covering the earliest cash-flow date to the snapshot date, using the existing URL template with the fixed currency list.
- Archived as `data/raw/<date>/fx/ecb-history.csv`. The `fx` folder is already public data for the privacy check.
- Each cash flow is converted at the latest ECB rate on or before its date, the same rule as valuation.
- If the fetch fails, there is a note, and the EUR total is "—" ("ECB history not available"). Each account's own-currency numbers still show.

**Carrying data forward**
- `--no-t212` and `--no-zerodha` already carry the newest earlier archive forward. Cash flows follow the same rule:
  - A skipped Trading 212 account carries its `transactions/` folder.
  - A skipped Zerodha account carries its `ledger/` folder. Cutting at the statement date still applies to the carried holdings' own date.
- If a source fails softly while the account itself was refreshed, the snapshot uses that source's newest earlier archive. The tab says "deposits as of <archive date>".
- A ledger or transactions fetch alone never changes the major/minor version rule. Versions stay tied to holdings data.

### Data model

- **`CashFlow`** (new table, one row per deposit or withdrawal per snapshot, rebuilt from the archive):
  - `snapshot_id`, `account_id`, `on` (date), `direction` (`in` | `out`), `amount` (positive `Decimal`), `currency`, `source` (`trading212_api` | `zerodha_ledger`).
  - No bank references, settlement numbers or free text: they aren't needed, and they are private.
  - Rows are stored per snapshot so that `--as-of` and `make rebuild` work like everything else. The duplication is cheap.
- **`CashFlowSource`** (new table, one row per account per snapshot):
  - `snapshot_id`, `account_id`, `archive_date` (where the data came from), `first_on`, `last_on`, `complete` (bool), `notes` (the partial and stale reasons above).
- Schema changes are handled by `make rebuild`, as always.

### Calculation (pure module, e.g. `portfolyzer/returns.py`)

Inputs: the cash flows, the account values and cash from the existing valuation, and the historical rates. Per account, in the account's currency:

- `net_invested = sum(in) − sum(out)`
- `value_now` = the account's holdings plus cash in its own currency.
  - Trading 212 has one currency (EUR).
  - Zerodha has one currency (INR).
  - If an account's value mixes currencies, use the EUR value only and leave out the own-currency columns.
- `gain = value_now − net_invested`
- `gain_pct = gain / net_invested`, only when `net_invested > 0`. Otherwise "—" with the reason.
- **Account EUR line:**
  - `net_invested_eur` = each flow converted at its day's ECB rate.
  - `value_now_eur` = from the existing valuation.
  - The gain in EUR therefore includes currency moves, and the tab says so.
- **Total (EUR):** the sum of the account EUR lines.
  - If any account is partial, the total is marked partial.
  - If any account is missing, the total is "—" with the reason. A total that silently leaves out an account is worse than none.
- **Money and rounding:** all arithmetic uses `Decimal` in the backend. The frontend does no arithmetic on amounts, as today. Rounding follows the existing rules: totals are sums of rounded rows.
- **Unvalued holdings:** if a holding has no price, the account's value is partial, so its gain is partial. Show the same note as elsewhere.

### Report and API

- `report.portfolio(...)` gains a `returns` section, so `make report` and `GET /api/portfolio` carry it:

```json
{"returns": {
  "accounts": [{"name": "Trading 212", "currency": "EUR",
                "net_invested": "1000.00", "value_now": "1100.00", "gain": "100.00", "gain_pct": "10.00",
                "net_invested_eur": "1000.00", "value_now_eur": "1100.00", "gain_eur": "100.00",
                "history": {"first_on": "2024-01-02", "last_on": "2026-12-01", "complete": true,
                            "archive_date": "2026-12-21", "notes": []}}],
  "total_eur": {"net_invested": "…", "value_now": "…", "gain": "…", "gain_pct": "…", "partial": false, "notes": []},
  "flows": [{"on": "2026-12-01", "account": "Trading 212", "direction": "in", "amount": "500.00", "currency": "EUR",
             "amount_eur": "500.00"}],
  "caveat": "Gain is value now minus net invested. It is not yearly and not a rate of return; XIRR comes later. The EUR figures include currency moves."
}}
```

- With no cash-flow data at all, `returns` is `null`, and a `returns_note` field says what to do: add the API permission, drop the ledger.

### Returns tab (`frontend/client/src/Returns.jsx`)

- A new tab after Net worth: **Returns**.
- **Sketch:**

```
Returns                                                    as of v5 · 21 Dec 2026
                 Net invested     Value now      Gain         Gain %
Trading 212      €1,000           €1,100         +€100        +10.0%
Zerodha          ₹80,000          ₹88,000        +₹8,000      +10.0%
                 €880             €880           €0           0.0%     ← EUR, at the rate on each deposit day
Total (EUR)      €1,880           €1,980         +€100        +5.3%

Trading 212: deposits since 2 Jan 2024, up to 1 Dec 2026 · complete
Zerodha: deposits since 4 Mar 2025, up to 20 May 2026 · ledger not updated since 16 Dec ⚠

Money in and out                                              [All ▾] [Show as table]
1 Dec 2026   Trading 212   Deposit      €500
7 Jun 2025   Zerodha       Withdrawal   ₹2,000   (≈ €22)
…
```

- **Account rows:**
  - Each account row shows its own currency.
  - The Zerodha row has a second, smaller line in EUR, so the total is visibly the sum of the EUR figures.
  - A Trading 212 row in EUR needs no second line.
- **Colour:** gain is green or red with its sign printed, using the same semantic colours as the holdings map. Within ±1% it is neutral.
- **History lines:**
  - Under the table, one line per account says where the history starts and ends, and whether it is complete.
  - Partial and stale reasons are shown in full, not as a count.
- **Flow list:** every cash flow, newest first, with an account filter. Amounts in their own currency, with the EUR figure in brackets for non-EUR flows.
- **Caveat:** the report's `caveat` is shown under the table in small text.
- **Hide amounts:** masks every amount (net invested, value, gain, flows) using the existing `money()` helpers. Percentages and dates stay visible.
- **No data:** the tab explains what to do, using `returns_note`.
- **Data-quality notes:** cash-flow notes join the snapshot notes shown above the tabs.

### Refresh panel and CLI

- `refresh_info` also returns the ledger file it will use (name and date saved).
- The panel lists the ledger files it will use (archived and inbox) and accepts an optional dropped `.csv`, up to 1 MB.
- `POST /api/refresh` gains an optional `ledger` upload.
- The refresh outcome lists the cash-flow step as its own soft step: fetched / carried forward / not available, with the reason.
- **CLI:**
  - `refresh` gains `--ledger FILE`, which may be repeated (default: every `data/inbox/ledger-*.csv`, plus the ledgers in the newest earlier archive).
  - A new command, `ledger-backfill`, adds the current ledger set to older archives that it covers (see Zerodha cash).
  - `--no-zerodha` also skips the ledger and carries it forward.
  - `t212-fetch` prints the number of transactions and their date range. It never prints amounts.
  - The refresh summary prints net invested and gain per account, next to the EUR totals it already prints.

### Privacy

- The new raw files sit under `data/`, so the existing privacy check already turns their values into blocked tokens: JSON values from Trading 212 pages, CSV values from the ledger.
- Add a test that a reference from a synthetic ledger and a synthetic transactions page is blocked.
- Test fixtures are made up: synthetic amounts, references like `REF0000000001`, no real client ID.

### Docs and skills

- **README:**
  - the Returns tab;
  - the ledger in the monthly routine;
  - the new key permission;
  - the "Zerodha cash" limitation, now only when there's no ledger;
  - the XIRR line in limitations, now "coming in step 2".
- **`plan.md`** (local): update the History and Dashboard rows with today's reversal, and list the eight steps.
- **Skills:**
  - The `portfolio-review` skill currently says a change in total value is never presented as a return. Change it to: report the Returns section's gain, with its caveat and completeness, and still never present a change between two snapshots as a return.
  - The `portfolio-strategy` skill may quote the gain. Web searches still never contain figures.

### Tests (made-up data)

- **Trading 212 parser:**
  - each type, including a negative and a positive transfer;
  - paging across three pages;
  - a 403 becomes a note;
  - repeated 429s up to the overall limit;
  - an unknown type becomes a note.
- **Ledger parser:**
  - joining several files: overlaps counted once; a gap fails the join with a note;
  - kinds;
  - integrity checks (balance mismatch, broken running balance);
  - non-zero opening balance means partial;
  - missing column means rejected;
  - future date means rejected.
- **Completeness and coverage rules:**
  - a ledger saved before the statement date means partial;
  - an identical ledger set with newer holdings means partial.
- **`returns.py`:**
  - net invested, gain and gain % (including net invested ≤ 0);
  - EUR conversion on weekends (rate from the previous business day);
  - a partial account makes the total partial;
  - a missing account makes the total "—".
- **Refresh:**
  - cash flows are archived;
  - rebuild produces the same `CashFlow` rows;
  - carry-forward with `--no-t212` and `--no-zerodha`;
  - a soft failure still saves the snapshot.
- **Zerodha cash:**
  - The `CashBalance` row is the running balance at the holdings statement date, not the closing balance.
  - Flows after the statement date are left out.
  - `ledger-backfill` gives older snapshots their exact cash, and leaves alone the archives it doesn't cover.
  - The strategy section is unchanged.
- **Report JSON shape;** `null` and `returns_note` when there's no data.
- **API:** refresh with a ledger upload; the write guard still applies.

## Owner's to-dos before the first real run

1. In Trading 212, add the read-only permission **history:transactions** to the API key, plus **history:dividends** for step 5. Update `.env` if the key changes.
2. In Zerodha Console, download the **ledger** (Funds → Statements → Ledger, segment Equity) from the day the account opened to today, and drop it in `data/inbox/`.

## Left to the builder

- Exact CSS, the column widths and the account filter widget.
- Module and function names, and whether the Trading 212 pages are fetched by the existing client or a small helper.
- The page-file naming.
- Wording of notes, within the meaning above.
- If the real Trading 212 response differs from the docs (field names, the sign on withdrawals), adapt the parser and record the observed shape in the parser's docstring, with no real values.
