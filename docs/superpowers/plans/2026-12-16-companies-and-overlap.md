# M17 Companies Tab and ETF Overlap Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Split every held index ETF into its companies (own issuer file or a same-index proxy file from Xtrackers), group share classes into one company, and show a Companies tab with the full company table and an etfrc-style pairwise ETF overlap panel.

**Architecture:** `etf.py` gains an `xtrackers` parser and a proxy check (`file_isin`); refresh archives URL and `file_isin` so rebuild reproduces. A new pure module `portfolyzer/companies.py` turns direct holdings + ETF splits into company rows, overlap sides and pairs; `report.py` calls it and also derives the existing sector bars and the strategy's company figures from it. The React app gets a `Companies` tab (table + overlap panel); the company table leaves `LookThrough.jsx`.

**Tech Stack:** Python 3.11, SQLModel/SQLite, openpyxl, pytest; React 19 + Vite (no frontend test runner: lint, build and a browser check).

**Spec:** `docs/superpowers/specs/2026-12-16-companies-and-overlap-design.md` (read it first; section numbers below refer to it).

## Global Constraints

- **Privacy (hard rule):** no real holdings anywhere in committed files — no real fund names, ISINs, URLs, figures. Tests and examples use made-up ISINs of the form `XX00TEST####` / `US0000TEST##` and made-up names. Every commit passes the pre-commit privacy hook; never use `--no-verify`.
- Money is `Decimal`, serialised with `report._s`; rounding only for display; displayed parts must add to the total exactly (use `numbers.round_to_total`).
- Missing is not zero: an ETF that cannot be split stays one block with a reason; unknown sectors are `None` / "No sector", never guessed.
- ETF downloads are soft: a failure is a note, never blocks a refresh.
- External requests only for issuer files of held ETFs (`refresh._held_isins`).
- Weights in JSON output are **fractions** (0.0627 = 6.27%), like every existing `weight` field; constituent weights stored in the DB stay in **percent** (as today).
- Dashboard text is descriptive only: no advice words ("too much", "reduce", "sell").
- Each commit keeps `cd backend && venv/bin/python -m pytest -q` green; frontend commits also pass `cd frontend/client && npm run lint && npm run build`.
- Commit messages start with `M17: `, end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **A proxied ETF whose file fails or changes format** → refresh still saves the snapshot, the ETF shows "not split" with the reason, and it is not an overlap side. (Task 3 test `test_xtrackers_failure_is_soft`.)
2. **Archives made before M17** (manifest `etf` entries without `url`/`file_isin`) → `make rebuild` still reproduces SSGA splits. (Task 3 test `test_old_manifest_without_url_rebuilds`.)
3. **A grouped company held directly as one ISIN and inside an ETF as another** → one row, one overlap key, one strategy `max_company` key; a group listing an ISIN nobody holds is harmless. (Task 4 tests `test_group_merges_share_classes_and_adr`, `test_group_with_unheld_isin`.)
4. **Fewer than two overlap sides** (no direct equities, or only one split ETF) → `pairs == []` and the panel shows a sentence instead of empty pickers. (Task 4 test `test_no_pairs_with_one_side`; Task 7 step.)
5. **"Hide amounts" on** → the company table masks every EUR figure, the overlap panel shows none. (Task 6 and Task 7 browser steps.)

---

### Task 1: Xtrackers parser and proxy check

**Files:**
- Modify: `backend/portfolyzer/etf.py`
- Create: `backend/tests/etf_fixtures.py`
- Test: `backend/tests/test_etf_xtrackers.py` (new)

**Interfaces:**
- Produces:
  - `etf.ISSUERS == {"ssga": "https://www.ssga.com/", "xtrackers": "https://etf.dws.com/"}`
  - `etf.XTRACKERS_SECTORS: dict[str, str | None]` — the 12 entries of spec §5.2 (`"unbekannt": None`).
  - `EtfHoldings` gains `file_isin: str` (the fund the file describes; equals `etf_isin` for an own file) and `unmapped_sectors: tuple[str, ...] = ()`; property `proxy -> bool` (`file_isin != etf_isin`).
  - `parse(issuer: str, body: bytes, held_isin: str, *, file_isin: str | None = None, url: str | None = None) -> EtfHoldings` (third parameter renamed from `expected_isin`; existing callers pass it positionally).
- Test fixture for this and later tasks: `xtrackers_xlsx(as_of="2026-11-27", rows=None, cash=0.005) -> bytes` in a new `backend/tests/etf_fixtures.py` (not in a test module, so `test_lookthrough.py` can import it without a circular import; `test_etf_xtrackers.py` imports `ssga_xlsx`/`ETF` from `tests.test_lookthrough`). Layout as the real file: sheet title = date; row 1 empty; row 2 a disclaimer string; row 3 empty; row 4 header `[None, "Name", "ISIN", "Country", "Currency", "Exchange", "Type of Security", "Rating", "Primary Listing", "Industry Classification", "Weighting"]`; then rows `(n, name, isin, country, ccy, exch, "Aktien", "-", "-", category, fraction)`; plus one `"Cash"` row with ISIN `"-"`. Default rows (made up): `("US0000TEST01","ACME CORP","Technologie",0.6)`, `("US0000TEST19","BOLT INDUSTRIES","Industrieunternehmen",0.25)`, `("CH0000TEST07","DELTA PHARMA","unbekannt",0.095)`, `("DE0000TEST03","ECHO MEDIA","Sonstiges",0.05)`.

- [ ] **Step 1: Write the failing tests**

```python
PROXY = "IE00TEST0043"; HELD = "IE00TEST0035"
URL = f"https://etf.dws.com/etfdata/export/DEU/DEU/excel/product/constituent/{PROXY}/"

def test_parse_xtrackers_as_proxy():
    h = parse("xtrackers", xtrackers_xlsx(), HELD, file_isin=PROXY, url=URL)
    assert (h.etf_isin, h.file_isin, h.proxy, h.issuer, h.as_of) == (HELD, PROXY, True, "xtrackers", date(2026, 11, 27))
    assert [c.isin for c in h.constituents] == ["US0000TEST01", "US0000TEST19", "CH0000TEST07", "DE0000TEST03"]
    assert h.constituents[0].weight == Decimal("60.0")            # fraction x 100
    assert [c.sector for c in h.constituents] == ["Information Technology", "Industrials", None, None]
    assert h.unmapped_sectors == ("Sonstiges",)                     # "unbekannt" is known-unknown, not unmapped
    assert h.other_weight == Decimal("0.5")                         # the cash row is not a constituent

def test_parse_ssga_own_file_is_not_proxy():  # reuse ssga_xlsx from test_lookthrough
    h = parse("ssga", ssga_xlsx(), ETF)
    assert (h.file_isin, h.proxy) == (ETF, False)

def test_ssga_file_isin_may_differ_from_held():
    assert parse("ssga", ssga_xlsx(isin="IE00TEST0050"), ETF, file_isin="IE00TEST0050").proxy is True

@pytest.mark.parametrize("kwargs, body, message", [
    ({"file_isin": PROXY, "url": URL.replace(PROXY, "IE00TEST0068")}, None, "URL is for IE00TEST0068"),
    ({"file_isin": PROXY}, None, "URL needed"),
    ({"file_isin": PROXY, "url": URL}, lambda: xtrackers_xlsx(as_of="Sheet1"), "holdings date"),
    ({"file_isin": PROXY, "url": URL}, lambda: xtrackers_xlsx(rows=[("US0000TEST01", "ACME", "Technologie", 0.4)], cash=0), "add up to 40"),
    ({"file_isin": PROXY, "url": URL}, lambda: b"<html>", "not a readable XLSX"),
])
def test_parse_xtrackers_rejects(kwargs, body, message):
    with pytest.raises(EtfError, match=message):
        parse("xtrackers", (body or xtrackers_xlsx)(), HELD, **kwargs)
```

- [ ] **Step 2: Run them — expect FAIL** (`unsupported issuer 'xtrackers'`, missing `file_isin`)

Run: `cd backend && venv/bin/python -m pytest tests/test_etf_xtrackers.py -q`

- [ ] **Step 3: Implement in `etf.py`**

`parse` dispatches by issuer; both parsers receive `held_isin`, `file_isin or held_isin` as the expected file ISIN, and `url`. SSGA: compare the file's `ISIN:` to the expected file ISIN (existing message format `file is for ISIN X, expected Y`). Xtrackers: `url` required (`EtfError("URL needed to check an Xtrackers file")`); last non-empty path segment must equal the expected file ISIN (`EtfError(f"URL is for {seg}, expected {expected}")`); date = `datetime.strptime(sheet.title, "%Y-%m-%d")` (else `EtfError("sheet title is not a holdings date")`); header row = first row whose cell 1 is `"Name"`; required columns `Name, ISIN, Type of Security, Industry Classification, Weighting, Country, Currency`; weight = `to_decimal(Weighting) * 100`; the **file total** (all rows with a numeric weight, cash included) must lie in `WEIGHT_RANGE`, message `weights add up to {total}%`; constituents are rows with a valid ISIN and `Type of Security` in `{"Aktien", "Equity"}`; sector via `XTRACKERS_SECTORS` — a category not in the map gives `None` and is collected (sorted, unique) in `unmapped_sectors`. Update the module docstring (Xtrackers verified 2026-12-16; proxy = same-index file, physical replication only, checked by whoever tags it).

- [ ] **Step 4: Run the new tests and the old look-through tests — expect PASS**

Run: `cd backend && venv/bin/python -m pytest tests/test_etf_xtrackers.py tests/test_lookthrough.py -q`

- [ ] **Step 5: Commit** — `M17: Xtrackers holdings parser and proxy files`

---

### Task 2: Tags — proxy look-through keys and company groups

**Files:**
- Modify: `backend/portfolyzer/tags.py`
- Test: `backend/tests/test_tags_companies.py` (new)

**Interfaces:**
- Produces:
  - `lookthrough` mapping accepts optional `file_isin` (valid ISIN) and `label` (non-empty string); any other key → problem `lookthrough has unknown keys ...`. `issuer` may be `xtrackers` (comes free from `etf.ISSUERS`).
  - `etf_sources()` unchanged in shape: values now may contain `file_isin` and `label`.
  - `load_company_groups(path: Path = DEFAULT_PATH) -> tuple[dict[str, str], list[str]]` — ISIN → group name from the optional top-level `companies:` mapping; problems for: not a mapping, a name that is not a non-empty string, a value that is not a non-empty list, an invalid ISIN, an ISIN in two groups (`"... in more than one company group"`; first group wins). Missing file or missing section → `({}, [])` (the missing-file problem is already reported by `load_tags`).

- [ ] **Step 1: Write the failing tests**

```python
def test_company_groups(tmp_path):
    p = tmp_path / "i.yaml"
    p.write_text("instruments: {}\ncompanies:\n  Example Holdings: [US0000TEST11, US0000TEST29]\n"
                 "  Sample Semi: [TW0000TEST05, US0000TEST11]\n  Bad: [nope]\n  Empty: []\n")
    groups, problems = load_company_groups(p)
    assert groups == {"US0000TEST11": "Example Holdings", "US0000TEST29": "Example Holdings", "TW0000TEST05": "Sample Semi"}
    assert any("more than one company group" in x for x in problems)
    assert any("Bad" in x and "ISIN" in x for x in problems) and any("Empty" in x for x in problems)

def test_no_groups_section(tmp_path):
    p = tmp_path / "i.yaml"; p.write_text("instruments: {}\n")
    assert load_company_groups(p) == ({}, [])

def test_proxy_lookthrough_tag(tmp_path):
    url = "https://etf.dws.com/etfdata/export/DEU/DEU/excel/product/constituent/IE00TEST0043/"
    p = tmp_path / "i.yaml"
    p.write_text(f"instruments:\n  IE00TEST0035: {{asset_class: equity, region: us, exposure_currency: USD, "
                 f"lookthrough: {{issuer: xtrackers, url: '{url}', file_isin: IE00TEST0043, label: Example 100}}}}\n"
                 f"  IE00TEST0050: {{asset_class: equity, region: us, exposure_currency: USD, "
                 f"lookthrough: {{issuer: xtrackers, url: '{url}', file_isin: bad, colour: red}}}}\n")
    tags, problems = load_tags(p)
    assert tags["IE00TEST0035"].lookthrough["file_isin"] == "IE00TEST0043" and tags["IE00TEST0035"].fund
    assert "IE00TEST0050" not in tags and any("file_isin" in x and "unknown keys" in x for x in problems)
```

- [ ] **Step 2: Run — expect FAIL** (`ImportError: load_company_groups`)

Run: `cd backend && venv/bin/python -m pytest tests/test_tags_companies.py -q`

- [ ] **Step 3: Implement** in `tags.py` (reuse `ISIN_RE`; read the YAML once per call like `load_tags`).

- [ ] **Step 4: Run all backend tests — expect PASS**

Run: `cd backend && venv/bin/python -m pytest -q`

- [ ] **Step 5: Commit** — `M17: proxy look-through tags and company groups`

---

### Task 3: Refresh, archive, store and backfill for proxy files

**Files:**
- Modify: `backend/portfolyzer/models.py` (`EtfSource`), `backend/portfolyzer/store.py:82-95`, `backend/portfolyzer/refresh.py:242-300`, `backend/portfolyzer/__main__.py` (etf-backfill help text only)
- Test: `backend/tests/test_lookthrough.py` (extend)

**Interfaces:**
- Consumes: Task 1 `parse(..., file_isin=, url=)`, `EtfHoldings.file_isin/unmapped_sectors`; Task 2 source dicts `{"issuer", "url", "file_isin"?, "label"?}`.
- Produces:
  - `EtfSource.file_isin: Optional[str] = None` (schema change → `make rebuild` after merge).
  - Manifest `etf` entry: `{isin: {"issuer", "url", "file_isin"}}` (`file_isin` = the source's or the held ISIN). `_load_etfs` passes `url`/`file_isin` from the manifest when present (old entries: SSGA without them still parse).
  - Note when a file has unmapped sectors, added in `_load_etfs` so rebuild reproduces it: `f"ETF look-through: {isin} sector names not mapped: {', '.join(names)}"`.
  - `backfill_etfs(raw_root, fetch, sources)` now also visits archives that already have `etf/`, fetching only held ETFs **missing** from `manifest["etf"]`; it merges into the manifest (existing entries untouched, notes appended) and reports `(archive, added_count, notes)` only for archives where something was attempted.

- [ ] **Step 1: Write the failing tests** (in `test_lookthrough.py`, reuse `_client`, `build_workbook`, `ecb_csv`, `xtrackers_xlsx`; the fixture portfolio holds `ETF`; `PROXY`/`XURL` made up)

```python
def test_proxy_file_is_archived_and_rebuilt(tmp_path):
    # refresh with etf_sources={ETF: {"issuer": "xtrackers", "url": XURL, "file_isin": PROXY}}, fetch -> xtrackers_xlsx()
    # assert manifest["etf"][ETF] == {"issuer": "xtrackers", "url": XURL, "file_isin": PROXY}
    # assert the EtfSource row has file_isin == PROXY; rebuild(); same constituents and file_isin
    # assert any("sector names not mapped: Sonstiges" in n for n in result.notes)

def test_xtrackers_failure_is_soft(tmp_path):
    # fetch returns ssga_xlsx() for the xtrackers source (wrong format)
    # -> snapshot saved, a note "ETF look-through: <ETF> not available", no EtfSource rows

def test_old_manifest_without_url_rebuilds(tmp_path, snapshot_with_etf):
    # strip "url"/"file_isin" from manifest["etf"][ETF] in the archive, rebuild, SSGA constituents still there

def test_backfill_adds_missing_etf_to_existing_folder(tmp_path):
    # archive with SSGA ETF already in etf/; sources add a second held ISIN (use a fixture ISIN the
    # Zerodha/T212 fixtures hold, tagged xtrackers) -> done == [(date, 1, [])], manifest has both,
    # running again -> []
```
Write them as full tests with these assertions.

- [ ] **Step 2: Run — expect FAIL**

Run: `cd backend && venv/bin/python -m pytest tests/test_lookthrough.py -q`

- [ ] **Step 3: Implement** the Produces list. `_fetch_etfs` keeps returning `(raw, notes)` but `raw[isin]` becomes `(source_dict, body)`; `_archive_etfs` writes the manifest entry from it; `store.replace_snapshot` writes `file_isin=holdings.file_isin`.

- [ ] **Step 4: Run all backend tests — expect PASS**

Run: `cd backend && venv/bin/python -m pytest -q`

- [ ] **Step 5: Commit** — `M17: archive and rebuild proxy look-through files; backfill missing ETFs`

---

### Task 4: Pure company and overlap module

**Files:**
- Create: `backend/portfolyzer/companies.py`
- Test: `backend/tests/test_companies.py` (new; pure, no DB)

**Interfaces:**
- Consumes: `etf.Constituent`.
- Produces (all `Decimal`, frozen dataclasses):

```python
@dataclass(frozen=True)
class Direct:            # one directly held equity (not fund/gold/silver/cash), listings already merged by caller or not
    isin: str            # ISIN, or listing symbol when the broker gave none
    name: str
    sector: str | None   # the owner's tag
    eur: Decimal
    classified: bool     # has tags -> counts for the strategy

@dataclass(frozen=True)
class Split:             # one held ETF that has a holdings file in this snapshot
    isin: str; name: str; eur: Decimal; issuer: str; file_isin: str; classified: bool
    constituents: tuple[Constituent, ...]   # weights in percent

GICS_ISSUERS = {"ssga"}   # sector precedence: tag > GICS issuer > mapped proxy > None

@dataclass(frozen=True)
class Row:  key: str; name: str; isins: tuple[str, ...]; sector: str | None
            direct: Decimal; via: dict[str, Decimal]   # ETF name -> EUR
            @property total -> Decimal

@dataclass(frozen=True)
class Side: key: str; name: str; weights: dict[str, Decimal]; sectors: dict[str, Decimal]  # fractions; key "direct" or ETF ISIN

@dataclass(frozen=True)
class Pair: a: str; b: str; overlap: Decimal; shared: int; a_also: Decimal; b_also: Decimal
            sector_diff: dict[str, Decimal]          # a minus b, every sector in either side
            top_shared: tuple[tuple[str, str, Decimal, Decimal], ...]   # (key, name, weight in a, weight in b), max 10
            same_file: bool

@dataclass(frozen=True)
class View: rows: list[Row]                          # sorted by total desc, then name
            sides: list[Side]; pairs: list[Pair]     # pairs sorted by overlap desc
            multi_way_eur: Decimal                   # EUR in companies with >= 2 of (direct, each ETF)
            strategy_companies: dict[str, tuple[str, Decimal]]   # classified parts only
            sector_eur: dict[str | None, Decimal]    # all company money by resolved sector
            strategy_sector_eur: dict[str | None, Decimal]
            etf_other_eur: Decimal; strategy_etf_other_eur: Decimal   # ETF value not assigned to constituents

def build(direct: list[Direct], splits: list[Split], groups: dict[str, str]) -> View
```

Rules (spec §5.2–5.4): company key = `groups.get(isin, isin)`; name = group name, else a `Direct` name, else the first constituent name seen; sector by precedence (tag → constituent from a `GICS_ISSUERS` split → other constituent → None); a split's EUR per constituent = `split.eur * weight / 100`, `etf_other_eur` = `split.eur - sum`; the direct side's weights = each direct company's EUR / sum of direct EUR (side omitted when that sum is 0); an ETF side's weights = summed constituent weights per key / 100; side `sectors` = weights summed by resolved sector (`None` → `"No sector"`); `overlap = Σ min`, `a_also = Σ_{k in both} a.weights[k]`; `same_file` when both sides are splits with equal `file_isin`; `top_shared` ordered by `min` desc then name.

- [ ] **Step 1: Write the failing tests** (made-up data; `D = Decimal`)

```python
def test_rows_merge_direct_and_etfs():
    v = build([Direct("US0000TEST01", "Acme", "Information Technology", D(100), True)],
              [split("IE00TEST0027", "World", D(1000), [("US0000TEST01", 10), ("US0000TEST19", 50)])], {})
    acme = v.rows[0] if v.rows[0].key == "US0000TEST01" else v.rows[1]
    assert (acme.direct, acme.via, acme.total) == (D(100), {"World": D(100)}, D(200))
    assert v.etf_other_eur == D(400) and v.multi_way_eur == D(200)

def test_group_merges_share_classes_and_adr():
    groups = {"US0000TEST11": "Example Holdings", "US0000TEST29": "Example Holdings"}
    v = build([Direct("US0000TEST29", "Example C", None, D(50), True)],
              [split("IE00TEST0027", "World", D(1000), [("US0000TEST11", 5), ("US0000TEST29", 5)])], groups)
    [row] = [r for r in v.rows if r.key == "Example Holdings"]
    assert row.total == D(150) and set(row.isins) == {"US0000TEST11", "US0000TEST29"} and row.name == "Example Holdings"
    assert set(v.strategy_companies) == {"Example Holdings"}

def test_group_with_unheld_isin():
    assert build([], [], {"US0000TEST99": "Nobody"}).rows == []

def test_sector_precedence():
    # same ISIN in an ssga split (GICS "Communication Services") and an xtrackers split (mapped "Information Technology")
    # -> "Communication Services"; with a direct tag "Energy" -> "Energy"

def test_overlap_by_weight_and_also_in():
    a = split("IE00TEST0027", "A", D(100), [("X1", 50), ("X2", 30), ("X3", 20)])
    b = split("IE00TEST0035", "B", D(100), [("X1", 10), ("X2", 60), ("X4", 30)])
    [p] = build([], [a, b], {}).pairs
    assert (p.overlap, p.shared, p.a_also, p.b_also) == (D("0.4"), 2, D("0.8"), D("0.7"))
    assert p.top_shared[0][0] == "X2" and not p.same_file

def test_same_proxy_file_flagged():  # two splits with file_isin equal -> same_file True, overlap 1
def test_no_pairs_with_one_side():   # one split, no direct -> sides has 1, pairs == []
def test_unclassified_parts_left_out_of_strategy():  # Direct(classified=False) not in strategy_companies, in rows
```
Write each with concrete asserts; `split(...)` is a small test helper building `Split` with `issuer="ssga"`, `file_isin=isin`, `classified=True`.

- [ ] **Step 2: Run — expect FAIL** (`ModuleNotFoundError`)

Run: `cd backend && venv/bin/python -m pytest tests/test_companies.py -q`

- [ ] **Step 3: Implement `companies.py`** (docstring: descriptive only, spec link).

- [ ] **Step 4: Run — expect PASS**

Run: `cd backend && venv/bin/python -m pytest tests/test_companies.py -q`

- [ ] **Step 5: Commit** — `M17: pure company rows and ETF overlap`

---

### Task 5: Report integration and `make report` trimming

**Files:**
- Modify: `backend/portfolyzer/report.py` (`portfolio`, `_lookthrough`, `_strategy_inputs`), `backend/portfolyzer/__main__.py` (`report_cmd`, parser)
- Test: `backend/tests/test_lookthrough.py`, `backend/tests/test_strategy_report.py`, `backend/tests/test_changes_and_report_cli.py`

**Interfaces:**
- Consumes: Task 2 `load_company_groups`, Task 3 `EtfSource.file_isin`, Task 4 `build`/`View`.
- Produces (JSON):
  - `portfolio["lookthrough"]`: keeps `etfs`, `sectors`, `sectors_direct`; **drops** `top_companies` and `companies_count`. Each `etfs[]` entry gains `proxy: bool`, `file_isin`, `label` (tag `label`, else `"Xtrackers <file_isin>"` / `"State Street SPDR <file_isin>"` for a proxy, `None` for an own file). `sectors` now uses the resolved sectors from `View.sector_eur` (plus Funds/Commodities/Cash/`Other inside ETFs` blocks as today).
  - `portfolio["companies"]` = `{"rows": [...], "count": int, "blocks": [...], "sources": lookthrough["etfs"], "multi_way": {"eur_value", "weight"}, "overlap": {"sides": [...], "pairs": [...]}}`
    - row: `{"key", "name", "isins", "sector", "eur_value", "weight", "direct", "via": [{"etf", "eur_value"}]}` — `eur_value`/`direct`/`via` rounded so that **all rows + all blocks sum exactly to `total_eur`** (`round_to_total` over every part).
    - blocks: keys `"Cash"`, `"Commodities"`, `"Funds (not split)"`, `"Other inside ETFs"` (unvalued holdings are already outside the total, so they are no block); `{"key", "eur_value", "weight"}`, zero blocks dropped.
    - side: `{"key", "name", "companies": int, "sectors": {sector: weight}}`; pair: `{"a", "b", "overlap", "shared", "a_also", "b_also", "sector_diff", "top_shared": [{"key", "name", "a", "b"}], "same_file"}`.
  - Strategy: `Inputs.companies = View.strategy_companies`, `Inputs.sectors` from `View.strategy_sector_eur` + blocks as today.
  - Group problems are appended to `portfolio["config_problems"]`.
  - `report.trim_companies(section: dict, limit: int = 25) -> dict` returns a copy with `rows[:limit]` and `rows_shown`; `report_cmd` applies it unless `--all-companies` (new flag, help: "print every company row (default: top 25)"). The API (`/api/portfolio`) is not trimmed.

- [ ] **Step 1: Rewrite the failing tests**
  - `test_lookthrough_report`: replace the `top_companies` asserts with the same facts read from `portfolio["companies"]["rows"]` (Acme: `via == [{"etf": "World ETF", ...}]`, direct > 0, `eur_value == direct + sum(via)`), and add `assert sum(rows) + sum(blocks) == total`.
  - New `test_companies_section_with_groups_and_proxy`: tags with a `companies:` group joining two fixture ISINs and a proxy-tagged fixture ETF; asserts one row for the group, `lookthrough.etfs[...]["proxy"] is True` with the label, and one pair in `overlap.pairs` with `a`/`b` among the side keys.
  - `test_strategy_report.py::test_company_limit_counts_lookthrough`: read Acme from `companies.rows`; add a grouped case whose breach `key` is the group name.
  - `test_changes_and_report_cli.py`: `report` prints at most 25 rows and `rows_shown`; `--all-companies` prints all (fixture with > 25 constituents via a synthetic SSGA file, or `limit` exercised through `trim_companies` directly).

- [ ] **Step 2: Run — expect FAIL**

Run: `cd backend && venv/bin/python -m pytest tests/test_lookthrough.py tests/test_strategy_report.py tests/test_changes_and_report_cli.py -q`

- [ ] **Step 3: Implement.** `_lookthrough` becomes an adapter: walk `valuation.holdings` as today to classify each valued holding into a `Split` (ETF with an `EtfSource`), a block (gold/silver → Commodities; tagged `fund` without source → Funds), or a `Direct`; call `companies.build`; build `lookthrough` and `companies` JSON from the `View`. Keep `Direct` per ISIN (merge listings of the same ISIN before building, as the old code did via the ISIN key).

- [ ] **Step 4: Run all backend tests — expect PASS**

Run: `cd backend && venv/bin/python -m pytest -q`

- [ ] **Step 5: Commit** — `M17: companies and overlap in the report; make report shows top 25`

---

### Task 6: Companies tab with the company table

**Files:**
- Create: `frontend/client/src/Companies.jsx`, `frontend/client/src/CompanyTable.jsx`
- Modify: `frontend/client/src/App.jsx` (TABS: `{ key: 'companies', title: 'Companies' }` after Exposure; render), `frontend/client/src/LookThrough.jsx` (remove the company table and its heading; status line shows proxies as `✓ <name>: split using index weights from <label>, as of <date>`), `frontend/client/src/App.css`

**Interfaces:**
- Consumes: `data.companies` (Task 5), `useFormat().money`, `percent`, `day` from `format.js`.
- Produces: `<Companies data={data} />` renders, in order: the source line (same rendering as LookThrough's, extracted into `export function SourceLine({ etfs })` in `LookThrough.jsx` and reused), the multi-way summary line (`"<weight>% of your portfolio is in companies you hold in more than one way"`, weight only — no amount), `<CompanyTable companies={data.companies} />`, and the overlap panel slot (Task 7).
- `CompanyTable`: search input (filters by name or any ISIN, case-insensitive); columns Company (ISINs as `.sub`), Sector (`—` when null), Total (money), Share (`percent(weight, 2)`), Split (a stacked horizontal bar: direct first, then each ETF in `sources` order, fixed colours from the existing palette, `title` tooltip listing each part with money); first 50 rows with a "Show all <count>" button; below the table the blocks as one muted line each (`<key>: <share>`).

- [ ] **Step 1: Implement the components and tab.**
- [ ] **Step 2: Lint and build — expect no errors**

Run: `cd frontend/client && npm run lint && npm run build`

- [ ] **Step 3: Browser check** with `make dev` (real local data, nothing leaves the machine; screenshots stay local): Companies tab shows rows largest first; searching a name narrows the list; with **Hide amounts** (`h`) every EUR in table, tooltip and summary is `€•••` while shares stay; the Exposure tab no longer shows the company table.
- [ ] **Step 4: Commit** — `M17: Companies tab with the full company table`

---

### Task 7: ETF overlap panel

**Files:**
- Create: `frontend/client/src/Overlap.jsx`
- Modify: `frontend/client/src/Companies.jsx`, `frontend/client/src/App.css`

**Interfaces:**
- Consumes: `data.companies.overlap` (Task 5): `sides`, `pairs`.
- Produces: `<Overlap overlap={...} />`:
  - Fewer than 2 sides → one sentence: `"Overlap needs at least two split ETFs, or one split ETF and direct shares."`
  - Two `<select>`s (Fund 1, Fund 2) over `sides` by name; initial pair = `pairs[0]` (highest overlap); choosing the same side in both shows `"Pick two different holdings."`; the pair lookup is order-independent (swap `a_also`/`b_also` and negate `sector_diff` when the user's order is reversed).
  - Left: two SVG circles with equal radius whose horizontal offset shrinks as overlap grows (offset = `2r * (1 - overlap)`); beside them the overlap as `percent(overlap, 0)` with caption "overlap by weight", and `shared` with caption "shared companies".
  - Under it, per side: name, `companies` count, `percent(also, 0)` "also in <other name>".
  - Right: diverging bars of `sector_diff` (Fund 1 minus Fund 2), sorted from most positive to most negative, zero line in the middle, labels with signed percent.
  - Below: shared-companies table (company, weight in Fund 1, weight in Fund 2) from `top_shared`.
  - `same_file` → a muted note `"Both are split with the same index file, so they overlap fully by construction."`
  - No money anywhere in the panel.

- [ ] **Step 1: Implement.** Use the dataviz skill's guidance for the diverging bars and circles (colours from the existing palette in `App.css`).
- [ ] **Step 2: Lint and build — expect no errors**

Run: `cd frontend/client && npm run lint && npm run build`

- [ ] **Step 3: Browser check:** the panel opens on the highest-overlap pair; switching pickers (both orders) updates every number consistently; sector bars sum to ~0; hide-amounts changes nothing in the panel; at a narrow window width (≈ 800 px) the panel stacks instead of overflowing.
- [ ] **Step 4: Commit** — `M17: ETF overlap panel`

---

### Task 8: Docs, example config and skills

**Files:**
- Modify: `README.md` (Dashboard: new Companies tab bullet; Exposure: company table moved; Instrument tags: `lookthrough.file_isin`/`label`, issuer `xtrackers`, the physical-replication rule, `companies:` groups; `make report` options: `--all-companies`; `etf-backfill` now also adds missing ETFs), `config/instruments.example.yaml` (made-up `xtrackers` proxy entry and a `companies:` section, header comments), `.claude/skills/portfolio-review/SKILL.md:83-86` (read `portfolio.companies`: top rows, `multi_way`, highest-overlap pair; `top_companies` no longer exists), `.claude/skills/portfolio-strategy/SKILL.md` (lines ~95, ~126, ~149: `companies` section and overlap pairs for the diversification step; `max_company` keys can be group names; `--all-companies` when a smaller company matters)
- Test: `backend/tests/test_tags_companies.py` — add `test_example_file_is_valid`: `load_tags` and `load_company_groups` on `config/instruments.example.yaml` return no problems.

- [ ] **Step 1: Write the example-file test; run — expect FAIL** (no `companies:`/xtrackers example yet, or passes trivially — then make it assert the example contains at least one group and one `xtrackers` source).
- [ ] **Step 2: Update the files.**
- [ ] **Step 3: Run all backend tests and the privacy check — expect PASS / clean**

Run: `cd backend && venv/bin/python -m pytest -q && cd .. && make privacy-check`

- [ ] **Step 4: Commit** — `M17: README, example tags and skills for companies and overlap`

---

### Task 9: Local setup with the real data (main session only, not a subagent)

Private files; nothing from this task is committed.

- [ ] **Step 1:** Draft the proxy `lookthrough` entries (the two Xtrackers ISINs/URLs checked during brainstorming; confirm on each factsheet that the fund replicates physically) and the `companies:` groups (share classes, ADR + local listing seen in the company list) for `config/instruments.yaml`; show the owner the diff and write it only after they approve.
- [ ] **Step 2:** `cd backend && venv/bin/python -m portfolyzer etf-backfill` then `make rebuild` (schema change). Expect each archive to report the added ETFs; rebuild completes without errors.
- [ ] **Step 3:** `make report` — no `config_problems`, both ETFs `looked_through: true` with `proxy: true`, no unmapped-sector notes (else extend the map in a follow-up commit).
- [ ] **Step 4:** `make dev` and walk the Companies tab with the owner (hide-amounts on and off).
- [ ] **Step 5:** `make privacy-check` (new private tokens now exist) over the branch; update the local `plan.md` (M17 line, open items).
