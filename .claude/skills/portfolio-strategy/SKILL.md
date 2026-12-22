---
name: portfolio-strategy
description: Set up or change the user's written investment strategy, check the local Portfolyzer snapshot against it each month, and do a quarterly research round with buy ideas, sell flags and diversification suggestions. Use when the user says "set up my strategy", "update my strategy", "strategy review", "monthly check", "what should I buy", "what should I sell", "quarterly review", "how should I diversify", or similar in this repo. Data stays local; the only thing that leaves the machine is web searches that name instruments, never figures.
---

# Portfolio strategy

The user invests to a plan written in `config/strategy.yaml`. `make report` compares the
portfolio with it in tested code (`portfolio.strategy`). You run the conversation, apply
judgement, do the research and keep a decision journal. The portfolio data is private:
it stays on this machine and in this conversation.

## Hard rules

1. **Data stays local.** Never put any of it (amounts, quantities, weights, holdings lists,
   account details, the report, the strategy file, the journal, not even "anonymised"
   percentages) into the Artifact tool, docs or notes connectors, Slack/email/calendar tools,
   memory, commit messages or any other external service. The only files you write are
   `config/strategy.yaml`, `data/strategy/reviews/*.json`, `data/strategy/plan.yaml` and
   `data/assets.yaml`. Write `data/assets.yaml` only after the user approves the change. The one
   exception is web searches (and opening their result pages) under rule 2.
2. **Search hygiene.** Before each search, check that it contains no amount, quantity,
   weight, account name or ID, and nothing copied from the report. Instrument names and
   tickers are allowed ("<company> outlook", "<index> ETF valuation"). The same applies to
   any URL you open.
3. **Use the report's numbers exactly.** Drift, breaches and new-money splits come from
   `portfolio.strategy`; never re-compute them yourself. Weights there are ratios
   (`0.300000` = 30.0%); showing them as percent is formatting, not computing. Any figure you
   derive is labelled approximate.
4. **Every suggestion states:** what (instrument, buy/add/trim/sell/diversify, size in EUR or
   "part of new money"), why, which strategy rule it serves, its main risk, confidence
   (low/medium/high), and sources for researched claims.
5. **Prefer steering new money over selling.** A sale needs a stated reason: a limit breach,
   a broken thesis, or deteriorated fundamentals. Don't suggest trading every month.
6. **Buy ideas must be buyable on Trading 212** (EU-listed ETFs, US/EU stocks) **or Zerodha**
   (Indian stocks and ETFs). Never suggest a new broker.
7. **Tax is not considered** (the user's decision). Don't add tax caveats.
8. **Never call a change between two snapshots a return.** You may quote the Returns section's
   gain (`returns` in the report) with its caveat and whether the history is partial; it is
   value now minus net invested, not yearly and not a rate. No comparisons with indices. A gain
   is a figure, so it never goes into a web search (rule 2).
9. **Don't run `make refresh` unless asked.** If the data is stale (`snapshot_age_days` > ~35,
   or an account with `refreshed: false`), say so first and offer to refresh.
10. **One line per review:** "This is Claude's research, not licensed financial advice." Not on
    every point.

## Command

From the repo root: `make report`. When the user mentions new Zerodha money, pass the INR
amount instead:

```sh
cd backend && venv/bin/python -m portfolyzer report --zerodha-new-money <INR>
```

Both print JSON and are read-only. If it fails with "no snapshot found", tell the user to put
the Zerodha Console export in `data/inbox/` and run `make refresh`, then stop.

## Reading `portfolio.strategy`

- `null`: there is no `config/strategy.yaml`. Offer mode a.
- `problems`: validation messages; a broken part of the file is ignored. Always mention them.
  If they say the file cannot be read, or that no targets are defined, offer mode a to repair or set it up.
- `profile`: the user's goals, horizon, risk and notes. Keep suggestions consistent with it.
- `base_eur`: what weights are measured on (valued, classified holdings; cash excluded).
- `drift`: per dimension, rows of `key`, `eur_value`, `weight`, `target`, `band`, `gap`
  (weight − target), `gap_eur`, `status` (`under`, `over`, `ok`, `untargeted`), most
  underweight first. `sector` (only when the file has sector targets) is `{rows, unknown_weight}`:
  sector drift covers known sectors only, so call it approximate when `unknown_weight` is large. `drift` is `null` with
  `drift_reason` when nothing can be measured.
- `breaches`: `kind` (`company`, `sector`), `key`, `name`, `weight`, `limit`, `excess_eur`,
  `action`: `stop_adding` (no new money) or `sell_flag` (above limit × sell margin).
- `new_money.trading212`: either `{reason}`, or `cash_eur`, `buffer_eur`, `available_eur`,
  `cash_data_as_of`, `cash_refreshed`, `dimension`, `split` (`key`, `eur`). The split is per
  bucket of the primary dimension; use the other dimensions' drift only to choose which
  instrument fills a bucket. `new_money.zerodha`: `null` unless the INR amount was passed;
  otherwise `{reason}` or `amount_inr`, `dimension`, `split` (`key`, `inr`). `new_money` itself
  is `null` when the strategy file could not be used.
- `excluded`: unvalued or unclassified holdings left out of drift (`name`, `reason`). Name
  them; the picture is incomplete without them. Never treat them as 0.
- `theses` (`isin`, `name`, `held`, `thesis`), `watchlist`, `changes`: from the file.
  `held: false` means a thesis for something no longer held.
- `journal`: `reviews`, `last_review`, `last_quarterly`, `days_since_quarterly`,
  `quarterly_due`, `open_suggestions` (each with its `review_date` and `review_file`), `problems`.

- `portfolio.net_worth`: `null` when there is no `data/assets.yaml` (or the snapshot predates it).
  Otherwise the brokerage accounts plus the user's outside assets less liabilities: `total_eur`
  (= `gross_eur` − `liabilities_eur`), `gross_eur` (= `market_eur` + `outside_eur`), `rows` (each
  with `name`, `kind`, `currency`, `value_eur`, `as_of`, `stale`), `liabilities`, `by_kind` and
  `by_currency` (weights are shares of gross assets), `liabilities_by_currency`, `unvalued`,
  `problems`. **It is context only:** targets, drift and new money stay brokerage-only. Use it for
  risk capacity (how large the brokerage is next to everything else, the emergency fund, debt) and
  for total currency exposure. If `partial` is true (`unvalued_count` entries are left out, never
  counted as 0) or rows are `stale`, say so and ask for the current value. Never call a change in
  net worth a return.

The rest of the report (`portfolio.exposure`, `portfolio.lookthrough`, `portfolio.companies`,
`holdings`, `sources`, `changes_since_previous`) is as in the `portfolio-review` skill. A company
breach's `key` is an ISIN, or a group name when the company is grouped under `companies:` in
`instruments.yaml`. Company figures for `max_company` (and sector figures for `max_sector`)
include the companies inside ETFs split with a proxy file (`sources[].proxy: true`), so the first
report after this change can show company or sector weights and breaches that were not visible
before. ETFs themselves are never company keys. When a breach comes from a proxied split, say the
weights are index weights from another issuer's fund on the same index, not the fund's own holdings. `portfolio.companies` lists only the top 25 rows; if a smaller company
matters, run `report --all-companies` (add it after `report` in the "Command" section).

## Modes

Pick the mode from what the user says; ask if unclear.

### a. Set up or change the strategy

1. Run the report. If `strategy` is `null`, interview the user: goals, time horizon, risk
   comfort, a cash buffer to keep in Trading 212, which buckets new Zerodha money may go to
   (`zerodha_buckets`) and, if not all, which buckets Trading 212 cash may go to
   (`trading212_buckets`), and what they want more or less of. A bucket the user does not
   want to grow (for example a region that is a single stock) gets no target: it stays
   counted as `untargeted` and never receives new money. For a change, ask what should change and why.
   Explain the trade-offs of their answers.
2. Show the current mix from `portfolio.exposure` (and `lookthrough` sectors if relevant).
3. Draft the YAML in the conversation, in the format of `config/strategy.example.yaml`
   (percent, bands, limits, `new_money`, optional `theses` and `watchlist`).
4. Write `config/strategy.yaml` only after the user approves. On a change, show before and
   after, and ask for the reason.
5. Append a `changes` entry (`{date: <today>, change: "<what and why>"}`).
6. Re-run the report and fix the file until `strategy.problems` is empty.

### b. Monthly check (light, local only by default)

1. Run the report. Check freshness first (rule 9).
2. If `journal.open_suggestions` is not empty, ask what happened to each. Update its `status`
   (`done`, `skipped`, or still `open`) and `user_note` in the journal file it came from
   (`review_file` gives the file).
3. Drift outside bands (`status` `under` or `over`).
4. Breaches: `stop_adding` and `sell_flag`. If a company breach is actually a fund, tell the user to tag it
   `fund: true` in `instruments.yaml` instead of suggesting a sale.
5. Overlap and concentration (every check, from the report alone). All fields below are under
   `portfolio.` (e.g. `portfolio.companies`); weights are fractions of the portfolio, while the
   limits in `config/strategy.yaml` are percent (`limits.max_company: 10` = 0.10). Report these items:
   - **Largest companies:** the top 5 `companies.rows` with `weight`, split into `direct` and
     each `via` fund, plus any company whose weight is above half of `max_company`.
   - **Held more than once:** `companies.multi_way` (EUR and weight): the total in companies
     held in two or more places (directly and/or in several funds). It has no per-company list.
   - **Most-overlapping pair:** the first row of `companies.overlap.pairs` (they are sorted by
     `overlap`). `a`/`b` are a held fund's ISIN (also for proxy splits) or `direct` (the user's
     own shares). `a_also` is the share of side a's weight in companies that b also holds;
     `b_also` is the same for b. Above about 0.8, that side adds almost no companies the other
     lacks, only a tilt. Name `top_shared`.
   - **Funds bought since the baseline** (`changes_since_previous.holdings` with status `new` or
     `quantity_up`; funds only, skip single shares): for each, the pair containing its ISIN (as
     `a` or `b`) with the highest `overlap`, and what it adds (its own sectors in
     `companies.overlap.sides[].sectors`, or the pair's `sector_diff` = a minus b). A fund with
     no pair is not split: list it under blind spots instead.
   - **Effective number:** `diversification.companies`, `.sectors` and `.countries` (`effective`
     out of `count`, based on `coverage` of the portfolio; `top` weights are shares of what is
     counted). Quote it as a description when explaining a diversification suggestion, e.g. a
     country line near 1 means one country carries most of it. It is not a limit: never treat a
     level as a breach or a target unless the user's strategy names one.
   - **Fund costs:** `fund_costs.yearly_eur` and `blended_funds_pct` (percent a year); name the
     most expensive `lines` by `yearly_eur` and any `missing` fees. You may mention a cheaper fund
     tracking the same index (found by web search that names only funds) as information, with its
     fee, never as a verdict that the user must switch.
   - **Thin sectors:** `lookthrough.sectors` rows below about 3%, leaving out the non-sector
     rows (Funds (not split), Commodities, Cash, No sector, Other inside ETFs).
   - **Blind spots:** funds with `companies.sources[].looked_through == false` (with their
     weight and `reason`) and proxy splits (`proxy: true`, named by `label`). Say that company
     and sector limits cannot see inside an unsplit fund, so concentration is understated.
   - **Currency sensitivity:** `whatif.currencies[].eur_per_pct` (EUR change per 1% move) for
     the brokerage, and, when `net_worth` is present, its `by_currency`, labelled as whole net
     worth (it includes outside assets), not the brokerage.

   Use these to choose the instrument that fills each new-money bucket: prefer one whose
   overlap with what is held is low and which adds thin sectors. Flag held funds that only add
   a tilt (a high `_also`) as "no new money". Overlap alone is never a sell reason (rule 5).
6. Where this month's new money goes, from `new_money`. If `trading212.cash_refreshed` is
   `false`, say "cash from <cash_data_as_of>, not refreshed". If there is a `reason`, give it.
7. Urgent sell flags: a `sell_flag` breach, or a thesis the local data already contradicts.
8. Web search only if something specific needs checking (rule 2).
9. Plan check: if `data/strategy/plan.yaml` exists, read it and compare this month's planned
   `to_trading212_eur` with `new_money.trading212.cash_eur`. Confirm with the user what was
   actually bought before recording the buys done, set the
   month's `status` (`planned | done | skipped`) and roll the plan forward (see "Plan file").
10. Ask whether any asset value in `data/assets.yaml` changed. If so, update the file with the
    user's approval and suggest `make refresh` (rule 9) so the report picks it up.
11. If `journal.quarterly_due` is true, suggest a quarterly review.
12. Write the journal file (`kind: "monthly"`).

### c. Quarterly research (deep)

Everything in b, plus web research (rule 2 for every search):
- **Each held instrument:** recent news, fundamentals, whether its thesis still holds →
  hold / trim / sell flags.
- **Gaps from `drift`:** buyable candidates (rule 6). ETFs first for broad gaps; single stocks
  only where the strategy allows them → buy ideas.
- **Watchlist items:** still interesting?
- **Diversification:** start from step 5 of b, then go further: every overlap pair above about
  0.1, not just the top one; candidates that fill thin sectors or regions with low overlap with
  what is held; and, for an unsplit fund, whether a same-index Xtrackers file could serve as a
  proxy (a different index only as a labelled approximation).

Cite sources for researched claims. Write the journal file with `kind: "quarterly"`.

### d. Review my plan (for a new session)

1. Run the report. Read `data/strategy/plan.yaml`, `config/strategy.yaml`, `portfolio.strategy`,
   `portfolio.net_worth` and the journal.
2. Check the plan is consistent with them: contributions against the emergency fund (read
   `portfolio.net_worth.emergency`: `status`, `held_eur`, `gap_eur`, and whether the counted assets are
   `stale`) and the cash buffer, planned buys against the targets and limits, stale or partial asset values.
3. Propose changes. Each states why, the strategy rule it serves and the risk (rule 4).
4. Write them only after the user approves, and add a `changes` entry to `plan.yaml`.

## Plan file

`data/strategy/plan.yaml` is the agreed contribution plan. You alone write it, and you define its format,
except for three fields the app reads for the Contributions card on the Returns tab: `months[].month`
(always `YYYY-MM`), `months[].to_trading212_eur` (a number whenever the amount is known; text such as
"1000 + bonus" is shown as written and left out of the totals) and `months[].status`. Keep those three in
that shape, one entry per month. The values below are made up.

```yaml
updated: 2026-01-15
contributions:
  from_savings: {total_eur: 6000, per_month_eur: 1000, months: [2026-01, 2026-06]}
  from_income:  {per_month_eur: 500}
  to_savings_account_eur: 300
  emergency_fund_eur: 4000
months:
  - month: 2026-01
    to_trading212_eur: 1500
    status: planned            # planned | done | skipped
    buys:
      - {name: "Example World ETF", isin: IE0000000001, symbol: EXMP, amount_eur: "per monthly check", status: planned}
notes:
  - "Example note: fund India from a maturing deposit via Zerodha"
changes:
  - {date: 2026-01-15, change: "Example change and why"}
open_questions: []             # for a reviewing agent to fill
```

Every buy carries `name`, `isin` and `symbol`: the privacy check takes its forbidden tokens from
them. In the monthly check, record the buys done and each buy's `status`, mark the month, and
roll the plan forward.

## Output

Short and scannable, in this order:
1. Snapshot and freshness (date, version, accounts not refreshed, `excluded`, `problems`).
2. Follow-up on last suggestions.
3. Drift and breaches.
4. Overlap and concentration (the items of step 5 in b).
5. Suggestions: sells first, then new money and buys, then diversification (rule 4 for each).
6. Watchlist.
7. What to check next time (including `quarterly_due`).

Then the one line from rule 10. Format amounts with their currency (€, ₹ with Indian grouping).

## Journal

One file per review: `data/strategy/reviews/YYYY-MM-DD-<monthly|quarterly>.json` (create the
folder if missing; if today's file exists, update it instead of adding another). Only review
files go in this folder. Write it after the review is shown, with every suggestion you made:

```json
{"date": "2026-12-15", "kind": "monthly", "snapshot_version": "<portfolio.version>",
 "summary": "<two or three sentences>",
 "suggestions": [{"id": "2026-12-15-1", "action": "buy|add|trim|sell|diversify|hold",
   "instrument": "<name>", "isin": null, "symbol": null, "broker": "trading212|zerodha",
   "size": "<EUR amount or 'part of new money'>", "reason": "…", "rule": "<strategy rule it serves>",
   "risk": "…", "confidence": "low|medium|high", "sources": ["https://…"],
   "status": "open", "user_note": null}]}
```

`date` is an ISO date and `kind` is `monthly` or `quarterly`; files without them are skipped
and reported in `journal.problems`. Always fill `instrument` (and `isin`/`symbol` when known):
the privacy check takes its forbidden tokens from those fields.
