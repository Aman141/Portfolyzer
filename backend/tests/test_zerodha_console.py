from datetime import date
from decimal import Decimal

import pytest

from portfolyzer.sources.zerodha import ZerodhaParseError, parse_console_holdings
from tests.zerodha_console_fixture import (
    COLUMNS,
    FAKE_CLIENT_ID,
    build_workbook,
    default_rows,
    holding,
    summary_for,
)


@pytest.fixture
def xlsx(tmp_path):
    def make(*args, **kwargs):
        return build_workbook(tmp_path / "holdings-ZZ9999.xlsx", *args, **kwargs)

    return make


def rejected(path) -> str:
    with pytest.raises(ZerodhaParseError) as info:
        parse_console_holdings(path)
    message = str(info.value)
    assert FAKE_CLIENT_ID not in message  # the Client ID cell is never read
    return message


# --- happy path ---------------------------------------------------------------


def test_parses_positions_with_exact_decimals(xlsx):
    result = parse_console_holdings(xlsx())

    assert result.as_of == date(2026, 11, 30)
    assert result.currency == "INR"
    assert result.price_source == "zerodha_console_prev_close"
    assert result.warnings == []
    assert [p.symbol for p in result.positions] == ["ALPHAIND", "BETAFIN", "GOLDETF-E"]

    alpha = result.positions[0]
    assert alpha.isin == "INETEST00011"
    assert alpha.sector == "BUILDING MATERIALS"
    assert alpha.row == 24
    # Values were stored as Excel floats; they must come back as exact decimals.
    assert alpha.quantity == Decimal("7") and isinstance(alpha.quantity, Decimal)
    assert alpha.avg_price == Decimal("1234.5678")
    assert alpha.close_price == Decimal("1300.25")


def test_etf_suffix_kept_in_symbol_and_isin_is_identity(xlsx):
    gold = parse_console_holdings(xlsx()).positions[2]
    assert gold.symbol == "GOLDETF-E"
    assert gold.isin == "INFTEST00037"
    assert gold.sector == "ETF"


def test_long_term_quantity_is_a_subset_not_added(xlsx):
    beta = parse_console_holdings(xlsx()).positions[1]
    assert beta.quantity == Decimal("120")  # Available, regardless of Long Term = 20


def test_empty_portfolio(xlsx):
    result = parse_console_holdings(xlsx(rows=[], summary={"Invested Value": 0, "Present Value": 0, "Unrealized P&L": 0}))
    assert result.positions == []


def test_sector_dash_becomes_none(xlsx):
    rows = default_rows()
    rows[0]["Sector"] = "-"
    assert parse_console_holdings(xlsx(rows)).positions[0].sector is None


# --- mutual funds: out of scope, never silently dropped --------------------------


def test_empty_mutual_fund_sheet_gives_no_warning(xlsx):
    assert parse_console_holdings(xlsx()).warnings == []


def test_mutual_fund_rows_produce_a_warning(xlsx):
    mf = {"Symbol": "SOME FUND", "ISIN": "INFTEST00045", "Quantity Available": 10}
    result = parse_console_holdings(xlsx(mf_rows=[mf, dict(mf, ISIN="INFTEST00052")]))
    assert len(result.positions) == 3
    assert any("2 mutual fund holding(s)" in w and "NOT included" in w for w in result.warnings)


# --- quantities we refuse to guess about ---------------------------------------


@pytest.mark.parametrize(
    "column", ["Quantity Discrepant", "Quantity Pledged (Margin)", "Quantity Pledged (Loan)"]
)
def test_non_zero_discrepant_or_pledged_quantity_is_rejected(xlsx, column):
    rows = default_rows()
    rows[1][column] = 5
    message = rejected(xlsx(rows))
    assert f"row 25 (BETAFIN): {column} is 5" in message


def test_long_term_above_available_is_rejected(xlsx):
    rows = default_rows()
    rows[0]["Quantity Long Term"] = 8
    assert "row 24 (ALPHAIND): Quantity Long Term 8" in rejected(xlsx(rows))


def test_zero_quantity_is_rejected(xlsx):
    rows = [holding("ALPHAIND", "INETEST00011", "X", 0, "10", "11")]
    assert "must be positive" in rejected(xlsx(rows, summary={"Invested Value": 0, "Present Value": 0, "Unrealized P&L": 0}))


# --- integrity checks ------------------------------------------------------------


def test_row_pnl_mismatch_is_rejected(xlsx):
    rows = default_rows()
    rows[2]["Unrealized P&L"] = Decimal("1000.00")
    assert "row 26 (GOLDETF-E): Unrealized P&L 1000" in rejected(xlsx(rows))


def test_row_pnl_within_avg_price_rounding_is_accepted(xlsx):
    # Real exports round Average Price to 4 dp, so P&L can be off by qty × 0.00005.
    rows = default_rows()
    rows[2]["Unrealized P&L"] += Decimal("0.04")  # 850 × 0.00005 = 0.0425
    parse_console_holdings(xlsx(rows))


def test_summary_mismatch_is_rejected(xlsx):
    rows = default_rows()
    summary = summary_for(rows)
    summary["Invested Value"] += Decimal("100")
    assert "summary Invested Value" in rejected(xlsx(rows, summary=summary))


def test_missing_row_detected_by_summary(xlsx):
    rows = default_rows()
    summary = summary_for(rows)
    assert "rows add up to" in rejected(xlsx(rows[:2], summary=summary))


def test_missing_summary_is_rejected(xlsx):
    rows = default_rows()
    summary = summary_for(rows)
    del summary["Present Value"]
    assert "'Present Value' not found" in rejected(xlsx(rows, summary=summary))


# --- format changes ----------------------------------------------------------------


def test_missing_equity_sheet(xlsx):
    assert "sheet 'Equity' not found" in rejected(xlsx(sheet_name="Stocks"))


def test_missing_title_date(xlsx):
    assert "cannot date the snapshot" in rejected(xlsx(title="Holdings Statement"))


def test_missing_column(xlsx):
    columns = [c for c in COLUMNS if c != "ISIN"]
    assert "missing columns ['ISIN']" in rejected(xlsx(columns=columns))


def test_unexpected_column(xlsx):
    assert "unexpected columns ['Exchange']" in rejected(xlsx(columns=COLUMNS + ["Exchange"]))


def test_not_an_xlsx_file(tmp_path):
    path = tmp_path / "holdings.xlsx"
    path.write_text("Instrument,Qty.\nABC,1\n")
    assert "not a readable .xlsx file" in rejected(path)


# --- row values ----------------------------------------------------------------------


def test_all_bad_rows_reported_together(xlsx):
    rows = default_rows()
    summary = summary_for(rows)
    rows[0]["Quantity Available"] = "seven"
    rows[2]["ISIN"] = "GOLD"
    message = rejected(xlsx(rows, summary=summary))
    assert "row 24 (ALPHAIND): Quantity Available: expected a number, got 'seven'" in message
    assert "row 26 (GOLDETF-E): invalid ISIN 'GOLD'" in message


def test_duplicate_isin(xlsx):
    rows = default_rows()
    rows[1]["ISIN"] = rows[0]["ISIN"]
    summary = summary_for(rows)
    assert "ISIN INETEST00011 already appears in row 24" in rejected(xlsx(rows, summary=summary))


def test_missing_price_means_unvalued_not_zero(xlsx):
    rows = default_rows()
    summary = summary_for(rows)
    rows[2]["Previous Closing Price"] = None
    rows[2]["Unrealized P&L"] = None
    result = parse_console_holdings(xlsx(rows, summary=summary))
    gold = result.positions[2]
    assert gold.close_price is None
    assert any("GOLDETF-E" in w and "unvalued" in w for w in result.warnings)
    assert any("not cross-checked" in w for w in result.warnings)


def test_long_term_quantity_is_kept(xlsx):
    alpha, beta, gold = parse_console_holdings(xlsx()).positions
    assert (alpha.long_term_quantity, beta.long_term_quantity, gold.long_term_quantity) == (
        Decimal("7"), Decimal("20"), Decimal("0"),
    )
