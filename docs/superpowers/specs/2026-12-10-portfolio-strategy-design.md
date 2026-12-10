# Portfolio strategy: written plan, monthly check, quarterly research

*Design, 2026-12-10. Milestone M15 (proposed). Replaces the "descriptive only, no advice" rule of 2026-12-02/03.*

## Intent

Until now Portfolyzer only described what the user holds. The user now wants to **invest to a plan**: a written strategy, a regular review that checks the portfolio against it, and concrete suggestions for what to do next. In their words: "a review as well as a future plan", "more market research and diversification, monthly or quarterly".

What the user wants Claude to do:
1. Suggest how to **diversify** the portfolio.
2. **Look for good buys** in the market.
3. Say when something **should be sold**.
4. **Ignore tax** entirely.

## Goals

- A **strategy file** written once, together with Claude, and edited over time. It is what every review is measured against, so advice stays consistent from month to month.
- A **monthly check** (after `make refresh`): drift from targets, limit breaches, where to put this month's new money, urgent sell flags.
- A **quarterly research round**: web research on held instruments and on candidates that fill gaps; buy ideas, sell flags, diversification suggestions.
- A **decision journal** so each review starts from what was suggested last time and what the user did.
- Drift and limit numbers are **calculated in tested code**, not by Claude.

## Non-goals

- **Tax.** Not considered in suggestions, by the user's decision. (Tax reporting stays out of scope as before.)
- **Placing orders.** Nothing trades. The Trading 212 key stays read-only.
- **Dashboard changes.** Everything new lives in Claude Code and `make report`. A drift view on the dashboard can come later if missed.
- **Returns, XIRR, performance vs. index.** Still not possible (deposits are not tracked) and not part of this.
- Daily cadence, price alerts, automation that runs without the user.

## Anti-goals (failure even if it works)

- **Leaking the portfolio.** Any search, file or service outside the machine that carries amounts, quantities, weights or account details.
- **Invented numbers.** A suggestion resting on arithmetic Claude did in its head instead of the report's figures.
- **Advice that ignores the strategy.** Suggestions that contradict the user's own written targets or limits without saying so.
- **Churn.** Telling the user to trade every month. Prefer steering new money; suggest a sale only with a clear, stated reason.
- **False confidence.** "Easy buy" language. Every idea comes with its main risk and a confidence level.

## Constraints (from the project and this conversation)

- **Local only.** Strategy file and journal live on this machine, gitignored, covered by the privacy hooks. Report output and suggestions go only into the Claude Code conversation. No artifacts, docs connectors, Slack, email, memory or commit messages carry any of it.
- **Web search boundary (decided: option A).** Searches **may name instruments** (held or candidate), e.g. "TSMC outlook", "Nifty midcap ETF valuation". They must **never contain amounts, quantities, weights, account names or IDs**, or text pasted from the report. Accepted residual risk: someone seeing all searches of a session could roughly infer what is held. This extends the existing ETF-issuer exception.
- **Buyable universe.** Buy ideas must be buyable on Trading 212 (EU-listed ETFs, US/EU stocks) or Zerodha (Indian stocks and ETFs). No suggestions requiring a new broker.
- **Existing rules that stay:** Decimal money; missing is not zero (unvalued and unclassified holdings are excluded from drift and named, never counted as 0); rebuildable DB; raw inputs archived; tests on synthetic fixtures only; privacy check on commit and push.
- **Not licensed advice.** One line per review says this is Claude's research, not licensed financial advice. No disclaimer on every point.

## Approaches considered

1. **New skill backed by tested code (chosen).** New `portfolyzer/strategy.py` loads and validates the strategy file and computes drift, limit breaches and a new-money split; `make report` gains a `strategy` section. A new `portfolio-strategy` skill does the conversation, judgement and web research. `portfolio-review` stays as the quick descriptive look.
2. **Skill only, no code.** Claude reads the strategy file and `make report` and does the drift arithmetic itself. Cheaper, but suggestions rest on untested, run-to-run-variable arithmetic, which breaks the "use the report's exact numbers" rule. Rejected.
3. **Option 1 plus parallel research agents** for the quarterly round (one per region or holding group). More thorough, several times the tokens. Deferred: can be layered on option 1 later without rework if single-agent research proves shallow.

The user chose **1**.

## Design

### 1. Strategy file: `config/strategy.yaml`

Private (already gitignored by `config/*.yaml`). A made-up `config/strategy.example.yaml` is committed as the format reference, like `instruments.example.yaml`. Plain words plus numbers, editable by hand.

Contents (field names are the builder's call; these are the things it must hold):
- **Profile:** goals in the user's words, time horizon, risk comfort, anything the user wants every review to know.
- **Target mix** on the dimensions the report already computes from `instruments.yaml` tags: `asset_class`, `region`, `exposure_currency` (and optionally `sector`, using the M12 look-through figures). Each target is a weight with a tolerance band, e.g. "india 30% ± 5".
- **Limits:** maximum weight of any single holding; optional maximum per sector and per single company counted *with* look-through (a company held directly and inside ETFs counts once, as in M12).
- **New money:** the user's monthly money goes almost entirely into Trading 212 in EUR and is **already in the account as uninvested cash** when they run `make refresh` (user's answers, 2026-12-10). So new money = Trading 212 cash in the snapshot, minus an optional **cash buffer to keep** (EUR, default 0). No fixed contribution amount is stored, and nothing is double-counted. The split rule: most underweight buckets first.
- **Occasional Zerodha money** (rare): Zerodha cash is not tracked, so the user says it in the conversation and the skill passes it to the report as an INR amount (e.g. `report --zerodha-new-money 50000`). The report then adds a second, separate split for that amount over buckets fillable through Zerodha. Without that argument there is no Zerodha split.
- **Thesis per holding** (my call, see below): one or two lines of why the user holds it, so a review can check whether that reason still holds. Optional per holding.
- **Watchlist:** candidates the user liked but has not bought, each with a short note and the date it was added.
- **Change log:** dated entries for each strategy change ("2026-12-10: created"; "2027-03-02: raised India target to 35% because …").

Validation follows `tags.py`: problems are reported in the report (`config_problems`-style), never crash it. Targets in a dimension must sum to 100%.

**Measurement rules (Claude's calls, from the builder check):**
- **Base = invested money only.** Weights and EUR gaps are measured against valued, classified holdings. Cash is left out of the base and is not a target bucket; uninvested cash feeds `new_money` instead (see below). Unclassified holdings are left out of the base and listed in `excluded`, so targets still sum to 100% over what can be measured.
- **Sector targets** (optional) apply only to sectors known through look-through and direct `sector` tags. The placeholder groups ("Funds (not split)", "Other inside ETFs", "No sector", "Commodities", "Cash") are not targetable; the report states what share of the base they make up, and the skill says sector drift is approximate when that share is large.
- **Limits are soft, and apply to single companies, not funds.** "Max single holding" counts a company once per ISIN across accounts, listings and ETFs (look-through, as in M12). Broad ETFs/funds are not subject to it. Above the limit → "stop adding" (no new money). A sell flag only when above the limit by a sell margin (default: limit × 1.25, configurable). Same two-step rule for sector limits.
- **New money is split on one primary dimension** (default `region`, configurable in the file). The split goes to the most underweight buckets of that dimension; other dimensions are reported, and the skill uses them only to choose *which instrument* fills the bucket (e.g. an India bucket can be filled with an INR- or USD-exposed fund depending on currency drift). The report never produces two contradicting splits.

### 2. `portfolyzer/strategy.py` and the `strategy` report section

Pure functions over the existing `portfolio()` output (exposure, holdings, look-through). No new tables, no schema change, nothing extra stored in the DB.

`make report` (and `report.portfolio` / the CLI JSON) gains `strategy`:
- `null` if `config/strategy.yaml` does not exist (the skill then offers setup).
- `problems`: validation messages.
- `drift`: per dimension and bucket, current weight, target, tolerance, gap in percentage points and in EUR, and whether it is outside the band.
- `breaches`: holdings / sectors / companies over their limits, with current weight and limit.
- `new_money`: the available Trading 212 cash (cash minus buffer), split in EUR across buckets of the primary dimension to close gaps without selling; plus a separate INR split when `--zerodha-new-money` is given. Exact Decimals, rounded to cents only for output, parts summing exactly to the amount split. `null` with a reason when there is nothing to split.
- `excluded`: unvalued and unclassified holdings left out of drift (named, with the reason), so the skill can say the picture is incomplete.
- `thesis` and `watchlist` passed through for the skill.

The API (`/api/...`) may expose the same section for free if it reuses `portfolio()`; no UI work is planned.

### 3. Decision journal: `data/strategy/`

One file per review, e.g. `data/strategy/reviews/2026-12-15-quarterly.md`, with structured suggestions (id, type buy/sell/add/trim/diversify, instrument, reason, strategy rule it serves, main risk, confidence, status `open | done | skipped`, user note) and a free-text summary. The skill writes it at the end of a review and, at the start of the next one, reads the latest open suggestions and asks the user what happened.

`data/` is already gitignored and blocked by the privacy hooks. Requirement for `tools/privacy_check.py`: instrument identifiers that appear in the journal and strategy file (names, symbols, ISINs) should become forbidden tokens, but free-text words must not (they would flood the check with false positives). How to extract them is the builder's call.

This relaxes the review skill's "never write figures to files" rule **only for `data/strategy/`**.

### 4. Skill: `.claude/skills/portfolio-strategy/SKILL.md`

Triggers: "set up my strategy", "update my strategy", "strategy review", "what should I buy/sell", "quarterly review", "diversification", and similar. Three modes, picked from what the user says:

**a. Set up / change strategy.** Interview the user (goals, horizon, risk comfort, contribution, what they want more or less of), explain trade-offs, show the current mix from `make report`, draft `config/strategy.yaml` for approval, write it, and add a change-log entry. On a change, show before/after and log the reason.

**b. Monthly check** (light, local only by default). Run `make report`. Follow up on open journal suggestions. Then: drift outside bands, limit breaches, where this month's new money goes (from `new_money`), and urgent sell flags (limit breach, or a thesis the local data already contradicts). Web search only if something specific needs checking. Write the journal entry.

**c. Quarterly research** (deep). Everything in the monthly check, plus web research:
- each held instrument: recent news, fundamentals, whether its thesis still holds → hold / trim / sell flags;
- gaps from `drift`: find buyable candidates (ETFs first for broad gaps, single stocks only where the strategy allows) → buy ideas;
- watchlist items: still interesting?
- diversification: concentration through look-through, overlap between ETFs, missing regions/sectors.
If more than ~95 days have passed since the last quarterly journal entry, the monthly check suggests running one.

**Hard rules in the skill:**
1. Data stays local (same list as `portfolio-review`), except searches under rule 2.
2. **Search hygiene:** before each search, check it contains no amount, quantity, weight, account name or ID, and nothing copied from the report. Instrument names and tickers are allowed.
3. Use the report's numbers exactly; derived figures are labelled approximate. Drift and splits come from `strategy`, never re-computed by Claude.
4. Every suggestion states: what (instrument, buy/sell/trim/add, size in EUR or as "part of new money"), why, which strategy rule it serves, main risk, confidence (low/medium/high), and sources for researched claims.
5. Prefer steering new money over selling. A sale needs a stated reason: limit breach, broken thesis, or deteriorated fundamentals.
6. Buy ideas must be buyable on Trading 212 or Zerodha.
7. Tax is not considered (user's decision); do not add tax caveats.
8. Never call a change in total value a return (deposits are not tracked). No comparisons with indices.
9. Don't run `make refresh` unless asked; flag stale data (> ~35 days) first.
10. One line per review: Claude's research, not licensed financial advice.

**Output:** short and scannable: snapshot and freshness → follow-up on last suggestions → drift and breaches → suggestions (sells, then new-money/buys, then diversification) → watchlist → what to check next time.

### 5. Changes to existing parts

- **`portfolio-review` skill:** stays descriptive. Rule 2 changes from "no advice, ever" to "this skill doesn't advise; for suggestions, use the strategy skill" (and mention it when the user asks for advice).
- **`plan.md`:** record the decision reversal (2026-12-10) in §1 Decisions and §10 boundaries, and add M15.
- **README:** status line ("descriptive only") updated; `config/strategy.yaml` and `data/strategy/` added to the Privacy section; the new skill in Layout.
- **Claude's memory:** the "portfolio data stays local" memory is updated to say that web searches may name instruments but never figures.

## Calls made by Claude (user may correct)

- Strategy file at `config/strategy.yaml`, journal under `data/strategy/`.
- Per-holding **thesis** field, so "the reason you bought it no longer holds" is checkable rather than guessed.
- Monthly = local only by default; quarterly = web research. ~95-day nudge.
- Targets use the existing tag dimensions; sector targets via look-through are optional.
- No dashboard work in this milestone.
- Weights measured on invested, classified money (cash and unclassified excluded and named).
- Limits apply per company (ISIN, with look-through), not to broad funds; soft limit then a 1.25× sell margin.
- New money split on one primary dimension (default region); the others guide instrument choice.
- New money = Trading 212 uninvested cash minus an optional buffer; rare Zerodha money passed in by hand as an INR amount.
- `portfolio-review` kept as a separate, descriptive skill.

## Left to the builder

- Exact YAML field names and validation messages; example file content (made up).
- The new-money split algorithm, as long as it is deterministic, never suggests selling, and its parts sum exactly to the contribution.
- Journal file format details and how the privacy check extracts identifiers from it.
- Tests: synthetic fixtures for drift, bands, breaches (with and without look-through), new-money split, missing/invalid strategy file, unvalued/unclassified exclusion, privacy-check tokens from the journal.
- Branch: `m15-strategy`, after M14 is committed.
