# M17: Companies tab and ETF overlap — design

*2026-12-16. Agreed in conversation; written for the builder. Contains no real holdings: every name, ISIN and number below is made up or generic.*

## 1. Intent

The owner holds several index ETFs and a set of individual shares (Trading 212 and Zerodha). They want to see, in the dashboard:

1. **How much each company matters to the whole portfolio**: one line per company, adding what is held directly and what sits inside each ETF.
2. **How much overlap there is**:
   - **A. shares vs ETFs**: for a company held directly, how much more of it comes through ETFs;
   - **B. ETFs vs each other** (and the direct shares vs each ETF): how much of one is the same companies at the same weights as another.

The prior art the owner pointed at is the etfrc.com "Fund Overlap" page: two fund pickers, two overlapping circles, "overlap by weight", number of overlapping holdings, per fund "holdings" and "% also in the other", and a "sector drift" bar chart (fund 1 minus fund 2).

Today the Exposure tab has a "Largest underlying companies" table (top 15) that does part of (1), but:
- only SPDR ETFs are split (`etf.py`, issuer `ssga`); iShares is gated and other ETFs are `fund: true`, shown as one block, so companies they hold are understated;
- companies are merged by ISIN, so two share classes of one company (e.g. class A and class C) appear as two lines, and a stock held directly as an ADR does not merge with its local listing inside an ETF.

## 2. Goals, non-goals, anti-goals

**Goals**
- Split every held index ETF into its companies, automatically during `make refresh`, including ETFs whose own issuer file is gated, by using **another issuer's file for the same index** (a "proxy").
- One line per company across share classes / listings, via a hand-kept grouping list.
- A new **Companies** tab: the full company table (direct + per-ETF parts) and the overlap panel.
- The strategy's per-company limits use the same improved figures.

**Non-goals**
- No exact per-fund holdings for gated issuers (no manual download step, no scraping behind terms dialogs).
- No advice, targets or judgement on the dashboard ("too concentrated", "sell one ETF"): descriptive only, as for every tab (plan.md §2).
- No history of overlap over time; current snapshot only.
- No new external data beyond issuer holdings files for held ETFs.

**Anti-goals (would be a failure even if it works)**
- A proxy file shown as if it were the fund's own holdings. Every proxied split is labelled as such, with the proxy's date.
- Real holdings, names, URLs or figures in committed code, tests, fixtures or docs (the repo has a public remote; privacy check must pass).
- A failed or changed proxy file blocking a refresh (soft, like SPDR today).
- Amounts appearing while "Hide amounts" is on.

## 3. Constraints (from the project)

- Money is `Decimal`; rounding only for display; missing is not zero (plan.md §3).
- Raw inputs archived under `data/raw/<date>/etf/`; `make rebuild` must reproduce everything. A DB schema change means a rebuild.
- External requests only for issuer files of **held** ETFs (already the accepted exception in plan.md §3.7; a proxy file for a held ETF falls under it).
- Pure, tested Python for all maths (`report.py` / a new module); the frontend only displays and selects.
- Dashboard is localhost-only and read-only.

## 4. Approaches considered

**Data for ETFs without a usable own file**
- **A. Proxy: another issuer's file for the same index (chosen).** Tested 2026-12-16: Xtrackers (DWS) serves gate-free daily XLSX files at `https://etf.dws.com/etfdata/export/DEU/DEU/excel/product/constituent/<ISIN>/`, with ISINs and weights summing to 100%. Physically replicating funds on the same index hold nearly the same weights, so the error is fractions of a percent. Automatic, no extra monthly step. Trade-off: not the fund's own book; sectors come in a German, non-GICS scheme.
- **B. Owner downloads each fund's own file into `data/inbox/` monthly.** Exact, but one more manual step per fund every month, two more formats to parse, and not every issuer offers a clean file. Rejected by the owner.
- Hand-typed top holdings: partial and goes stale. Dropped.

**Overlap measure**
- **Overlap by weight (chosen):** Σ over shared companies of min(weight in X, weight in Y). Standard (etfrc uses it), symmetric, and tiny positions barely count.
- Count-based "X% of names are also in Y": overstates duplication through tiny positions. Not used as a headline.

**Where it lives**
- **New Companies tab (chosen, builder's proposal, owner agreed).** The Exposure tab is already crowded.

## 5. Decisions

### 5.1 Proxy look-through source

- New issuer `xtrackers` in `etf.ISSUERS`, base URL `https://etf.dws.com/`.
- Tag format in `config/instruments.yaml`, extending `lookthrough`:
  ```yaml
  IE00TEST0035: {name: "Tech 100 UCITS ETF (made up)", ..., lookthrough: {issuer: xtrackers, url: "https://etf.dws.com/etfdata/export/DEU/DEU/excel/product/constituent/IE00TEST0043/", file_isin: IE00TEST0043}}
  ```
  `file_isin` (optional) is the ISIN of the fund the file describes. Absent → it is the held ETF's own ISIN (today's SSGA behaviour). Present and different → the split is a **proxy**. Allowed for any issuer.
- Validation of an Xtrackers file (it has no ISIN inside): the URL's last path segment must equal `file_isin` (or the held ISIN); the sheet title is the holdings date (`YYYY-MM-DD`); header row has `Name, ISIN, Country, Currency, …, Type of Security, …, Industry Classification, Weighting`; weights are fractions (×100 to get %); rows whose `Type of Security` is not an equity (e.g. `Cash`) are not constituents and fall into "other"; the weight sum must be within today's `WEIGHT_RANGE`. Rows without a valid ISIN are skipped as today.
- **Which ETFs.** In scope: the held equity index ETFs that are not split today (two at the time of writing; their proxy tags are drafted locally in the private `config/instruments.yaml`, never in the repo), plus any later index ETF whose issuer is Xtrackers itself (then its own file, not a proxy). An ETF for which no suitable proxy exists stays `fund: true`, unsplit, with its reason: that is acceptable, and no second proxy issuer is added now.
- **Physical replication only (decided while writing).** A proxy must be a fund that holds the index shares directly. A swap-based fund's file can list a substitute basket that has nothing to do with the index, and it would pass every format check. The parser cannot reliably tell the two apart, so this is checked by whoever adds the tag (the fund's factsheet says "physical" / "direct replication"; for the two current proxies, the 2026-12-16 files were checked and list the index's own top companies). `config/instruments.example.yaml` and the README say so next to `file_isin`.
- `EtfSource` gains `file_isin` (nullable); the archive manifest records it together with the URL, so `make rebuild` can re-validate a file that has no ISIN inside; the report labels proxied splits: "split using index weights from <proxy fund name>, as of <date>". The proxy fund's name comes from the tag (a new optional `lookthrough.label`, default the issuer's display name + `file_isin`).
- Existing archives: `etf-backfill` today only fills archives that have no `etf/` folder. Extend it so it also adds files for held ETFs **missing** from an archive's `etf/` folder (today's file, its own date shown), then `make rebuild`.

### 5.2 Sectors

All sources must end up in the GICS names already used (`tags.SECTORS`), otherwise sector bars and sector differences don't line up.
- A fixed mapping from the Xtrackers German categories to GICS: Technologie → Information Technology, Telekommunikation → Communication Services, Verbrauchsgüter → Consumer Discretionary, Basiskonsumgüter → Consumer Staples, Gesundheitswesen → Health Care, Finanzdienstleister → Financials, Industrieunternehmen → Industrials, Grundstoffe → Materials, Energie → Energy, Versorgungsunternehmen → Utilities, Immobilien → Real Estate, unbekannt → none. An unknown category → none, plus one note per file listing the unmapped names.
- Per company the sector is taken in this order: the owner's tag (direct holdings) → a GICS source (SSGA) for the same company → the mapped proxy category → none. Known imperfection: the German "Technologie" bucket also holds companies GICS calls Communication Services; the precedence fixes this wherever the company also appears in a GICS source.

### 5.3 Company grouping

- New optional top-level section in `config/instruments.yaml`:
  ```yaml
  companies:
    Example Holdings: [US0000TEST11, US0000TEST29]   # two share classes
    Sample Semiconductor: [TW0000TEST05, US0000TEST37]  # local share + ADR
  ```
  Display name → ISINs. Validated like the rest of the file (ISIN format, an ISIN in at most one group). Ungrouped ISINs are their own company, keyed by ISIN as today.
- Grouping applies everywhere companies are counted: the company table, overlap (a group counts as one company on each side; its weight on a side is the sum of its members), and the strategy's `max_company` check (keys become the group name or the ISIN).
- Display name: the group name, else the owner's tag/broker name, else the issuer file's name (today's rule).

### 5.4 Backend output (`make report` and the dashboard API)

A new `companies` section (the old `lookthrough.top_companies` moves here; the sector bars stay in `lookthrough`):
- `rows`: **every** company (not top 15), sorted by total EUR descending: key, name, member ISINs, sector, total EUR, share of the portfolio total, direct EUR, and EUR per ETF (by ETF name). Shares use the same total as the rest of the report (holdings + cash), so cash, gold/silver and unsplit funds are separate blocks and everything adds to 100%.
- `blocks`: the non-company parts (cash, commodities, funds still not split, "other inside ETFs") with EUR and share, so the table can show what the remaining percentage is.
- `sources`: one entry per ETF: split or not, own file or proxy (with label), holdings date.
- `overlap`:
  - `sides`: every split ETF plus `direct` ("Your direct shares": all directly held equities, i.e. not funds, not gold/silver/cash, each weighted by its EUR value over their sum). Each side: name, number of companies, sector weights.
  - `pairs`: for every unordered pair of sides: overlap by weight (Σ min of the two weights, in %), number of shared companies, for each side the share of its weight in companies the other side also holds, sector difference (side 1 minus side 2, per GICS sector), and the top 10 shared companies with both weights.
  - Weights inside an ETF are the file's weights (%) as is; cash/other lines are not companies and so never overlap.
- Unsplit funds appear in `sources` (with the reason) but not as overlap sides. Two held ETFs split with the same proxy file overlap ~100%, and the pair carries a note saying so.
- **Size (decided while writing).** The dashboard API returns every company row. `make report` (read by the review and strategy skills, which load the whole JSON) returns only the top 25 company rows plus `companies_count`, `blocks`, `sources` and the full `overlap` section (a handful of sides, so it stays small). Its top-10 shared lists are unchanged. A new `--all-companies` flag on `report` prints every row. The strategy's `max_company` check always uses all companies internally, independent of what is printed.
- **Sector bars.** The sector precedence of §5.2 also feeds the Exposure tab's sector bars and the strategy's `max_sector`, so all views agree.
- All maths in a pure, tested module (e.g. `portfolyzer/companies.py`), called from `report.py`.

### 5.5 Companies tab (frontend)

New tab "Companies" after Exposure.
1. **Source line**: what each ETF was split with ("✓ own issuer file", "✓ index weights from <label>", "– not split: <reason>"), with dates.
2. **Company table**: search box (name or ISIN); columns company (member ISINs as subtext), sector, total EUR, share, and a stacked bar split into direct / each ETF, with the parts in a tooltip. Shows the largest first; long list paged or "show all" (builder's call). Under the table, the non-company blocks with their share. Amounts masked by "Hide amounts" (shares stay).
3. **Overlap panel**, modelled on the etfrc page: pickers Fund 1 / Fund 2 (the sides), opening on the pair with the highest overlap by weight; two overlapping circles; big "overlap by weight" figure and "shared companies" count; per side "companies" and "% also in the other"; sector difference bars diverging from zero; the shared-companies list. Percentages and counts only, so nothing to mask. One summary line above it: "<n>% of your invested money is in companies you hold in more than one way" (share of total in companies with value from two or more of direct / ETFs).
4. Exposure keeps the sector bars and source line; its company table is removed (it moved here).

Charts follow the repo's existing look (Bars, Treemap); the dataviz skill applies to new charts.

## 6. Also to update

- `README.md` (Dashboard section, tag format, supported look-through issuers), `config/instruments.example.yaml` (made-up `companies:` and an `xtrackers` proxy example).
- `.claude/skills/portfolio-review` and `portfolio-strategy`: mention the companies/overlap sections in `make report` (top 25 rows; `--all-companies` when a specific smaller company matters); the strategy skill notes that `max_company` now counts groups and proxied ETFs.
- Local `plan.md` (not committed): add M17; the owner adds the proxy tags and company groups to the private `config/instruments.yaml` (Claude can draft them locally).
- Tests use synthetic XLSX fixtures only. Run `make privacy-check` after the private config is edited.

## 7. Left to the builder

- Module boundaries and names; exact JSON field names.
- Table paging vs "show all"; circle drawing (proportional area is enough, exact Venn geometry not needed).
- Whether the `label` default is good enough or always required.
- Order of work, as long as each commit keeps `make test` green and the privacy check passing.
