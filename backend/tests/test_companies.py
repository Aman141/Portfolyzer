from decimal import Decimal as D

from portfolyzer.companies import Direct, Split, build
from portfolyzer.etf import Constituent


def split(isin, name, eur, items, issuer="ssga", file_isin=None, sector=None, classified=True):
    cons = tuple(Constituent(i, f"Name {i}", sector, None, None, D(w)) for i, w in items)
    return Split(isin, name, eur, issuer, file_isin or isin, classified, cons)


def test_rows_merge_direct_and_etfs():
    v = build([Direct("US0000TEST01", "Acme", "Information Technology", D(100), True)],
              [split("IE00TEST0027", "World", D(1000), [("US0000TEST01", 10), ("US0000TEST19", 50)])], {})
    acme = v.rows[0] if v.rows[0].key == "US0000TEST01" else v.rows[1]
    assert (acme.direct, acme.via, acme.total) == (D(100), {"IE00TEST0027": D(100)}, D(200))
    assert v.etf_other_eur == D(400) and v.multi_way_eur == D(200)
    assert v.rows[0].total >= v.rows[1].total


def test_group_merges_share_classes_and_adr():
    groups = {"US0000TEST11": "Example Holdings", "US0000TEST29": "Example Holdings"}
    v = build([Direct("US0000TEST29", "Example C", None, D(50), True)],
              [split("IE00TEST0027", "World", D(1000), [("US0000TEST11", 5), ("US0000TEST29", 5)])], groups)
    [row] = [r for r in v.rows if r.key == "Example Holdings"]
    assert row.total == D(150) and set(row.isins) == {"US0000TEST11", "US0000TEST29"} and row.name == "Example Holdings"
    assert set(v.strategy_companies) == {"Example Holdings"}
    assert v.strategy_companies["Example Holdings"] == ("Example Holdings", D(150))


def test_direct_entries_of_one_company_are_summed():
    groups = {"US0000TEST11": "Example Holdings", "US0000TEST29": "Example Holdings"}
    v = build([Direct("US0000TEST11", "Ex A", None, D(30), True),
               Direct("US0000TEST29", "Ex C", None, D(20), False)], [], groups)
    [row] = v.rows
    assert row.direct == D(50)
    assert v.strategy_companies == {"Example Holdings": ("Example Holdings", D(30))}
    assert v.sides[0].weights == {"Example Holdings": D(1)}


def test_group_with_unheld_isin():
    assert build([], [], {"US0000TEST99": "Nobody"}).rows == []


def test_sector_precedence():
    ss = split("IE00TEST0027", "A", D(100), [("US0000TEST01", 10)], sector="Communication Services")
    xt = split("IE00TEST0035", "B", D(100), [("US0000TEST01", 10)], issuer="xtrackers",
               sector="Information Technology")
    assert build([], [xt, ss], {}).rows[0].sector == "Communication Services"
    assert build([], [xt], {}).rows[0].sector == "Information Technology"
    v = build([Direct("US0000TEST01", "Acme", "Energy", D(10), True)], [ss, xt], {})
    assert v.rows[0].sector == "Energy"
    assert build([], [split("IE00TEST0027", "A", D(100), [("X1", 10)])], {}).rows[0].sector is None


def test_sector_totals_and_no_sector_key():
    ss = split("IE00TEST0027", "A", D(100), [("X1", 50), ("X2", 25)], sector="Energy")
    v = build([Direct("X2", "Two", None, D(10), False)], [ss], {})
    assert v.sector_eur == {"Energy": D(85)}
    v2 = build([Direct("Y1", "Why", None, D(10), True)], [], {})
    assert v2.sector_eur == {None: D(10)} and v2.strategy_sector_eur == {None: D(10)}
    assert v2.sides[0].sectors == {"No sector": D(1)}


def test_overlap_by_weight_and_also_in():
    a = split("IE00TEST0027", "A", D(100), [("X1", 50), ("X2", 30), ("X3", 20)])
    b = split("IE00TEST0035", "B", D(100), [("X1", 10), ("X2", 60), ("X4", 30)])
    [p] = build([], [a, b], {}).pairs
    assert (p.overlap, p.shared, p.a_also, p.b_also) == (D("0.4"), 2, D("0.8"), D("0.7"))
    assert p.top_shared[0][0] == "X2" and not p.same_file
    assert p.top_shared[0] == ("X2", "Name X2", D("0.3"), D("0.6"))
    assert p.a == "IE00TEST0027" and p.b == "IE00TEST0035"


def test_same_proxy_file_flagged():
    a = split("IE00TEST0027", "A", D(100), [("X1", 60), ("X2", 40)], file_isin="IE00TEST0100")
    b = split("IE00TEST0035", "B", D(100), [("X1", 60), ("X2", 40)], file_isin="IE00TEST0100")
    [p] = build([], [a, b], {}).pairs
    assert p.same_file and p.overlap == D(1)


def test_no_pairs_with_one_side():
    v = build([], [split("IE00TEST0027", "A", D(100), [("X1", 60)])], {})
    assert len(v.sides) == 1 and v.pairs == []
    assert v.etf_other_eur == D(40)


def test_direct_side_pairs_and_zero_direct_omitted():
    a = split("IE00TEST0027", "A", D(100), [("X1", 50)])
    v = build([Direct("X1", "One", None, D(10), True), Direct("X2", "Two", None, D(30), True)], [a], {})
    assert [s.key for s in v.sides] == ["direct", "IE00TEST0027"]
    assert v.sides[0].name == "Your direct shares"
    assert v.sides[0].weights == {"X1": D("0.25"), "X2": D("0.75")}
    assert v.pairs[0].overlap == D("0.25") and not v.pairs[0].same_file
    assert [s.key for s in build([Direct("X1", "One", None, D(0), True)], [a], {}).sides] == ["IE00TEST0027"]


def test_pairs_sorted_by_overlap_and_sector_diff():
    a = split("IE00TEST0027", "A", D(100), [("X1", 50), ("X2", 50)], sector="Energy")
    b = split("IE00TEST0035", "B", D(100), [("X3", 100)], sector="Utilities")
    c = split("IE00TEST0043", "C", D(100), [("X1", 50), ("X2", 50)], sector="Energy")
    v = build([], [a, b, c], {})
    assert (v.pairs[0].a, v.pairs[0].b) == ("IE00TEST0027", "IE00TEST0043")
    ab = [p for p in v.pairs if p.b == "IE00TEST0035"][0]
    assert ab.sector_diff == {"Energy": D(1), "Utilities": D(-1)}


def test_unclassified_parts_left_out_of_strategy():
    ss = split("IE00TEST0027", "A", D(100), [("X1", 50)], classified=False)
    v = build([Direct("US0000TEST01", "Acme", None, D(10), False), Direct("X9", "Nine", None, D(5), True)],
              [ss], {})
    assert "US0000TEST01" not in v.strategy_companies and "X1" not in v.strategy_companies
    assert {r.key for r in v.rows} == {"US0000TEST01", "X1", "X9"}
    assert set(v.strategy_companies) == {"X9"}
    assert v.strategy_etf_other_eur == D(0) and v.etf_other_eur == D(50)
    assert v.strategy_sector_eur == {None: D(5)}


def test_weights_over_100_percent_are_scaled_down():
    # Issuer files may add up to slightly more than 100% (rounded line weights): never a negative remainder.
    v = build([], [split("IE00TEST0027", "World", D(1000), [("US0000TEST01", "60.3"), ("US0000TEST19", "40.2")])], {})
    by_key = {r.key: r.total for r in v.rows}
    assert v.etf_other_eur == 0 and v.strategy_etf_other_eur == 0
    assert sum(by_key.values()) == D(1000)
    assert by_key["US0000TEST01"] == D(1000) * D("60.3") / D("100.5")
    assert sum(v.sides[0].weights.values()) == 1


def test_weights_under_100_percent_are_left_alone():
    v = build([], [split("IE00TEST0027", "World", D(1000), [("US0000TEST01", "60"), ("US0000TEST19", "39.5")])], {})
    assert v.etf_other_eur == D(5) and {r.key: r.total for r in v.rows}["US0000TEST01"] == D(600)


def test_via_is_keyed_by_etf_isin_not_name():
    a = split("IE00TEST0027", "Same Name", D(100), [("X1", 50)])
    b = split("IE00TEST0035", "Same Name", D(200), [("X1", 50)])
    [row] = build([], [a, b], {}).rows
    assert row.via == {"IE00TEST0027": D(50), "IE00TEST0035": D(100)}


def test_zero_weight_constituent_is_not_held():
    a = split("IE00TEST0027", "A", D(100), [("US0000TEST01", 0), ("X1", 60), ("X2", -1)])
    v = build([Direct("US0000TEST01", "Acme", None, D(10), True)], [a], {})
    assert {r.key for r in v.rows} == {"US0000TEST01", "X1"}
    acme = next(r for r in v.rows if r.key == "US0000TEST01")
    assert acme.via == {} and v.multi_way_eur == 0
    [pair] = v.pairs
    assert pair.shared == 0 and pair.overlap == 0
    assert v.sides[1].weights == {"X1": D("0.6")}


def test_unclassified_direct_is_a_row_but_not_on_the_direct_side():
    v = build([Direct("US0000TEST01", "Acme", None, D(10), True),
               Direct("IE00TEST0043", "Untagged", None, D(30), False)], [], {})
    assert {r.key for r in v.rows} == {"US0000TEST01", "IE00TEST0043"}
    assert v.sides[0].weights == {"US0000TEST01": D(1)}
    assert build([Direct("IE00TEST0043", "Untagged", None, D(30), False)], [], {}).sides == []


def test_country_totals():
    cons = (Constituent("US0000TEST01", "Acme", None, "United States", None, D(10)),
            Constituent("JP0000TEST05", "Cherry", None, "Japan", None, D(30)),
            Constituent("XX0000TEST07", "Nowhere", None, None, None, D(20)))
    v = build([Direct("US0000TEST01", "Acme", None, D(100), True, country="United States")],
              [Split("IE00TEST0027", "World", D(1000), "ssga", "IE00TEST0027", True, cons)], {})
    assert v.country_eur == {"United States": D(200), "Japan": D(300), None: D(200)}


def test_direct_without_country_counts_under_none():
    v = build([Direct("US0000TEST01", "Acme", None, D(100), False)], [], {})
    assert v.country_eur == {None: D(100)}
