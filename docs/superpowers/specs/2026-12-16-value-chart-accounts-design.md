# Total value over time, split by account — design

*2026-12-16. Small change, agreed in conversation. Contains no real figures: every number below is made up.*

## Intent

The owner wants to see **which account drove each change** in the total, and **how each account develops over time**. Today the Overview tab's "Total value over time" chart has one line (the total) and sits low on the page, below the holdings map and the currency effect. A large jump in the total cannot be traced to an account without opening snapshots one by one.

## Goals, non-goals, anti-goals

**Goals**
- Move the "Total value over time" section up, directly after **Accounts** on the Overview tab.
- Draw one line per account (Trading 212, Zerodha) next to the total, on the same chart.
- On hover, show for the chosen snapshot each series' value **and its change since the previous snapshot**, e.g. "Total +€1,200 · Trading 212 +€1,250 · Zerodha −€50".

**Non-goals**
- No split of a change into new money vs market moves (not in the data today).
- No per-account chart in the account's own currency; everything is in EUR, like the total.
- The Net worth tab's chart (same component, `series="net_worth_eur"`) stays as it is.

**Anti-goals**
- Amounts (values or changes) visible while "Hide amounts" is on.
- An account's colour changing when another account appears or disappears.
- Real figures in committed code, tests or docs.

## Approaches

- **A. Stacked areas** (accounts stacked, top edge = total). Shows composition, but the top band's own ups and downs are hard to read, and a ~17% account becomes a thin strip. Rejected: works against "how each account develops".
- **B. Three lines on one chart** (total + one per account), end labels, per-account change in the tooltip. **Chosen**: answers both goals in one chart and reuses the existing line chart; exact numbers in the tooltip, so no reading slopes. Trade-off: one euro scale, so the smaller account's line looks flatter.
- **C. Small multiples** (total, then one small chart per account, each its own scale). Good per-account trend, but comparing across panels works against "which one drove it". Rejected.

## Design

**Backend** (`report.snapshots`, `/api/snapshots`)
- Each snapshot gains `accounts`: `{account name: EUR total as a decimal string}`, from the valuation that is already computed there (`valuation.accounts[name].eur_total`).
- Each snapshot also gains `total_change_eur` and `account_changes` (`{name: change}`): the change since the previous value of that series, computed with `Decimal` in the backend (the frontend never does arithmetic on amounts, see `format.js`); `null` on the first snapshot and on an account's first appearance; an account missing from a snapshot has no entry and its next change compares with its last earlier value.
- Test: extend `test_snapshots_series` to cover the new field (made-up data from the existing seed).

**Frontend** (`ValueChart.jsx`, `Overview.jsx`)
- Overview: the "Total value over time" section moves to right after Accounts.
- When `series` is the total (`total_eur`), the chart draws the total plus one line per account found in any snapshot. Net worth mode is unchanged.
- Colours follow the account, never its rank: the total keeps `--series-1`; accounts take `--cat-2`, `--cat-3`, … in order of first appearance (oldest snapshot first, ties by name), so an account added later takes the next colour and never shifts the others.
- The total line stays visually primary (as now); account lines are the same 2px weight. Dots: filled/hollow (major/minor) on the total line as now; account lines get small plain dots.
- Each line is named at its right end (direct labels), nudged apart if two ends would overlap; right padding grows to fit the labels. No separate legend box.
- The y-axis spans the smallest to the largest value across all lines (same 15% padding, three ticks as now).
- An account missing from a snapshot leaves a gap in its line at that point (no zero).
- Tooltip: date and version as now, then one row per series: name, value, and the signed change since the previous snapshot (none on the first snapshot). Uses `money()`, so "Hide amounts" masks values and changes.
- Table view ("Show as table"): one EUR column per account after the total; values only, no change columns.

**Left to the builder**: exact label offsets, the nudge rule, dot sizes for account lines, and CSS names.
