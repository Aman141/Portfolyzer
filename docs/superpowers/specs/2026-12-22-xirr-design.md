# XIRR on the Returns tab — design

Roadmap step 2, built on M19 (money in/out, Returns tab). Approved 2026-12-22.

## Why

The Returns tab shows gain and gain % against net invested. Neither says how fast the money grew, because they
ignore when each deposit went in. XIRR is the one yearly rate that accounts for that timing. The owner asked for it
by name.

## Goals

- A yearly return (XIRR) per account, in the account's own currency and in EUR, and for the total in EUR, shown on the
  Returns tab next to Gain %.
- Honest for short histories: no yearly rate until there is a year of history (owner's choice, option A).

## Non-goals

- No time-weighted return (roadmap step 7) and no index comparison (step 3).
- No XIRR history or chart: the latest snapshot's figure only, like the rest of the Returns tab.
- No new inputs, no refresh changes. XIRR is computed at report time from the stored flows and values, so
  `make rebuild` reproduces it.

## Anti-goals

- A big yearly number made from a few weeks of data (for example +2 % over 3 weeks shown as +40 % a year).
- A yearly figure the dashboard computes itself: the frontend does no arithmetic on amounts or rates.

## The rule (owner's choice A, details my calls)

- **An account with at least 365 days from its first recorded flow to the snapshot date** gets a yearly XIRR, in its own
  currency and in EUR.
- **An account with less than that** gets no yearly figure. The cell reads "under a year (since <first date>): see Gain %".
  Its Gain % already is the honest return so far. *My call:* no de-annualised money-weighted return for short periods.
  It overstates when most of the money is recent. For example, a small early deposit followed by large recent ones can show
  several times the plain gain %.
- **The total gets a yearly XIRR only when every account has a yearly XIRR in EUR.** Otherwise the cell reads
  "not yet: <account> is under a year old (a year on <first date + 365>)".
- **A partial account's XIRR is partial too:** the row already carries the partial chip. A partial total stays partial.
- *My call:* the year test is 365 calendar days. The value's date is the snapshot date (`as_of`). Zerodha's prices
  can be a few days older (statement date), and the error over a year is negligible.

## How XIRR is computed

- Cash flows from the investor's side, on their dates:
  - a deposit (`in`) is negative;
  - a withdrawal (`out`) is positive;
  - the value now (cash included, as in M19) is positive on `as_of`.
- XIRR is the rate `r > -1` where `sum(cf_i / (1 + r) ** (days_i / 365)) == 0`, with `days_i` counted from the first
  flow. This is the Excel/LibreOffice XIRR convention.
- Own currency: flows' own amounts and `value_local`. Not available when the account's own line is blank (mixed
  currencies, `value_local` None).
- EUR: flows' `amount_eur` (ECB rate on the flow's day, M19) and `value_eur`. Not available when any `amount_eur` is
  missing.
- Total: all accounts' EUR flows plus the total EUR value.
- Solver: a small pure-Python function, no new dependency.
  - Bracketed bisection over `r` in [-0.9999, 100], in floats, to 1e-10, at most 300 iterations.
  - If there is no sign change in the bracket, there is no rate: the result is None with the note
    "no single yearly rate fits these deposits and withdrawals".
  - The result is rounded to 0.01 percentage points as a Decimal, like `gain_pct`.
- *Approaches considered:*
  - **Own solver (chosen):** about 30 lines.
  - **A library** (pyxirr, numpy-financial): rejected, since it adds a compiled dependency for one function.
  - **Computing in the dashboard:** rejected, because it breaks the rule that the frontend does no arithmetic.

## Data shape (report JSON, `portfolio.returns`)

Each account gains:

```
"xirr": {"status": "yearly" | "under_a_year" | "not_available",
         "pct": "<own currency, yearly %>" | null,
         "pct_eur": "<EUR, yearly %>" | null,
         "since": "<first flow date>" | null,
         "note": "<why not shown>" | null}
```

`total_eur` gains:

```
"xirr": {"status": "yearly" | "under_a_year" | "not_available",
         "pct": "<EUR yearly %>" | null,
         "pct_eur": null, "since": "<first flow date>" | null, "note": "<why not shown>" | null}
```

- `under_a_year` on the total means at least one account is under a year. The note names those accounts and the date
  each reaches a year.
- `not_available` covers these cases:
  - no deposits recorded;
  - no cash-flow data;
  - the EUR line is missing;
  - no rate fits.
- A yearly account can still have `pct` or `pct_eur` null, for example a missing EUR line; its note then says why.

The caveat (`returns.CAVEAT`) is reworded. It must no longer say "XIRR comes later". It must say that Gain % is not
yearly and that XIRR weighs each deposit by how long it has been invested, shown once an account has a year of history.

## Screen

```
                 Gain %    Yearly return (XIRR)
Trading 212      +2.0%     under a year (since 1 Mar): see Gain %
Zerodha (INR)    +y.y%     +x.x% a year            [partial]
   in EUR                  +x.x% a year
Total (EUR)                not yet: Trading 212 is under a year old (a year on 1 Mar 2027)
```

A new last column, "Yearly return (XIRR)", is coloured like Gain %. A missing figure uses the existing `Missing` marker
with the note as its reason.

## Also updated

- README: the Returns tab description.
- `.claude/skills/portfolio-review/SKILL.md`: the field descriptions for `xirr`.

## Left to the builder

- Function and constant names.
- The exact UI wording within the strings above.
- Test layout.
