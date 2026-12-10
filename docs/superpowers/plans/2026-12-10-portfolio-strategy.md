# Portfolio Strategy (M15) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A written, local investment strategy (`config/strategy.yaml`), a tested `strategy` section in `make report` (drift, limit breaches, new-money split, journal status), and a `portfolio-strategy` Claude Code skill that runs setup, monthly checks and quarterly research against it.

**Architecture:** A new pure module `backend/portfolyzer/strategy.py` loads/validates the strategy file and computes everything numeric from a small `Inputs` value that `report.portfolio()` builds from data it already has (valuation, tags, look-through). The report gains one key, `strategy` (null when no file). The skill does the conversation, judgement and web research; it never recomputes numbers. The privacy check learns to treat identifiers in the strategy file and journal as private.

**Tech Stack:** Python 3.11, SQLModel, PyYAML, pytest (existing). No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-10-portfolio-strategy-design.md` (approved 2026-12-10). Read it before starting; this plan argues from it.

## Global Constraints

- Money and weights are `Decimal`, never `float`. Output serialises as strings (reuse `report._s`). Weights/targets/bands/gaps in the **output are ratios** (0.30), like the existing report; in the **file they are percent** (30).
- Missing is not zero: unvalued and unclassified holdings are never counted; they are listed in `excluded`.
- Base for all weights = EUR value of **valued, classified holdings**. Cash is not in the base.
- Limits apply per company (ISIN, merged across accounts, listings and ETFs by look-through), never to funds. Above limit → `stop_adding`; above limit × `sell_margin` (default `1.25`) → `sell_flag`.
- New money: Trading 212 cash in the snapshot minus `cash_buffer_eur` (default `0`), split over the primary dimension (default `region`); an optional INR amount (`--zerodha-new-money`) gets a second split over `zerodha_buckets` (default `[india]`). Splits never suggest selling and their rounded parts sum exactly to the amount.
- Quarterly nudge after **95** days since the last quarterly journal entry.
- Tests use synthetic data only. Tests must never read `config/strategy.yaml` or `data/strategy/` (env overrides `PORTFOLYZER_STRATEGY`, `PORTFOLYZER_JOURNAL` set in `conftest.py`).
- No dashboard/frontend changes. No new tables, no schema change.
- Every commit goes through the privacy hook (`make install` enabled it). Never `--no-verify`.
- Branch: `m15-strategy`, created from `m14-snapshot-versions` **after** the user has committed M14 (ask them; don't commit their work unasked).

## Review Focus

1. **Hand-written weights in the wrong unit** (fractions `0.3` instead of `30`, or summing to 99.9): a clear problem naming the dimension and the sum, never silent nonsense. Test in Task 1.
2. **Stale cash in a minor version** (Trading 212 carried forward): the new-money split must say its cash is not from this refresh (`cash_refreshed: false`, `cash_data_as_of`). Test in Task 5.
3. **A bucket that is held but not targeted** (e.g. a new region appears): counted in the base, status `untargeted`, never receives new money. Test in Task 2/3.
4. **Empty base** (everything unclassified or unvalued): no division by zero; `drift`/`new_money` null with a reason. Test in Task 2.
5. **Hand-edited or corrupt journal JSON**: reported in `journal.problems`, rest of the report unaffected. Test in Task 4.

---

### Task 0: Branch

- [ ] **Step 1:** Confirm with the user that M14 is committed (`git status` shows no M14 changes). Then `git switch -c m15-strategy`.
- [ ] **Step 2:** `git add docs/superpowers/specs/2026-12-10-portfolio-strategy-design.md docs/superpowers/plans/2026-12-10-portfolio-strategy.md && git commit -m "M15: strategy design and plan"`.

---

### Task 1: Strategy file — loading, validation, example

**Files:**
- Create: `backend/portfolyzer/strategy.py` (loader part)
- Create: `config/strategy.example.yaml` (made-up content)
- Modify: `backend/tests/conftest.py` (env overrides)
- Test: `backend/tests/test_strategy.py`

**Interfaces:**
- Produces:
  - `strategy.DEFAULT_PATH: Path` = env `PORTFOLYZER_STRATEGY` or `REPO_ROOT/config/strategy.yaml`
  - `strategy.JOURNAL_DIR: Path` = env `PORTFOLYZER_JOURNAL` or `REPO_ROOT/data/strategy/reviews`
  - `strategy.TARGET_DIMENSIONS = ("asset_class", "region", "exposure_currency", "sector")`
  - `@dataclass(frozen=True) Target(weight: Decimal, band: Decimal)` — ratios
  - `@dataclass(frozen=True) Strategy(profile: dict[str, str], targets: dict[str, dict[str, Target]], max_company: Optional[Decimal], max_sector: Optional[Decimal], sell_margin: Decimal, primary_dimension: str, cash_buffer_eur: Decimal, zerodha_buckets: tuple[str, ...], theses: dict[str, str], watchlist: list[dict], changes: list[dict])` — limits as ratios
  - `load_strategy(path: Path = DEFAULT_PATH) -> tuple[Optional[Strategy], list[str]]`

File format (percent in the file):

```yaml
profile: {goals: "...", horizon: "...", risk: "...", notes: "..."}   # free text, all optional
targets:                     # any of asset_class, region, exposure_currency, sector
  region:
    india:  {weight: 30, band: 5}
    global: {weight: 50, band: 5}
    us:     {weight: 20}     # band defaults to 5
limits: {max_company: 10, max_sector: 30, sell_margin: 1.25}          # all optional
new_money: {primary_dimension: region, cash_buffer_eur: 0, zerodha_buckets: [india]}  # defaults shown
theses: {US0000TEST01: "why I hold it"}                               # keyed by ISIN
watchlist: [{name: "...", isin: optional, symbol: optional, broker: trading212|zerodha, note: "...", added: 2026-12-10}]
changes: [{date: 2026-12-10, change: "created"}]
```

Rules: missing file → `(None, [])`. Bad YAML / not a mapping → `(None, [message])`. Unknown top-level key → problem. Per target dimension, a problem drops **that dimension only** (keeps the rest): unknown dimension; bucket key not in the tag vocabulary (`tags.REGIONS`, `tags.ASSET_CLASSES`, ISO-4217 for currency, `tags.SECTORS` for sector); weight/band not a number or negative; weights not summing to exactly 100. Bad limit → that limit `None` + problem; `sell_margin < 1` → default + problem. `primary_dimension` not among valid targets → problem (new money later reports why it is null). Theses keys must be valid ISINs (`tags.ISIN_RE`). Numbers parsed with `numbers.to_decimal`.

- [ ] **Step 1: Write failing tests** in `backend/tests/test_strategy.py`:
  - `test_missing_file_is_not_a_problem`: `load_strategy(tmp_path/"none.yaml") == (None, [])`.
  - `test_loads_example_file`: loading `config/strategy.example.yaml` gives no problems, `primary_dimension == "region"`, `sell_margin == Decimal("1.25")`, and region targets' weights sum to `Decimal(1)`.
  - `test_percent_becomes_ratio_and_band_defaults`: `{india: {weight: 30}}`-style file → `Target(Decimal("0.3"), Decimal("0.05"))`.
  - `test_fraction_weights_are_reported` (Review Focus 1): region weights `0.3, 0.5, 0.2` → `"region" not in s.targets` and a problem containing `"region"`, `"add up to 1"` and `"percent"`.
  - `test_unknown_bucket_drops_only_that_dimension`: region has `mars`, currency valid → region dropped with a problem naming `mars`; `exposure_currency` kept.
  - `test_bad_limits_fall_back`: `max_company: -5`, `sell_margin: 0.9` → `max_company is None`, `sell_margin == Decimal("1.25")`, two problems.
  - `test_invalid_yaml_and_unknown_keys`: `"targets: ["` → `(None, [msg])`; top-level `targts:` → problem mentioning `targts`.
- [ ] **Step 2:** Run `cd backend && venv/bin/python -m pytest tests/test_strategy.py -v` → FAIL (module missing).
- [ ] **Step 3:** Add to `conftest.py` next to `PORTFOLYZER_TAGS`: `PORTFOLYZER_STRATEGY = <tmpdir>/strategy.yaml`, `PORTFOLYZER_JOURNAL = <tmpdir>/reviews`. Write `config/strategy.example.yaml` (header comment like `instruments.example.yaml`: "all names and ISINs are made up", explains each field and that the real file is private). Implement the loader per the rules above, following `tags.load_tags` style.
- [ ] **Step 4:** Run the tests → PASS. Run `make test` → all pass.
- [ ] **Step 5:** Commit: `git add backend/portfolyzer/strategy.py backend/tests/test_strategy.py backend/tests/conftest.py config/strategy.example.yaml && git commit -m "M15: strategy file loader and example"`.

---

### Task 2: Drift and limit breaches

**Files:**
- Modify: `backend/portfolyzer/strategy.py`
- Test: `backend/tests/test_strategy.py`

**Interfaces:**
- Consumes: `Strategy`, `Target` (Task 1).
- Produces:
  - `@dataclass(frozen=True) Inputs(buckets: dict[str, dict[str, Decimal]], base_eur: Decimal, sectors: dict[str, Decimal], companies: dict[str, tuple[str, Decimal]], excluded: list[dict], t212_cash_eur: Optional[Decimal], cash_data_as_of: Optional[str], cash_refreshed: Optional[bool], inr_per_eur: Optional[Decimal], held: dict[str, str])`
    - `buckets`: dimension (`asset_class`/`region`/`exposure_currency`) → bucket → EUR, over the base only.
    - `sectors`: sector → EUR with look-through, over the base, placeholders included (`Funds (not split)` etc.).
    - `companies`: company key (ISIN, or symbol if no ISIN) → (name, EUR with look-through), base only, funds never appear.
    - `held`: ISIN → name of held, classified holdings.
  - `drift(targets: dict[str, Target], values: dict[str, Decimal], base: Decimal) -> list[dict]` — rows `{key, eur_value, weight, target, band, gap, gap_eur, status}`; `status` ∈ `under | over | ok | untargeted`; `gap = weight - target`; `gap_eur = eur_value - target × base`; targeted buckets with no holding appear with `eur_value 0`; sorted by `gap` ascending (most underweight first). Strings via a local `_s` (same as `report._s`).
  - `sector_drift(targets, sectors: dict[str, Decimal]) -> dict` — `{rows: drift(...) over known GICS sectors with base = their sum, unknown_weight: placeholders / all sectors}`.
  - `breaches(strategy: Strategy, inputs: Inputs) -> list[dict]` — `{kind: company|sector, key, name, weight, limit, excess_eur, action: stop_adding|sell_flag}`; sector breaches over known GICS sectors only; base `inputs.base_eur`; sorted by `weight` desc.

- [ ] **Step 1: Write failing tests:**
  - `test_drift_statuses`: base 1000; targets india 30±5, global 50±5, us 20±5; values india 200, global 500, us 250, taiwan 50 → india `under` (gap `-0.1`, gap_eur `-100`), global `ok`, us `ok` (0.25 is inside 0.20±0.05 inclusive), taiwan `untargeted` (Review Focus 3); first row is india.
  - `test_targeted_bucket_with_nothing_held`: targets include europe 10, values have none → row `eur_value "0"`, status `under`.
  - `test_sector_drift_ignores_placeholders`: sectors IT 300, Financials 100, "Funds (not split)" 600; targets IT 50, Financials 50 → IT weight `0.75`, `unknown_weight "0.6"`.
  - `test_company_limit_is_soft_then_sell`: max_company 10 %, base 1000: A 110 → `stop_adding`; B 130 → `sell_flag` (130 > 125); C 100 → no breach; excess_eur for B = `30`.
  - `test_sector_limit`: max_sector 30 %, IT 400 of base 1000 → `sell_flag` (0.4 > 0.375).
  - `test_empty_base_returns_reason` (Review Focus 4): base 0 → `drift(...)` returns `[]` and does not raise; `breaches` returns `[]`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement `Inputs`, `drift`, `sector_drift`, `breaches`. Bands are inclusive.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `"M15: strategy drift and limit breaches"`.

---

### Task 3: New-money split

**Files:**
- Modify: `backend/portfolyzer/numbers.py` (move rounding helper here)
- Modify: `backend/portfolyzer/report.py` (use the moved helper), `backend/tests/test_lookthrough.py` (import path)
- Modify: `backend/portfolyzer/strategy.py`
- Test: `backend/tests/test_strategy.py`

**Interfaces:**
- Produces:
  - `numbers.round_to_total(parts: dict[str, Decimal], total: Decimal, step: Decimal = Decimal("0.01")) -> dict[str, Decimal]` — `report._round_to_total` moved unchanged apart from `step`; `report` and `test_round_to_total_is_exact` use it.
  - `split_new_money(amount: Decimal, targets: dict[str, Target], values: dict[str, Decimal], base: Decimal, eligible: Iterable[str]) -> Optional[dict[str, Decimal]]` — unrounded EUR per bucket; `None` if no eligible bucket has a target > 0.

Algorithm (not determined by the tests alone):

```
B' = base + amount
E  = eligible buckets with target weight > 0
d_i = max(0, t_i·B' − v_i)            for i in E
if Σd == 0:      a_i = amount · t_i / Σt_E
elif Σd ≥ amount: a_i = amount · d_i / Σd
else:            a_i = d_i + (amount − Σd) · t_i / Σt_E
```

- [ ] **Step 1: Write failing tests:**
  - `test_split_fills_biggest_gap_first`: base 1000, targets india 30 / global 50 / us 20, values 200/500/300, amount 100 → B' 1100, d = {india 130, global 50, us 0}, Σd 180 ≥ 100 → india `72.22…`, global `27.77…`, us `0`.
  - `test_split_small_gaps_then_by_target`: amount 1000 with the same values → each gets its deficit, the rest by target; parts sum to exactly 1000.
  - `test_split_only_eligible`: eligible `["india"]` → all money to india.
  - `test_untargeted_never_gets_money` (Review Focus 3): values include taiwan 50 (no target) → taiwan not in the result.
  - `test_no_eligible_target_returns_none`: eligible `["taiwan"]` → `None`.
  - `test_round_to_total_step`: `round_to_total({"a": Decimal("1.5"), "b": Decimal("1.5")}, Decimal("3"), Decimal("1"))` sums to `3`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Move the helper, implement `split_new_money`.
- [ ] **Step 4:** Run `make test` → all PASS (look-through tests still green after the move).
- [ ] **Step 5:** Commit `"M15: new-money split; rounding helper moved to numbers"`.

---

### Task 4: Journal status

**Files:**
- Modify: `backend/portfolyzer/strategy.py`
- Test: `backend/tests/test_strategy.py`

**Interfaces:**
- Produces: `journal_status(journal_dir: Path, today: date) -> dict` →
  `{reviews: int, last_review: {date, kind} | None, last_quarterly: str | None, days_since_quarterly: int | None, quarterly_due: bool, open_suggestions: [suggestion + {"review_date": ...}], problems: [str]}`.
  `quarterly_due` is true when there is no quarterly review or `days_since_quarterly > 95`.

Journal file (written by the skill, one per review): `data/strategy/reviews/YYYY-MM-DD-<monthly|quarterly>.json`:

```json
{"date": "2026-12-15", "kind": "quarterly", "snapshot_version": "3", "summary": "…",
 "suggestions": [{"id": "2026-12-15-1", "action": "buy|add|trim|sell|diversify|hold",
   "instrument": "…", "isin": null, "symbol": null, "broker": "trading212|zerodha",
   "size": "…", "reason": "…", "rule": "…", "risk": "…", "confidence": "low|medium|high",
   "sources": ["https://…"], "status": "open|done|skipped", "user_note": null}]}
```

Missing directory → `reviews 0`, `quarterly_due true`, no problems. A file that isn't valid JSON or lacks `date`/`kind` → a problem naming the file, file skipped.

- [ ] **Step 1: Write failing tests:**
  - `test_journal_empty_dir`: nonexistent dir → `{reviews: 0, last_review: None, quarterly_due: True, open_suggestions: [], problems: []}` (subset check).
  - `test_journal_open_suggestions_and_due`: quarterly on 2026-08-01 with one `open` and one `done`; monthly on 2026-11-01 with one `open`; today 2026-11-10 → 2 open suggestions with their `review_date`, `last_review.kind == "monthly"`, `days_since_quarterly == 101`, `quarterly_due True`.
  - `test_journal_not_due_within_95_days`: quarterly 2026-10-01, today 2026-12-01 → `quarterly_due False`.
  - `test_corrupt_journal_is_reported` (Review Focus 5): one file `"{"` → problem with its file name; the valid file still counted.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `"M15: decision journal status"`.

---

### Task 5: `strategy` section in the report and CLI

**Files:**
- Modify: `backend/portfolyzer/strategy.py` (add `evaluate`)
- Modify: `backend/portfolyzer/report.py` (`_lookthrough` totals, `_strategy_inputs`, `portfolio()` params and key)
- Modify: `backend/portfolyzer/__main__.py` (`report --zerodha-new-money INR`)
- Test: `backend/tests/test_strategy_report.py`

**Interfaces:**
- Consumes: everything from Tasks 1–4; `report._lookthrough`, `report._sources`, `store.T212_ACCOUNT`.
- Produces:
  - `evaluate(strategy: Optional[Strategy], problems: list[str], inputs: Inputs, journal: dict, zerodha_new_money_inr: Optional[Decimal] = None) -> Optional[dict]` — `None` when `strategy is None and not problems`. Output keys: `problems, profile, base_eur, drift` (dimension → rows; `sector` → `sector_drift` output), `breaches, new_money, excluded, theses, watchlist, changes, journal`.
    - `new_money = {trading212: {...} | {reason}, zerodha: {...} | {reason} | None}`. Trading 212 part: `{cash_eur, buffer_eur, available_eur, cash_data_as_of, cash_refreshed, dimension, split: [{key, eur}]}`; reason when available ≤ 0, no T212 account, or primary dimension invalid. The split uses `round_to_total` to cents. Zerodha part only when an INR amount is given: computed **after** applying the T212 split to `values`, eligible = `zerodha_buckets`, EUR amount = INR / `inr_per_eur`; output `{amount_inr, dimension, split: [{key, inr}]}` rounded to paise via `round_to_total`; reason when there is no INR rate.
    - `theses`: `[{isin, name, held: bool, thesis}]` (`held` from `inputs.held`).
  - `report.portfolio(session, as_of=None, tags_path=DEFAULT_PATH, strategy_path=strategy.DEFAULT_PATH, journal_dir=strategy.JOURNAL_DIR, zerodha_new_money_inr: Optional[Decimal] = None, today: Optional[date] = None) -> Optional[dict]` — adds `"strategy"`. `today` defaults to `date.today()`.
  - `_lookthrough(...)` additionally returns the full company totals and sector totals it already computes (`companies`, `lt_sectors` without `Cash`) so `_strategy_inputs` can use them; the public JSON is unchanged.
  - `_strategy_inputs(...) -> strategy.Inputs`: base = valued holdings with tags; `buckets` from tags; `sectors`/`companies` from look-through **minus unclassified direct holdings** (subtract their value from the `No sector` bucket and drop their company key); `excluded` = unvalued (`reason "unvalued"`) and unclassified (`reason "unclassified"`) with `name, symbol, account, eur_value`; T212 cash = that account's `eur_cash`; `cash_data_as_of`/`cash_refreshed` from the T212 entry of `_sources`; `inr_per_eur` from the snapshot's FX rates.
  - CLI: `python -m portfolyzer report --zerodha-new-money 50000` (Decimal via `numbers.to_decimal`; negative → error exit 1).

- [ ] **Step 1: Write failing tests** in `backend/tests/test_strategy_report.py`, reusing the `snapshot_with_etf` setup from `test_lookthrough.py` (import the fixture or move it to `conftest.py` if needed) and writing a strategy file to `strategy.DEFAULT_PATH`:
  - `test_no_strategy_file_gives_null`: `report.portfolio(session)["strategy"] is None`.
  - `test_strategy_section_end_to_end`: region targets covering the fixture's regions → `base_eur` equals the sum of classified holdings' `eur_value` (cash excluded); every `drift["region"]` row present; `new_money.trading212.cash_eur` equals the T212 account's `eur_cash`; split parts sum to `available_eur`.
  - `test_company_limit_counts_lookthrough`: `max_company` set just below Acme's direct + via-ETF weight → one `company` breach for `US0000TEST01` whose weight uses the merged amount; the World ETF itself never appears as a company.
  - `test_unclassified_excluded`: remove one ISIN from the tags → it is in `excluded` with `reason "unclassified"` and not in `base_eur`.
  - `test_stale_cash_is_flagged` (Review Focus 2): a second `refresh(...)` on a later date with `t212_client=None` (Trading 212 carried forward, as in `test_refresh.py`) → `cash_refreshed is False` and `cash_data_as_of` is the first fetch date.
  - `test_zerodha_split_in_inr`: `zerodha_new_money_inr=Decimal("50000")`, `zerodha_buckets [india]` → `split == [{"key": "india", "inr": "50000.00"}]`.
  - `test_cli_flag`: `main(["report", "--zerodha-new-money", "50000"])` returns 0 and the JSON has `portfolio.strategy.new_money.zerodha`; `"-1"` returns 1.
  - `test_buffer_leaves_nothing`: `cash_buffer_eur` ≥ cash → `new_money.trading212` has a `reason`.
- [ ] **Step 2:** Run `venv/bin/python -m pytest tests/test_strategy_report.py -v` → FAIL.
- [ ] **Step 3:** Implement `evaluate`, the report changes and the CLI flag.
- [ ] **Step 4:** Run `make test` → all PASS. Then locally, without a strategy file: `make report | python3 -c "import json,sys; print(json.load(sys.stdin)['portfolio']['strategy'])"` → `None`. (Don't paste real output anywhere.)
- [ ] **Step 5:** Commit `"M15: strategy section in report and --zerodha-new-money"`.

---

### Task 6: Privacy check covers strategy identifiers

**Files:**
- Modify: `tools/privacy_check.py`
- Test: `backend/tests/test_privacy_check.py`

**Interfaces:**
- Produces: `privacy_check.STRATEGY_FILE: Path` (= `REPO/config/strategy.yaml`, monkeypatchable); `_strategy_identifiers(obj) -> Iterator[str]` yielding only values of keys `instrument`, `name`, `isin`, `symbol` (recursively) plus ISIN keys of `theses`.
- Behaviour: files under `data/strategy/` (JSON) and `STRATEGY_FILE` (YAML) contribute **only** identifiers via `_strategy_identifiers` → `_tokens_from`; free text (`reason`, `summary`, `thesis` text, `profile`) never becomes a token. Unreadable → same `SystemExit` as other files.

- [ ] **Step 1: Write failing tests** (extend the `private` fixture with `data/strategy/reviews/2026-12-15-quarterly.json` containing `instrument "Zyxel Widgets Corp"`, `symbol "ZYXW"`, `reason "Stop adding new money here"`, and a strategy YAML with watchlist `name "Quornia Holdings"` and theses key `US00QUOR0012`):
  - `test_strategy_identifiers_are_tokens`: tokens include `"Zyxel Widgets Corp"`, `"ZYXW"`, `"Quornia Holdings"`, `"US00QUOR0012"`.
  - `test_strategy_free_text_is_not_a_token`: `"Stop adding new money here"` not in tokens; a patch adding that line passes `check`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `make test` → PASS; `make privacy-check` → clean.
- [ ] **Step 5:** Commit `"M15: privacy check covers strategy file and journal identifiers"`.

---

### Task 7: Skills, docs and memory

**Files:**
- Create: `.claude/skills/portfolio-strategy/SKILL.md`
- Modify: `.claude/skills/portfolio-review/SKILL.md` (rule 2 + description)
- Modify: `README.md`, `plan.md` (local, not committed), memory file `portfolio-data-local-only.md`

**Content of `portfolio-strategy/SKILL.md`** — implements spec §4 exactly:
- Frontmatter `name: portfolio-strategy`; description lists the triggers from spec §4 and says data stays local except instrument-name web searches.
- **Hard rules 1–10** from spec §4, in that order, rule 2 (search hygiene) and rule 3 (numbers only from `portfolio.strategy`) word-for-word in meaning.
- **Command:** `cd backend && venv/bin/python -m portfolyzer report` (add `--zerodha-new-money <INR>` when the user mentions Zerodha money); `make report` otherwise.
- **Mode a (setup/change):** if `strategy` is null, interview (goals, horizon, risk, cash buffer, what they want more/less of), show current `exposure`, draft the YAML in the conversation using `config/strategy.example.yaml`'s format, write `config/strategy.yaml` only after approval, append a `changes` entry, re-run the report and fix until `strategy.problems` is empty.
- **Mode b (monthly):** stale-data check; ask about `journal.open_suggestions` and update their `status`/`user_note` in the old journal file; then drift outside bands → breaches → `new_money` (say "cash from <cash_data_as_of>, not refreshed" when `cash_refreshed` is false) → urgent sell flags; mention `quarterly_due`; write the journal file.
- **Mode c (quarterly):** everything in b plus research per spec §4c, ETFs first for broad gaps, buyable on T212/Zerodha only, sources cited; write the journal file with `kind: quarterly`.
- **Output order** and the one-line "Claude's research, not licensed financial advice" from spec §4.
- **Journal format:** the JSON shape from Task 4; file name `YYYY-MM-DD-<kind>.json` in `data/strategy/reviews/` (create the folder if missing).

- [ ] **Step 1:** Write the skill. Edit `portfolio-review`: rule 2 becomes "This skill doesn't advise. If the user asks what to buy, sell or change, point them to the strategy skill (`portfolio-strategy`)"; description drops "never gives investment advice" in favour of "descriptive only".
- [ ] **Step 2:** README: status line (descriptive dashboard + strategy skill), Privacy section adds `config/strategy.yaml` and `data/strategy/`, `report --zerodha-new-money` in the Run table, the new files in Layout. `plan.md`: §1 Decisions "Strategy" row → reversed 2026-12-10 with link to the spec; §10 boundaries updated; add **M15** with checkboxes mirroring Tasks 1–7. Memory: update `portfolio-data-local-only.md` — web searches may name instruments, never amounts/quantities/weights/accounts.
- [ ] **Step 3:** Verify: `make test` → all pass; `make privacy-check` → clean; `git status` shows no `config/strategy.yaml` or `data/` files.
- [ ] **Step 4:** Commit `"M15: portfolio-strategy skill; review skill and README updated"`.
- [ ] **Step 5:** With the user, run the skill's setup mode once on real data (in the conversation only) and a monthly check; adjust the skill text from what goes wrong; commit any skill fixes.
