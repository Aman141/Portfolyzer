import warnings
from datetime import date
from decimal import Decimal

import pytest

from portfolyzer.etf import EtfError, parse
from tests.etf_fixtures import XTRACKERS_ROWS, without_default_style, xtrackers_xlsx
from tests.test_lookthrough import ETF, ssga_xlsx

PROXY = "IE00TEST0043"
HELD = "IE00TEST0035"
URL = f"https://etf.dws.com/etfdata/export/DEU/DEU/excel/product/constituent/{PROXY}/"


def test_parse_xtrackers_as_proxy():
    h = parse("xtrackers", xtrackers_xlsx(), HELD, file_isin=PROXY, url=URL)
    assert (h.etf_isin, h.file_isin, h.proxy, h.issuer, h.as_of) == (HELD, PROXY, True, "xtrackers", date(2026, 11, 27))
    assert [c.isin for c in h.constituents] == ["US0000TEST01", "US0000TEST19", "CH0000TEST07", "DE0000TEST03"]
    assert h.constituents[0].weight == Decimal("60.0")  # fraction x 100
    assert [c.sector for c in h.constituents] == ["Information Technology", "Industrials", None, None]
    assert h.unmapped_sectors == ("Sonstiges",)  # "unbekannt" is known-unknown, not unmapped
    assert h.other_weight == Decimal("0.5")  # the cash row is not a constituent


def test_sector_fund_industry_names_map_to_health_care():
    # Xtrackers sector funds label rows with industry names instead of sector names.
    rows = [("US0000TEST01", "ACME PHARMA", "Pharmazeutika", 0.5),
            ("US0000TEST19", "BOLT BIO", "Biotechnologie", 0.3),
            ("CH0000TEST07", "DELTA CARE", "Gesundheitswesen: Ausstattung", 0.195)]
    h = parse("xtrackers", xtrackers_xlsx(rows=rows), PROXY, url=URL)
    assert [c.sector for c in h.constituents] == ["Health Care"] * 3 and h.unmapped_sectors == ()


def test_skipped_rows_of_other_types_are_listed():
    rows = XTRACKERS_ROWS + [("US0000TEST27", "SOME FUTURE", "-", 0.002, "Futures"),
                             ("US0000TEST35", "EMPTY LINE", "-", 0, "Anleihen")]
    h = parse("xtrackers", xtrackers_xlsx(rows=rows), HELD, file_isin=PROXY, url=URL)
    assert h.skipped_types == ("Futures",)  # cash is expected; a row with no weight is not listed
    assert "US0000TEST27" not in [c.isin for c in h.constituents]
    assert parse("xtrackers", xtrackers_xlsx(), HELD, file_isin=PROXY, url=URL).skipped_types == ()


def test_missing_default_style_does_not_warn():
    body = without_default_style(xtrackers_xlsx())
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert len(parse("xtrackers", body, HELD, file_isin=PROXY, url=URL).constituents) == 4


def test_parse_ssga_own_file_is_not_proxy():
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
