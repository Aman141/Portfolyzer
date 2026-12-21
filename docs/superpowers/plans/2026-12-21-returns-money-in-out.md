# Returns step 1 (money in and out) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Import every deposit and withdrawal from Trading 212 (API) and Zerodha (ledger CSV files), archive them with each refresh, take Zerodha cash from the ledger, and show net invested vs value now in a new Returns tab and in `make report`.

**Architecture:**
- Two new source parsers produce `Flow` records:
  - `sources/t212_transactions.py`
  - `sources/zerodha_ledger.py`
- `fx.py` gains a historical ECB range.
- A pure `returns.py` computes the numbers.
- `refresh.py` fetches, archives and carries cash-flow inputs forward softly. `build_from_archive` parses them into two new tables, `CashFlow` and `CashFlowSource`, and the Zerodha `CashBalance` row.
- `report.py` adds a `returns` section, which `Returns.jsx` renders.

**Tech Stack:** Python 3.11+, SQLModel/SQLite, FastAPI, pytest; React 19 + Vite (no frontend test runner: lint, build, browser check).

**Spec:** `docs/superpowers/specs/2026-12-21-returns-money-in-out-design.md`. Read it before any task. Section names below refer to it.

## Global Constraints

- **Money** is `Decimal` and is never `float`. It is stored with `DecimalText`. Rounding is cents, half-even (`valuation.money`), and totals are sums of rounded rows.
- **Missing is never zero.** Absent or partial data shows as `None` with a reason.
- **Cash-flow problems never block a refresh.** They become notes. Holdings stay strict, exactly as today.
- **No real figures**, bank references, settlement numbers or client IDs in code, tests, fixtures, docs or commit messages. Use synthetic values such as `REF0000000001` and the fixture client ID `ZZ9999`.
- **Never store** bank references or `particulars` text in the DB.
- **Allowed Trading 212 types:** `DEPOSIT` = in, `WITHDRAW` = out, `TRANSFER` = by sign, `FEE` = not a flow. Any other type is a note.
- **Zerodha voucher types:** `Bank Receipts` = in (credit), `Bank Payments` = out (debit). `Book Voucher` and `Journal Entry` are not flows. Any other type is a note.
- **Zerodha cash and flows** are cut at the holdings statement date (`ZerodhaHoldings.as_of`).
- **Upload cap:** the ledger upload is at most 1 MB and must be `.csv`.
- **Trading 212 rate limiting:** an overall wait budget of 300 s per refresh for the transactions endpoint, with page `limit=50`.
- **Hide amounts** masks every amount on the Returns tab. Percentages and dates stay visible.
- **Tests:** `cd backend && venv/bin/python -m pytest -q` must stay green after every task. Commit after every task, with messages prefixed `M19:` and ending with the attribution line `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **A new key with empty Trading 212 history while positions exist:** parsing gives zero flows, the account is marked partial with the "no deposit before" note, and there is no crash or division by zero. Test in Task 1 and Task 4.
2. **A ledger saved by Excel or Windows** (UTF-8 BOM, `\r\n` line endings): it parses exactly like a plain file. Test in Task 2.
3. **The first deposit falls on a weekend or holiday:** the ECB history request starts 10 days before the earliest flow, so a rate on or before that day exists. Test in Task 3 and Task 5.
4. **A second refresh on the same day** after removing the ledger from the inbox: the ledger set includes the same-day archive being replaced, so nothing is lost. Test in Task 6.
5. **Zerodha skipped, with no earlier ledger:** the Returns tab shows Trading 212 alone, the total is "—" with a reason naming Zerodha, and there is no crash. Test in Task 4 and Task 7.

---

### Task 1: Trading 212 transactions: fetch, archive, parse

**Files:**
- Create: `backend/portfolyzer/cashflows.py`
- Create: `backend/portfolyzer/sources/t212_transactions.py`
- Modify: `backend/portfolyzer/sources/trading212.py` (client method `get_with_budget`)
- Create: `backend/tests/t212_transactions_fixture.py`
- Create: `backend/tests/test_t212_transactions.py`

**Interfaces:**
- Produces (`cashflows.py`):
  ```python
  @dataclass(frozen=True)
  class Flow:
      on: date
      direction: str      # "in" | "out"
      amount: Decimal     # > 0
      currency: str
      source: str         # "trading212_api" | "zerodha_ledger"

  @dataclass(frozen=True)
  class FlowHistory:
      account: str        # store.T212_ACCOUNT / store.ZERODHA_ACCOUNT
      currency: str
      flows: list[Flow]   # sorted by date
      archive_date: date  # archive the inputs came from
      complete: bool
      notes: list[str]
      @property first_on -> Optional[date]
      @property last_on -> Optional[date]
  ```
- Produces (`trading212.py`): `Trading212Client.get_with_budget(path: str, budget: float) -> tuple[bytes, float]`. It returns the body and the seconds spent waiting. It retries 429 repeatedly, using `_retry_after`, while the total wait stays within `budget`. Other statuses raise `Trading212Error(_explain(...))`, as `get` does. For a 403 on a history path the message must name the `history:transactions` permission.
- Produces (`t212_transactions.py`):
  - `TRANSACTIONS_PATH = "/equity/history/transactions?limit=50"`
  - `fetch_transaction_pages(client: Trading212Client, *, wait_budget: float = 300.0) -> list[bytes]`. It follows `nextPagePath` until null, and strips a leading `/api/v0` from it before calling the client. The budget is shared across pages.
  - `archive_transactions(pages: list[bytes], directory: Path) -> None`. Writes `page-001.json`, `page-002.json` and so on.
  - `load_transactions(directory: Path) -> list[bytes]`. Reads the pages in name order.
  - `parse_transactions(pages: list[bytes], account_currency: str) -> tuple[list[Flow], list[str]]`. Returns the flows and the notes. It raises `TransactionsParseError(ValueError)` when a page isn't JSON or lacks `items`.
  - The direction comes from `type`, with the absolute `amount`. For `TRANSFER` the sign decides: positive = in. Currency is `item.get("currency", account_currency)`, and `on` is the UTC date of `dateTime`.
- Fixture: `page(items, next_path=None) -> bytes` and `item(type, amount, when="2026-01-05T10:00:00Z", reference="REF0000000001") -> dict`.

- [ ] **Step 1: Write the failing tests** in `test_t212_transactions.py`:
  - `test_types_map_to_directions`: DEPOSIT 100 → in 100; WITHDRAW −40 → out 40; TRANSFER 25 → in 25; TRANSFER −10 → out 10; FEE −1 → no flow. The notes are empty.
  - `test_unknown_type_is_a_note`: type `"BONUS"` → no flow, and one note containing `"BONUS"`.
  - `test_paging_follows_next_path`: a fake transport serves three pages, the first `nextPagePath` being `"/api/v0/equity/history/transactions?cursor=2&limit=50"`. Assert 3 pages are returned and the requested URLs end with `cursor=2&limit=50` and `cursor=3&limit=50`.
  - `test_repeated_429_waits_within_budget`: the transport returns 429 twice and then 200, with header `x-ratelimit-reset` = clock + 10. The fake sleep records the waits; assert the page is returned and the waits sum to ≤ budget.
  - `test_429_beyond_budget_raises`: the budget is 5 and the reset is +60, so `Trading212Error` is raised.
  - `test_403_names_history_permission`: a 403 raises `Trading212Error` whose message contains `"history:transactions"`.
  - `test_empty_history_parses_to_no_flows`: one page with `items: []` → `([], [])`.
  - `test_archive_roundtrip`: `archive_transactions` followed by `load_transactions` returns identical bytes in order.
- [ ] **Step 2: Run** `cd backend && venv/bin/python -m pytest tests/test_t212_transactions.py -v`. Expected: FAIL (module not found).
- [ ] **Step 3: Implement** `cashflows.py`, `get_with_budget` and `t212_transactions.py` per Interfaces.
- [ ] **Step 4: Run** the same command. Expected: all PASS. Then run the full suite: `venv/bin/python -m pytest -q`, which must be green.
- [ ] **Step 5: Commit** `M19: Trading 212 transactions fetch, archive and parser`.

### Task 2: Zerodha ledger parser and joiner

**Files:**
- Create: `backend/portfolyzer/sources/zerodha_ledger.py`
- Create: `backend/tests/zerodha_ledger_fixture.py`
- Create: `backend/tests/test_zerodha_ledger.py`

**Interfaces:**
- Consumes: `Flow` (Task 1).
- Produces:
  ```python
  LEDGER_COLUMNS = ("particulars", "posting_date", "cost_center", "voucher_type", "debit", "credit", "net_balance")
  @dataclass(frozen=True)
  class LedgerRow: on: date; voucher_type: str; particulars: str; debit: Decimal; credit: Decimal; balance: Decimal
  @dataclass(frozen=True)
  class Ledger: name: str; opening: Decimal; closing: Decimal; rows: list[LedgerRow]
  class LedgerError(ValueError): problems: list[str]
  def parse_ledger(body: bytes, name: str, *, today: date) -> Ledger
  @dataclass(frozen=True)
  class JoinedLedger:
      opening: Decimal; rows: list[LedgerRow]; notes: list[str]
      def balance_at(self, day: date) -> Decimal      # balance of last row with on <= day, else opening
      def flows_until(self, day: date) -> list[Flow]  # in/out rows with on <= day, currency "INR", source "zerodha_ledger"
      first_on / last_on: Optional[date] properties
  def join_ledgers(ledgers: list[Ledger]) -> JoinedLedger
  ```
- **Parsing rules:**
  - Decode with `utf-8-sig`.
  - The first row must be `Opening Balance` and the last `Closing Balance`, with no date. Dated rows lie between them.
  - The checks are listed in the spec under "Integrity checks". Every failure is gathered into `LedgerError.problems`, never raised at the first one.
- **Join algorithm.** The signature doesn't settle this, so follow it exactly:
  1. Sort the ledgers by first row date. A ledger with no rows sorts by name and contributes only its opening.
  2. Start from the first ledger's opening and rows.
  3. For each further ledger, drop the rows already present, counting duplicates. Two rows are the same when the whole `LedgerRow` tuple matches, including the balance.
  4. Append the remaining rows. Stable-sort all rows by date, so the order within each file is kept.
  5. Walk the merged rows from the opening. Each `balance` must equal the previous balance + credit − debit. A row where it doesn't means a gap: raise `LedgerError([f"gap in the Zerodha ledgers between {prev_date} and {row.on}"])`.
  6. Notes: a non-zero first opening gives the spec's "starts on <date> with money already in the account…" note. An unknown voucher type gives one note per type.
- Fixture: `ledger_csv(rows, opening="0.00", bom=False, crlf=False) -> bytes` and `receipt(on, amount, balance)`, `payment(...)`, `settlement(...)`, `charge(...)` row helpers with synthetic particulars ("Funds added using UPI from ZZ9999 with reference number REF0000000001").

- [ ] **Step 1: Write the failing tests:**
  - `test_receipts_and_payments_are_flows`: one receipt of 1000, one settlement of −600, one payment of 200 → `flows_until` gives [in 1000, out 200].
  - `test_balance_mismatch_rejected`: the closing balance doesn't match → `LedgerError`, and the problems mention "closing balance".
  - `test_broken_running_balance_rejected`: a problem names the row's date.
  - `test_missing_column_rejected` and `test_future_date_rejected` (with `today=date(2026,12,21)` and a row dated 2026-12-22).
  - `test_bom_and_crlf_parse_identically`: the parsed `Ledger` objects are equal for a plain and a BOM+CRLF version.
  - `test_nonzero_opening_marks_partial_note`.
  - `test_unknown_voucher_type_is_a_note`.
  - `test_join_overlap_counted_once`: two files share their last and first two rows → `flows_until` has no duplicates.
  - `test_join_gap_rejected`: the second file's opening doesn't continue the first → `LedgerError` with "gap".
  - `test_balance_at`:
    - before the first row → opening;
    - on a row's date → that row's balance (the last of that day);
    - between rows → the previous row's balance.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/test_zerodha_ledger.py -v`. Expected: FAIL (module not found).
- [ ] **Step 3: Implement** `zerodha_ledger.py`.
- [ ] **Step 4: Run** it again. Expected: PASS, and the full suite is green.
- [ ] **Step 5: Commit** `M19: Zerodha ledger parser and joiner`.

### Task 3: Historical ECB rates

**Files:**
- Modify: `backend/portfolyzer/fx.py`
- Test: `backend/tests/test_fx_and_valuation.py` (add tests) and `backend/tests/ecb_fixture.py` (allow several dates)

**Interfaces:**
- Produces:
  - `HISTORY_LOOKBACK_DAYS = 10`
  - `fetch_ecb_history(start: date, end: date, needed: Iterable[str] = (), *, timeout: float = 30) -> bytes`. Same URL template and fixed currency list; the request starts at `start - HISTORY_LOOKBACK_DAYS`.
  - `EcbHistoryFetcher = Callable[[date, date, Iterable[str]], bytes]`
  - `@dataclass(frozen=True) class FxHistory: by_date: dict[date, dict[str, Decimal]]`, with method `rate_on(currency: str, day: date) -> Optional[Decimal]`. It returns 1 for EUR, otherwise the latest rate on or before `day`, otherwise `None`.
  - `parse_ecb_history(body: bytes | str) -> FxHistory`. It shares the row parsing with `parse_ecb_csv`: extract `_rows_by_date(text) -> dict[date, dict[str, Decimal]]`, and leave `parse_ecb_csv`'s behaviour unchanged.

- [ ] **Step 1: Write the failing tests:**
  - `test_history_rate_on_weekend_uses_friday`
  - `test_history_rate_before_first_date_is_none`
  - `test_history_eur_is_one`
  - `test_fetch_history_url_starts_ten_days_early`: monkeypatch `urllib.request.urlopen` to capture the URL, then assert `startPeriod=2025-12-26` for start `2026-01-05`.
  - The existing `parse_ecb_csv` tests are unchanged.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/test_fx_and_valuation.py -v`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** per Interfaces.
- [ ] **Step 4: Run** it again. Expected: PASS, and the full suite is green.
- [ ] **Step 5: Commit** `M19: historical ECB rates`.

### Task 4: Pure returns calculation

**Files:**
- Create: `backend/portfolyzer/returns.py`
- Create: `backend/tests/test_returns.py`

**Interfaces:**
- Consumes: `FlowHistory` and `Flow` (Task 1), `FxHistory` (Task 3), `valuation.money`.
- Produces:
  ```python
  @dataclass(frozen=True)
  class AccountInput:
      name: str; currency: str
      value_local: Optional[Decimal]   # None when the account's value mixes currencies
      value_eur: Decimal
      value_partial: bool              # some holding unvalued
      history: Optional[FlowHistory]   # None = no cash-flow data for this account
  @dataclass(frozen=True)
  class AccountReturn:
      name: str; currency: str
      net_invested: Optional[Decimal]; value_now: Optional[Decimal]; gain: Optional[Decimal]; gain_pct: Optional[Decimal]
      net_invested_eur: Optional[Decimal]; value_now_eur: Decimal; gain_eur: Optional[Decimal]
      history: Optional[FlowHistory]; partial: bool; notes: list[str]
  @dataclass(frozen=True)
  class TotalReturn:
      net_invested: Optional[Decimal]; value_now: Optional[Decimal]; gain: Optional[Decimal]; gain_pct: Optional[Decimal]
      partial: bool; notes: list[str]
  @dataclass(frozen=True)
  class FlowRow: flow: Flow; account: str; amount_eur: Optional[Decimal]
  @dataclass(frozen=True)
  class Returns: accounts: list[AccountReturn]; total: TotalReturn; flows: list[FlowRow]  # flows newest first
  CAVEAT = "Gain is value now minus net invested. It is not yearly and not a rate of return; XIRR comes later. The EUR figures include currency moves."
  def compute(accounts: list[AccountInput], fx: Optional[FxHistory]) -> Returns
  ```
- **Rules** (spec, "Calculation"):
  - `gain_pct = (gain / net_invested * 100).quantize(Decimal("0.01"))`, only when `net_invested > 0`. Otherwise `None` with the note "net invested is zero or negative, so a gain % means nothing".
  - Each flow's EUR amount is `money(amount / rate_on(currency, on))`, and `net_invested_eur` is the sum of the rounded rows.
  - Any missing rate makes that account's `net_invested_eur` and `gain_eur` `None`, with the note "ECB history not available".
  - **Total:**
    - `None` (every field) when any account has `history is None` or a `None` EUR line. The note names the account.
    - Partial when any account is partial (`history.complete` false or `value_partial`).
    - Otherwise the sum of the account EUR lines, with `gain_pct` by the same rule.

- [ ] **Step 1: Write the failing tests:**
  - `test_net_invested_gain_and_pct`: in 1000 and out 200, value 880 → net 800, gain 80, pct 10.00.
  - `test_zero_or_negative_net_invested_has_no_pct`
  - `test_inr_flows_converted_on_their_day`: rates on 2026-01-02 (Fri) of 90, and a flow on 2026-01-04 (Sun) of 9000 → `amount_eur` 100.00.
  - `test_missing_rate_blanks_eur_line_and_total`
  - `test_partial_account_makes_total_partial`
  - `test_account_without_history_blanks_total` (Review Focus 5): the total fields are `None` and the note contains "Zerodha".
  - `test_empty_flows_with_value`: a T212 history with no flows, `complete=False` → net 0, gain = value, pct `None`, partial (Review Focus 1).
  - `test_mixed_currency_account_has_no_local_columns`
  - `test_flows_newest_first`
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/test_returns.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `returns.py`.
- [ ] **Step 4: Run** it again. Expected: PASS, and the full suite is green.
- [ ] **Step 5: Commit** `M19: pure returns calculation`.

### Task 5: Archive and build: cash flows into the snapshot

**Files:**
- Modify: `backend/portfolyzer/models.py` (new tables)
- Modify: `backend/portfolyzer/store.py`
- Modify: `backend/portfolyzer/refresh.py`
- Test: `backend/tests/test_refresh_cashflows.py` (new)

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces (models):
  - `CashFlow`: `id`, `snapshot_id` (FK, index), `account_id` (FK), `on: date`, `direction: str`, `amount: Decimal` (DecimalText), `currency`, `source: str`.
  - `CashFlowSource`: `id`, `snapshot_id` (FK, index), `account_id` (FK), `archive_date: date`, `first_on: Optional[date]`, `last_on: Optional[date]`, `complete: bool`, `notes: Optional[str]` (newline-joined). It is unique on (`snapshot_id`, `account_id`).
- Produces (store): `replace_snapshot(..., cash_flows: Sequence[FlowHistory] = (), zerodha_cash: Optional[Decimal] = None)`.
  - It deletes the old `CashFlow` and `CashFlowSource` rows with the old snapshot.
  - When `zerodha_cash` is not `None`, it adds a Zerodha INR `CashBalance` row.
  - The "Zerodha cash is not imported" comment is removed.
- Produces (refresh):
  - `refresh(..., ledger_files: Sequence[Path] = (), fetch_ecb_history: Optional[EcbHistoryFetcher] = None)`
  - `Result` gains `cashflows: dict[str, str]` (account name → one-line status for the CLI and panel).
  - `latest_ledger_files(inbox: Path) -> list[Path]` returns every `ledger-*.csv`, sorted by modification time.
- **Archive layout:**
  - `trading212/transactions/page-NNN.json`
  - `zerodha/ledger/NN.csv`, ordered by first entry date. Read each file leniently for ordering; an unparsable file sorts last by name.
  - `fx/ecb-history.csv`
- **Manifest keys:**
  - `"transactions": {"from": "<archive date>"}`
  - `"ledger": [{"file": "01.csv", "saved_at": iso, "origin": "inbox" | "upload" | "archive:<date>"}]`
  - `"ledger_unchanged_since": "<date>"`, only when the set is byte-identical to the newest earlier archive's and the holdings export is newer
  - `"cashflow_notes": [...]`
- **Refresh step 1** (in memory, before staging):
  - Fetch the Trading 212 pages when `t212_client` is given. On `Trading212Error`, add a note.
  - Build the ledger set: the ledger files in the newest archive dated **on or before** `as_of` (Review Focus 4), plus `ledger_files`, with identical bytes counted once.
  - Find the earliest flow date from a lenient parse.
  - Call `fetch_ecb_history(earliest, as_of, currencies)` softly.
- **`build_from_archive`:**
  - **Trading 212:** when `trading212/transactions/` exists, parse it into a `FlowHistory`. It is complete only when the earliest in-flow is on or before the earliest `opened_at` among the snapshot's Trading 212 positions; otherwise add the spec's note.
  - **Zerodha:** when `zerodha/ledger/` exists and Zerodha holdings are present:
    - parse each file and join them, with `today` = the archive date;
    - take `flows_until(zerodha.as_of)` and cash `balance_at(zerodha.as_of)`;
    - it is complete unless one of these holds:
      - the opening isn't zero;
      - the newest `saved_at` date is before `zerodha.as_of`;
      - `ledger_unchanged_since` is set.
    - Each of those reasons gets its spec note, with dates.
    - A `LedgerError` gives the notes "Zerodha ledger ignored: …", no history and no cash.
  - The note "Zerodha cash is not tracked (not in the holdings export)" is added only when there is no Zerodha cash.
  - Cash-flow notes join the snapshot notes, prefixed "Trading 212:" or "Zerodha:".

- [ ] **Step 1: Write the failing tests** (made-up data; reuse `run()`, `t212_client` and `fake_ecb` from `test_refresh.py` by moving them into a shared `tests/refresh_helpers.py`, with the transport also serving the transactions path):
  - `test_refresh_archives_cashflow_inputs`: the archive contains `trading212/transactions/page-001.json`, `zerodha/ledger/01.csv` and `fx/ecb-history.csv`, and the manifest has a `ledger` entry with `saved_at`.
  - `test_build_stores_flows_and_sources`: the `CashFlow` rows equal the synthetic flows, and there is one `CashFlowSource` per account with `first_on` and `last_on`.
  - `test_zerodha_cash_is_balance_at_statement_date`: the ledger has a receipt after the holdings `AS_OF` date (2026-11-30). The `CashBalance` INR equals the balance on 2026-11-30, and that later receipt isn't in `CashFlow`.
  - `test_ledger_saved_before_statement_marks_partial`: set the file's modification time to 2026-11-20 → `complete` False, and the note names both dates.
  - `test_t212_position_older_than_first_deposit_marks_partial`
  - `test_rebuild_reproduces_cashflows`: refresh, then `rebuild` → identical `CashFlow`, `CashFlowSource` and `CashBalance` rows (extend `snapshot_rows`).
  - `test_weekend_first_deposit_gets_a_rate` (Review Focus 3): the earliest flow is on a Sunday. The fake history fetcher records `start`, the archive holds `ecb-history.csv`, and the report EUR line (Task 7) isn't needed here. Assert `FxHistory.rate_on` for that day is not `None`.
  - `test_no_ledger_keeps_not_tracked_note`
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/test_refresh_cashflows.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** the models, store and refresh changes per Interfaces.
- [ ] **Step 4: Run** it again, then the full suite (`test_refresh.py` must still pass unchanged apart from the helper move). Expected: PASS.
- [ ] **Step 5: Commit** `M19: cash flows archived and stored with each snapshot; Zerodha cash from the ledger`.

### Task 6: Soft failures, carry-forward and ledger backfill

**Files:**
- Modify: `backend/portfolyzer/refresh.py`
- Test: `backend/tests/test_refresh_cashflows.py`

**Interfaces:**
- Consumes: Task 5.
- Produces:
  - `backfill_ledgers(raw_root: Path, ledger_files: Sequence[Path], fetch_ecb_history: Optional[EcbHistoryFetcher]) -> list[tuple[str, list[str]]]` returns (archive name, notes) for each archive changed.
  - It adds `zerodha/ledger/` and the manifest `ledger` entry to every archive that has Zerodha holdings and no ledger, when the newest `saved_at` is on or after that archive's holdings statement date.
  - It adds `fx/ecb-history.csv` when that file is missing and flows exist.
  - It never touches other files.
- **Rules:**
  - **`--no-t212`:** the carried archive's `transactions/` folder is copied along with the positions.
  - **`--no-zerodha`:** the carried archive's `ledger/` folder is copied and `ledger_files` is ignored.
  - **A transactions fetch that fails while Trading 212 was refreshed:** copy `transactions/` from the newest earlier archive that has it, and set `manifest["transactions"]["from"]` to that date. The note is "Trading 212 deposits as of <date>: <reason>". With no earlier archive, there is no Trading 212 history and the note is kept.
  - **A failed ECB history fetch:** a note, no file.

- [ ] **Step 1: Write the failing tests:**
  - `test_transactions_403_still_saves_snapshot`: the snapshot exists, a note contains "history:transactions", and the earlier archive's flows are used, with `archive_date` = the earlier date.
  - `test_no_t212_carries_transactions` and `test_no_zerodha_carries_ledger`
  - `test_same_day_refresh_keeps_ledger_after_inbox_emptied` (Review Focus 4): the first refresh has the ledger; the second, the same day with no `ledger_files`, still has `zerodha/ledger/01.csv` and the same flows.
  - `test_unchanged_ledger_with_newer_holdings_marks_partial`
  - `test_ledger_backfill_adds_to_older_archives`: two archives without a ledger, then backfill and rebuild. Each snapshot's Zerodha `CashBalance` is the balance at its own statement date, and the T212 files are byte-identical before and after.
  - `test_ecb_history_failure_is_soft`
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/test_refresh_cashflows.py -v`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** it again, then the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `M19: cash flows fail softly, carry forward, ledger backfill`.

### Task 7: Report section and API

**Files:**
- Modify: `backend/portfolyzer/report.py`
- Test: `backend/tests/test_returns_report.py` (new)

**Interfaces:**
- Consumes: Task 4 `compute` and Task 5 tables and archive.
- Produces: `report.portfolio(...)` keys:
  - `"returns"`: the JSON shape in the spec's "Report and API" section, with Decimal values via `_s`, `history` from `CashFlowSource`, and `caveat` = `returns.CAVEAT`;
  - `"returns_note"`: `None`, or, when no account has a `CashFlowSource` row, the text "No deposit history yet: add the history:transactions permission to the Trading 212 API key and drop the Zerodha ledger CSV into data/inbox/, then refresh." In that case `returns` is `None`.
- **`AccountInput` per account:**
  - `value_local`: the same rule as `_net_worth`'s local total, so the account's own currency when its holdings and cash share it, else `None`.
  - `value_eur`: `eur_total`.
  - `value_partial`: any unvalued holding in that account.
- **FX history:** loaded from the snapshot's archive `fx/ecb-history.csv`, resolving the archive like `_net_worth` does. A missing file gives `None`.
- `GET /api/portfolio` carries it unchanged.

- [ ] **Step 1: Write the failing tests:**
  - `test_report_returns_shape` (keys and string values for a seeded snapshot)
  - `test_report_returns_null_without_data` (the note text is as above)
  - `test_zerodha_missing_total_dash` (Review Focus 5)
  - `test_api_portfolio_includes_returns` (via `client`)
  - `test_strategy_section_unchanged_by_zerodha_cash`: the same seeded snapshot, with and without a Zerodha `CashBalance` row, gives an identical `strategy` section (spec: strategy weights leave cash out; new Zerodha money stays manual).
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/test_returns_report.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `_returns(session, snap, valuation, account_rows) -> tuple[Optional[dict], Optional[str]]` and wire it into `portfolio()`.
- [ ] **Step 4: Run** it again, then the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `M19: returns section in the report and API`.

### Task 8: CLI and browser refresh API

**Files:**
- Modify: `backend/portfolyzer/__main__.py`
- Modify: `backend/refresh_api.py`
- Test: `backend/tests/test_config_and_cli.py` and `backend/tests/test_refresh_api.py` (add tests)

**Interfaces:**
- Consumes: Tasks 5–7.
- **CLI:**
  - `refresh --ledger FILE` (`action="append"`). The default is `latest_ledger_files(INBOX)`, and `--no-zerodha` passes `()`. Pass `fetch_ecb_history=fx.fetch_ecb_history`.
  - New `ledger-backfill` command: `backfill_ledgers(RAW_DIR, latest_ledger_files(INBOX), fetch_ecb_history)`, print per archive, then `rebuild_cmd`.
  - The refresh summary adds one line per account from `report.portfolio(session)["returns"]`: `"  <name>: net invested <x> <ccy>, gain <y> <ccy> (<pct>%)"`, or the reason when it isn't available.
  - `t212-fetch` prints the transaction count and date range, never amounts.
- **API:**
  - `RefreshDeps.fetch_ecb_history: Optional[Callable] = None`, wired in `refresh_deps()`.
  - `GET /api/refresh/info` adds `"ledger_files": [{"name": str, "modified": iso}]` (inbox) and `"ledger_archived_from": Optional[str]` (the newest archive date with `zerodha/ledger/`).
  - `POST /api/refresh` adds `ledger: Optional[UploadFile] = File(None)`:
    - It must be `.csv`, otherwise 415, with step `"ledger"`.
    - It may be at most 1 MB, otherwise 413.
    - It is written to `workdir/ledger-upload.csv` and passed together with the inbox files.
    - `skip_zerodha` ignores it.
  - The response `steps` gains `{"step": "cashflows", "status": "ok" | "warning", "detail": ...}` built from `result.cashflows`.

- [ ] **Step 1: Write the failing tests:**
  - `test_refresh_cli_passes_all_inbox_ledgers`
  - `test_refresh_cli_no_zerodha_passes_no_ledgers`
  - `test_ledger_backfill_cli_rebuilds`
  - `test_info_lists_ledger_files`
  - `test_upload_ledger_csv`
  - `test_upload_ledger_wrong_type_415`
  - `test_upload_ledger_too_large_413`
  - `test_cashflow_step_in_response`
  - `test_ledger_upload_requires_write_header` (the write guard still applies)
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/test_config_and_cli.py tests/test_refresh_api.py -v`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** it again, then the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `M19: CLI --ledger, ledger-backfill, refresh API ledger upload`.

### Task 9: Returns tab and refresh panel

**Files:**
- Create: `frontend/client/src/Returns.jsx`
- Modify: `frontend/client/src/App.jsx` (`TABS` gets `{ key: 'returns', title: 'Returns' }` after `networth`, plus the render line)
- Modify: `frontend/client/src/RefreshPanel.jsx`
- Modify: `frontend/client/src/App.css`, only if new classes are needed

**Interfaces:**
- Consumes: `data.returns` and `data.returns_note` (Task 7), and `ledger_files` and `ledger_archived_from` from `/api/refresh/info` (Task 8).
- Uses `useFormat()`'s `money` and `hidden`, plus `signedPercent`, `signClass` and `day` from `format.js`. It does no arithmetic on amounts.
- **Layout:** follow the spec's "Returns tab" section and its sketch exactly:
  - the account table, with a second EUR line for non-EUR accounts and a total row;
  - the colour rule: neutral within ±1%;
  - one history line per account, showing the full notes;
  - the caveat in small text;
  - the flow list, newest first, with an account filter and a "Show as table" toggle consistent with other tabs;
  - the `returns_note` banner when `returns` is `null`.
- **RefreshPanel:**
  - Below the holdings dropzone, a line listing the ledger files it will use: the inbox names with their saved dates, plus "earlier ledgers from the snapshot of <date>".
  - A second small dropzone accepting `.csv`, appended to the form as `ledger`.
  - It is disabled when Zerodha is skipped.

- [ ] **Step 1: Implement** `Returns.jsx`, the tab and the panel changes.
- [ ] **Step 2: Run** `cd frontend/client && npm run lint && npm run build`. Expected: no errors.
- [ ] **Step 3: Browser check.**
  - Run `make dev` with a test DB built from synthetic data, not the real archive: `PORTFOLYZER_DB=<scratch>/demo.db` seeded by the Task 7 test seed or a small script in the scratchpad.
  - Open `http://localhost:5173/?private=1`.
  - Confirm that:
    - the Returns tab renders;
    - amounts show `€•••` while percentages and dates stay visible;
    - pressing `h` shows the amounts;
    - the account filter works;
    - a `null` `returns` shows the note.
  - Then open the refresh panel and confirm the ledger line and the second dropzone. Don't run a real refresh.
- [ ] **Step 4: Commit** `M19: Returns tab; refresh panel lists and accepts ledger files`.

### Task 10: Privacy coverage, docs and skills

**Files:**
- Test: `backend/tests/test_privacy_check.py`
- Modify: `README.md`
- Modify: `.claude/skills/portfolio-review/SKILL.md`
- Modify: `.claude/skills/portfolio-strategy/SKILL.md`
- Modify (local, gitignored, not committed): `plan.md`

- [ ] **Step 1: Write the failing tests** following the existing `private` fixture:
  - `test_archived_ledger_values_are_tokens`: a synthetic `data/raw/2026-12-21/zerodha/ledger/01.csv` containing `REF0000000009` → the token is present.
  - `test_archived_transactions_values_are_tokens`: `data/raw/2026-12-21/trading212/transactions/page-001.json` with reference `REF0000000008` → the token is present.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/test_privacy_check.py -v`. Expected: PASS without code changes, since the existing walk covers `data/`. If they fail, fix `tools/privacy_check.py`.
- [ ] **Step 3: Update the docs** per the spec's "Docs and skills" section:
  - **README:**
    - add the Returns tab under Dashboard;
    - add the ledger download and `make refresh` to the monthly routine;
    - add the new key permission to the `T212_API_KEY` row;
    - add the `--ledger` and `ledger-backfill` commands to Run;
    - state that Zerodha cash comes from the ledger, and is untracked only without one;
    - change the XIRR limitation to "coming in step 2";
    - add the ledger to Supported import formats.
  - **Review skill:** rule 3 becomes "report the Returns section's gain with its caveat and completeness; never present a change between two snapshots as a return".
  - **Strategy skill:** may quote the gain; web searches still never contain figures.
  - **`plan.md`:**
    - the History and Dashboard rows get the 2026-12-21 reversal;
    - add M19 to the milestones;
    - list the eight steps under open items.
- [ ] **Step 4: Run** `make test` and `make privacy-check`. Expected: green and clean.
- [ ] **Step 5: Commit** `M19: privacy coverage for cash-flow files; README and skills for Returns` (plan.md excluded).
