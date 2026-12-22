from decimal import Decimal

from sqlmodel import Session

from portfolyzer import report
from portfolyzer.db import engine
from portfolyzer.tags import DEFAULT_PATH
from tests.test_lookthrough import ETF, TAGS, snapshot_with_etf  # noqa: F401 (fixture)


def test_fund_costs_section(snapshot_with_etf):
    DEFAULT_PATH.write_text(TAGS.replace("lookthrough: {issuer: ssga", "ter: 0.2, lookthrough: {issuer: ssga"))
    with Session(engine) as session:
        portfolio = report.portfolio(session)
    costs = portfolio["fund_costs"]
    [line] = costs["lines"]
    world = Decimal(line["eur_value"])
    assert (line["isin"], line["ter_pct"]) == (ETF, "0.2") and world > 0
    assert Decimal(line["yearly_eur"]) == (world * Decimal("0.002")).quantize(Decimal("0.01"))
    assert {m["isin"] for m in costs["missing"]} == {"GB00TEST0035", "INFTEST00037"}  # unsplit fund, gold
    assert sum(Decimal(x["yearly_eur"]) for x in costs["lines"]) == Decimal(costs["yearly_eur"])
    assert costs["funds_eur"] == line["eur_value"]
    assert costs["blended_funds_pct"] == "0.200"
    assert costs["blended_total_pct"] is None  # two funds have no fee: a whole-portfolio rate would be too low


def test_fund_costs_without_fees(snapshot_with_etf):
    with Session(engine) as session:
        costs = report.portfolio(session)["fund_costs"]
    assert costs["lines"] == [] and costs["yearly_eur"] == "0.00"
    assert costs["blended_funds_pct"] is None and costs["blended_total_pct"] is None
    assert {m["isin"] for m in costs["missing"]} == {ETF, "GB00TEST0035", "INFTEST00037"}
