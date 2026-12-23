---
name: portfolio-review
description: Explain the user's local Portfolyzer snapshot in plain language - what they hold, what they are exposed to, and what changed since the previous snapshot. Use when the user asks to "review my portfolio", "what changed this month", "how is my portfolio doing", or similar in this repo. Descriptive only (for suggestions, use portfolio-strategy); never sends the data anywhere.
---

# Portfolio review

The user's portfolio data is private and stays on this machine. You read it locally
and explain it in this conversation. That is the only place it goes.

## Hard rules

1. **Never publish, upload or send the data.** Do not use the Artifact tool, docs or notes
   connectors, Slack/email/calendar tools, web search or fetch, or any other external
   service with any of it, not even "anonymised" percentages. Do not write the report or
   any figures to files in the repo, to memory, or into commit messages.
2. **This skill doesn't advise.** Do not recommend buying, selling, rebalancing, target
   weights or "what to do next", and don't hint at it ("you might consider…"). If the user
   asks what to buy, sell or change, point them to the strategy skill (`portfolio-strategy`,
   e.g. "strategy review"). You can still explain facts or general concepts (what currency
   exposure means, what moved a number).
3. **Report the Returns section's gain with its caveat and completeness; never present a
   change between two snapshots as a return or "performance".** A higher total between
   snapshots may just be new money. Say what moved: quantities (buying/selling), prices
   (in each listing's own currency), and currencies. The gain is value now minus net
   invested over the whole history: not yearly, not a rate of return.
4. **Missing is not zero.** Mention unvalued or unclassified holdings and data notes. Never
   treat them as 0.
5. **Don't run `make refresh` unless the user asks.** It calls the Trading 212 API and
   writes a new snapshot. If the data looks stale, tell them and offer to refresh.

## Steps

1. From the repo root, run `make report`. It prints JSON and has no side effects. If it fails
   with "no snapshot found", tell the user to download the Zerodha Console holdings export to
   `data/inbox/` and run `make refresh`, then stop.
2. Read the JSON:
   - `today`, `snapshot_age_days`: if the snapshot is more than ~35 days old, say so first.
   - `portfolio.version`, `portfolio.major`, `portfolio.sources[]`: the snapshot's version. A major
     version (1, 2…) means every account has fresh data; a minor one (1.1, 1.2…) means at least one
     account's data was carried forward or is the same export again. For each account with
     `refreshed: false`, say its data is unchanged since version `since_version` (`since_as_of`) and
     give `data_as_of`, so a carried account isn't read as current.
   - `portfolio`: `total_eur`, `holdings_eur`, `cash_eur`, `accounts[]` (native-currency
     holdings, EUR total, cash, price sources/dates), `holdings[]` (per listing: quantity, price,
     local value, local P&L and %, FX rate, EUR value, weight, tags, `opened_at` (Trading 212 only),
     `long_term_quantity` (Zerodha only), and `broker` (Trading 212 only: value, cost and
     `fx_impact` in the account currency, as the broker reports them)), `exposure` (asset_class,
     exposure_currency, region, account with EUR value and weight), `fx_rates`/`fx_date` (ECB),
     `unvalued`, `unclassified`, `notes`, `config_problems`.
   - `changes_since_previous`: `null` if there is nothing to compare with. It compares with the
     *baseline*, not necessarily the previous snapshot: `compared_with` is "previous major version" or
     "start of this version" (`from_version` → `to_version`); say which. Accounts with
     `refreshed: false` have the same data in both, so their holdings are left out and any EUR change
     there is currency only. Otherwise `from`/`to`/`days`,
     total/account changes, `holdings[]` with `status` (`new`, `closed`, `quantity_up`,
     `quantity_down`, `same_quantity`), `price_change_pct` (own currency), EUR values,
     `fx[]` with `currency_vs_eur_pct` (+ means that currency strengthened against the EUR),
     and `exposure_weights` before/after. Repeat its `caveat` in your own words.
   - `net_worth`: when present (not `null`), describe it: brokerage plus outside assets less
     liabilities (`total_eur`, `by_kind`, `by_currency`), and mention `partial`, `unvalued`,
     `problems` and `stale` rows. It is descriptive context, not a return. `net_worth.emergency`
     (null when there is neither a target nor a marked asset): the assets marked `emergency: true`
     (`assets[]` with `as_of` and `stale`, `held_eur`) against `target_eur` from `plan.yaml`;
     `status` is `covered`, `short` (by `gap_eur`), `no_target` or `nothing_marked`. Say the status,
     the dates of the counted assets, and when a value is stale or the block is `partial`.
   - `returns`: `null` when there are no cash flows (`returns_note` says why). Otherwise
     `accounts[]` with `net_invested`, `value_now`, `gain`, `gain_pct` (in the account's own
     currency), the same in EUR for every account (`net_invested_eur`, `value_now_eur`, `gain_eur`,
     `gain_pct_eur`; at the rate on each deposit day, so they include currency moves, and
     `gain_pct_eur` can differ in sign from `gain_pct` for a non-EUR account), `partial` and `notes`,
     `history` (`first_on`, `last_on`, `complete`), `split_eur` (non-EUR accounts: the EUR gain =
     `stock_eur` (own-currency gain at today's rate) + `currency_eur` (money paid in at today's rate minus
     its EUR value on the deposit days), with `stock_pct`/`currency_pct` that add up to `gain_pct_eur`;
     null when a figure is missing; say how much of the EUR result came from the currency), `xirr` (on each account and on `total_eur`:
     `status` `yearly` / `under_a_year` / `not_available`, `pct` in the account's own currency (EUR on
     the total), `pct_eur`, `since`, `note`, `caution`), `total_eur`, `flows[]` (money in and out) and
     `caveat`. Repeat the `caveat` in your own words. Say which accounts are partial and why
     (the notes), and treat a `null` gain or total as unknown, never 0. Do not annualise the gain
     yourself. Quote `xirr.pct` only when `status` is `yearly`, as a yearly money-weighted return;
     for `under_a_year`, say there is not yet a year of history (the `note` says until when on the total). When `caution` is set, say that most of the money is under a year old, so the yearly rate leans on a short period.
     `benchmarks` (same money in an ETF): `accounts[]` (`account`, `key`, `name`, `symbol`, `currency`,
     `value_now`, `etf_value`, `difference` = your value minus the ETF value, `difference_pct`, `price_date`,
     `partial`, `note`, `caution`), `total_eur[]` (two lines: world + Nifty 50, S&P 500 + Nifty 50) and
     `caveat`. Report the difference and repeat the caveat in your own words. Never say "you should switch":
     the strategy skill decides what to do. When `caution` is set (under a year of history), call the
     difference mostly short-term noise; say when a row is `partial`, and treat a `null` figure as unknown.
   - `contributions`: `null` without a Trading 212 deposit history. Otherwise Trading 212 money in per
     month against `data/strategy/plan.yaml`: `plan_found`, `known_until` (deposits known up to this
     date), `rows[]` (`month`, `planned_eur` or `planned_text`, `status`, `in_eur`/`out_eur` (null = not
     known yet), `diff_eur` = in − out − planned, `so_far` for the month still running, `zerodha_in_inr`)
     and the totals `planned_eur`, `net_eur`, `diff_eur` over finished months with a numeric plan,
     plus the running month once its plan is met (so early in a month it is not yet "behind"). Say whether deposits are ahead of or behind the plan and by how much; a month-end
     transfer can be booked in the next month, so a one-month gap followed by a catch-up is not a miss.
   - `snapshot_totals`: EUR total and version per snapshot (the trend; minor versions include carried-forward data).
3. Write the review. Keep it short and scannable:
   - **Snapshot:** date, version (and what it means if minor), FX date, freshness. Zerodha prices are the previous day's close;
     Trading 212 prices are from the fetch time.
   - **Total and accounts:** EUR total, split into holdings and cash, with each account in its
     own currency and in EUR.
   - **What changed** (only if `changes_since_previous` exists): new/closed positions and
     quantity changes first (the user's own actions), then the largest price moves in local
     currency, then currency moves (e.g. "INR weakened 1.2% vs EUR, which lowered the EUR
     value of the Zerodha account by about €X even where rupee prices were flat"). Use EUR
     amounts that come from the JSON. If you derive a number, say it's approximate.
   - **Holding age / currency effect** (if present): "held since …" for Trading 212 (`opened_at`,
     `held_days`), the long-term share count for Zerodha. Use `portfolio.currency_effect`
     (`pnl` = `price_effect` + `fx_impact`, as reported by Trading 212) and don't re-add the
     numbers yourself. **Caveat:** `fx_impact` covers only the conversion between the account
     currency and the *listing* currency. Name the holdings in `currency_effect.hidden_in_price`:
     they are bought in EUR but move with another currency, so their currency effect sits inside the
     price change. Don't call `fx_impact` a total FX effect.
   - **Markets (context only, optional):** `portfolio.markets` holds index levels (with the date of
     each close) at this and the previous snapshot, plus USD/INR moves against the euro. You may
     mention them as context, but **never compare them with the user's portfolio** or imply
     out- or under-performance (a total gain is not comparable with an index level, so no comparison is valid).
   - **Exposure:** the largest asset-class, currency and region weights. If `portfolio.lookthrough`
     exists, mention the largest sectors (with look-through). Read `portfolio.companies` for the
     underlying companies: the first `rows` (the report shows the top 25; `rows_shown` says how many,
     `count` is the total, and `report --all-companies` lists every row), noting any company held both
     directly and through an ETF (`rows[].direct` and `via`). `multi_way` is the value held in
     companies that appear in more than one place (directly or in several ETFs). From
     `overlap.pairs`, name the pair with the highest `overlap` (a fraction) and what it shares
     (`top_shared`). Name the ETFs that were not split (`sources[].looked_through == false`, with
     its `reason`), and any split by a proxy file (`sources[].proxy`, named by `label`), so the
     picture isn't overstated. There is no `top_companies` field any more. Note that exposure
     currency is the currency a holding's value moves with, not the currency it was bought in.
   - **Diversification:** `portfolio.diversification` has `companies`, `sectors` and `countries`,
     each with `effective` (the effective number: how many equal-sized holdings would spread the
     money the same way, 1 / sum of squared weights; null when nothing is counted), `count`, the
     three biggest in `top` (`weight` is a share of what is counted, not of the portfolio) and
     `coverage` (the share of the portfolio counted: cash, gold/silver, unsplit funds and "Other
     inside ETFs" are left out; sectors also leave out "No sector"; countries do count an unsplit
     fund, as one line under its region's country when it is tagged us, india or taiwan, and leave
     out the europe/global tags and untagged holdings). Describe it ("spread like 40 equal companies out of
     600, based on 85% of the portfolio"); there is no good or bad level, so never call it high or low.
   - **Fund costs:** `portfolio.fund_costs` has `lines` (per fund: `ter_pct` = yearly fee in
     percent, `eur_value`, `yearly_eur`), `yearly_eur` (the total a year), `blended_funds_pct` (on
     the money in funds) and `blended_total_pct` (on the whole portfolio; null while any fund is in `missing`, so never
     quote a whole-portfolio rate then; either may be null), and
     `missing` (funds with no `ter` set: tell the user to add it in `instruments.yaml`). It is an
     estimate at today's value; the fee is taken out of the fund's price, not billed.
   - **Data quality:** anything in `unvalued`, `unclassified`, `config_problems` and `notes`
     (e.g. Zerodha cash is untracked when there is no usable ledger).
4. Use the JSON's numbers exactly (they are exact decimals). Format amounts with their currency
   (€, ₹ with Indian grouping, US$). Don't invent figures that aren't in the report.
